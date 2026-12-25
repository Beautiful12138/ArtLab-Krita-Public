"""Exercise an ordinary project window in a disposable profile. Windows only."""
import argparse
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from artlab.session.config import project_executable
from PIL import Image
from artlab.protocol.messages import RpcError
from artlab.session.foreground import _client, _discover
from tests.session import Krita
from tests.unit.test_mcp import McpPeer


@contextlib.contextmanager
def window(exe, output, *, qt_args=()):
    profile = output / "home"
    env = dict(os.environ, QT_QPA_PLATFORM="windows", QT_FORCE_STDERR_LOGGING="1")
    for name, path in {"LOCALAPPDATA": "AppData/Local", "APPDATA": "AppData/Roaming", "USERPROFILE": ".",
                       "HOME": ".", "TEMP": "Temp", "TMP": "Temp", "XDG_CONFIG_HOME": "config",
                       "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache"}.items():
        (profile / path).mkdir(parents=True, exist_ok=True)
        env[name] = str(profile / path)
    env.update(HOMEDRIVE=profile.drive, HOMEPATH=str(profile)[len(profile.drive):])
    prefix = ROOT / "build/T001/qt6/prefix"
    if exe.parent == prefix / "bin":
        env.update(QT_PLUGIN_PATH=str(prefix / "plugins"), PATH=os.pathsep.join((
            str(exe.parent), str(ROOT / "build/T001/toolchain/llvm-mingw/x86_64-w64-mingw32/bin"), env["PATH"])))
    with (output / "krita.log").open("wb") as log:
        proc = subprocess.Popen([exe, "--nosplash", *qt_args], cwd=output, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            print("Test PID", proc.pid, flush=True)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise AssertionError(f"Window exited with {proc.returncode}, see {log.name}")
                # A previous disposable window can exit between enumerating
                # its pipe and reading its status. No view is bound yet.
                try:
                    instances = _discover(None, 5)
                except BrokenPipeError:
                    instances = []
                for info in instances:
                    if info["pid"] == proc.pid and info["windows"]:
                        assert len(info["windows"]) == 1 and not info["windows"][0]["views"], info
                        yield info["run_id"], proc
                        return
                time.sleep(0.2)
            raise TimeoutError(log.name)
        finally:
            # Only the process created above, never an attached application.
            if proc.poll() is None:
                proc.terminate()
                proc.wait(15)


def cli(*args):
    output = subprocess.run([sys.executable, "-B", ROOT / "tools/studio.py", *args],
                            capture_output=True, encoding="utf8", timeout=30, cwd=ROOT)
    if output.returncode:
        raise AssertionError(output.stderr)
    return json.loads(output.stdout)


def check_bound_preview(mcp, binding, state):
    before = mcp("doc_info", binding=binding)
    pixels = mcp("observe_canvas", binding=binding).tobytes()
    preset = "b) Basic-2 Opacity"
    data, image = mcp("brush_preview", binding=binding, preset_name=preset, size=18, color="#1267FF",
                      pressure_opacity=False, width=320, height=140)
    assert "output_path" not in data and image.size == (320, 140)
    assert data["brush"]["preset_name"] == preset and data["brush"]["size"] == 18, data
    assert not data["brush"]["pressure_opacity"]
    red, _, blue, _ = image.getpixel((160, 70))
    assert blue > red + 40, "Preview did not paint the blue stroke over the brown middle band"
    assert mcp("foreground", action="status", binding=binding)["state"] == state
    assert mcp("doc_info", binding=binding) == before
    assert mcp("observe_canvas", binding=binding).tobytes() == pixels
    return before


def check_bound_edits(mcp, binding, sketch, foreign):
    def call(tool, **params):
        return mcp(tool, binding=binding, **params)

    def layers():
        return {item["uuid"]: item for item in call("layer_list")["layers"]}

    def children():
        return [uid for uid, item in layers().items() if item["parent"] == "Edit tests"]

    # The previous binding left real commands on both sides of the undo cursor.
    original = call("layer_list")["layers"]
    canvas = call("observe_canvas")
    call("undo", error=-32004)
    call("redo", error=-32004)
    call("layer_update", target_uuid=foreign, visible=False, error=-32003)
    call("layer_create", name="Wrong view", placement="above", reference_uuid=foreign, error=-32003)
    assert call("layer_list")["layers"] == original

    group = call("layer_create", name="Edit tests", layer_type="group",
                 placement="above", reference_uuid=sketch)["layer"]["uuid"]
    ink = call("layer_create", name="Ink", placement="inside", reference_uuid=group)["layer"]["uuid"]
    base = call("layer_create", name="Backing", placement="below", reference_uuid=ink)["layer"]["uuid"]
    assert children() == [ink, base]
    cli("layer-select", "--binding", binding, "--target-uuid", ink)
    assert layers()[ink]["active"]

    call("layer_update", target_uuid=base, locked=True)
    locked = layers()
    assert locked[base]["locked"] and locked[base]["name"] == "Backing"
    call("layer_delete", target_uuid=base, error=-32003)
    call("layer_reorder", target_uuid=base, placement="above", reference_uuid=ink, error=-32003)
    call("layer_merge_down", target_uuid=ink, reference_uuid=base, error=-32003)
    assert layers() == locked
    call("layer_update", target_uuid=base, locked=False)
    assert not layers()[base]["locked"]

    rect = dict(x=96, y=248, width=80, height=24)
    assert call("selection_rectangle", **rect)["bounds"] == rect
    mask = next(uid for uid, item in layers().items() if item["type"] == "KisSelectionMask")
    call("layer_update", target_uuid=mask, visible=False, error=-32003)
    assert call("selection_info")["bounds"] == rect
    line = dict(preset_name="b) Basic-5 Size", size=13, color="#164675")
    call("stroke", target_uuid=ink, points=[dict(x=60, y=260), dict(x=210, y=260)], **line)
    clipped = call("observe_canvas")
    blue = (22, 70, 117, 255)
    for x in (95, 96, 175, 176):
        expected = blue if 96 <= x < 176 else canvas.getpixel((x, 260))
        assert clipped.getpixel((x, 260)) == expected, x
    assert not call("selection_clear")["active"]
    assert call("undo")["undone"] == 1
    assert call("selection_info")["bounds"] == rect
    assert call("redo")["redone"] == 1
    assert not call("selection_info")["active"]

    call("layer_update", target_uuid=ink, new_name="Hidden ink", visible=False, opacity=0.4)
    hidden = layers()[ink]
    assert hidden["name"] == "Hidden ink" and not hidden["visible"] and hidden["opacity"] == 0.4
    assert call("observe_canvas").tobytes() == canvas.tobytes()
    assert call("undo", steps=1)["undone"] == 1
    restored = layers()[ink]
    assert restored["name"] == "Ink" and restored["visible"] and restored["opacity"] == 1
    assert call("observe_canvas").tobytes() == clipped.tobytes()
    assert call("redo", steps=1)["redone"] == 1 and layers()[ink] == hidden
    call("layer_update", target_uuid=ink, new_name="Ink", visible=True, opacity=1)

    copy = call("layer_duplicate", target_uuid=ink, new_name="Proof")["layer"]["uuid"]
    assert copy != ink and children() == [copy, ink, base]
    assert call("observe_canvas", layer_name="Proof").getpixel((125, 260)) == blue
    call("stroke", target_uuid=copy, points=[dict(x=60, y=290), dict(x=210, y=290)], **line)
    call("layer_reorder", target_uuid=copy, placement="below", reference_uuid=ink)
    assert children() == [ink, copy, base]
    call("layer_reorder", target_uuid=copy, placement="above", reference_uuid=group)
    assert layers()[copy]["parent"] is None
    call("layer_reorder", target_uuid=copy, placement="inside", reference_uuid=group)
    assert children() == [copy, ink, base]
    # A valid but nonadjacent UUID must not authorize a merge with another layer.
    call("layer_merge_down", target_uuid=copy, reference_uuid=base, error=-32003)
    call("layer_update", target_uuid=ink, visible=False)
    call("layer_merge_down", target_uuid=copy, reference_uuid=ink, error=-32003)
    call("layer_update", target_uuid=ink, visible=True)
    assert children() == [copy, ink, base]
    call("layer_merge_down", target_uuid=copy, reference_uuid=ink)
    merged = children()
    assert len(merged) == 2 and merged[-1] == base
    result = call("observe_canvas")
    assert result.getpixel((125, 260)) == result.getpixel((75, 290)) == blue
    call("layer_delete", target_uuid=base)
    call("layer_select", target_uuid=base, error=-32003)
    call("layer_delete", target_uuid=group)
    call("layer_select", target_uuid=sketch)
    assert call("layer_list")["layers"] == original
    assert call("observe_canvas").tobytes() == canvas.tobytes()
    print("Foreground UUID edits, selection clipping and binding history OK", flush=True)


def main(exe):
    output = ROOT / "build/tests" / ("foreground-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(output, flush=True)
    with window(exe, output) as (run, proc), contextlib.closing(McpPeer(None, installed=True)) as peer:
        peer.initialize()
        print("Discovered ordinary window", run, flush=True)
        journal = []

        def mcp(tool, error=None, **args):
            reply = peer.tool("krita_" + tool, args)
            result = reply["result"]
            data = json.loads(result["content"][0]["text"])
            journal.append({"tool": tool, "args": args, "error": data.get("error")})
            assert result["isError"] == (error is not None), data
            if error:
                assert data["error"]["code"] == error, data
            if tool in ("observe_canvas", "brush_preview") and not error:
                image = Image.open(io.BytesIO(base64.b64decode(result["content"][1]["data"]))).convert("RGBA")
                return image if tool == "observe_canvas" else (data, image)
            if not error and tool in ("doc_info", "foreground") and "history" in data:
                # A v7 writer can commit between otherwise identical reads.
                # Compare the session and queued step, not its flush progress.
                for key in ("committed_step", "pending_frames", "pending_bytes"):
                    data["history"].pop(key, None)
            return data

        first = cli("foreground", "--action", "new", "--run-id", run, "--name", "Study", "--width", "480", "--height", "320")
        original = first["binding"]
        before = check_bound_preview(mcp, original, "connected")
        assert (before["width"], before["height"]) == (480, 320)
        sketch = mcp("layer_create", binding=original, name="Sketch")["layer"]["uuid"]
        cli("stroke", "--binding", original, "--target-uuid", sketch, "--size", "23", "--color", "#AD3120",
            "--points", '[{"x":80,"y":60},{"x":220,"y":200}]')
        after = mcp("doc_info", binding=original)
        assert after["modified"] and after["can_undo"] and after["brush"] == before["brush"]
        assert after["foreground_color"] == before["foreground_color"]
        mcp("layer_update", binding=original, target_uuid=sketch, new_name="Earlier edit")
        assert mcp("undo", binding=original)["undone"] == 1
        restored = check_bound_preview(mcp, original, "painting")
        expected = after | {"can_redo": True}
        if after.get("history", {}).get("enabled"):
            # Rename and undo are both real steps, even at the original pixels.
            expected["history"] = after["history"] | {"queued_step": after["history"]["queued_step"] + 2}
        assert restored == expected, {k: (v, restored.get(k)) for k, v in expected.items() if v != restored.get(k)}
        mcp("foreground", action="detach", binding=original)
        other = mcp("foreground", action="new", width=480, height=320, name="Study", run_id=run)
        assert other["view_id"] != first["view_id"]
        mcp("doc_info", binding=original, error=-32004)
        other_info = mcp("doc_info", binding=other["binding"])
        assert not other_info["modified"]
        mcp("foreground", action="detach", binding=other["binding"])

        bound = mcp("foreground", action="attach", run_id=run, view_id=first["view_id"])
        binding = bound["binding"]
        assert binding != original
        mcp("layer_update", binding=original, target_uuid=sketch, visible=False, error=-32004)
        if "history" in bound:
            # Binding the original view again creates a fresh archive. Compare
            # the entire document, allowing precisely that path to change.
            if bound["history"]["enabled"]:
                from artlab.recording.tile_history import frame_at
                archives = [Path(v["history"]["path"]) for v in (first, other, bound)]
                assert len(set(archives)) == 3 and all(p.is_file() for p in archives)
                assert frame_at(archives[0], 4).metadata["method"] == "history.undo"
                assert frame_at(archives[1], 0).metadata["method"] == "document.create"
            restored = restored | {"history": bound["history"]}
        assert mcp("doc_info", binding=binding) == restored
        crop = mcp("observe_canvas", binding=binding, crop_rect=dict(x=145, y=125, width=10, height=10))
        assert crop.getpixel((5, 5)) == (173, 49, 32, 255)
        check_bound_edits(mcp, binding, sketch, other_info["layers"][0]["uuid"])
        layer = mcp("layer_create", binding=binding, name="Light")["layer"]["uuid"]
        stroke = dict(binding=binding, target_uuid=layer, preset_name="b) Basic-5 Size", color="#F4C086",
                      size=13, points=[dict(x=280, y=120), dict(x=320, y=160)])
        for target in (before["layers"][-1]["uuid"], "{00000000-0000-0000-0000-000000000000}"):
            mcp("stroke", error=-32003, **(stroke | {"target_uuid": target}))
        mcp("stroke", **stroke)
        assert mcp("sample_color", binding=binding, x=300, y=140)["hex"] == "#F4C086"
        current = mcp("doc_info", binding=binding)
        png, kra = output / "study.png", output / "study.kra"
        mcp("export", binding=binding, path=str(png))
        mcp("doc_save", binding=binding, path=str(kra), copy_only=True)
        mcp("export", binding=binding, path=str(kra), error=-32004)
        mcp("doc_save", binding=binding, path=str(kra), error=-32004)
        assert mcp("doc_info", binding=binding) == current
        native = _client(run, 10)
        # Exercise native validation independently of the Python path guard.
        forbidden = output / "forbidden-preview.png"
        with patch("artlab.protocol.transport.validate_params", side_effect=lambda method, params: params):
            try:
                native.call("brush.preview", {"binding": binding, "output_path": str(forbidden)})
            except RpcError as exc:
                assert exc.code == -32602, exc
            else:
                raise AssertionError("Foreground preview accepted an output path")
        assert not forbidden.exists()
        for method in ("document.close", "agent.shutdown"):
            try:
                native.call(method, {"force": True})
            except RpcError as exc:
                assert exc.code == -32004
            else:
                raise AssertionError(method)
        assert proc.poll() is None

        # Reopen the exact layered copy in a separate, disposable offscreen process.
        with Krita(exe, output.name) as offscreen:
            offscreen.call("doc_open", path=str(kra))
            saved = offscreen.call("doc_info")
            assert [v["name"] for v in saved["layers"]] == [v["name"] for v in current["layers"]]
            offscreen.call("observe_canvas")
            assert Image.open(io.BytesIO(offscreen.images[0])).convert("RGBA").tobytes() == Image.open(png).convert("RGBA").tobytes()
            assert mcp("doc_info", binding=binding) == current
        print("Bound by view, CLI/MCP strokes, copy and KRA reopen OK", flush=True)
        registered = mcp("call_log", action="start", binding=binding) if bound["history"]["enabled"] else None

        # Pipeline work through MCP and pause from another connection. Native
        # pause must overtake pending writes and leave read access intact.
        with contextlib.closing(McpPeer(None, installed=True)) as queue:
            queue.initialize()
            for i in range(64):
                queue.send_json(dict(jsonrpc="2.0", method="tools/call", id=i + 2,
                                     params=dict(name="krita_stroke", arguments=stroke)))
            first_reply = json.loads(queue.line())
            assert not first_reply["result"]["isError"], first_reply
            status = mcp("foreground", action="pause", binding=binding)
            assert status["paused"] and status["pending"] > 0, status
            replies = [json.loads(queue.line()) for _ in range(63)]
            errors = [json.loads(r["result"]["content"][0]["text"])["error"] for r in replies if r["result"]["isError"]]
            assert errors and all("paused" in err["message"] for err in errors), errors
        paused = mcp("observe_canvas", binding=binding)
        paused_layers = mcp("layer_list", binding=binding)["layers"]
        assert [{k: v for k, v in layer.items() if k != "paint_bounds"} for layer in paused_layers] == current["layers"]
        mcp("brush_preview", binding=binding, error=-32004)
        mcp("stroke", **stroke, error=-32004)
        mcp("layer_create", binding=binding, name="Late", error=-32004)
        for tool, args in (
            ("layer_select", dict(target_uuid=sketch)),
            ("layer_update", dict(target_uuid=layer, visible=False)),
            ("layer_reorder", dict(target_uuid=layer, placement="below", reference_uuid=sketch)),
            ("layer_duplicate", dict(target_uuid=layer, new_name="Late copy")),
            ("layer_merge_down", dict(target_uuid=layer, reference_uuid=sketch)),
            ("layer_delete", dict(target_uuid=layer)),
            ("selection_rectangle", dict(x=5, y=5, width=20, height=20)),
            ("selection_clear", {}), ("undo", {}), ("redo", {}),
        ):
            mcp(tool, binding=binding, error=-32004, **args)
        assert mcp("layer_list", binding=binding)["layers"] == paused_layers
        assert not mcp("selection_info", binding=binding)["active"]
        assert mcp("doc_info", binding=binding)["width"] == 480
        mcp("foreground", action="detach", binding=binding, error=-32004)
        mcp("foreground", action="attach", run_id=run, error=-32004)
        assert mcp("foreground", action="status", binding=binding)["state"] == "paused"
        assert mcp("observe_canvas", binding=binding).tobytes() == paused.tobytes()
        handback = mcp("foreground", action="list", run_id=run)["instances"][0]
        assert handback["takeover_ready"] and "binding" not in handback and "owner_id" not in handback
        target = {key: handback[key] for key in ("run_id", "view_id", "connection_id")}
        mcp("foreground", action="reconnect", **target, error=-32004)
        mcp("foreground", action="open", run_id=run, path=str(kra), error=-32004)
        mcp("doc_save", binding=binding, path=str(output/"late.kra"), error=-32004)
        assert not (output/"late.kra").exists()
        mcp("foreground", action="resume", **(target | {"connection_id": bound["connection_id"]}), error=-32004)
        resumed = mcp("foreground", action="resume", **target)
        assert resumed["binding"] != binding and resumed["history"].get("path") == bound["history"].get("path")
        if registered:
            assert mcp("call_log", action="status", binding=resumed["binding"])["path"] == registered["path"]
        mcp("foreground", action="resume", **target, error=-32004)
        mcp("stroke", **stroke, error=-32004)
        mcp("undo", binding=resumed["binding"], error=-32004)
        assert mcp("observe_canvas", binding=resumed["binding"]).tobytes() == paused.tobytes()
        mcp("layer_create", binding=resumed["binding"], name="After handback")
        mcp("foreground", action="detach", binding=resumed["binding"])
        (output / "checks.json").write_text(json.dumps(dict(calls=journal, paused=status, rejected=len(errors)), indent=2))
        print(f"Paused with {status['pending']} requests queued. Blocked {len(errors)} of 64 strokes.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    options = parser.parse_args()
    main(options.exe.resolve() if options.exe else project_executable(ROOT))
