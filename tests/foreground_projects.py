"""Verify real foreground KRA persistence and cross-client recovery in disposable windows."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artlab.protocol.messages import RpcError
from artlab.session.config import project_executable
from artlab.session.foreground import _client
from tests.foreground import ROOT, window
from tests.portable_client import mcp


def rejected(client, method, **fields):
    try:
        client.call(method, fields)
    except RpcError as exc:
        assert exc.code == -32004, exc
    else:
        raise AssertionError(f"Unexpected success: {method}")


def pixels(call, binding):
    call("observe_canvas", binding=binding)
    return call.png


def main(exe, packaged=False):
    work = ROOT / "build/tests" / ("projects-" + uuid4().hex[:10])
    work.mkdir(parents=True)
    draft, final = [work / name / "同名.kra" for name in ("草稿", "项目")]
    command = [exe.with_name("artlab-krita-mcp.exe")] if packaged else [sys.executable, "-B", ROOT/"tools/studio.py", "mcp"]
    print("Testing", exe, work, flush=True)
    with window(exe, work) as (run, process):
        native = _client(run, 10)
        with mcp(command, work, dict(cwd=work)) as call:
            initial = call("foreground", action="new", run_id=run, width=500, height=320, name="Study")
            assert not initial["path"] and initial["pid"] == process.pid
            old = initial["binding"]
            ink = call("layer_create", binding=old, name="线稿")["layer"]["uuid"]
            call("stroke", binding=old, target_uuid=ink, size=10, color="#662222",
                 points=[dict(x=100, y=50), dict(x=250, y=200)])
            preview = pixels(call, old)
            assert call("doc_info", binding=old)["modified"]
            first = call("doc_save", binding=old, path=str(draft))
            assert Path(first["path"]) == draft and draft.is_file() and not first["modified"]
            assert not call("doc_info", binding=old)["modified"]
            call("undo", binding=old)
            assert call("doc_info", binding=old)["modified"] and pixels(call, old) != preview
            call("redo", binding=old)
            assert not call("doc_info", binding=old)["modified"] and pixels(call, old) == preview
            print("Named tab and verified the undo save point", flush=True)

        # Kill no windows. A fresh stdio client discovers the exact view without a cached binding.
        with mcp(command, work, dict(cwd=work)) as call:
            listing = call("foreground", action="list", run_id=run)["instances"][0]
            assert Path(listing["path"]) == draft and listing["view_id"] == initial["view_id"]
            assert "binding" not in listing and "owner_id" not in listing
            token = {key: listing[key] for key in ("run_id", "view_id", "connection_id")}
            rejected(native, "foreground.control", action="reconnect", **token, owner_id="f"*32)
            reconnected = call("foreground", action="reconnect", **token)
            binding = reconnected["binding"]
            assert binding != old and pixels(call, binding) == preview
            assert initial["history"].get("path") == reconnected["history"].get("path")
            rejected(native, "document.info", binding=old)
            rejected(native, "layer.create", binding=old, name="Stale")
            rejected(native, "history.undo", binding=binding)
            rejected(native, "document.save", binding=binding, path=str(draft))
            rejected(native, "document.save", binding=binding, path=str(final), update_current=True)
            before = draft.read_bytes()
            call("layer_create", binding=binding, name="高光")
            call("doc_save", binding=binding, path=str(final))
            assert draft.read_bytes() == before and Path(call("doc_info", binding=binding)["path"]) == final
            previous = final.read_bytes()
            call("layer_create", binding=binding, name="颜色")
            result = call("doc_save", binding=binding, path=str(final), update_current=True)
            assert Path(result["backup_path"]).read_bytes() == previous and final.read_bytes() != previous
            assert not call("doc_info", binding=binding)["modified"]
            print("Reconnected, saved as project, verified previous KRA backup", flush=True)
            call("foreground", action="detach", binding=binding)
            a = call("foreground", action="open", path=str(draft), run_id=run)
            assert a["view_id"] != initial["view_id"] and pixels(call, a["binding"]) == preview
            names = [v["name"] for v in call("layer_list", binding=a["binding"])["layers"]]
            assert "线稿" in names and "高光" not in names
            call("layer_create", binding=a["binding"], name="未保存")
            call("foreground", action="detach", binding=a["binding"])
            b = call("foreground", action="open", path=str(final), run_id=run)
            assert b["view_id"] == initial["view_id"]
            call("foreground", action="detach", binding=b["binding"])
            again = call("foreground", action="open", path=str(draft), run_id=run)
            assert again["view_id"] == a["view_id"] and again["modified"]
            assert "未保存" in [v["name"] for v in call("layer_list", binding=again["binding"])["layers"]]
            assert draft.read_bytes() == before
            visible = call("foreground", action="list", run_id=run)["instances"][0]["windows"][0]["views"]
            assert len(visible) == 2 and {Path(v["path"]) for v in visible} == {draft, final}
            call("foreground", action="detach", binding=again["binding"])
            print("Same names, two tabs, exact path and unsaved edits retained", flush=True)
    with window(exe, work / "reopen") as (run, process), mcp(command, work, dict(cwd=work)) as call:
        loaded = call("foreground", action="open", path=str(final), run_id=run)
        binding = loaded["binding"]
        assert loaded["has_project_baseline"] and not loaded["modified"]
        names = [v["name"] for v in call("layer_list", binding=binding)["layers"]]
        assert {"线稿", "高光", "颜色"} <= set(names) and pixels(call, binding) == preview
        call("layer_create", binding=binding, name="续画")
        final.write_bytes(before)  # another writer replaces this disposable project
        rejected(_client(run, 10), "document.save", binding=binding, path=str(final), update_current=True)
        assert final.read_bytes() == before and call("doc_info", binding=binding)["modified"]
        safe = work / "新版本.kra"
        call("doc_save", binding=binding, path=str(safe))
        assert safe.is_file() and not call("doc_info", binding=binding)["modified"]
        call("foreground", action="detach", binding=binding)
    (work / "checks.json").write_text(json.dumps({"exe": str(exe), "layers": names, "verified": True}))
    print("Fresh process opened layers and original pixels. External changes protected.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--packaged", action="store_true")
    opts = parser.parse_args()
    main(opts.exe.resolve() if opts.exe else project_executable(ROOT), opts.packaged)
