"""Read and verify native RGBA recording bundles without a Krita process."""

import hashlib
import json
import zlib
from pathlib import Path

from PIL import Image


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def image_hash(image):
    return hashlib.sha256(image.tobytes()).hexdigest()


class RecordingBundle:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.manifest = manifest = json.loads((self.directory / "manifest.json").read_bytes())
        if (manifest.get("format"), manifest.get("version"), manifest.get("complete")) != ("krita-agent-recording", 1, True):
            raise ValueError("Expected a completed version 1 Krita recording")
        bases = manifest["bases"]
        if not bases:
            raise ValueError("This recording ended before a document was opened")
        self.bases = {}
        for number, base in enumerate(bases):
            name = f"base_{number:04d}.png"
            if base["file"] != name or min(base["width"], base["height"], base["pixel_scale"]) < 1:
                raise ValueError("Invalid recording baseline")
            self.bases[name] = base
        self.initial = bases[0]
        index = (self.directory / "events.jsonl").read_bytes()
        if hashlib.sha256(index).hexdigest() != manifest["events_sha256"]:
            raise ValueError("Recording event index hash mismatch")
        self.events = [json.loads(line) for line in index.splitlines()]
        if len(self.events) != manifest["recorded_frames"]:
            raise ValueError("Recording frame count mismatch")
        if (self.directory / "patches.bin").stat().st_size != manifest["patch_bytes"]:
            raise ValueError("Recording patch file length mismatch")
        op = -1
        resets = 0
        for seq, row in enumerate(self.events):
            if row["seq"] != seq or row["op_seq"] not in (op, op + 1) or row["op_seq"] < 0:
                raise ValueError("Invalid recording sequence")
            op = row["op_seq"]
            if row["kind"] == "reset":
                resets += 1
                if row["base"] != f"base_{resets:04d}.png" or row["base"] not in self.bases:
                    raise ValueError("Invalid recording reset")
            elif not (0 < row["sub_index"] <= row["sub_total"] <= 32 and row["changed_pixels"] > 0):
                raise ValueError("Invalid recording substep")
        if op + 1 != manifest["recorded_operations"] or resets + 1 != len(bases):
            raise ValueError("Recording operation or baseline count mismatch")

    def read_base(self, base):
        with Image.open(self.directory / base["file"]) as source:
            if source.size != (base["width"], base["height"]):
                raise ValueError("Recording baseline dimensions differ")
            image = source.convert("RGBA")
        if image_hash(image) != base["rgba_sha256"]:
            raise ValueError("Recording baseline hash mismatch")
        return image

    def projections(self):
        """Yield an initial baseline, then mutable projections and their changed bounding boxes."""
        base = self.initial
        canvas = self.read_base(base)
        yield None, base, canvas, None
        with (self.directory / "patches.bin").open("rb") as stream:
            for row in self.events:
                if row["kind"] == "reset":
                    if image_hash(canvas) != row["previous_rgba_sha256"]:
                        raise ValueError("Recording projection hash mismatch before reset")
                    base = self.bases[row["base"]]
                    canvas = self.read_base(base)
                    box = None
                else:
                    x, y, w, h = row["dirty_rect"]
                    if not (0 <= x < x+w <= canvas.width and 0 <= y < y+h <= canvas.height):
                        raise ValueError("Recording patch is outside the current canvas")
                    length = row["patch_length"]
                    if row["patch_offset"] != stream.tell() or not 4 < length <= self.manifest["patch_bytes"] - stream.tell():
                        raise ValueError("Invalid recording patch extent")
                    block = stream.read(length)
                    if len(block) != length or hashlib.sha256(block).hexdigest() != row["patch_sha256"]:
                        raise ValueError("Recording patch checksum mismatch")
                    size = w*h*4
                    if int.from_bytes(block[:4], "big") != size:
                        raise ValueError("Invalid uncompressed patch size")
                    decoder = zlib.decompressobj()
                    raw = decoder.decompress(block[4:], size+1)
                    if len(raw) != size or not decoder.eof or decoder.unused_data:
                        raise ValueError("Invalid compressed patch")
                    box = (x, y, x+w, y+h)
                    canvas.paste(Image.frombytes("RGBA", (w, h), raw), (x, y))
                yield row, base, canvas, box
            if stream.tell() != self.manifest["patch_bytes"] or image_hash(canvas) != self.manifest["final_rgba_sha256"]:
                raise ValueError("Recording final projection hash mismatch")
