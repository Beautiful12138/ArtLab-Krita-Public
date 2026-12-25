"""Replay completed historical Krita calls in an independent offscreen process."""

import base64
from collections import Counter
from contextlib import contextmanager
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

from PIL import Image, ImageChops, ImageStat

from ..session.config import Config
from ..session.launcher import Launcher
from ..protocol.models import LAYER_UUID, METHODS, PAINT_SEQUENCE, REPLAY, RPC_BY_TOOL, STROKE_BATCH, TOOLS
from ..painting.batch import prepare_batch
from ..painting.sequence import prepare_sequence
from .bundle import RecordingBundle, image_hash
from ..protocol.transport import JsonRpcClient
from ..protocol.validation import check
from .video import video_export


def _call(name, args, failed=False):
    for prefix in ("mcp__krita_artlab__", "mcp_krita_artlab_", "mcp__krita__", "mcp_krita_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if name in (STROKE_BATCH.tool, PAINT_SEQUENCE.tool):
        method = name
    elif name in METHODS:
        method = name
    elif name in RPC_BY_TOOL:
        method = RPC_BY_TOOL[name]
    elif name == "krita_launch":
        method = "launch"
    elif name in ("krita_video_export", "krita_session_replay", "krita_history_inspect", "krita_call_log",
                  "krita_history_branch", "krita_review_canvas", "krita_feedback_details", "krita_webui"):
        return None
    elif name.startswith("krita_"):
        raise ValueError(f"Unsupported historical Krita call {name}")
    else:
        return None
    if isinstance(args, str):
        args = json.loads(args)
    if not isinstance(args, dict):
        raise ValueError(f"Invalid historical arguments for {name}")
    return {"method": method, "params": dict(args), "failed": bool(failed)}


def _failed(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return result.lstrip().lower().startswith(("error:", "invalid arguments"))
    return isinstance(result, dict) and bool(result.get("isError") or result.get("error"))


def _capture_ids(call, result):
    """Keep only confirmed IDs, never other response data or image attachments."""
    mask = call["method"] in ("layer.mask", "layer.filter_mask") and call["params"].get("action") == "create"
    warp = call["method"] == "layer.transform" and ("mesh" in call["params"] or "pushes" in call["params"])
    if call["failed"] or not (mask or warp):
        return
    # Traces may wrap native metadata in JSON-RPC, MCP or a JSON text block.
    while result:
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                return
        elif isinstance(result, list):
            result = next((v.get("text") for v in result if isinstance(v, dict) and v.get("type") == "text"), None)
        elif isinstance(result, dict):
            if _failed(result) or result.get("ok") is False:
                call["failed"] = True
                return
            if mask and "mask_uuid" in result:
                key = result["mask_uuid"]
                if isinstance(key, str) and re.fullmatch(LAYER_UUID["pattern"], key):
                    call["created_mask_uuid"] = key.lower()
                return
            if warp and "layer_uuid" in result:
                ids = {k: result.get(k) for k in ("source_uuid", "layer_uuid")}
                if (all(isinstance(v, str) and re.fullmatch(LAYER_UUID["pattern"], v) for v in ids.values())
                        and ids["source_uuid"].lower() != ids["layer_uuid"].lower()):
                    call["warp_ids"] = {k: v.lower() for k, v in ids.items()}
                return
            result = result.get("structuredContent") or result.get("content") or result.get("result")
        else:
            return


def _antigravity(rows, source):
    planned = iter(())
    calls = []
    for row in sorted(rows, key=lambda r: r["step_index"]):
        if row.get("type") == "PLANNER_RESPONSE":
            planned = iter(row.get("tool_calls", []))
        elif row.get("type") == "GENERIC" and (req := next(planned, None)):
            args, name = req.get("args", {}), req.get("name", "")
            if name == "call_mcp_tool" and args.get("ServerName") in ("krita_artlab", "krita"):
                name, args = args["ToolName"], args["Arguments"]
            call = _call(name, args)
            if call is None:
                continue
            body = row.get("content", "")
            output = source.parent.parent/"steps"/str(int(row["step_index"]))/"output.txt"
            if output.is_file():
                with output.open(encoding="utf-8-sig") as stream:
                    body = stream.read(4096)
            body = "\n".join(line for line in body.splitlines() if not line.startswith(("Created At:", "Completed At:"))).strip()
            call["failed"] = row.get("status") == "ERROR" or _failed(body) or '"error"' in body[:80]
            _capture_ids(call, body)
            calls.append(call)
    return calls


def read_calls(source_path):
    source = Path(source_path).resolve()
    if source.is_dir():
        source = source/".system_generated"/"logs"/"transcript_full.jsonl"
    with source.open(encoding="utf-8-sig") as stream:
        first = next((line for line in stream if line.strip()), "")
        if not first:
            raise ValueError("Empty session log")
        if first.lstrip().startswith("[") or source.suffix.lower() == ".json" or first.strip() == "{":
            stream.seek(0)
            doc = json.load(stream)
            entries = doc["calls"] if isinstance(doc, dict) and "calls" in doc else doc
            if not isinstance(entries, list):
                raise ValueError("Expected a JSON array of drawing calls")
            calls = []
            for item in entries:
                call = _call(item.get("name", item.get("method", item.get("tool", ""))),
                             item.get("args", item.get("params", item.get("arguments", item.get("input", {})))),
                             item.get("failed") or item.get("is_error") or item.get("error") or _failed(item.get("result")))
                if call:
                    _capture_ids(call, item.get("result"))
                    calls.append(call)
            fmt = "json"
        else:
            initial = json.loads(first)
            rows = itertools.chain([initial], (json.loads(line) for line in stream if line.strip()))
            if "step_index" in initial or source.name == "transcript_full.jsonl":
                calls, fmt = _antigravity(rows, source), "antigravity"
            else:
                calls, fmt = _chat_calls(rows)
    if not calls:
        raise ValueError("No completed Krita drawing calls found")
    return source, fmt, calls


def _chat_calls(rows):
    completed, pending, resolved = [], {}, []
    fmt = "codex"
    seen = set()
    for index, row in enumerate(rows):
        payload = row.get("payload", {})
        if payload.get("type") == "item_completed":
            item = payload.get("item", {})
            if item.get("type") == "McpToolCall" and item.get("server") in ("krita_artlab", "krita"):
                key = item.get("id")
                call = _call(item["tool"], item.get("arguments", {}),
                             item.get("error") or item.get("status") == "failed" or _failed(item.get("result")))
                if call and (key is None or key not in seen):
                    _capture_ids(call, item.get("result"))
                    completed.append((index, call))
                    seen.add(key)
        elif row.get("type") == "response_item" and payload.get("type") in ("function_call", "mcp_tool_call"):
            key = payload.get("call_id", payload.get("id"))
            call = _call(payload.get("name", ""), payload.get("arguments", {}))
            if call:
                pending[key] = (index, call)
                if payload.get("status") == "completed":
                    _capture_ids(call, payload.get("result", payload.get("output")))
                    resolved.append((key, *pending.pop(key)))
        elif payload.get("type") == "function_call_output":
            key = payload.get("call_id")
            if key in pending:
                at, call = pending.pop(key)
                call["failed"] = _failed(payload.get("output"))
                _capture_ids(call, payload.get("output"))
                resolved.append((key, at, call))
        elif row.get("type") in ("assistant", "user"):
            fmt = "claude"
            for block in row.get("message", {}).get("content", []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    call = _call(block["name"], block.get("input", {}))
                    if call:
                        pending[block["id"]] = (index, call)
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                    key = block["tool_use_id"]
                    at, call = pending.pop(key)
                    call["failed"] = bool(block.get("is_error"))
                    _capture_ids(call, block.get("content"))
                    resolved.append((key, at, call))
    completed.extend((i, c) for k, i, c in resolved if k not in seen)
    return [c for _, c in sorted(completed, key=lambda v: v[0])], fmt


def _difference(a, b):
    if a.size != b.size:
        return {"same_dimensions": False, "replay_size": a.size, "reference_size": b.size, "pixel_exact": False}
    r, g, blue, alpha = ImageChops.difference(a, b).split()
    rgb = ImageChops.lighter(ImageChops.lighter(r, g), blue)
    maximum = ImageChops.lighter(rgb, alpha)
    changed = a.width*a.height-maximum.histogram()[0]
    return {"same_dimensions": True, "pixel_exact": changed == 0, "changed_pixels": changed,
            "max_abs_diff": maximum.getextrema()[1], "rgb_mae": sum(ImageStat.Stat(c).mean[0] for c in (r,g,blue))/3}


def _join(segments, target):
    """Join recordings sealed by historical close/shutdown boundaries; preserve each native compressed block."""
    bundles = [RecordingBundle(p) for p in segments]
    if len(bundles) == 1:
        segments[0].rename(target)
        return
    target.mkdir()
    manifest = dict(bundles[-1].manifest)
    bases, seq, op_base = [], 0, 0
    with (target/"events.jsonl").open("wb") as events, (target/"patches.bin").open("wb") as patches:
        def write(row):
            nonlocal seq
            row["seq"] = seq
            events.write(json.dumps(row, separators=(",", ":")).encode()+b"\n")
            seq += 1

        for i, bundle in enumerate(bundles):
            mapping = {}
            for base in bundle.bases.values():
                name = f"base_{len(bases):04d}.png"
                shutil.copyfile(bundle.directory/base["file"], target/name)
                mapping[base["file"]] = name
                bases.append(base | {"file": name})
            if i:
                write({"op_seq": op_base, "kind": "reset", "method": "recording.start", "layer": "", "path_len_px": 0,
                       "sub_index": 1, "sub_total": 1, "cursor": None, "path_points": [], "dirty_rect": None,
                       "patch_offset": None, "patch_length": 0, "changed_pixels": 0, "base": mapping[bundle.initial["file"]],
                       "previous_rgba_sha256": bundles[i-1].manifest["final_rgba_sha256"]})
                op_base += 1
            offset = patches.tell()
            with (bundle.directory/"patches.bin").open("rb") as stream:
                shutil.copyfileobj(stream, patches)
            for event in bundle.events:
                row = event | {"op_seq": event["op_seq"] + op_base}
                if row["kind"] == "reset":
                    row["base"] = mapping[row["base"]]
                else:
                    row["patch_offset"] += offset
                write(row)
            op_base += bundle.manifest["recorded_operations"]
        manifest.update(bases=bases, recorded_operations=op_base, recorded_frames=seq, patch_bytes=patches.tell())
    manifest["events_sha256"] = hashlib.sha256((target/"events.jsonl").read_bytes()).hexdigest()
    (target/"manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@contextmanager
def _instance(work, exe):
    name = "replay-" + uuid.uuid4().hex
    client = JsonRpcClient(Config.load(instance_id=name, endpoint=f"pipe://krita-agent-{name}", timeout=120))
    launcher = Launcher(client)
    ping = launcher.launch(exe=exe, profile=work/name, qpa_platform="offscreen", show_preview=False, replay_seed=91871,
                           disable_history=True)
    if not ping["launched"]:
        raise OSError("Replay instance name already in use")
    try:
        if ping["qpa_platform"] != "offscreen" or ping["preview_visible"]:
            raise OSError("Replay requires a hidden offscreen instance")
        yield client, ping["pid"]
    finally:
        proc = launcher.process
        if proc is not None and proc.poll() is None:
            try:
                launcher.shutdown(force=True)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=15)


def _snapshot(client):
    data = base64.b64decode(client.call("canvas.observe", {})["base64"], validate=True)
    with Image.open(io.BytesIO(data)) as image:
        return image.convert("RGBA")


def session_replay(source_path, recording_dir, *, output_path=None, reference_image=None, exe=None,
                   source_session_id=None, substrokes=True, **video_options):
    params = {"source_path": os.fspath(source_path), "recording_dir": os.fspath(recording_dir), "substrokes": substrokes}
    params.update({k: os.fspath(v) for k, v in (("output_path", output_path), ("reference_image", reference_image),
                                                 ("exe", exe), ("source_session_id", source_session_id)) if v is not None})
    check(REPLAY.schema, params | video_options)
    source, fmt, calls = read_calls(source_path)
    sessions = sorted({c["params"]["session_id"] for c in calls if "session_id" in c["params"]})
    if source_session_id is None and len(sessions) > 1:
        raise ValueError("Select source_session_id from " + ", ".join(sessions))
    if source_session_id is not None and sessions and source_session_id not in sessions:
        raise ValueError("Unknown source_session_id")
    dest = Path(recording_dir).resolve()
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("recording_dir must be empty")
    dest.parent.mkdir(parents=True, exist_ok=True)
    skipped, executed = Counter(), Counter()
    segments, pids = [], []
    last_image = None
    with tempfile.TemporaryDirectory(prefix=".krita-replay-", dir=dest.parent) as tmp:
        work = Path(tmp)
        saved = {}
        # Creation allocates a fresh ID. Keep mappings across undo and reopen.
        # Masks and warp layers already in a source KRA keep their original IDs.
        mask_ids, warp_ids = {}, {}
        manager = client = segment = None
        active_document = False
        try:
            for ordinal, call in enumerate(calls, 1):
                method, p = call["method"], dict(call["params"])
                if method == "foreground.control" or "binding" in p:
                    skipped["foreground"] += 1
                    continue
                sid = p.pop("session_id", None)
                # Discard obsolete routing metadata from archived calls before replay.
                p.pop("canvas_id", None)
                p.pop("agent_id", None)
                p.pop("return_canvas", None)
                # A saved MCP layer edit may have opted into full metadata.
                # The playback process only needs the native edit.
                p.pop("include_layers", None)
                # A replay owns a new instance and document generation.
                p.pop("expected_run_id", None)
                p.pop("expected_document_generation", None)
                p.pop("expected_layer_uuid", None)
                if source_session_id and sid and sid != source_session_id:
                    skipped["other_session"] += 1
                    continue
                if call["failed"]:
                    skipped["historical_error"] += 1
                    continue
                if (method in ("launch", "agent.ping", "agent.set_project", "window.set_preview_visible", "document.info",
                               "document.export", "canvas.observe", "brush.get", "brush.list_presets",
                               "brush.preview", "layer.list", "layer.blend_modes", "selection.info", "selection.preview",
                               "layer.filter_preview", "canvas.histogram", "canvas.study", "canvas.focus", "canvas.contribution")
                        or method.startswith("recording.")
                        or (method == "layer.mask" and p.get("action") == "observe")
                        or (method == "document.save" and p.get("copy_only"))
                        or (method == "color.sample" and not p.get("set_foreground"))
                        or (method == "pixel.palette" and p["action"] == "get")):
                    skipped[method] += 1
                    continue
                if method == "agent.shutdown":
                    if client is not None:
                        if segment is not None:
                            if active_document:
                                last_image = _snapshot(client)
                            client.call("recording.stop")
                        manager.__exit__(None, None, None)
                        manager = client = segment = None
                        active_document = False
                    skipped[method] += 1
                    continue
                if client is None:
                    manager = _instance(work, exe)
                    client, pid = manager.__enter__()
                    pids.append(pid)
                if segment is None:
                    segment = work/f"part-{len(segments)}"
                    client.call("recording.start", {"output_dir": str(segment), "substrokes": substrokes})
                    segments.append(segment)
                if method == "document.open":
                    # Replay is an independent copy. Never take the original writer lease.
                    p.pop("continue_history", None)
                if method in ("document.save", "document.open", "layer.import_image"):
                    original = Path(p["path"])
                    key = os.path.normcase(os.path.normpath(str(original)))
                    if method == "document.save":
                        saved.setdefault(key, work/f"saved-{len(saved)}{original.suffix}")
                        p["path"] = str(saved[key])
                    else:
                        p["path"] = str(saved.get(key, (source.parent/original).resolve()))
                if method == "document.close" and active_document:
                    last_image = _snapshot(client)
                if method in ("layer.mask", "layer.filter_mask") and "mask_uuid" in p:
                    key = p.get("mask_uuid")
                    if isinstance(key, str) and key.lower() in mask_ids:
                        p["mask_uuid"] = mask_ids[key.lower()]
                if method == "layer.transform":
                    for field in ("source_uuid", "previous_uuid"):
                        key = p.get(field)
                        if isinstance(key, str) and key.lower() in warp_ids:
                            p[field] = warp_ids[key.lower()]
                try:
                    if method == PAINT_SEQUENCE.tool:
                        check(TOOLS[method].schema, p)
                        # Offline replay has a private document. Resolve aliases
                        # by name and never replay an observation or its tail.
                        for cmd in prepare_sequence(p["operations"], {}):
                            if cmd.method == "canvas.study":
                                break
                            cmd.params.pop("part", None)
                            client.call(cmd.method, cmd.params)
                            executed[cmd.method] += 1
                        continue
                    if method == STROKE_BATCH.tool:
                        check(TOOLS[method].schema, p)
                        strokes, _ = prepare_batch(p)
                        for stroke in strokes:
                            stroke.pop("part", None)
                            client.call("input.stroke", stroke)
                            executed["input.stroke"] += 1
                        continue
                    # Replays do not start a second native tile history.
                    if method in ("input.stroke", "layer.fill"):
                        p.pop("part", None)
                    result = client.call(method, p)
                    if "created_mask_uuid" in call:
                        check(LAYER_UUID, result["mask_uuid"], "mask_uuid")
                        mask_ids[call["created_mask_uuid"]] = result["mask_uuid"]
                    for field, old in call.get("warp_ids", {}).items():
                        check(LAYER_UUID, result[field], field)
                        warp_ids[old] = result[field]
                except Exception as error:
                    raise ValueError(f"Historical call {ordinal} ({method}) failed on replay: {error}") from error
                executed[method] += 1
                if method in ("document.open", "document.create"):
                    active_document = True
                if method == "document.close":
                    segment = None
                    active_document = client.call("agent.ping")["active_mode"] != "none"
            if client is not None and segment is not None:
                if active_document:
                    last_image = _snapshot(client)
                client.call("recording.stop")
        finally:
            if manager is not None:
                manager.__exit__(None, None, None)
        if last_image is None:
            raise ValueError("The selected calls did not produce a document")
        assembled = work/"assembled"
        _join(segments, assembled)
        bundle = RecordingBundle(assembled)
        for _, _, final, _ in bundle.projections():
            pass
        actual = image_hash(last_image)
        if image_hash(final) != actual:
            raise ValueError("Reconstructed recording differs from the independent live projection")
        result = {"ok": True, "source_path": str(source), "source_format": fmt, "recording_dir": str(dest),
                  "source_calls": len(calls), "executed": dict(executed), "skipped": dict(skipped), "pids": pids,
                  "qpa_platform": "offscreen", "preview_visible": False, "replay_seed": 91871,
                  "recorded_operations": bundle.manifest["recorded_operations"], "recorded_frames": len(bundle.events),
                  "live_rgba_sha256": actual, "reconstructed_equals_live": True}
        if reference_image is not None:
            with Image.open(reference_image) as reference:
                result["replay_vs_reference"] = _difference(last_image, reference.convert("RGBA"))
        if dest.exists():
            dest.rmdir()
        assembled.rename(dest)
    if output_path is not None:
        result["video"] = video_export(dest, output_path, **video_options)
    return result
