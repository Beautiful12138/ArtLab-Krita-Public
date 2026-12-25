"""Adapt a sealed tile history to the same timeline used by recording bundles."""

from contextlib import closing
from dataclasses import dataclass
from itertools import islice
import zlib

from PIL import Image, ImageChops

from .bulk import _stroke_layer
from .bundle import file_hash, image_hash
from .history_projection import Projector
from .stroke_reveal import StrokePlan, plan_stroke, reveal
from .tile_history import frames, read_history


@dataclass
class _Change:
    base: dict
    box: tuple | None
    length: int
    plan: StrokePlan | None
    rows: list


class HistoryVideo:
    """Index visible changes before allocating time. Spool compressed deltas only."""

    def __init__(self, path, spool, work, *, from_step=0, to_step=None, substrokes=True, renderer="auto"):
        self.directory = path
        self.spool = spool
        self.events = []
        self.bases = {}
        self.changes = []
        digest = file_hash(path)
        with read_history(path) as (db, version, _):
            first, last, count = db.execute("SELECT min(seq),max(seq),count(*) FROM event").fetchone()
            if first != 0 or count != last + 1:
                raise ValueError("Empty or discontinuous tile history")
            if to_step is None:
                to_step = last
            if not 0 <= from_step <= to_step <= last:
                raise ValueError(f"Expected 0 <= from_step <= to_step <= {last}")

        strokes = taps = 0
        previous = None
        with Projector(path, work, native=renderer == "native") as projector, closing(frames(path, start=from_step)) as stream:
            for frame in islice(stream, to_step - from_step + 1):
                canvas, box = projector.apply(frame)
                meta = frame.metadata
                if previous is None or previous.size != canvas.size:
                    key = str(frame.seq)
                    base = dict(file=key, mode="paint", width=canvas.width, height=canvas.height)
                    self.bases[key] = base
                    previous = canvas.copy()
                    if frame.seq == from_step:
                        self.initial = base
                        self.start = canvas.copy()
                        continue
                    self._append(frame, base, None, canvas, None, 1, canvas.width * canvas.height)
                    continue
                stroke = (meta["method"] == "input.stroke" or
                          meta["method"] == "layer.mask" and meta["params"].get("action") == "paint")
                strokes += stroke
                if not box:
                    continue
                # Compare all four channels. RGBA.getbbox() alone misses RGB-only changes.
                delta = ImageChops.difference(previous.crop(box), canvas.crop(box))
                bounds = delta.getbbox(alpha_only=False)
                if bounds is None:
                    continue
                rect = tuple(v + box[i % 2] for i, v in enumerate(bounds))
                patch = canvas.crop(rect)
                plan = plan_stroke(meta["params"]) if stroke else None
                taps += bool(plan and not plan.length)
                parts = plan.parts if plan and substrokes else 1
                red, green, blue, alpha = delta.split()
                mask = ImageChops.lighter(ImageChops.lighter(red, green), ImageChops.lighter(blue, alpha))
                changed = mask.width * mask.height - mask.histogram()[0]
                self._append(frame, base, rect, patch, plan, parts, changed)
                previous.paste(patch, rect[:2])

        if previous is None or frame.seq != to_step or file_hash(path) != digest:
            raise ValueError("History changed during export")
        self.last_hash = image_hash(previous)
        self.manifest = {"recorded_operations": len(self.changes)}
        self.report = dict(history_version=version, history_sha256=digest, from_step=from_step, to_step=to_step,
                           history_strokes=strokes, visible_strokes=sum(c.plan is not None for c in self.changes),
                           visible_strokes_without_motion=taps, native_projections=projector.native_count,
                           local_projections=projector.local_count, effects=sorted(projector.effects),
                           final_rgba_sha256=self.last_hash,
                           stroke_presentation="path_reveal" if substrokes else "endpoints")

    def _append(self, frame, base, box, patch, plan, parts, changed):
        data = zlib.compress(patch.tobytes(), 1)
        self.spool.write(data)
        meta = frame.metadata
        layer = None
        if plan:
            layer = meta["params"].get("mask_uuid") or _stroke_layer(meta)
        rows = []
        for i in range(1, parts+1):
            row = dict(seq=len(self.events), op_seq=len(self.changes), history_step=frame.seq,
                       method=meta["method"], kind="reset" if box is None else "stroke" if plan else "edit",
                       base=base["file"], layer=layer, sub_index=i, sub_total=parts,
                       path_len_px=plan.length if plan else 0, brush_size=plan.size if plan else 0,
                       changed_pixels=changed if i == parts else 0, path_points=[], cursor=None)
            self.events.append(row)
            rows.append(row)
        self.changes.append(_Change(base, box, len(data), plan, rows))

    def projections(self, selected):
        """Expand only scheduled intermediates. Always commit the true endpoint."""
        self.spool.seek(0)
        canvas = self.start.copy()
        yield None, self.initial, canvas, None
        for change in self.changes:
            base, box, plan = change.base, change.box, change.plan
            size = (box[2]-box[0], box[3]-box[1]) if box else (base["width"], base["height"])
            patch = Image.frombytes("RGBA", size, zlib.decompress(self.spool.read(change.length)))
            end = change.rows[-1]
            if box is None:
                canvas = patch
            else:
                if plan and plan.points:
                    rows = [r for r in change.rows[:-1] if r["seq"] in selected]
                    fractions = [r["sub_index"] / r["sub_total"] for r in rows]
                    if rows:
                        partials = reveal(canvas.crop(box), patch, box, plan, fractions)
                        for row, (partial, tip) in zip(rows, partials, strict=True):
                            canvas.paste(partial, box[:2])
                            yield row | dict(cursor=tip, path_points=[tip]), base, canvas, box
                    end = end | dict(cursor=plan.points[-1], path_points=plan.points if not rows else [plan.points[-1]])
                canvas.paste(patch, box[:2])
            yield end, base, canvas, box
        if image_hash(canvas) != self.last_hash:
            raise ValueError("Final video projection differs from the archived step")
