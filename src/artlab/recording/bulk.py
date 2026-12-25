"""Read-only history reports and checked, non-overwriting CLI exports."""

import base64
from collections import Counter
from contextlib import contextmanager
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from PIL import Image

from ..protocol.messages import ProtocolError, RpcError
from .replay import _instance
from .tile_history import event_metadata, read_history


def _archive(path):
    path = Path(path).resolve()
    if path.suffix.lower() != ".artlab" or not path.is_file():
        raise ValueError("Expected an existing .artlab history")
    return path


def _stroke_layer(meta):
    params, layers = meta.get("params", {}), meta["layers"]
    if "mark_layer" in meta:
        if not any(layer["uuid"] == meta["mark_layer"] for layer in layers):
            raise ValueError("Mark target missing from the layer tree")
        return meta["mark_layer"]
    if "target_uuid" in params:
        uid = str(params["target_uuid"]).strip("{}").lower()
        matches = [layer for layer in layers if layer["uuid"].strip("{}").lower() == uid]
    elif "target_layer" in params or "target_node" in params:
        name = params.get("target_layer", params.get("target_node"))
        matches = [layer for layer in layers if layer.get("name") == name]
    else:
        matches = [layer for layer in layers if layer.get("active")]
    return matches[0]["uuid"] if len(matches) == 1 else None


def history_analyze(path, *, history_allow_incomplete=False):
    """Scan committed metadata once. Never decode tiles or retain stroke paths."""
    path = _archive(path)
    methods, presets = Counter(), Counter()
    implicit = unknown = peak = 0
    nodes = {}
    with read_history(path, allow_incomplete=history_allow_incomplete) as (db, version, complete):
        query = db.execute("SELECT seq,method,detail FROM event ORDER BY seq")
        for expected, (seq, method, detail) in enumerate(query):
            if seq != expected:
                raise ValueError("Discontinuous tile history")
            event = event_metadata(seq, method, detail)
            methods[method] += 1
            layers = event["layers"]
            peak = max(peak, len(layers))
            for layer in layers:
                uid = layer["uuid"]
                if uid not in nodes:
                    nodes[uid] = dict(uuid=uid, first_step=seq, strokes=0)
                elif nodes[uid]["last_step"] == seq:
                    raise ValueError("Duplicate history layer UUID")
                nodes[uid].update(name=layer.get("name"), type=layer.get("type"), last_step=seq)
            if method == "input.stroke":
                params = event.get("params", {})
                if not isinstance(params, dict):
                    raise ValueError("Invalid history parameters")
                preset = params.get("preset_name")
                if isinstance(preset, str) and preset:
                    presets[preset] += 1
                else:
                    implicit += 1
                target = _stroke_layer(event)
                if target is None:
                    unknown += 1
                else:
                    nodes[target]["strokes"] += 1
    count = methods.total()
    if not count:
        raise ValueError("No committed history steps")
    return dict(path=str(path), version=version, complete=complete, events=count, latest_step=count-1,
                methods=dict(methods), strokes=methods["input.stroke"], presets=dict(presets),
                implicit_preset_strokes=implicit, unassigned_strokes=unknown, peak_layers=peak,
                layers=list(nodes.values()))


def _steps(value, last):
    selected = {}
    for item in value.split(","):
        match = re.fullmatch(r"([0-9]{1,10})(?:-([0-9]{1,10}))?", item.strip())
        if not match:
            raise ValueError("Expected steps like 0,4,8-10")
        start = int(match[1])
        end = int(match[2] or match[1])
        if not start <= end <= min(last, 2147483647):
            raise ValueError(f"Invalid range {item}, last committed step is {last}")
        for seq in range(start, end + 1):
            selected[seq] = None
    return list(selected)


@contextmanager
def _outputs(folder, names):
    """Catch known conflicts before starting and retain earlier successful exports."""
    for name in names:
        if os.path.lexists(folder / name):
            raise FileExistsError(f"Output already exists: {folder / name}")
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    try:
        with TemporaryDirectory(prefix=".artlab-", dir=folder) as temp:
            yield Path(temp), files
    except (ValueError, SyntaxError, ProtocolError, OSError, RpcError, Image.DecompressionBombError) as exc:
        data = dict(completed=len(files), files=files)
        if isinstance(exc, RpcError) and exc.data is not None:
            data["cause"] = exc.data
        code = exc.code if isinstance(exc, RpcError) else -32004
        raise RpcError(code, f"Export stopped after {len(files)} files: {exc}", data) from exc


def _publish(staged, path, files, width, height, **source):
    # A file can appear after preflight. On Windows rename fails if it exists.
    # On POSIX use link instead of rename to preserve that guarantee.
    if os.name == "nt":
        staged.rename(path)
    else:
        os.link(staged, path)
        staged.unlink()
    files.append(dict(path=str(path), width=width, height=height, **source))


def history_export(path, output_dir, *, steps, max_side=640, exe=None, history_allow_incomplete=False):
    path, folder = _archive(path), Path(output_dir).resolve()
    if type(max_side) is not int or not 32 <= max_side <= 2048:
        raise ValueError("max_side must be between 32 and 2048")
    with read_history(path, allow_incomplete=history_allow_incomplete) as (db, version, complete):
        first, last, count = db.execute("SELECT min(seq),max(seq),count(*) FROM event").fetchone()
        if not count or first != 0 or last != count-1:
            raise ValueError("Empty or discontinuous tile history")
        selected = _steps(steps, last)
    options = dict(path=str(path))
    if history_allow_incomplete:
        options["history_allow_incomplete"] = True
    targets = {step: f"step-{step:06}.png" for step in selected}
    with _outputs(folder, targets.values()) as (work, files), _instance(work, exe) as (client, _):
        staged = work / "frame.png"
        for step, name in targets.items():
            client.call("document.open", options | {"history_step": step})
            canvas = client.call("canvas.study", {"max_side": max_side})
            client.call("document.close", {"force": True})
            staged.write_bytes(base64.b64decode(canvas["base64"], validate=True))
            with Image.open(staged, formats=["PNG"]) as image:
                image.verify()
                width, height = image.size
            _publish(staged, folder / name, files, width, height, step=step)
    return dict(path=str(path), version=version, complete=complete, latest_step=last,
                completed=len(files), files=files)


def _revision(tools, route):
    if "binding" in route:
        state = tools.call("krita_foreground", route | {"action": "status"})
        if state["paused"] or not state["connected"]:
            raise RpcError(-32004, "Foreground editing stopped")
        sample = tools.call("krita_observe_canvas", route | {"crop_rect": dict(x=0, y=0, width=1, height=1)})
        owner = route["binding"]
    else:
        sample = tools.call("krita_ping", route)
        owner = sample.get("run_id")
    if not owner or not all(key in sample for key in ("document_generation", "frame_revision")):
        raise ProtocolError("Cannot verify canvas revision")
    return owner, sample["document_generation"], sample["frame_revision"]


def _targets(layers, sizes):
    if layers is not None and (not layers or any(not isinstance(s, str) or not s.strip() for s in layers)
                               or len(layers) != len(set(layers))):
        raise ValueError("Select distinct non-empty layer names")
    if sizes is not None and (not sizes or any(type(s) is not int or not 1 <= s <= 8192 for s in sizes)
                              or len(sizes) != len(set(sizes))):
        raise ValueError("Select distinct sizes between 1 and 8192")
    for index, layer in enumerate(layers or [None], 1):
        base = "canvas"
        if layer is not None:
            # Layer names are user data, never paths. An index disambiguates sanitized names.
            slug = re.sub(r"[^\w-]+", "-", layer)[:48].strip("-")
            base = f"layer-{index:03}-{slug or 'layer'}"
        yield layer, {s: (f"{base}-{s}.png" if s else f"{base}.png") for s in sizes or [None]}


def export_batch(tools, output_dir, *, layers=None, sizes=None, binding=None, session_id=None):
    if (binding is None) == (session_id is None):
        raise ValueError("Specify exactly one of binding and session_id")
    route = dict(binding=binding) if binding is not None else dict(session_id=session_id)
    folder = Path(output_dir).resolve()
    targets = list(_targets(layers, sizes))
    names = (name for _, group in targets for name in group.values())
    with _outputs(folder, names) as (work, files):
        stamp = _revision(tools, route)
        doc = tools.call("krita_doc_info", route)
        available = Counter(node["name"] for node in doc["layers"])
        for layer in layers or []:
            if available[layer] != 1:
                raise ValueError(f"Missing or ambiguous layer: {layer}")
        resampling = Image.Resampling.NEAREST if doc["mode"] == "true_pixel" else Image.Resampling.LANCZOS
        for layer, results in targets:
            source = work / "original.png"
            options = dict(path=str(source))
            if layer is not None:
                options["layer_name"] = layer
            tools.call("krita_export", route | options)
            with Image.open(source, formats=["PNG"]) as image:
                for size, name in results.items():
                    staged = work / "export.png"
                    width, height = image.size
                    if size is not None and size != max(width, height):
                        scale = size / max(width, height)
                        width, height = max(1, round(width*scale)), max(1, round(height*scale))
                        image.resize((width, height), resampling).save(staged)
                    else:
                        copyfile(source, staged)
                    if stamp != _revision(tools, route):
                        raise RpcError(-32004, "Document or canvas revision changed")
                    _publish(staged, folder / name, files, width, height, layer=layer)
            source.unlink()
    return dict(completed=len(files), files=files)
