"""Review saved KRA candidates while an unrelated, unsaved drawing stays open."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from artlab.session.config import project_executable
from tests.review_branches import digest
from tests.study import decode
from tests.tile_history import ROOT, pen, session


def pixels(k):
    k.call("observe_canvas")
    return decode(k.images[0])


def active(k):
    info = k.call("doc_info")
    # The async writer can commit while the board is being rendered.
    history = info.pop("history")
    return info, history["path"], history["queued_step"], pixels(k)


def layers(info):
    return [(layer["uuid"], layer["type"], layer["name"], layer["visible"]) for layer in info["layers"]]


def run(exe, cycles=0):
    root = ROOT / "build/tests" / ("candidates-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print("Testing", exe, "in", root, flush=True)
    main, dest = root / "master.kra", root / "方案"
    edited = dest / "A-edit.kra"
    with session(exe, root) as k:
        k.call("doc_create", width=192, height=128)
        k.call("layer_create", name="Ink", placement="top")
        k.call("stroke", **pen("Ink", 9, "#16638B", (12, 12), (82, 12)))
        k.call("doc_save", path=str(main))
        parent = Path(k.call("doc_info")["history"]["path"])
        k.call("doc_close", force=False)
        originals = {p: digest(p) for p in (main, parent)}
        k.call("history_branch", path=str(parent), history_step=2, directory=str(dest), variants=2, exe=str(exe))
        originals.update({p: digest(p) for p in (dest / "A.kra", dest / "B.kra", dest / "start.png")})

        k.call("doc_open", path=str(dest / "A.kra"))
        k.call("stroke", **pen("Ink", 16, "#E53D2B", (45, 64), (139, 64)))
        k.call("doc_save", path=str(edited))
        info = k.call("doc_info")
        history = Path(info["history"]["path"])
        assert history != parent
        expected = pixels(k)
        assert expected != decode((dest / "start.png").read_bytes())
        k.call("doc_close", force=False)
        originals.update({p: digest(p) for p in (edited, history)})

        def branch(action, **args):
            return k.call("history_branch", action=action, path=str(dest), **args)

        k.call("doc_create", width=96, height=96, name="Keep open")
        k.call("layer_create", name="Unsaved")
        before = active(k)
        branch("register", candidate="A", kra=edited.name, history=str(history))
        listing = branch("list")
        assert listing["current"] is None
        for key, path in (("A", edited), ("B", dest / "B.kra")):
            row = listing["candidates"][key]
            assert row["status"] == "ready" and Path(row["kra"]) == path and row["sha256"] == originals[path]
        assert Path(listing["candidates"]["A"]["history"]) == history
        cli = subprocess.run([sys.executable, "-B", ROOT / "tools/studio.py", "history-branch", dest,
                              "--action", "list"], cwd=ROOT, capture_output=True, timeout=45)
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["candidates"] == listing["candidates"]

        review = branch("compare", exe=str(exe), candidates=["start", "A", "B"], differences=True,
                        crop_rect=dict(x=24, y=32, width=144, height=64))
        board, = k.images
        assert decode(board).width > 0
        (root / "comparison.png").write_bytes(board)
        assert review["changes"]["A"]["changed_pixels"] > 0 and review["changes"]["B"]["changed_pixels"] == 0
        token = review["review_id"]
        assert isinstance(token, str) and token and active(k) == before
        current = branch("select", candidate="A", review_id=token)["current"]
        chosen = Path(current["kra"])
        assert chosen.is_absolute() and not chosen.samefile(edited)
        assert current["candidate"] == "A" and current["sha256"] == digest(chosen) == originals[edited]
        assert digest(Path(current["history"])) == originals[history]
        try:
            branch("select", candidate="A", review_id=token)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Accepted a stale candidate review")
        assert branch("list")["current"] == current and active(k) == before
        opened = k.call("doc_open", path=str(chosen))["document"]
        assert layers(opened) == layers(info) and pixels(k) == expected
        k.call("doc_close", force=False)
        assert all(digest(p) == old for p, old in originals.items())
        k.call("doc_close", force=True)
        for index in range(cycles):
            # Exercise rapid replacement of the layer docker's underlying image.
            k.call("doc_open", path=str(chosen))
            assert pixels(k) == expected
            k.call("doc_close", force=True)
            k.call("doc_create", width=96, height=96, name=f"Blank {index}")
            k.call("layer_create", name="After switch")
            k.call("doc_close", force=True)
        print("Completed document switch cycles:", cycles)
    print("Verified CLI/MCP list, registered history, cropped review, selection, stale token and KRA reopen.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--cycles", type=int, default=0)
    args = parser.parse_args()
    run((args.exe or project_executable(ROOT)).resolve(strict=True), args.cycles)
