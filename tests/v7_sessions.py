"""Continue one disposable project across distinct MCP processes and an isolated window."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys
from uuid import uuid4

from tests.foreground import ROOT, window
from tests.portable_client import mcp
from tests.tile_history import DEV, pen, session


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def view(k):
    k.call("observe_canvas")
    return k.images[0]


def save(k, path, step):
    result = k.call("doc_save", path=str(path))
    anchor = result["history_save"]
    assert anchor["queued"] and anchor["step"] == step and anchor["sha256"] == digest(path), result
    return result


def rejected(k, path, history):
    try:
        k.call("doc_open", path=str(path), continue_history=str(history))
    except RuntimeError as exc:
        assert "-32004" in str(exc), exc
        print("Refused", exc, flush=True)
    else:
        raise AssertionError(f"Unsafe continuation of {path}")


def main(exe):
    root = ROOT / "build/tests" / ("v7-sessions-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    kra, stale = root / "工作稿.kra", root / "earlier.kra"
    print("Testing", exe, root, flush=True)
    with session(exe, root) as k:
        first = k.call("doc_create", width=200, height=130)["document"]["history"]
        history = Path(first["path"])
        assert first["first_step"] == 0 and first["version"] == 7
        k.call("layer_create", name="Ink")
        k.call("stroke", **pen("Ink", 10, "#235518", (10, 10), (90, 70)), part="line")
        original = view(k)
        save(k, kra, 2)
        shutil.copyfile(kra, stale)
        k.call("doc_close")
        rows = k.call("history_inspect", path=str(history), versions=True)["versions"]
        assert rows[-1]["can_resume"] and rows[-1]["kra_sha256"] == [digest(kra)], rows

    args = dict(path=str(kra), continue_history=str(history))
    with session(exe, root) as k, session(exe, root) as other:
        broken = root / "wrong.kra"
        broken.write_bytes(kra.read_bytes()[:-3])
        before = digest(history)
        rejected(k, broken, history)
        assert before == digest(history)
        second = k.call("doc_open", **args)["document"]["history"]
        assert second["session_id"] != first["session_id"] and second["first_step"] == 3
        assert Path(second["path"]) == history and view(k) == original
        rejected(other, kra, history)
        k.call("stroke", **pen("Ink", 16, "#AA2244", (80, 15), (120, 90)), part="line")
        updated = view(k)
        assert updated != original
        # A disappeared or externally replaced project must not bypass the
        # guarded save by falling back to an ordinary export.
        held = root / "held.kra"
        kra.rename(held)
        for case in ("missing", "changed", "existing", "copy"):
            if case == "changed":
                kra.write_bytes(b"external edit")
            target = stale if case in ("existing", "copy") else kra
            previous = target.read_bytes() if target.exists() else None
            try:
                k.call("doc_save", path=str(target), copy_only=case == "copy")
            except RuntimeError as exc:
                assert "-32004" in str(exc), exc
            else:
                raise AssertionError(f"Unsafe save: {case}")
            assert (target.read_bytes() if target.exists() else None) == previous
        kra.rename(root / "external.kra")
        held.rename(kra)
        assert view(k) == updated
        save(k, kra, 4)
        assert any(digest(p) == digest(stale) for p in (root / ".artlab-versions").rglob("*.kra"))
        k.call("doc_close")
        before = digest(history)
        rejected(other, stale, history)
        assert before == digest(history)
        rows = k.call("history_inspect", path=str(history), versions=True)["versions"]
        assert [r["step"] for r in rows] == [0, 2, 3, 4], rows
        assert rows[-1]["can_resume"] and rows[-1]["parent_step"] == 2
        assert rows[2]["method"] == "session.begin" and rows[2]["kra_sha256"] == [digest(stale)]
        assert len(k.call("history_inspect", path=str(history), part="line")["events"]) == 2
        for step, expected in ((2, original), (3, original), (4, updated)):
            restored = k.call("doc_open", path=str(history), history_step=step)["document"]
            assert Path(restored["history"]["path"]) != history and view(k) == expected, step
            k.call("doc_close", force=True)
        assert digest(history) == before
        independent = k.call("doc_open", path=str(kra))["document"]["history"]
        assert Path(independent["path"]) != history and view(k) == updated
        k.call("doc_close")
        assert k.call("doc_open", **args)["document"]["history"]["first_step"] == 5
        k.call("doc_close")

    bundled = exe.with_name("artlab-krita-mcp.exe")
    command = [bundled] if bundled.is_file() else [sys.executable, "-B", ROOT / "tools/studio.py", "mcp"]
    with window(exe, root) as (run, process), mcp(command, root, dict(cwd=root)) as tool:
        bound = tool("foreground", action="open", run_id=run, **args)
        assert bound["pid"] == process.pid and bound["history"]["first_step"] == 6, bound
        binding = bound["binding"]
        log = tool("call_log", action="start", binding=binding, mode="full")
        assert Path(log["history_path"]) == history and log["enabled"]
        tool("layer_create", name="New", binding=binding)
        saved = tool("doc_save", path=str(kra), update_current=True, binding=binding)
        assert saved["history_save"]["queued"] and saved["history_save"]["sha256"] == digest(kra)
        tool("call_log", action="stop", binding=binding)
        calls = tool("call_log", action="read", path=log["path"], history_step=7)["calls"]
        assert any(c.get("first_step") == 7 and c["tool"] == "krita_layer_create" for c in calls), calls
        tool("foreground", action="detach", binding=binding)
        listing = tool("history_inspect", path=str(history), versions=True)
        assert listing["complete"] and listing["latest_step"] == 7, listing
        assert listing["versions"][-1]["can_resume"] and listing["versions"][-1]["parent_step"] == 5
    print("Verified four sessions, stale and competing writers, recovery, foreground and local backups")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=DEV)
    main(parser.parse_args().exe.resolve())
