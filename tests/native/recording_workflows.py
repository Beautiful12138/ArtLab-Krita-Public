"""Real portable Krita exercises run by the interactive desktop test worker."""

import base64
from contextlib import closing
import io
import json
from uuid import uuid4

from PIL import Image

from artlab.session.config import Config
from artlab.painting.tools import PaintingTools
from artlab.protocol.models import METHODS
from artlab.protocol.messages import RpcError
from artlab.recording.bundle import RecordingBundle, image_hash
from artlab.recording.replay import session_replay


def metrics(test, folder, monitor, pids, **details):
    foreground = bool(set(pids) & monitor.pids)
    result = {"krita_observed_in_foreground": foreground, "pids": pids, "monitor": monitor.metrics(), **details}
    (folder/"metrics.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    test.assertFalse(foreground)
    test.assertFalse(monitor.errors)
    test.assertGreater(len(monitor.samples), 10)


def capture(test, folder, monitor_class):
    name = "t003-" + uuid4().hex
    cfg = Config.load(instance_id=name, endpoint="pipe://krita-agent-"+name, timeout=30)
    pids = []
    expected = {}
    pack, second = folder/"bundle", folder/"existing"
    with monitor_class() as monitor, closing(PaintingTools(cfg)) as tools:
        def rpc(method, **p):
            return tools.call(METHODS[method].tool, p)

        def picture():
            raw = base64.b64decode(rpc("canvas.observe")["base64"])
            with Image.open(io.BytesIO(raw)) as im:
                return image_hash(im.convert("RGBA"))

        def changed(method, **p):
            old = rpc("recording.status")["recorded_operations"]
            rpc(method, **p)
            test.assertEqual(rpc("recording.status")["recorded_operations"], old+1, method)
            expected[old] = picture()
            return expected[old]

        launch = tools.call("krita_launch", {"profile": str(folder/"profile"), "record_dir": str(pack)})
        pids.append(launch["pid"])
        test.assertEqual((launch["qpa_platform"], launch["preview_visible"], launch["recording"]["armed"]),
                         ("offscreen", False, True))
        try:
            rpc("document.create", width=113, height=65)
            rpc("layer.create", name="Ink")
            rpc("layer.select", name="Ink")
            rpc("brush.set", preset_name="b) Basic-1", size=7)
            rpc("color.set", foreground="#274568")
            for method in ("document.info", "brush.get", "brush.list_presets", "layer.list", "agent.ping"):
                rpc(method)
            rpc("color.sample", x=0, y=0)
            base = picture()
            test.assertEqual(rpc("recording.status")["recorded_frames"], 0)
            line = [{"x": 3, "y": 10}, {"x": 60, "y": 28}, {"x": 110, "y": 15}]
            for dispatch in ("gui_tablet", "engine_stroke"):
                paint = changed("input.stroke", dispatch_mode=dispatch, points=line)
                test.assertEqual(changed("history.undo"), base)
                test.assertEqual(changed("history.redo"), paint)
                test.assertEqual(changed("history.undo"), base)
            rpc("layer.create", name="Cover")
            changed("input.stroke", dispatch_mode="engine_stroke", points=[{"x":56,"y":32}], size=300, color="#112233")
            count = rpc("recording.status")["recorded_frames"]
            rpc("input.stroke", dispatch_mode="engine_stroke", points=line, target_layer="Ink")
            test.assertEqual(rpc("recording.status")["recorded_frames"], count)
            changed("layer.update", name="Cover", visible=False)
            changed("document.create", mode="true_pixel", grid_width=24, grid_height=12, pixel_scale=2)
            empty = picture()
            args = {"from_gx":0,"from_gy":2,"to_gx":22,"to_gy":2,"color":"#225599"}
            grid = changed("pixel.line", **args)
            count = rpc("recording.status")["recorded_frames"]
            rpc("pixel.line", **args)
            rpc("pixel.palette", action="get")
            rpc("color.sample", gx=0, gy=0)
            test.assertEqual(rpc("recording.status")["recorded_frames"], count)
            test.assertEqual(changed("history.undo"), empty)
            test.assertEqual(rpc("pixel.palette", action="get")["palette"], [])
            test.assertEqual(changed("history.redo"), grid)
            changed("pixel.stroke", points=[{"gx":23,"gy":8},{"gx":0,"gy":8}], color="#FF8844")
            changed("pixel.rect", gx=1, gy=4, gwidth=3, gheight=3, filled=True, palette_index=1)
            changed("pixel.fill", gx=0, gy=0, palette_index=0)
            changed("pixel.palette", action="set_slot", index=0, color="#AA5599")
            rpc("document.save", path=str(folder/"grid.kra"))
            changed("document.open", path=str(folder/"grid.kra"))
            rpc("document.close")
            sealed = rpc("recording.status")
            test.assertFalse(sealed["active"] or sealed["armed"])
            bundle = RecordingBundle(pack)
            finals, rows = {}, []
            for row, _, canvas, box in bundle.projections():
                if row is None:
                    continue
                finals[row["op_seq"]] = image_hash(canvas)
                rows.append(row)
                if row["method"] == "pixel.line" and row["sub_index"] < row["sub_total"]:
                    end = row["cursor"][0]
                    test.assertEqual([canvas.getpixel((x*2,4))[3] for x in range(24)], [255]*(end+1)+[0]*(23-end))
            test.assertEqual(finals, expected)
            for method in ("input.stroke", "pixel.stroke", "pixel.line"):
                test.assertTrue(any(r["method"] == method and r["sub_total"] > 1 and r["path_points"] for r in rows))
            test.assertTrue(all(r["sub_total"] == 1 for r in rows if r["method"] in ("pixel.rect","pixel.fill")))
            test.assertTrue(all(r["kind"] == "state" for r in rows if r["method"].startswith(("layer.","history."))))
            test.assertEqual(len(bundle.bases), 3)
            test.assertEqual(sealed["bytes_written"], sum(p.stat().st_size for p in pack.iterdir()))
            with test.assertRaises(RpcError):
                rpc("recording.start", output_dir=str(pack))
            # Repeat the original pen gesture with capture disabled on the same clean paint state.
            rpc("document.create", width=113, height=65)
            rpc("layer.create", name="Ink")
            rpc("brush.set", preset_name="b) Basic-1", size=7)
            rpc("color.set", foreground="#274568")
            for operation, dispatch in ((0, "gui_tablet"), (4, "engine_stroke")):
                rpc("input.stroke", dispatch_mode=dispatch, points=line)
                test.assertEqual(picture(), finals[operation])
                rpc("history.undo")
            test.assertTrue(rpc("recording.start", output_dir=str(second), substrokes=False)["active"])
            rpc("input.stroke", points=line)
            test.assertEqual(rpc("recording.status")["recorded_frames"], 1)
        finally:
            rpc("agent.shutdown", force=True)
        test.assertEqual(RecordingBundle(second).manifest["recorded_frames"], 1)
    metrics(test, folder, monitor, pids, visible_operations=len(expected), verified_frames=len(rows))


def replay(test, folder, monitor_class):
    reference = folder/"reference.png"
    ref = Image.new("RGBA", (17,11), (0,0,0,0))
    for x in range(1,17):
        ref.putpixel((x,4), (68,119,170,255))
    ref.save(reference)
    old_output = folder/"historic.kra"
    args = {"from_gx":1,"from_gy":4,"to_gx":16,"to_gy":4,"color":"#4477AA"}
    calls = [{"method":"document.create","params":{"width":13,"height":9}},
             {"method":"document.close","params":{}},
             {"method":"document.create","params":{"mode":"true_pixel","grid_width":17,"grid_height":11}},
             {"method":"pixel.line","params":args},
             {"method":"document.save","params":{"path":str(old_output)}},
             {"method":"document.open","params":{"path":str(old_output)}}]
    source = folder/"calls.json"
    source.write_text(json.dumps(calls), encoding="utf8")
    with monitor_class() as monitor:
        report = session_replay(source, folder/"replay", reference_image=reference, output_path=folder/"replay.mp4",
                                target_duration_s=.5, outro_hold_s=.05, fps=24, view_scale=1)
    test.assertTrue(report["reconstructed_equals_live"])
    test.assertTrue(report["replay_vs_reference"]["pixel_exact"])
    test.assertTrue(report["video"]["moov_before_mdat"])
    test.assertEqual(report["video"]["decode_exit"], 0)
    test.assertFalse(old_output.exists())
    test.assertEqual(len(RecordingBundle(folder/"replay").bases), 3)
    metrics(test, folder, monitor, report["pids"], replay=report)


def seeded_paint(test, folder, monitor_class):
    source = folder/"oil.json"
    points = [{"x":7,"y":21,"pressure":.7},{"x":88,"y":18,"pressure":.9},{"x":174,"y":43,"pressure":.8}]
    calls = [{"method":"document.create","params":{"width":181,"height":64,"fill_color":"#B08C64"}}]
    for dispatch in ("engine_stroke", "gui_tablet"):
        calls.append({"method":"input.stroke","params":{"preset_name":"m) RGBA 04 Impasto","dispatch_mode":dispatch,
                                                       "size":28,"color":"#336F81","points":points}})
    source.write_text(json.dumps(calls), encoding="utf8")
    reports = []
    with monitor_class() as monitor:
        for subdivide in (False, True):
            capture_dir = folder/str(subdivide)
            report = session_replay(source, capture_dir, substrokes=subdivide)
            test.assertTrue(report["reconstructed_equals_live"])
            bundle = RecordingBundle(capture_dir)
            finals = {}
            for row, _, raw, _ in bundle.projections():
                if row:
                    finals[row["op_seq"]] = image_hash(raw)
            test.assertEqual(len(finals), 2)
            if subdivide:
                test.assertGreater(len(bundle.events), 2)
                test.assertEqual(finals, previous)
            else:
                test.assertEqual(len(bundle.events), 2)
            previous = finals
            reports.append(report)
    metrics(test, folder, monitor, [pid for r in reports for pid in r["pids"]], verified_ends=previous)
