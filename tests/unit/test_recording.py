from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

from PIL import Image

from artlab.adapters.cli import run
from artlab.recording.bundle import RecordingBundle, image_hash
from artlab.recording.replay import read_calls, session_replay
from artlab.recording.video import video_export


def fixture(directory):
    directory.mkdir()
    image = Image.new("RGBA", (17,11), "white")
    base = {"file": "base_0000.png", "width":17, "height":11, "mode":"paint", "pixel_scale":1,
            "rgba_sha256":image_hash(image)}
    image.save(directory/base["file"])
    events = []
    blocks = bytearray()
    for i, point in enumerate(((0,5), (5,5), (16,5))):
        x, y = point
        raw = bytes((30,70,110,255))
        data = len(raw).to_bytes(4, "big") + zlib.compress(raw)
        # The third cursor retraces clean canvas; contact is at the beginning of its path.
        events.append({"method":"input.stroke", "kind":"stroke", "op_seq":0 if i < 2 else 1, "seq":i,
                       "layer":"Ink" if i < 2 else "Top", "sub_index":i+1 if i < 2 else 1, "sub_total":2 if i < 2 else 1,
                       "dirty_rect":[x,y,1,1], "patch_length":len(data), "patch_offset":len(blocks),
                       "patch_sha256":hashlib.sha256(data).hexdigest(), "changed_pixels":1, "brush_size":2,
                       "path_len_px":6, "pixel_scale":1, "cursor":point if i < 2 else [0,0],
                       "path_points":[point] if i < 2 else [point,[0,0]]})
        blocks.extend(data)
        image.putpixel(point, tuple(raw))
    index = b"".join(json.dumps(row).encode()+b"\n" for row in events)
    (directory/"events.jsonl").write_bytes(index)
    (directory/"patches.bin").write_bytes(blocks)
    manifest = {"format":"krita-agent-recording", "version":1, "complete":True, "recorded_frames":3,
                "recorded_operations":2, "bases":[base], "events_sha256":hashlib.sha256(index).hexdigest(),
                "patch_bytes":len(blocks), "final_rgba_sha256":image_hash(image)}
    (directory/"manifest.json").write_text(json.dumps(manifest))
    return image


def decoded(path, report):
    data = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                                    "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    size = report["width"], report["height"]
    length = size[0]*size[1]*3
    return [Image.frombytes("RGB", size, data[i:i+length]) for i in range(0,len(data),length)]


class VideoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pack = self.root/"pack"
        self.final = fixture(self.pack)
        self.out = self.root/"export.mp4"

    def test_standalone_cli_universal_and_odd_tight_frame(self):
        r = run(["video-export", str(self.pack), str(self.out), "--target-duration-s", ".5", "--fps", "24",
                 "--intro-hold-s","0","--outro-hold-s","0","--phase-pause-s","0","--framing","tight"])
        self.assertEqual((r["frames"],r["width"],r["height"],r["duration_s"]), (12,18,12,.5))
        self.assertEqual((r["pix_fmt"],r["color_space"],r["color_range"],r["color_primaries"],r["color_transfer"]),
                         ("yuv420p","bt709","tv","bt709","bt709"))
        self.assertTrue(r["moov_before_mdat"])
        self.assertEqual(r["decode_exit"], 0)

    def test_archival_rgb_cfr_cursor_and_clean_studio_holds(self):
        args = dict(timing_mode="fixed_rate", frames_per_stroke=3, fps=24, phase_pause_s=1/24,
                    intro_hold_s=1/24, outro_hold_s=1/24, codec_profile="archival_rgb")
        captured = []
        for cursor in (False, True):
            report = video_export(self.pack, self.out, show_cursor=cursor, **args)
            self.assertEqual(report["frames"],9)
            self.assertEqual(report["cursor_steps"],3 if cursor else 0)
            captured.append([im.tobytes() for im in decoded(self.out,report)])
        clean, visible = captured
        for i in (0,4,8):
            self.assertEqual(clean[i], visible[i])
        for i in (1,2,3,5,6,7):
            self.assertNotEqual(clean[i],visible[i])
        im = Image.frombytes("RGB", (report["width"],report["height"]),clean[-1])
        self.assertEqual(im.crop((32,32,49,43)).tobytes(), self.final.convert("RGB").tobytes())
        self.assertEqual(im.getpixel((31,32)), (75,82,98))
        self.assertEqual(im.getpixel((0,0)), (35,38,46))
        edge = Image.frombytes("RGB", im.size,visible[1])
        self.assertNotEqual(edge.crop((23,32,31,43)).tobytes(), im.crop((23,32,31,43)).tobytes())

    def test_adaptive_clamp_fixed_path_and_infeasible_bound(self):
        opts = dict(fps=24, phase_pause_s=0, intro_hold_s=0, outro_hold_s=0, show_cursor=False)
        for timing, params, frames in [("adaptive",dict(target_duration_s=3,max_duration_s=1),24),
                                       ("adaptive",dict(target_duration_s=.1,min_duration_s=.5),12),
                                       ("fixed_rate",dict(strokes_per_second=24,path_pixels_per_second=12),24)]:
            with self.subTest(timing=timing,params=params):
                r = video_export(self.pack,self.out,timing_mode=timing,**opts,**params)
                self.assertEqual(r["frames"], frames)
        for params in (dict(max_duration_s=.01), dict(frames_per_stroke=2,strokes_per_second=20),dict(min_duration_s=3,max_duration_s=1)):
            with self.assertRaises(ValueError):
                video_export(self.pack,self.out,**opts,**params)

    def test_corrupt_block_does_not_replace_existing_mp4(self):
        self.out.write_bytes(b"prior export")
        blob = self.pack/"patches.bin"
        data = bytearray(blob.read_bytes())
        data[-1] ^= 1
        blob.write_bytes(data)
        with self.assertRaisesRegex(ValueError,"checksum"):
            video_export(self.pack,self.out,target_duration_s=.2,outro_hold_s=0)
        self.assertEqual(self.out.read_bytes(),b"prior export")

    def test_event_and_final_integrity(self):
        index = self.pack/"events.jsonl"
        original = index.read_bytes()
        index.write_bytes(original+b" ")
        with self.assertRaisesRegex(ValueError, "index hash"):
            RecordingBundle(self.pack)
        index.write_bytes(original)
        manifest = self.pack/"manifest.json"
        data = json.loads(manifest.read_bytes())
        manifest.write_text(json.dumps(data | {"final_rgba_sha256": "incorrect"}))
        with self.assertRaisesRegex(ValueError, "final projection"):
            list(RecordingBundle(self.pack).projections())


class TranscriptTests(unittest.TestCase):
    def test_replay_ignores_client_feedback_but_stops_at_first_review(self):
        sent = []

        def rpc(method, params=None):
            if method == "recording.start":
                fixture(Path(params["output_dir"]))
            elif not method.startswith("recording."):
                sent.append((method, params))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.json"
            source.write_text(json.dumps([
                dict(method="document.create", params=dict(width=64, height=64)),
                dict(method="krita_layer_create", params=dict(name="Ink", include_layers=True)),
                dict(method="krita_stroke_batch", params=dict(target_layer="Ink", part="eye", strokes=[dict(points=[dict(x=8, y=8)])],
                                                             auto_review=True, response_mode="visual")),
                dict(method="input.stroke", params=dict(target_layer="Ink", part="lid", points=[dict(x=2, y=3)])),
                dict(method="krita_paint_sequence", params=dict(response_mode="summary", operations=[
                    dict(op="fill", target_layer="Ink", color="#334455", part="iris"),
                    dict(op="clear"), dict(op="review"), dict(op="create", name="Never")])),
            ]))
            with patch("artlab.recording.replay._instance", return_value=nullcontext((Mock(call=rpc), 123))), \
                    patch("artlab.recording.replay._snapshot", return_value=fixture(root / "reference")):
                session_replay(source, root / "output")
        self.assertEqual([name for name, _ in sent], ["document.create", "layer.create", "input.stroke",
                                                      "input.stroke", "layer.fill", "selection.clear"])
        self.assertFalse(any("part" in args for _, args in sent))
        self.assertEqual(sent[1][1], dict(name="Ink"))
        self.assertFalse(any("response_mode" in args for _, args in sent))

    def test_replay_maps_warp_revisions_and_skips_read_only_proofs(self):
        original = "{aaaaaaaa-1234-5678-abcd-111111111111}"
        grid = "{bbbbbbbb-1234-5678-abcd-222222222222}"
        other = "{cccccccc-1234-5678-abcd-333333333333}"
        live = "{eeeeeeee-1234-5678-abcd-111111111111}"
        output = "{ffffffff-1234-5678-abcd-222222222222}"
        actions = []

        def rpc(method, params=None):
            if method == "recording.start":
                fixture(Path(params["output_dir"]))
            if method == "layer.transform":
                actions.append(params)
                return dict(ok=True, source_uuid=live, layer_uuid=output)
            self.assertIn(method, ("document.open", "recording.start", "recording.stop"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.json"
            result = dict(ok=True, source_uuid=original, layer_uuid=grid, base64="ignored")
            push = [dict(x=20, y=18, dx=3, dy=0, radius=12)]
            claims = dict(scope="layer", source_uuid=original.upper(), previous_uuid=grid, new_name="Trial", pushes=push)
            source.write_text(json.dumps([
                dict(method="document.open", params=dict(path="art.kra")),
                dict(method="krita_history_branch"), dict(method="krita_review_canvas"),
                dict(method="brush.preview"), dict(method="layer.mask", params=dict(action="observe")),
                dict(method="layer.transform", params=dict(name="Ink", group_name="Warp", new_name="First",
                                                            scope="layer", pushes=push),
                     result=dict(content=[dict(type="text", text=json.dumps(result))])),
                dict(method="layer.transform", params=dict(name="Warp", **claims)),
                dict(method="layer.transform", params=dict(claims, name="Other", source_uuid=other,
                                                            previous_uuid=live, new_name="Variant")),
            ]))
            parsed = read_calls(source)[2]
            self.assertNotIn("ignored", str(parsed))
            final = fixture(root / "reference")
            client = Mock(call=rpc)
            with patch("artlab.recording.replay._instance", return_value=nullcontext((client, 123))), \
                    patch("artlab.recording.replay._snapshot", return_value=final):
                session_replay(source, root / "output")
            self.assertEqual(len(actions), 3)
            self.assertEqual(actions[1], dict(claims, name="Warp", source_uuid=live, previous_uuid=output))
            self.assertEqual(actions[2]["source_uuid"], other)

    def test_capture_mask_identity_only_from_successful_creation(self):
        mask = "{AAAAAAAA-1234-5678-ABCD-111111111111}"
        result = dict(ok=True, mask_uuid=mask)
        text = [dict(type="text", text=json.dumps(result))]
        args = dict(name="Ink", action="create", mask_name="Edge")
        create = dict(method="layer.mask", params=args)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"source.json"
            path.write_text(json.dumps([
                create | dict(result=value) for value in (
                    result, dict(content=text), dict(structuredContent=result), dict(isError=True, content=text),
                    dict(ok=False, mask_uuid=mask), dict(mask_uuid="invalid"), None)
            ] + [create | dict(result=result, failed=True),
                 dict(method="layer.mask", params=dict(name="Ink", action="replace", mask_uuid=mask), result=result)]))
            calls = read_calls(path)[2]
            self.assertEqual([row.get("created_mask_uuid") for row in calls], [mask.lower()] * 3 + [None] * 6)
            self.assertTrue(all(calls[i]["failed"] for i in (3, 4, 7)))
            path = Path(root)/"chat.jsonl"
            path.write_text("\n".join(map(json.dumps, [
                dict(type="response_item", payload=dict(type="function_call", name="krita_layer_mask",
                                                         call_id="a", arguments=json.dumps(args))),
                dict(type="response_item", payload=dict(type="function_call_output", call_id="a",
                                                         output=json.dumps(dict(content=text)))),
            ])))
            self.assertEqual(read_calls(path)[2][0]["created_mask_uuid"], mask.lower())

    def test_replay_uses_recreated_mask_id_and_preserves_existing_ids(self):
        recorded = "{aaaaaaaa-1234-5678-abcd-111111111111}"
        live = "{bbbbbbbb-1234-5678-abcd-222222222222}"
        external = "{cccccccc-1234-5678-abcd-333333333333}"
        actions = []

        def rpc(method, params=None):
            if method == "recording.start":
                fixture(Path(params["output_dir"]))
            if method == "layer.mask":
                actions.append(params)
                return dict(ok=True, mask_uuid=live)

        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"source.json"
            create = dict(name="Ink", action="create", mask_name="Contour")
            path.write_text(json.dumps([
                dict(method="document.open", params=dict(path="art.kra")),
                dict(method="layer.mask", params=create, result=dict(mask_uuid=recorded)),
                dict(method="layer.mask", params=dict(name="Ink", action="replace", mask_uuid=recorded.upper())),
                dict(method="layer.mask", params=dict(name="Ink", action="remove", mask_uuid=recorded)),
                dict(method="layer.mask", params=dict(name="Ink", action="replace", mask_uuid=external)),
            ]))
            client = Mock(call=rpc)
            final = fixture(Path(root)/"reference")
            with patch("artlab.recording.replay._instance", return_value=nullcontext((client, 123))), \
                    patch("artlab.recording.replay._snapshot", return_value=final):
                session_replay(path, Path(root)/"output")
            self.assertEqual(actions[0], create)
            self.assertEqual([p["mask_uuid"] for p in actions[1:]], [live, live, external])

    def test_platform_parsers_and_completed_calls(self):
        args = {"width":15,"height":7}
        name = "krita_doc_create"
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            agy = root/".system_generated/logs"
            agy.mkdir(parents=True)
            cases = [(root/"calls.json",[{"name":name,"arguments":args}],"json"),
                     (root/"rollout.jsonl",[{"type":"event_msg","payload":{"type":"item_completed","item":{
                         "type":"McpToolCall","server":"krita_artlab","id":"a","tool":name,"arguments":args,"result":{"isError":False}}}}],"codex"),
                     (root/"claude.jsonl",[{"type":"assistant","message":{"content":[{"type":"tool_use","name":"mcp__krita_artlab__"+name,"id":"1","input":args}]}},
                                           {"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"1"}]}}],"claude"),
                     (agy/"transcript_full.jsonl",[{"type":"PLANNER_RESPONSE","step_index":1,"tool_calls":[{
                         "name":"call_mcp_tool","args":{"ServerName":"krita","ToolName":name,"Arguments":args}}]},
                         {"type":"GENERIC","step_index":2,"status":"DONE","content":"{}"}],"antigravity")]
            for path, rows, fmt in cases:
                path.write_text(json.dumps(rows) if fmt == "json" else "\n".join(map(json.dumps,rows)))
                with self.subTest(fmt=fmt):
                    _, detected, calls = read_calls(root if fmt=="antigravity" else path)
                    self.assertEqual((detected,calls), (fmt,[{"method":"document.create","params":args,"failed":False}]))

    def test_claude_failures_and_pending_calls(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/"raw.jsonl"
            path.write_text("\n".join(map(json.dumps,[
                {"type":"assistant","message":{"content":[{"type":"tool_use","name":"mcp__krita__krita_stroke","id":i,"input":{}}
                                                           for i in ("one","two")]}},
                {"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"one","is_error":True}]}}])))
            self.assertEqual(read_calls(path)[2], [{"method":"input.stroke","params":{},"failed":True}])
