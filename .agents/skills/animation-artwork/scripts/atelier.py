"""One private ArtLab stdio client. Never attach to a foreground document."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


@contextmanager
def session(folder):
    root = Path.cwd()
    entry = root / "tools/studio.py"
    if not entry.is_file() or not (root / "runtime/active.json").is_file():
        raise RuntimeError("Run from the ArtLab Krita repository with the active runtime installed")
    (folder / "history").mkdir(exist_ok=True)
    env = dict(os.environ, PYTHONUTF8="1", ARTLAB_TILE_HISTORY_DIR=str(folder / "history"))
    env.pop("KRITA_AGENT_ENDPOINT", None)
    sid = "parts-" + uuid4().hex[:14]
    cmd = [sys.executable, "-B", str(entry), "mcp", "--timeout", "150"]
    with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf8", creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        count = 0

        def rpc(method, params, notify=False):
            nonlocal count
            count += 1
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                msg["id"] = count
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            if notify:
                return
            reply = json.loads(proc.stdout.readline())
            if reply.get("id") != count or "error" in reply:
                raise RuntimeError(str(reply)[:600])
            return reply["result"]

        def call(tool, **kwargs):
            result = rpc("tools/call", dict(name="krita_" + tool, arguments=dict(session_id=sid, **kwargs)))
            if result.get("isError"):
                raise RuntimeError(f"{tool}: {str(result)[:600]}")
            data = json.loads(result["content"][0]["text"])
            if data.get("ok") is False:
                raise RuntimeError(f"{tool}: {str(data)[:600]}")
            return data

        owned = False
        try:
            rpc("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                   clientInfo=dict(name="animation-artwork", version="1")))
            rpc("notifications/initialized", {}, notify=True)
            info = call("launch", show_preview=False, qpa_platform="offscreen",
                        startup_timeout=120, project_root=str(folder), project_name="动画原画")
            if (info["instance_id"] != "artlab_native-" + sid or info["active_mode"] != "none"
                    or info["document_generation"] != 0):
                raise RuntimeError("Unexpected Krita instance")
            owned = True
            yield call
        finally:
            try:
                if owned:
                    call("shutdown", force=True)
            finally:
                proc.stdin.close()
                proc.wait(timeout=40)
