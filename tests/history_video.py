"""Compare a decoded .artlab movie with live Krita projections in an isolated session."""

from hashlib import sha256
from itertools import groupby
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from PIL import Image, ImageChops

from artlab.recording.video import video_export
from artlab.session.config import project_executable
from tests.history_inspect import projection
from tests.tile_history import ROOT, pen, session


def record(folder):
    exe = project_executable(ROOT)
    print(exe, folder, flush=True)
    with session(exe, folder) as k:
        doc = k.call("doc_create", width=240, height=128, fill_color="#F2EBD7")["document"]
        path = Path(doc["history"]["path"])
        assert doc["history"]["enabled"] and path.parent == folder
        k.call("layer_create", name="Ink", placement="top")
        blank = projection(k).convert("RGB")
        k.call("stroke", **pen("Ink", 20, "#DE382D", (16, 64), (120, 64), (224, 64)))
        painted = projection(k).convert("RGB")
        assert painted != blank
        assert k.call("undo", steps=1)["undone"] == 1
        assert projection(k).convert("RGB") == blank
        assert k.call("redo", steps=1)["redone"] == 1
        assert projection(k).convert("RGB") == painted
        for visible in (False, True):
            k.call("layer_update", name="Ink", visible=visible)
            assert projection(k).convert("RGB") == (painted if visible else blank)
        # An editable filter mask requires the native compositor.
        k.call("layer_filter_mask", name="Ink", action="create", mask_name="Hue",
               scope="layer", effect="hsv", hue=120)
        final = projection(k).convert("RGB")
        assert final != painted and final != blank
        k.call("doc_close", force=True)
        assert k.call("history_inspect", path=str(path))["complete"]
    return path, blank, painted, final


def close_rgb(image, expected):
    return max(high for _, high in ImageChops.difference(image, expected).getextrema()) <= 2


def exercise():
    folder = ROOT / "build/tests" / ("history-video-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    path, blank, painted, final = record(folder)
    digest = sha256(path.read_bytes()).digest()
    movie = folder / "history.mp4"
    report = video_export(path, movie, fps=30, codec_profile="archival_rgb",
                          framing="tight", show_cursor=False, target_duration_s=3)
    assert report["verified"] and report["decoded_frames"] == report["frames"] == 90, report
    assert sha256(path.read_bytes()).digest() == digest
    assert list(folder.glob("*.artlab")) == [path]

    raw = subprocess.run([os.environ.get("ARTLAB_FFMPEG", "ffmpeg"), "-nostdin", "-v", "error",
                          "-i", str(movie), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                         check=True, stdout=subprocess.PIPE, timeout=60).stdout
    stride = blank.width * blank.height * 3
    assert len(raw) == stride * report["frames"]
    phases = []
    for i in range(0, len(raw), stride):
        frame = Image.frombytes("RGB", blank.size, raw[i:i+stride])
        for name, expected in (("blank", blank), ("ink", painted), ("filter", final)):
            if close_rgb(frame, expected):
                phases.append(name)
                break
        else:
            # Partial ink must arrive at the left end before the right end.
            phases.append("stroke")
            assert close_rgb(frame.crop((14, 62, 18, 66)), painted.crop((14, 62, 18, 66)))
            assert close_rgb(frame.crop((222, 62, 226, 66)), blank.crop((222, 62, 226, 66)))
    changes = [name for name, _ in groupby(phases)]
    assert changes == ["blank", "stroke", "ink", "blank", "ink", "blank", "ink", "filter"], changes
    print("Verified stroke progress, undo, redo, hide, show, filter mask and archive integrity", flush=True)


if __name__ == "__main__":
    exercise()
