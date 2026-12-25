"""History to video contracts, without a running Krita."""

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
from artlab.recording.history_video import HistoryVideo
from artlab.recording.video import video_export
from tests.unit.test_mcp import McpPeer
from tests.unit.test_recording import decoded
from tests.unit.test_tile_history import pack


def layer(uid="ink", **kwargs):
    return dict(uuid=uid, type="KisPaintLayer", depth=0, visible=True, opacity=1,
                default_pixel="00000000", blend_mode="normal") | kwargs


STROKE = dict(target_uuid="ink", points=[dict(x=1, y=10), dict(x=61, y=10)], size=4)
PAPER = layer("paper", default_pixel="ffffffff")
BLACK = Image.new("RGBA", (64, 64), "black")
WHITE = Image.new("RGBA", (64, 64), "white")


class HistoryVideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root/"临摹.artlab"
        self.out = self.root/"过程.mp4"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.executescript("""
            PRAGMA user_version=6;
            CREATE TABLE status(complete);
            INSERT INTO status VALUES(1);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method,detail,capture_ns,checkpoint);
            CREATE TABLE tile(seq,layer,x,y,hash);
            CREATE TABLE block(hash PRIMARY KEY,payload);
        """)
        self.seq = 0
        self.add("document.create")

    def add(self, method, params=None, layers=None, blocks=None, width=64, checkpoint=False):
        meta = dict(width=width, height=64, layers=[layer(), PAPER] if layers is None else layers,
                    method=method, params=params or {})
        row = (self.seq, method, pack(json.dumps(meta).encode()), int(not self.seq or checkpoint))
        self.db.execute("INSERT INTO event VALUES(?,?,?,0,?)", row)
        for uid, image in (blocks or {}).items():
            key = None
            if image is not None:
                data = image.tobytes("raw", "BGRA") if image.mode == "RGBA" else image.tobytes()
                key = sha256(data).digest()
                self.db.execute("INSERT OR IGNORE INTO block VALUES(?,?)", (key, pack(data)))
            self.db.execute("INSERT INTO tile VALUES(?,?,0,0,?)", (self.seq, uid, key))
        self.db.commit()
        self.seq += 1

    def movie(self, **args):
        return HistoryVideo(self.path, BytesIO(), self.root, **args)

    def test_motion_and_true_endpoints_with_checkpoint_and_undo(self):
        ink = Image.new("RGBA", (64, 64))
        ink.paste("red", (1, 9, 62, 12))
        self.add("input.stroke", STROKE, blocks={"ink": ink})
        self.add("selection.clear", blocks={"ink": ink}, checkpoint=True)
        self.add("history.undo", blocks={"ink": None})
        self.add("history.redo", blocks={"ink": ink})
        movie = self.movie()
        self.assertEqual(len(movie.changes), 3)
        images = [im.copy() for _, _, im, _ in movie.projections(range(len(movie.events)))]
        self.assertEqual(images[0], WHITE)
        self.assertEqual(images[1].getpixel((10, 10)), (255, 0, 0, 255))
        self.assertEqual(images[1].getpixel((50, 10)), (255,)*4)
        self.assertEqual(images[-3], images[-1])
        self.assertEqual(images[-1].getpixel((60, 10)), (255, 0, 0, 255))
        self.assertEqual(images[-2], WHITE)
        clip = self.movie(from_step=2, to_step=3)
        self.assertEqual(clip.start, images[-1])
        self.assertEqual(len(clip.events), 1)
        self.assertEqual(len(self.movie(substrokes=False).events), 3)

    def test_group_and_mask_paint_and_hidden_edits(self):
        group = dict(uuid="g", type="KisGroupLayer", visible=True, blend_mode="normal", opacity=1, depth=0)
        mask = dict(uuid="m", type="KisTransparencyMask", visible=True, depth=1, opacity=1,
                    parent_uuid="{g}", blend_mode="normal", alpha_default=255)
        stack = [group, mask, layer(depth=1, parent_uuid="{g}"), PAPER]
        self.add("layer.create", layers=stack, blocks={"ink": BLACK})
        a8 = Image.new("L", (64, 64), 255)
        a8.paste(0, (0, 9, 64, 12))
        self.add("layer.mask", STROKE | dict(action="paint", mask_uuid="m"), stack, {"m": a8})
        hidden = [group | dict(visible=False), *stack[1:]]
        self.add("layer.update", layers=hidden)
        self.add("input.stroke", STROKE, hidden, {"ink": WHITE})
        movie = self.movie()
        self.assertEqual(movie.report["visible_strokes"], 1)
        self.assertEqual(movie.changes[1].rows[0]["layer"], "m")
        self.assertEqual(len(movie.changes), 3)
        images = [im.copy() for _, _, im, _ in movie.projections(range(len(movie.events)))]
        self.assertEqual(images[1], BLACK)
        self.assertEqual(images[2].getpixel((6, 10)), (255,)*4)
        self.assertEqual(images[2].getpixel((50, 10)), (0, 0, 0, 255))
        self.assertEqual(images[-1], WHITE)

    def test_stable_grain_and_checkpoint(self):
        for opacity in (1, .5, .5):
            self.add("layer.update", layers=[layer(blend_mode="dissolve", opacity=opacity), PAPER],
                     blocks={"ink": BLACK}, checkpoint=True)
        movie = self.movie()
        self.assertEqual(movie.report["effects"], ["stable_dissolve"])
        images = [im.copy() for _, _, im, _ in movie.projections(range(len(movie.events)))]
        self.assertEqual(len(images), 3)
        self.assertEqual(images[1], BLACK)
        self.assertTrue(1500 < images[-1].histogram()[0] < 2600)
        self.assertEqual(movie.last_hash, self.movie().last_hash)

    def test_mcp_and_cli_history_range_and_clean_finish(self):
        self.add("input.stroke", STROKE, blocks={"ink": BLACK})
        self.add("layer.update", layers=[layer(visible=False), PAPER])
        before = sha256(self.path.read_bytes()).digest()
        with closing(McpPeer(None, flags=("--with-recording",))) as peer:
            peer.initialize()
            reply = peer.tool("krita_video_export", dict(recording_dir=str(self.path), output_path=str(self.out),
                              fps=24, target_duration_s=1, to_step=1, outro_hold_s=.25, codec_profile="archival_rgb"))
        report = json.loads(reply["result"]["content"][0]["text"])
        self.assertTrue(report["verified"])
        self.assertEqual(report["reconstructed_intermediates"], 2)
        self.assertEqual(decoded(self.out, report)[-1], BLACK.convert("RGB"))
        out = self.root/"range.mp4"
        result = run(["video-export", str(self.path), str(out), "--from-step", "1", "--to-step", "2",
                      "--no-substrokes", "--fps", "24", "--codec-profile", "archival_rgb"])
        images = decoded(out, result)
        self.assertEqual(images[0], BLACK.convert("RGB"))
        self.assertEqual(images[-1], WHITE.convert("RGB"))
        self.assertEqual(sha256(self.path.read_bytes()).digest(), before)

    def test_resize_and_native_fallback(self):
        self.add("artist.edit", width=76, checkpoint=True)
        self.add("layer.update", width=76, layers=[layer(blend_mode="multiply"), PAPER])
        native = Image.new("RGBA", (76, 64), "green")
        with patch("artlab.recording.history_projection.Projector._native", return_value=native) as render:
            movie = self.movie()
        render.assert_called_once_with(2)
        self.assertEqual(movie.events[0]["kind"], "reset")
        images = [im.copy() for _, _, im, _ in movie.projections(range(len(movie.events)))]
        self.assertEqual(images[-1], native)

    def test_single_step_adaptive_hold(self):
        result = video_export(self.path, self.out, fps=30, target_duration_s=3)
        self.assertEqual(result["frames"], 90)
        self.assertEqual(result["visible_operations"], 0)
        self.assertEqual(result["reconstructed_intermediates"], 0)

    def test_invalid_range_timing_and_damage_fail_closed(self):
        self.add("input.stroke", STROKE, blocks={"ink": BLACK})
        for options in (dict(from_step=2), dict(from_step=1, to_step=0), dict(max_duration_s=.01),
                        dict(timing_mode="fixed_rate", max_duration_s=.1)):
            with self.assertRaises(ValueError):
                video_export(self.path, self.out, **options)
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            video_export(self.path, self.out)
        self.db.execute("UPDATE status SET complete=1")
        self.db.execute("UPDATE block SET payload=?", (pack(WHITE.tobytes()),))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Damaged"):
            video_export(self.path, self.out)
        self.assertFalse(self.out.exists())
        self.out.write_bytes(b"protected")
        with self.assertRaises(FileExistsError):
            video_export(self.path, self.out)
        self.assertEqual(self.out.read_bytes(), b"protected")
        self.assertFalse(list(self.root.glob(".artlab-*")))
