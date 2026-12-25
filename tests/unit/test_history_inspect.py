"""Read and compare small native history fixtures without starting Krita."""

import base64
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from artlab.adapters.cli import run
from artlab.recording.history_inspect import history_inspect
from artlab.recording.replay import _call
from artlab.recording.tile_history import frame_at, frames
from tests.unit.test_mcp import McpPeer
from tests.unit.test_tile_history import pack


class Projection:
    def __init__(self):
        self.opens = []

    def call(self, method, params):
        if method == "document.open":
            self.opens.append(params)
            return {}
        if method == "document.close":
            return {}
        if method != "canvas.study":
            raise AssertionError(method)
        projection = Image.new("RGBA", (70, 35), (15, 10, 5, 255))
        if self.opens[-1]["history_step"]:
            projection.putpixel((19, 1), (20, 10, 5, 255))
            projection.putpixel((61, 34), (15, 10, 5, 250))
        area = params.get("crop_rect", dict(x=0, y=0, width=70, height=35))
        x, y = area["x"], area["y"]
        projection = projection.crop((x, y, x+area["width"], y+area["height"]))
        projection.thumbnail((params["max_side"],) * 2)
        data = BytesIO()
        projection.save(data, format="PNG")
        rect = dict(x=0, y=0, width=projection.width, height=projection.height)
        return dict(base64=base64.b64encode(data.getvalue()).decode("ascii"), mimeType="image/png",
                    canvas_width=70, canvas_height=35, width=projection.width, height=projection.height,
                    area=area, panels=[dict(rect=rect, source="current", area=area)])


class HistoryInspectTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "sample.artlab"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.executescript("""
            PRAGMA user_version=6;
            PRAGMA journal_mode=WAL;
            CREATE TABLE status(complete INTEGER);
            INSERT INTO status VALUES(1);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method,detail,capture_ns,checkpoint);
            CREATE TABLE tile(seq,layer,x,y,hash);
            CREATE TABLE block(hash,payload);
        """)
        for i, method in enumerate(("document.create", "input.stroke", "selection.polygon", "input.stroke")):
            layers = [dict(uuid="a", name="Ink", active=True, default_pixel="00000000")]
            if i == 2:
                layers.append(dict(uuid="b", alpha_default=255))
            meta = dict(method=method, layers=layers, params=dict(target_layer="Ink", points=[{}, {}]))
            self.db.execute("INSERT INTO event VALUES(?,?,?,0,?)",
                            (i, method, pack(json.dumps(meta).encode()), int(i == 0)))
        self.coverage = bytes(range(256)) * 16
        key = sha256(self.coverage).digest()
        self.db.execute("INSERT INTO block VALUES(?,?)", (key, pack(self.coverage)))
        self.db.execute("INSERT INTO tile VALUES(2,'b',1,0,?)", (key,))
        self.db.commit()
        self.instance = self.enterContext(patch("artlab.recording.history_inspect._instance"))
        self.client = Projection()
        self.instance.return_value.__enter__.return_value = self.client, 7

    def test_directory_and_mcp_need_no_renderer(self):
        path = str(self.path)
        page = run(["history-inspect", path, "--method", "input.stroke", "--limit", "1"])
        self.assertEqual((page["latest_step"], page["next_step"]), (3, 3))
        self.assertEqual(page["events"][0]["params"], dict(target_layer="Ink", point_count=2))
        self.assertEqual(page["events"][0]["active_layer"], "Ink")
        self.instance.assert_not_called()
        with closing(McpPeer(None)) as peer:
            peer.initialize()
            reply = peer.tool("krita_history_inspect", dict(path=path, from_step=page["next_step"]))
            tail = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual([op["step"] for op in tail["events"]], [3])
        self.assertIsNone(tail["next_step"])
        self.assertIsNone(_call("krita_history_inspect", {"path": path}))

    def test_dense_layers_and_stroke_parameters_stay_compact(self):
        layers = [dict(uuid=str(i), name=f"光影 {i}", active=i == 143, default_pixel="00000000")
                  for i in range(256)]
        params = dict(target_layer="光影 143", preset_name="b) Basic-5 Size", color="#FF9933",
                      size=21, opacity=.45, points=[dict(x=i, y=i//4) for i in range(4096)])
        detail = pack(json.dumps(dict(method="input.stroke", layers=layers, params=params)).encode())
        self.db.execute("UPDATE event SET detail=? WHERE seq=1", (detail,))
        self.db.commit()
        page = history_inspect(self.path, from_step=1, limit=1)
        event, = page["events"]
        self.assertEqual((event["layers"], event["active_layer"]), (256, "光影 143"))
        self.assertEqual(event["params"], {k: v for k, v in params.items() if k != "points"} | {"point_count": 4096})
        self.assertLess(len(json.dumps(event)), 500)
        self.instance.assert_not_called()

    def test_live_snapshot_and_alpha_integrity(self):
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            history_inspect(self.path)
        with closing(frames(self.path, allow_incomplete=True)) as stream:
            self.assertEqual(next(stream).seq, 0)
            self.db.execute("DELETE FROM event WHERE seq=3")
            self.db.commit()
            _, selected, cleared = list(stream)
        self.assertEqual(selected.alpha_defaults, {"b": 255})
        self.assertEqual(selected.alpha_tiles, {"b": {(1, 0): self.coverage}})
        self.assertEqual(selected.tiles, {"a": {}})
        self.assertFalse(cleared.alpha_tiles)
        self.db.execute("UPDATE block SET payload=?", (pack(bytes(4096)),))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Damaged"):
            frame_at(self.path, 2, allow_incomplete=True)
        for version in (4, 5):
            self.db.execute(f"PRAGMA user_version={version}")
            self.db.commit()
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                history_inspect(self.path, history_allow_incomplete=True)

    def test_older_complete_directories(self):
        for version in (5, 4):
            self.db.execute(f"PRAGMA user_version={version}")
            if version == 4:
                self.db.execute("ALTER TABLE event DROP COLUMN checkpoint")
            self.db.commit()
            self.assertEqual(frame_at(self.path, 1).seq, 1)
            result = history_inspect(self.path, limit=1)
            self.assertEqual(result["version"], version)
            self.assertEqual(result["events"][0]["checkpoint"], version == 5)
            self.assertFalse(result["mark_index"])
            with self.assertRaisesRegex(ValueError, "no mark index"):
                history_inspect(self.path, part="eye")

    def test_mark_index_filters_by_authored_part_not_active_layer(self):
        self.db.execute("CREATE TABLE mark(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,part TEXT)")
        for i in (1, 3):
            params = dict(part="眼/虹膜", points=[dict(x=2, y=3)])
            meta = dict(method="input.stroke", layers=[dict(uuid="a", name="Other", active=True), dict(uuid=f"target-{i}")],
                        params=params, mark_id=str(i)*32, mark_layer=f"target-{i}")
            self.db.execute("UPDATE event SET detail=? WHERE seq=?", (pack(json.dumps(meta).encode()), i))
            self.db.execute("INSERT INTO mark VALUES(?,?,?)", (i, meta["mark_id"], params["part"]))
        self.db.commit()
        page = run(["history-inspect", str(self.path), "--part", "眼/虹膜", "--limit", "1"])
        self.assertEqual(page["next_step"], 3)
        event, = page["events"]
        self.assertEqual(event["layer_uuid"], "{target-1}")
        self.assertEqual(history_inspect(self.path, mark_id=event["mark_id"])["events"], [event])
        self.assertEqual(history_inspect(self.path, stroke_step=1)["part"], "眼/虹膜")
        self.assertEqual(history_inspect(self.path, part="眼")["events"], [])
        self.assertEqual(history_inspect(self.path, part="眼/虹膜", from_step=3)["events"][0]["step"], 3)
        for options in (dict(part="a", mark_id="a"*32), dict(stroke_step=1, part="a"),
                        dict(history_step=1, mark_id="a"*32)):
            with self.assertRaises(ValueError):
                history_inspect(self.path, **options)
        self.db.execute("UPDATE mark SET part='wrong' WHERE seq=3")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "does not match"):
            history_inspect(self.path, part="wrong")
        self.instance.assert_not_called()

    def test_thumbnail_comparison_counts_full_resolution_alpha_and_rgb(self):
        out = self.root / "panels.png"
        result = run(["history-inspect", str(self.path), "--history-step", "1", "--compare-to", "0",
                      "--out-image", str(out), "--max-side", "32", "--history-allow-incomplete"])
        self.assertEqual([v["history_step"] for v in self.client.opens], [0, 1])
        self.assertTrue(all(v["history_allow_incomplete"] for v in self.client.opens))
        canvas = result["canvas"]
        self.assertEqual(canvas["changed_pixels"], 2)
        self.assertEqual(canvas["changed_bounds"], dict(x=19, y=1, width=43, height=34))
        self.assertNotIn("base64", canvas)
        self.assertEqual([p["source"] for p in canvas["panels"]], ["before", "current", "difference"])
        with Image.open(out) as image:
            self.assertEqual(image.size, (104, 16))
        same = history_inspect(self.path, history_step=1, compare_to=1)["canvas"]
        self.assertEqual(same["changed_pixels"], 0)
        self.assertIsNone(same["changed_bounds"])

    def test_region_limits_comparison_but_bounds_stay_in_canvas_coordinates(self):
        area = dict(x=10, y=1, width=40, height=15)
        canvas = history_inspect(self.path, history_step=1, compare_to=0, max_side=32, crop_rect=area)["canvas"]
        self.assertEqual(canvas["changed_pixels"], 1)
        self.assertEqual(canvas["changed_bounds"], dict(x=19, y=1, width=1, height=1))
        self.assertEqual([p["area"] for p in canvas["panels"]], [area]*3)

    def test_single_stroke_samples_are_bounded_and_keep_endpoints(self):
        points = [dict(x=i, y=12, pressure=.99 if i == 1 else .2) for i in range(122)]
        meta = dict(method="input.stroke", layers=[], params=dict(points=points, size=6, binding="private"))
        self.db.execute("UPDATE event SET detail=? WHERE seq=1", (pack(json.dumps(meta).encode()),))
        self.db.commit()
        stroke = run(["history-inspect", str(self.path), "--stroke-step", "1"])
        self.assertEqual(stroke["params"], {"size": 6})
        self.assertEqual(stroke["point_count"], 122)
        self.assertEqual(stroke["peak_pressure"], .99)
        self.assertEqual(len(stroke["samples"]), 24)
        self.assertEqual(stroke["samples"][-1]["x"], 121)
        self.instance.assert_not_called()

    def test_invalid_combinations_precede_launch(self):
        for fields in (dict(compare_to=0), dict(max_side=32), dict(history_step=4), dict(history_step=0, compare_to=4),
                       dict(history_step=1, limit=2), dict(history_step=1, method="input.stroke"),
                       dict(stroke_step=2), dict(stroke_step=1, history_step=0), dict(stroke_step=1, limit=3),
                       dict(crop_rect=dict(x=1, y=1, width=4, height=4))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                history_inspect(self.path, **fields)
        for options in (["--limit", "101"], ["--out-image", "p.png"],
                        ["--history-step", "0", "--out-image", str(self.path)]):
            with self.assertRaises(ValueError):
                run(["history-inspect", str(self.path), *options])
        self.instance.assert_not_called()
