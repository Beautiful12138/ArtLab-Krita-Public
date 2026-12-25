"""Transfer normal RGBA layers between See-through, the animation skill and Zipzi."""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import BlendMode, Tag
from tempfile import TemporaryDirectory


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def unpack(path, out):
    """Use See-through's alpha-corrected PSD and retain document offsets and order."""
    path = path.resolve(strict=True)
    report = json.loads(path.read_text(encoding="utf8"))
    file = (path.parent / report["zipzi_psd"]).resolve(strict=True)
    if file.parent != path.parent or file.suffix.lower() != ".psd":
        raise ValueError("Expected the sibling See-through color PSD")
    doc = PSDImage.open(file)
    if [n.name for n in doc] != report["layers"] or not len(doc):
        raise ValueError("Layer inventory mismatch")
    plates = []
    out.mkdir(parents=True)
    for i, layer in enumerate(doc, 1):
        if not isinstance(layer, PixelLayer) or layer.has_mask() or layer.clipping or layer.blend_mode != BlendMode.NORMAL:
            raise ValueError(f"Only flat normal layers with native alpha supported. Check {layer.name}")
        pixels = layer.topil()
        if pixels is None or pixels.mode != "RGBA":
            raise ValueError(f"Invalid RGBA data on {layer.name}")
        dest = out / f"plate-{i:03}.png"
        pixels.save(dest)
        plates.append(dict(name=f"{i:03} · {layer.name}", offset=[layer.left, layer.top],
                           visible=layer.visible, opacity=layer.opacity, sha256=digest(dest)))
    data = dict(size=doc.size, psd_sha256=digest(file), plates_bottom_to_top=plates,
                review_occlusion=report.get("review_occlusion", []))
    (out / "plates.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return len(plates)


def pack(path, dest):
    """Export explicitly listed groups only. Verify decoded channels after the PSD round trip."""
    if dest.suffix.lower() != ".psd" or dest.exists():
        raise ValueError("Supply a new .psd file")
    report = json.loads(path.read_text(encoding="utf8"))
    items = report["parts_top_to_bottom"]
    if not items:
        raise ValueError("No parts to package")
    doc = PSDImage.new("RGBA", tuple(report["size"]), color=(0, 0, 0, 0))
    expected = []
    for item in reversed(items):
        file = (path.parent / item["texture"]).resolve(strict=True)
        if file.parent != path.resolve().parent or file.suffix.lower() != ".png":
            raise ValueError("Expected a sibling RGBA plate")
        with Image.open(file) as im:
            image = im.convert("RGBA")
        box = image.getchannel("A").getbbox()
        if not box or list(box) != item["bounds"] or image.size != doc.size:
            raise ValueError(f"Stale bounds for {item['name']}. Refresh exports.")
        crop = image.crop(box)
        layer = PixelLayer.frompil(crop, doc, f"Part_{len(expected)+1:03}", left=box[0], top=box[1])
        layer.tagged_blocks.set_data(Tag.UNICODE_LAYER_NAME, item["name"])
        if layer.has_mask():
            if (layer.mask.bbox != layer.bbox or
                    layer.mask.topil().tobytes() != crop.getchannel("A").tobytes()):
                raise ValueError("Unexpected PSD user mask")
            # psd-tools 1.14 writes an extra copy of alpha. Zipzi would apply it twice.
            layer.remove_mask()
        expected.append((item["name"], box, hashlib.sha256(crop.tobytes()).digest()))
    with TemporaryDirectory(dir=dest.parent) as folder:
        temp = Path(folder) / "parts.psd"
        doc.save(temp)
        restored = PSDImage.open(temp)
        actual = [(n.name, tuple(n.bbox), hashlib.sha256(n.topil().tobytes()).digest()) for n in restored]
        if actual != expected or any(n.has_mask() for n in restored):
            raise RuntimeError("PSD round trip changed layer data. Do not deliver.")
        with dest.open("xb") as file:
            file.write(temp.read_bytes())
    return len(actual)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["unpack", "pack"])
    cli.add_argument("manifest", type=Path)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    print("Layers:", (pack if args.action == "pack" else unpack)(args.manifest, args.destination))
