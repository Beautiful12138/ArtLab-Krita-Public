"""Browse committed history steps and compare native projections in a private process."""

import base64
from hashlib import sha256
from io import BytesIO
from itertools import islice
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops

from .replay import _instance
from .tile_history import _unpack, event_metadata, packed_limit, read_history, session_info


def _mark(meta):
    if "mark_id" not in meta or meta["method"] not in ("input.stroke", "layer.fill"):
        return {}
    layer = meta.get("mark_layer")
    if not layer or not any(item["uuid"] == layer for item in meta["layers"]):
        raise ValueError("Mark target missing from the layer tree")
    return dict(mark_id=meta["mark_id"], layer_uuid="{" + layer + "}", part=meta["params"].get("part"))


def _summary(seq, method, detail, checkpoint):
    meta = event_metadata(seq, method, detail)
    params = meta.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("Invalid history parameters")
    # Keep large paths, paint samples and filter settings out of a directory page.
    fields = ("name", "target_layer", "target_uuid", "preset_name", "color", "size", "opacity",
              "action", "effect", "scope", "steps")
    args = {k: params[k] for k in fields if k in params and isinstance(params[k], (str, int, float))}
    if isinstance(params.get("points"), list):
        args["point_count"] = len(params["points"])
    active = next((layer.get("name") for layer in meta["layers"] if layer.get("active")), None)
    return dict(step=seq, method=method, checkpoint=bool(checkpoint), layers=len(meta["layers"]),
                active_layer=active, params=args, **_mark(meta), **session_info(meta))


def _directory(path, allow, start, limit, method, step, reference, part=None, mark_id=None):
    with read_history(path, allow_incomplete=allow) as (db, version, complete):
        latest, = db.execute("SELECT max(seq) FROM event").fetchone()
        if latest is None:
            raise ValueError("No committed history steps")
        for target in (step, reference):
            if target is not None and not db.execute("SELECT 1 FROM event WHERE seq=?", (target,)).fetchone():
                raise ValueError(f"No committed history step {target}")
        marker = "checkpoint" if version >= 5 else "0"
        where, args = ("seq>=?", [start]) if step is None else ("seq=?", [step])
        if method is not None:
            where += " AND method=?"
            args.append(method)
        indexed = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mark'").fetchone())
        source = "event"
        if part is not None or mark_id is not None:
            if not indexed:
                raise ValueError("This archive has no mark index. Use the step directory instead.")
            source = "mark JOIN event USING(seq)"
            where += " AND mark.part=?" if part is not None else " AND mark.id=?"
            args.append(part if part is not None else mark_id)
        query = db.execute(f"SELECT seq,method,detail,{marker} FROM {source} WHERE {where} ORDER BY seq LIMIT ?",
                           [*args, limit + 1])
        # A dense layer tree or a long brush path can make a single event large.
        # Discard its detail before fetching the next row.
        events = [_summary(*row) for row in islice(query, limit)]
        extra = query.fetchone()
        if any((part is not None and event.get("part") != part) or
               (mark_id is not None and event.get("mark_id") != mark_id) for event in events):
            raise ValueError("Mark index does not match the history event")
        return dict(path=str(path), version=version, complete=complete, latest_step=latest, events=events,
                    mark_index=indexed,
                    next_step=extra[0] if extra else None)


def _versions(path, allow, start, limit):
    """Group saves by event before paging, including a session that starts before this page."""
    if type(start) is not int or start < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Expected a nonnegative from_step and limit between 1 and 100")
    with read_history(path, allow_incomplete=allow) as (db, version, complete):
        if version != 7:
            raise ValueError("Version listing requires a v7 history")
        latest, = db.execute("SELECT max(seq) FROM event").fetchone()
        if latest is None:
            raise ValueError("No committed history steps")
        # UNION deduplicates a checkpoint with several saves. The partial
        # checkpoint index avoids scanning every stroke in a long session.
        page = db.execute(
            "SELECT seq FROM event WHERE checkpoint=1 AND method IN ('document.create','session.begin') AND seq>=? "
            "UNION SELECT seq FROM kra_save WHERE seq>=? ORDER BY seq LIMIT ?", (start, start, limit + 1)
        ).fetchall()
        rows = []
        for seq, in page[:limit]:
            event = db.execute("SELECT method FROM event WHERE seq=?", (seq,)).fetchone()
            if event is None:
                raise ValueError("Saved version refers to a missing history step")
            method, = event
            if not rows or method in ("document.create", "session.begin"):
                boundary = db.execute(
                    "SELECT seq,method,detail FROM event WHERE checkpoint=1 AND seq<=? "
                    "AND method IN ('document.create','session.begin') ORDER BY seq DESC LIMIT 1", (seq,)
                ).fetchone()
                if not boundary:
                    raise ValueError("Missing version session boundary")
                session_start = boundary[0]
                session = session_info(event_metadata(*boundary))
                if "session_id" not in session:
                    raise ValueError("Missing history session identifier")
            saved = [key for key, in db.execute("SELECT sha256 FROM kra_save WHERE seq=? ORDER BY sha256", (seq,))]
            if any(not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) for key in saved):
                raise ValueError("Invalid saved KRA digest")
            rows.append(dict(step=seq, method=method, session_start=session_start, session_id=session["session_id"],
                             parent_step=session.get("parent_step"), kra_sha256=saved,
                             can_resume=complete and seq == latest and bool(saved)))
        return dict(path=str(path), version=version, complete=complete, latest_step=latest, versions=rows,
                    next_step=page[-1][0] if len(page) > limit else None)


def _png(data):
    with Image.open(BytesIO(data)) as image:
        return image.convert("RGBA")


def _area(thumb):
    return thumb.get("area") or dict(x=0, y=0, width=thumb["canvas_width"], height=thumb["canvas_height"])


def _crops(client, thumb):
    """Collect full-resolution native pixels in bounded windows without changing the view."""
    region = _area(thumb)
    width, height = region["width"], region["height"]
    if (width, height) == (thumb["width"], thumb["height"]):
        yield (0, 0), base64.b64decode(thumb["base64"], validate=True)
        return
    for y in range(0, height, 2048):
        for x in range(0, width, 2048):
            area = dict(x=x+region["x"], y=y+region["y"], width=min(2048, width-x), height=min(2048, height-y))
            result = client.call("canvas.study", dict(crop_rect=area, max_side=2048))
            if (result["width"], result["height"]) != (area["width"], area["height"]):
                raise ValueError("Unexpected history crop size")
            yield (x, y), base64.b64decode(result["base64"], validate=True)


def _compare(client, work, before, current):
    """Match canvas.study: alpha changes contribute equally to all difference channels."""
    size = current["canvas_width"], current["canvas_height"]
    if (before["canvas_width"], before["canvas_height"]) != size:
        raise ValueError("Cannot compare different history dimensions")
    region = _area(current)
    if region != _area(before):
        raise ValueError("Cannot compare different history regions")
    difference = Image.new("RGB", (region["width"], region["height"]))
    count = 0
    for (x, y), data in _crops(client, current):
        old = _png((work / f"{x}-{y}.png").read_bytes())
        r, g, b, a = ImageChops.difference(old, _png(data)).split()
        rgb = tuple(ImageChops.lighter(channel, a) for channel in (r, g, b))
        maximum = ImageChops.lighter(ImageChops.lighter(rgb[0], rgb[1]), rgb[2])
        count += maximum.width * maximum.height - maximum.histogram()[0]
        difference.paste(Image.merge("RGB", rgb), (x, y))
    bounds = None
    if box := difference.getbbox():
        x, y, right, bottom = box
        bounds = dict(x=x+region["x"], y=y+region["y"], width=right-x, height=bottom-y)
    w, h = current["width"], current["height"]
    board = Image.new("RGBA", (3*w + 8, h))
    panels = []
    for i, (source, thumb) in enumerate((("before", before), ("current", current), ("difference", current))):
        x = i * (w + 4)
        panel = thumb["panels"][0]
        panels.append(panel | dict(source=source, rect=panel["rect"] | {"x": x}))
        image = (difference.resize((w, h), Image.Resampling.BOX) if source == "difference"
                 else _png(base64.b64decode(thumb["base64"], validate=True)))
        board.paste(image, (x, 0))
    output = BytesIO()
    board.save(output, format="PNG")
    return dict(mimeType="image/png", base64=base64.b64encode(output.getvalue()).decode("ascii"),
                canvas_width=size[0], canvas_height=size[1], width=board.width, height=board.height,
                panels=panels, changed_pixels=count, changed_bounds=bounds)


def _render(path, step, reference, max_side, allow, exe, crop_rect):
    options = dict(path=str(path))
    study = dict(max_side=max_side)
    if crop_rect is not None:
        study["crop_rect"] = crop_rect
    if allow:
        options["history_allow_incomplete"] = True
    with TemporaryDirectory(prefix="artlab-inspect-") as folder:
        work = Path(folder)
        with _instance(work, exe) as (client, _):
            if reference is not None:
                client.call("document.open", options | {"history_step": reference})
                before = client.call("canvas.study", study)
                # A reference ID is bound to its document. Keep only its cropped PNGs
                # privately while loading the second step, then remove the temp folder.
                for (x, y), data in _crops(client, before):
                    (work / f"{x}-{y}.png").write_bytes(data)
                client.call("document.close", {"force": True})
            client.call("document.open", options | {"history_step": step})
            current = client.call("canvas.study", study)
            if reference is None:
                return current
            return _compare(client, work, before, current)


def _brush_summary(db, brush):
    """Verify this stroke's shared resources without embedding brush data in replies."""
    if not isinstance(brush, dict):
        raise ValueError("Invalid history brush")
    keys = brush.get("resource_sha256", [])
    links = brush.get("links", [])
    if (not isinstance(keys, list) or not isinstance(links, list)
            or not all(isinstance(link, dict) for link in links)
            or not all(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key) for key in keys)):
        raise ValueError("Invalid brush resource references")
    referenced = [brush[k] for k in ("preset_sha256", "samples_sha256") if k in brush]
    referenced.extend(link["sha256"] for link in links if "sha256" in link)
    known = set(keys)
    if (len(known) != len(keys) or any(not isinstance(key, str) or key not in known for key in referenced)
            or brush.get("sample_source") == "json" and "samples_sha256" not in brush
            or brush.get("capture") == "resolved" and "preset_sha256" not in brush):
        raise ValueError("Missing or duplicate brush resource reference")
    remaining = 16 * 1024 * 1024
    for key in keys:
        row = db.execute(
            "SELECT payload FROM resource WHERE hash=? AND typeof(payload)='blob' AND length(payload)<=?",
            (bytes.fromhex(key), packed_limit(remaining))
        ).fetchone()
        if row is None:
            raise ValueError("Missing or oversized brush resource")
        raw = _unpack(row[0], remaining)
        if sha256(raw).hexdigest() != key:
            raise ValueError("Damaged brush resource")
        remaining -= len(raw)
    fields = ("dispatch_mode", "capture", "preset_name", "paintop_id", "read_scope", "seed_mode",
              "deterministic", "selection", "selection_scope", "preset_sha256", "samples_sha256",
              "sample_source", "sample_count")
    summary = {k: brush[k] for k in fields if type(brush.get(k)) in (str, bool, int)}
    summary.update(resource_count=len(keys), resource_sha256=keys[:8])
    return summary


def _stroke(path, step, allow):
    with read_history(path, allow_incomplete=allow) as (db, version, complete):
        row = db.execute("SELECT seq,method,detail FROM event WHERE seq=?", (step,)).fetchone()
        if not row or row[1] != "input.stroke":
            raise ValueError("stroke_step must identify an input.stroke event")
        meta = event_metadata(*row)
        params = meta["params"]
        points = params["points"]
        if not isinstance(points, list) or not points:
            raise ValueError("Missing stroke points")
        count = min(24, len(points))
        samples = []
        for j in range(count):
            i = round(j * (len(points)-1) / max(1, count-1))
            point = points[i]
            samples.append(dict(index=i, x=point["x"], y=point["y"], pressure=point.get("pressure", 1)))
        brush = {"brush": _brush_summary(db, meta["brush"])} if version == 7 and "brush" in meta else {}
        return dict(version=version, complete=complete, stroke_step=step, point_count=len(points), **_mark(meta), **brush,
                    peak_pressure=max(p.get("pressure", 1) for p in points), samples=samples,
                    params={k: params[k] for k in ("target_layer", "target_uuid", "preset_name", "size",
                                                   "color", "opacity", "pressure_size") if k in params})


def history_inspect(path, *, from_step=None, limit=None, method=None, history_step=None, compare_to=None,
                    part=None, mark_id=None, versions=False,
                    max_side=None, crop_rect=None, stroke_step=None, history_allow_incomplete=False, exe=None):
    if versions and any(v is not None for v in (method, history_step, compare_to, part, mark_id,
                                                max_side, crop_rect, stroke_step, exe)):
        raise ValueError("Use versions only with from_step, limit and history_allow_incomplete")
    if mark_id is not None and any(v is not None for v in (part, method, from_step, limit)):
        raise ValueError("Use mark_id on its own")
    if (mark_id is not None or part is not None) and (history_step is not None or stroke_step is not None):
        raise ValueError("Part and mark_id filters are for directory queries only")
    if history_step is None and any(v is not None for v in (compare_to, max_side, exe, crop_rect)):
        raise ValueError("compare_to, max_side, crop_rect and exe require history_step")
    if stroke_step is not None and any(v is not None for v in (history_step, from_step, limit, method)):
        raise ValueError("Use stroke_step on its own")
    if history_step is not None and any(v is not None for v in (from_step, limit, method)):
        raise ValueError("Choose either a history_step thumbnail or a from_step, limit and method listing")
    path = Path(path).resolve()
    if path.suffix.lower() != ".artlab" or not path.is_file():
        raise ValueError("Expected an existing .artlab history")
    if versions:
        return _versions(path, history_allow_incomplete, 0 if from_step is None else from_step,
                         20 if limit is None else limit)
    if stroke_step is not None:
        return _stroke(path, stroke_step, history_allow_incomplete)
    result = _directory(path, history_allow_incomplete, from_step or 0, limit or 20, method, history_step, compare_to,
                        part, mark_id)
    if history_step is not None:
        # End the metadata read transaction before starting a possibly slow renderer.
        result["canvas"] = _render(path, history_step, compare_to, max_side or 640, history_allow_incomplete, exe, crop_rect)
        result["history_step"] = history_step
        if compare_to is not None:
            result["compare_to"] = compare_to
    return result
