"""Exercise native mark receipts, then spatial feedback in a disposable foreground window."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from artlab.protocol.messages import RpcError
from artlab.session.foreground import _client
from tests.foreground import ROOT, cli, window
from tests.foreground_takeover import (
    canvas_target, check_owner, checked, click, connected_blank, coordinates, function, keypress,
    main_window, mark_in, mask_for, message, pause, preview_image, user, view_gestures, viewer_point,
    wait_frame, watching, wt,
)
from tests.portable_client import mcp
from tests.tile_history import DEV, pen, session


@contextmanager
def rejects(code):
    try:
        yield
    except RpcError as exc:
        assert exc.code == code, exc
    else:
        raise AssertionError(f"Expected rejection {code}")


def marks(exe, root):
    with session(exe, root) as k:
        doc = k.call("doc_create", width=160, height=100)["document"]
        path = Path(doc["history"]["path"])
        assert path.parent == root
        a, b = [k.call("layer_create", name=n, placement="top")["layer"]["uuid"] for n in ("A", "B")]
        p = pen("A", 10, "#237555", (10, 10), (120, 40))
        first = k.call("stroke", **p, part="眼/瞳孔")
        assert first["layer_uuid"] == a, first
        point = dict(size=7, points=[dict(x=10, y=30), dict(x=40, y=70)])
        batch = k.call("stroke_batch", target_layer="B", part="眼/瞳孔",
                       strokes=[point, point | dict(part="眼/高光")])
        seq = k.call("paint_sequence", session_id=k.launch["session_id"], operations=[
            dict(op="paint", target_layer="A", part="眼/高光", strokes=[point]),
            dict(op="fill", target_layer="B", part="眼/瞳孔", color="#634523",
                 points=[dict(x=x, y=y) for x, y in ((10, 10), (40, 20), (10, 45))])])
        wanted = [first["mark_id"], batch["marks"][0]["mark_id"], seq["marks"][1]["mark_id"]]
        assert len(set(wanted)) == 3
        k.call("undo", steps=1)
        k.call("redo", steps=1)
        unnamed = k.call("stroke", **p)["mark_id"]
        k.call("layer_update", name="B", new_name="Renamed")
        args = dict(path=str(path), part="眼/瞳孔", history_allow_incomplete=True)
        deadline = time.monotonic() + 12
        while True:
            page = k.call("history_inspect", **args, limit=2)
            if page["next_step"] is not None:
                break
            assert time.monotonic() < deadline, page
            time.sleep(.05)
        assert page["mark_index"] and not page["complete"]
        rows = page["events"] + k.call("history_inspect", **args, from_step=page["next_step"])["events"]
        assert [r["mark_id"] for r in rows] == wanted, rows
        assert [r["layer_uuid"] for r in rows] == [a, b, b], rows
        k.call("doc_close", force=True)
        moved = path.rename(root / "moved.artlab")
        assert k.call("history_inspect", path=str(moved), mark_id=unnamed)["events"][0]["part"] is None
        assert k.call("history_inspect", path=str(moved), mark_id=wanted[0])["events"] == rows[:1]
        assert len(cli("history-inspect", str(moved), "--part", "眼/高光")["events"]) == 2
        k.call("doc_open", path=str(moved), history_step=rows[-1]["step"])
        assert [r["name"] for r in k.call("layer_list")["layers"]][:2] == ["B", "A"]
    with session(exe) as k:
        k.call("doc_create", width=160, height=100)
        k.call("layer_create", name="A")
        before = k.call("doc_info")
        for tool, fields in (("stroke", p | dict(part="A")),
                             ("stroke_batch", dict(target_layer="A", strokes=[point, point | dict(part="A")])),
                             ("paint_sequence", dict(session_id=k.launch["session_id"], operations=[dict(op="create", name="Wrong"),
                                dict(op="paint", created="Wrong", part="A", strokes=[point])]))):
            try:
                k.call(tool, **fields)
            except RuntimeError as exc:
                assert "history" in str(exc), exc
            else:
                raise AssertionError(tool)
            assert k.call("doc_info") == before
    print("Mark IDs, parts, live paging, restore and disabled-history checks OK", flush=True)


def note_box(proc, main, canvas, root):
    frame = wait_frame(proc, main, lambda f: watching(main, f, "#66d5b1") and mark_in(f),
                       "Missing viewer or reference stroke", save=root / "watching.png")
    assert canvas == main, "Expected the viewer inside the same Qt client"
    icon = frame.crop((*viewer_point(main, frame, 172, 12), *viewer_point(main, frame, 140, 44)))
    box = mask_for(icon, "#d4d4de", 44).getbbox()
    assert box and box[2]-box[0] > icon.width // 4 and box[3]-box[1] > icon.height // 4, box
    click(proc, main, *viewer_point(main, frame, 156, 28))
    x, y, size = mark_in(frame)
    for kind, flags, dx in ((0x200, 0, -size), (0x201, 1, -size), (0x200, 1, size), (0x202, 0, size)):
        check_owner(proc, canvas)
        message(canvas, kind, flags, coordinates(x+dx, y+dx))
        time.sleep(.05)
    for vk, scan in ((0x41, 0x1e), (0x42, 0x30)):
        keypress(proc, main, vk, scan)
    time.sleep(.1)
    preview_image(main, render_full=True).save(root / "editor.png")


def notes(exe, root):
    checked(function(user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)(-4))
    bundled = exe.with_name("artlab-krita-mcp.exe")
    command = [bundled] if bundled.is_file() else [sys.executable, "-B", ROOT/"tools/studio.py", "mcp"]
    print("Foreground MCP", *command, flush=True)
    with window(exe, root) as (run, proc), mcp(command, root, dict(cwd=root)) as tool:
        native = _client(run, 10)
        bound = tool("foreground", action="new", run_id=run, width=480, height=320, name="Notes")
        assert bound["pid"] == proc.pid and bound["artlab_capabilities"]["canvas_notes"]
        binding = bound["binding"]

        def call(method, **args):
            return native.call(method, dict(binding=binding, **args))

        connected_blank(proc, main_window(proc), call, root / "connected.png")
        layer = call("layer.create", name="Ink")["layer"]["uuid"]
        ink = dict(size=16, color="#B42343", preset_name="b) Basic-5 Size",
                   points=[dict(x=236, y=160), dict(x=244, y=160)])
        part = "眼"*95 + "\U00020000"
        # Exercise the native validator independently of the Python schema.
        with patch("artlab.protocol.transport.validate_params", side_effect=lambda method, params: params):
            for invalid in (part + "睛", "\u3000眼", "左\x7f眼"):
                with rejects(-32602):
                    call("input.stroke", target_uuid=layer, part=invalid, **ink)
        batch = tool("stroke_batch", binding=binding, target_uuid=layer, part=part, strokes=[ink])
        mark_id = batch["marks"][0]["mark_id"]
        before = call("canvas.observe")["base64"]
        time.sleep(.3)
        main, canvas, x, y, mark = canvas_target(proc, False)
        view_gestures(proc, main, canvas, x, y, mark)
        note_box(proc, main, canvas, root)
        assert not call("foreground.control", action="notes")["notes"]
        keypress(proc, main, 0x1b, 0x01)
        assert call("canvas.observe")["base64"] == before
        assert not call("foreground.control", action="notes")["notes"]
        note_box(proc, main, canvas, root)
        keypress(proc, main, 0x0d, 0x1c)
        time.sleep(.15)
        stored = tool("foreground", binding=binding, action="notes")["notes"]
        assert len(stored) == 1, stored
        note = stored[0]
        assert note["text"].lower() == "ab", stored
        rect = note["crop_rect"]
        assert abs(rect["x"] + rect["width"]/2 - 240) < 4 and abs(rect["y"] + rect["height"]/2 - 160) < 4, rect
        assert tool("foreground", action="status", binding=binding)["pending_notes"] == 1
        crop = call("canvas.observe", crop_rect=rect)
        assert crop["width"] == rect["width"] and crop["pending_notes"] == 1
        assert call("canvas.observe")["base64"] == before
        assert "notes" not in native.call("foreground.control", dict(action="list"))
        note_box(proc, main, canvas, root)
        _, paused = pause(proc, main, call, True)
        assert call("foreground.control", action="notes")["notes"] == stored
        with rejects(-32004):
            call("foreground.control", action="note_done", note_id=note["note_id"])
        assert call("canvas.observe")["base64"] == before
        resumed = tool("foreground", action="resume", run_id=run, view_id=bound["view_id"],
                       connection_id=paused["connection_id"])
        with rejects(-32004):
            call("foreground.control", action="notes")
        binding = resumed["binding"]
        assert cli("foreground", "--binding", binding, "--action", "notes")["notes"] == stored
        note_box(proc, main, canvas, root)
        _, paused = pause(proc, main, call, False)
        binding = tool("foreground", action="resume", run_id=run, view_id=bound["view_id"],
                       connection_id=paused["connection_id"])["binding"]
        assert call("canvas.observe")["base64"] == before
        assert not tool("foreground", binding=binding, action="note_done", note_id=note["note_id"])["notes"]
        with rejects(-32003):
            call("foreground.control", action="note_done", note_id=note["note_id"])
        note_box(proc, main, canvas, root)
        keypress(proc, main, 0x0d, 0x1c)
        assert len(call("foreground.control", action="notes")["notes"]) == 1
        call("foreground.control", action="detach")
        binding = tool("foreground", action="new", run_id=run, width=320, height=160)["binding"]
        assert not call("foreground.control", action="notes")["notes"]
        call("foreground.control", action="detach")
        events = tool("history_inspect", path=bound["history"]["path"])["events"]
        assert [e["method"] for e in events] == ["document.create", "layer.create", "input.stroke"], events
        assert events[-1]["mark_id"] == mark_id and events[-1]["layer_uuid"] == layer
        assert events[-1]["part"] == part
        print("Native notes, coordinates, takeover, handback and history isolation OK", note, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--only", choices=["marks", "notes"])
    args = parser.parse_args()
    directory = ROOT / "build/tests" / ("parts-notes-" + uuid4().hex[:10])
    directory.mkdir(parents=True)
    print(args.exe.resolve(), directory, flush=True)
    for check in (marks, notes):
        if not args.only or check.__name__ == args.only:
            check(args.exe.resolve(), directory)
