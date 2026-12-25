"""Exercise the actual MCP connection, active Krita, and a fresh reader process."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from tests.portable_client import mcp

ROOT = Path(__file__).resolve().parents[1]


def exercise(work):
    exe = ROOT / "runtime" / json.loads((ROOT / "runtime/active.json").read_text())["name"] / "bin/krita.exe"
    print("Krita", exe, flush=True)
    command = [sys.executable, "-B", str(ROOT / "tools/studio.py"), "mcp"]
    opts = dict(cwd=ROOT, env=dict(os.environ, ARTLAB_TILE_HISTORY_DIR=str(work)))
    sid = "log-" + uuid4().hex[:10]
    area = dict(x=26, y=34, width=80, height=60)
    with mcp(command, work, opts) as call:
        def tool(name, /, **options):
            return call(name, session_id=sid, **options)
        proc = tool("launch", exe=str(exe), profile=str(work / "profile"), show_preview=False)
        assert proc["launched"] and proc["qpa_platform"] == "offscreen"
        try:
            tool("doc_create", width=180, height=140, fill_color="#FFFFFF")
            assert tool("call_log", action="status") == {"enabled": False}
            log = tool("call_log", action="start")
            path, archive = Path(log["path"]), Path(log["history_path"])
            assert archive.parent == work and path == archive.with_suffix(".calls.jsonl")
            layer = "Only in native history"
            tool("layer_create", name=layer, placement="top")
            stroke = dict(preset_name="b) Basic-5 Size", size=7, pressure_size=True, color="#006161",
                          points=[dict(x=36+i, y=55, pressure=(i+1)/40) for i in range(40)])
            result = tool("stroke_batch", strokes=[stroke, stroke], target_layer=layer)
            assert result["completed"] == 2
            tool("study_canvas", crop_rect=area, max_side=128, views=[{"mirror": True}])
            assert call.png
            status = tool("call_log", action="status")
            assert status["calls"] == 3 and status["linked"], status
            tool("doc_close", force=True)
            assert tool("call_log", action="status") == {"enabled": False}
        finally:
            tool("shutdown", force=True)
    with mcp(command, work, opts) as fresh:
        text = path.read_text(encoding="utf-8")
        assert not any(s in text for s in (layer, sid, "base64", "iVBOR", "points", "binding", str(work)))
        batch, = fresh("call_log", action="read", path=str(path), history_step=2)["calls"]
        assert batch["first_step"] == 2 and batch["last_step"] == 3 and batch["completed"] == 2
        study, = fresh("call_log", action="read", path=str(path), filter_tool="krita_study_canvas")["calls"]
        assert study["at_step"] == 3 and study["crop_rect"] == area and study["views"][0]["mirror"]
        detail = fresh("history_inspect", path=str(archive), stroke_step=2)
        assert detail["complete"] and detail["point_count"] == 40 and detail["peak_pressure"] == 1
        canvas = fresh("history_inspect", path=str(archive), history_step=study["at_step"],
                       compare_to=1, crop_rect=study["crop_rect"], max_side=48, exe=str(exe))["canvas"]
        assert fresh.png and canvas["changed_pixels"] > 0 and canvas["changed_bounds"]["x"] >= area["x"]
        assert canvas["panels"][0]["area"] == area
        print("Verified", path.stat().st_size, "bytes", canvas["changed_bounds"])


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / "build", prefix="call-log-") as folder:
        exercise(Path(folder))
