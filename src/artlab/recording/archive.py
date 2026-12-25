"""Read-only joins of sealed native histories and opt-in MCP evidence."""

from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re

from ..protocol.messages import loads
from ..protocol.models import DEEP_BRUSH, PAINT_BRUSH
from .bulk import _stroke_layer
from .call_log import read_log
from .observations import EXPERIMENTS, VISUAL, image_file, read_index
from .tile_history import event_metadata, read_history, session_info


_CONTROLS = (*PAINT_BRUSH, *DEEP_BRUSH, "color", "eraser", "action", "effect", "scope", "visible",
             "dispatch_mode", "mask_name", "new_name", "dynamics", "radius", "mode", "pointer_type",
             "mask_uuid", "value", "taper_start", "taper_end", "smooth",
             "curve", "snap_radius", "antialias", "feather")


def _steps(path):
    events = []
    previous = None
    with read_history(path) as (db, version, _):
        for seq, method, detail in db.execute("SELECT seq,method,detail FROM event ORDER BY seq"):
            if seq != len(events):
                raise ValueError("Discontinuous history")
            if not seq:
                initial = sha256(detail).hexdigest()
            meta = event_metadata(seq, method, detail)
            layers, params = meta["layers"], meta.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("Invalid history parameters")
            row = dict(step=seq, method=method, **session_info(meta))
            row.update({k: params[k] for k in _CONTROLS if k in params})
            if "mark_id" in meta and method in ("input.stroke", "layer.fill"):
                row.update(mark_id=meta["mark_id"], part=params.get("part"))
            if "mark_layer" in meta:
                uid = _stroke_layer(meta)
                row.update(layer_id=uid, layer=next(layer.get("name") for layer in layers if layer["uuid"] == uid))
            elif method == "layer.create":
                row["layer"] = params.get("name")
            elif (method.startswith("layer.") or method == "selection.store") and "name" in params and "target_uuid" not in params:
                row["layer"] = params["name"]
            elif method == "input.stroke" or any(k in params for k in ("target_layer", "target_uuid", "target_node")):
                uid = _stroke_layer(meta)
                if uid:
                    row["layer_id"] = uid
                    row["layer"] = next(layer.get("name") for layer in layers if layer["uuid"] == uid)
            if method == "input.stroke" or (method == "layer.mask" and row.get("action") == "paint"):
                erase = row.get("eraser") or row.get("pointer_type") == "eraser"
                row["stroke"] = "mask" if method == "layer.mask" else "eraser" if erase else "paint"
                # A directly targeted layer can differ from the selected UI layer.
                target = row.get("mask_uuid") or row.get("layer_id") or row.get("layer")
                if target and previous and target != previous[0]:
                    row["previous_stroke_step"] = previous[1]
                    row["previous_layer"] = previous[2]
                previous = (target, seq, row.get("layer")) if target else None
                points = params.get("points") or []
                row["point_count"] = len(points)
                pressure = [p["pressure"] for p in points if isinstance(p, dict)
                            and type(p.get("pressure")) in (float, int)]
                if pressure:
                    row.update(min_pressure=min(pressure), peak_pressure=max(pressure))
            events.append(row)
    if not events:
        raise ValueError("No committed history steps")
    return events, version, initial


def _logs(path):
    pattern = re.compile(re.escape(path.stem) + r"(?:\.\d{8}-\d{6}-\d{6})?\.calls\.jsonl$")
    return sorted(p for p in path.parent.iterdir() if pattern.fullmatch(p.name))


def _time(header):
    try:
        started = datetime.fromisoformat(header["started"])
        if started.tzinfo is None:
            raise ValueError
        return started.timestamp()
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("Invalid call log timestamp") from exc


def _span(row, last):
    if row.get("unlinked"):
        return None, None
    a, b = row.get("at_step", row.get("first_step")), row.get("at_step", row.get("last_step"))
    if a is None and b is None:
        return None, None
    if type(a) is not int or type(b) is not int or not 0 <= a <= b <= last:
        raise ValueError("Call outside the selected history")
    return a, b


class Take:
    def __init__(self, path, log):
        self.path = path
        self.steps, self.version, initial = _steps(path)
        self.notes, self.calls, self.warnings, self.sessions = [], [], [], []
        self.sources = {}
        logs = [log] if log else _logs(path)
        records = [read_log(f, limit=None, include_header=True) for f in logs]
        self.start = min((_time(r["header"]) for r in records), default=float("inf"))
        if not logs:
            self.warnings.append("未找到调用日志，仅列原生步骤")
        for f, record in sorted(zip(logs, records), key=lambda pair: _time(pair[1]["header"])):
            self._session(f, record, initial)

    def _session(self, log, record, initial):
        header = record["header"]
        session = len(self.sessions) + 1
        token = header.get("observation_id")
        if record["incomplete_tail"]:
            self.warnings.append(f"连接 {session} 的日志尾行不完整，已跳过")
        self.sessions.append(dict(session=session, log=log.name, started=header["started"],
                                  mode="full" if token else "basic"))
        attachments = {}
        if token:
            if header.get("initial") != initial:
                raise ValueError("Call log does not match this history")
            try:
                directory, attachments, notes = read_index(log, token, initial)
                self.sources[session] = directory
                for note in notes:
                    link = note["call"]
                    if link is not None and not 1 <= link <= len(record["calls"]):
                        self.warnings.append(f"连接 {session} 有批注缺少对应调用")
                        continue
                    if note["step"] is not None and not 0 <= note["step"] < len(self.steps):
                        self.warnings.append(f"连接 {session} 有批注超出该档案的范围，已跳过")
                        continue
                    self.notes.append(dict(note, session=session))
            except (ValueError, OSError) as exc:
                self.warnings.append(f"连接 {session} 的附件索引不可用 · {exc}")
        for item in record["calls"]:
            if {"details", "status", "image", "digest", "kind", "clip", "completion_frame",
                    "display_frame", "display_step"} & item.keys():
                raise ValueError("Unexpected attachment fields in call log")
            row = dict(item, session=session)
            a, b = _span(row, len(self.steps)-1)
            if a is not None and "first_step" in item:
                for seq in range(a, b+1):
                    self.steps[seq].setdefault("calls", []).append(f"{session}/{row['call']}")
            attachment = attachments.pop(row["call"], None)
            if (row.get("attachment") or row["tool"] in VISUAL or row.get("reviewed") or
                    row.get("auto_review") or "study" in row or row.get("mask_observation")):
                row["kind"] = "experiment" if row["tool"] in EXPERIMENTS else "observation"
                if not row.get("ok"):
                    row["status"] = "failed"
                elif row.get("summary_only") or row.get("response_mode") == "summary":
                    row["status"] = "summary"
                elif attachment and attachment["kind"] == row.get("attachment") == row["kind"]:
                    try:
                        details = loads(attachment["details"])
                        if not isinstance(details, dict) or not isinstance(details.get("proof", {}), dict):
                            raise ValueError
                        row.update(details=details, digest=attachment["digest"], status="indexed")
                    except (ValueError, TypeError):
                        row["status"] = "missing"
                else:
                    row["status"] = "missing" if token else "not_recorded"
            self.calls.append(row)
        if attachments:
            self.warnings.append(f"连接 {session} 有 {len(attachments)} 张附件缺少对应调用，已跳过")

    def check_images(self, target=None, *, experiments=False, rows=None):
        for row in self.calls if rows is None else rows:
            if row.get("status") != "indexed" or experiments and row["kind"] != "experiment":
                continue
            directory, digest = self.sources[row["session"]], row["digest"]
            try:
                data = image_file(directory, digest)
            except (OSError, ValueError, SyntaxError):
                row["status"] = "missing"
                continue
            if target is not None:
                dest = target / "images" / (digest + ".png")
                dest.parent.mkdir(exist_ok=True)
                if not dest.exists():
                    dest.write_bytes(data)
                row["image"] = dest.relative_to(target).as_posix()
            else:
                row["image"] = str(directory / "images" / (digest + ".png"))
            row["status"] = "available"

    def describe(self):
        return dict(take=self.number, history=self.path.name, version=self.version, sessions=self.sessions,
                    last_step=len(self.steps)-1, warnings=self.warnings)


def _statistics(takes):
    strokes, presets, layers, methods, tools, images = (Counter() for _ in range(6))
    unlinked = unlinked_visuals = experiments = notes = switches = 0
    for take in takes:
        notes += len(take.notes)
        for row in take.steps:
            methods[row["method"]] += 1
            if "stroke" in row:
                switches += "previous_stroke_step" in row
                strokes[row["stroke"]] += 1
                presets[row.get("preset_name") or "(unspecified)"] += 1
                layers[row.get("layer") or "(unknown)"] += 1
        for row in take.calls:
            tools[row["tool"]] += 1
            unlinked += bool(row.get("unlinked"))
            if "status" in row:
                images[row["status"]] += 1
                unlinked_visuals += bool(row.get("unlinked"))
                experiments += row["kind"] == "experiment"
    return dict(takes=len(takes), events=methods.total(), methods=dict(methods), strokes=dict(strokes),
                presets=dict(presets.most_common()), strokes_by_layer=dict(layers.most_common()),
                calls=tools.total(), tools=dict(tools), unlinked=unlinked, notes=notes,
                layer_switches=switches, visual_calls=images.total(), unlinked_visuals=unlinked_visuals,
                experiments=experiments, images=dict(images))


def _query(takes, query="", from_step=None, to_step=None, limit=20):
    bounded = from_step is not None or to_step is not None
    from_step = from_step or 0
    if not 1 <= limit <= 100 or from_step < 0 or to_step is not None and to_step < from_step:
        raise ValueError("Invalid step range or limit (1..100)")
    term = query.strip().casefold()
    results = dict(steps=[], calls=[], observations=[], notes=[])
    counts = Counter()

    def hit(row, *fields):
        return any(term in str(row.get(k, "")).casefold() for k in fields)

    def add(kind, row, **extra):
        counts[kind] += 1
        if len(results[kind]) < limit:
            results[kind].append(dict(row, take=take.number, **extra))

    for take in takes:
        end = len(take.steps)-1 if to_step is None else to_step
        matching = set()
        for row in take.steps[from_step:end+1]:
            if hit(row, "layer", "method", "preset_name", "mask_name", "effect", "stroke", "action",
                   "part", "mark_id", "session_id"):
                matching.add(row["step"])
        selected = set()
        for note in take.notes:
            seq = note["step"]
            if (seq is None and bounded) or (seq is not None and not from_step <= seq <= end):
                continue
            if hit(note, "text", "kind") or seq in matching:
                add("notes", note)
                selected.add((note["session"], note["call"]))
                if seq is not None:
                    matching.add(seq)
        matching = sorted(matching)
        for seq in matching:
            add("steps", take.steps[seq])
        visuals = []
        for row in take.calls:
            a, b = _span(row, len(take.steps)-1)
            if (a is None and bounded) or (a is not None and (b < from_step or a > end)):
                continue
            proof = row.get("details", {}).get("proof", {})
            direct = ((row["session"], row["call"]) in selected or hit(row, "tool", "kind")
                      or hit(proof, "preset_name", "effect", "variants") or
                      a is not None and bisect_left(matching, a) < bisect_right(matching, b))
            if direct:
                if len(results["calls"]) < limit:
                    take.check_images(rows=[row])
                add("calls", {k: v for k, v in row.items() if k not in ("details", "digest")})
            if "kind" in row:
                visuals.append((b, direct, row))
        nearby = sorted({b for b, _, _ in visuals if b is not None})
        neighbors = set()
        for seq in matching:
            i = bisect_left(nearby, seq)
            neighbors.update(nearby[max(0, i-1):bisect_right(nearby, seq)+1])
        for b, direct, row in visuals:
            if direct or b in neighbors:
                if len(results["observations"]) < limit:
                    take.check_images(rows=[row])
                data = {k: v for k, v in row.items() if k not in ("details", "digest")}
                if "proof" in row.get("details", {}):
                    data["proof"] = {k: v for k, v in row["details"]["proof"].items() if k != "points"}
                add("observations", data, relation="match" if direct else "nearby")
    return dict(histories=[t.describe() for t in takes], matches=dict(counts), **results)


def archive(action, source, output_dir=None, *, log=None, with_replay=False, **options):
    from .materials import export, publish
    source = Path(source)
    if action == "publish":
        if log or with_replay:
            raise ValueError("Publish accepts only explicit release files and credits")
        return publish(source, output_dir, **options)
    if options.keys() - {"query", "from_step", "to_step", "limit"} or options and action != "query":
        raise ValueError("Use search filters for query and publication fields for publish only")
    if with_replay and action != "materials":
        raise ValueError("Use --with-replay only for materials")
    if source.is_file() and source.suffix.lower() == ".artlab":
        paths = [source]
    elif source.is_dir() and not log:
        folder = source / "history" if (source / "history").is_dir() else source
        paths = sorted(folder.glob("*.artlab"))
    else:
        raise ValueError("Choose a work directory, history directory, or one .artlab with optional --log")
    if not paths:
        raise ValueError("No .artlab histories found")
    takes = sorted([Take(p, log) for p in paths], key=lambda t: (t.start, t.path.name))
    for number, take in enumerate(takes, 1):
        take.number = number
    if action in ("query", "statistics") and output_dir is None:
        if action == "query":
            return _query(takes, **options)
        for take in takes:
            take.check_images()
        return dict(histories=[t.describe() for t in takes], statistics=_statistics(takes))
    if action not in ("statistics", "materials", "observations", "experiments", "replay") or not output_dir:
        raise ValueError("Use query or statistics to inspect, or supply a new export directory")
    return export(takes, action, Path(output_dir), with_replay, _statistics)
