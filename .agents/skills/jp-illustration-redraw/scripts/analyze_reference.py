"""Study a single reference offline. Write only a fresh analysis directory."""

# /// script
# dependencies = ["Pillow>=10"]
# ///

import argparse
from datetime import datetime
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import sys
from tempfile import mkdtemp

try:
    from PIL import Image, ImageCms
except ImportError:
    sys.exit("Reference analysis needs Pillow >= 10 with ImageCms support.")

# Python -I omits the directory containing these portable sibling modules.
if __name__ == "__main__" and (sys.flags.isolated or getattr(sys.flags, "safe_path", False)):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from inspect_reference import check_box, pixel_coords, read_original, sample
from reference_maps import analyze, reduced
from reference_report import write_report


def remap(box, source, target):
    """Map half-open rectangles between frames, rounding both edges outwards."""
    result = []
    for i in (0, 1):
        a, b = source[i+2], target[i+2]
        lo = (box[i]-source[i])*b
        hi = lo + box[i+2]*b
        if lo < 0 or hi > a*b or lo >= hi:
            raise ValueError(f"Region {box} must be inside {source}")
        result.append((target[i] + lo//a, (hi+a-1)//a - lo//a))
    (x, w), (y, h) = result
    return [x, y, w, h]


def analysis_folder(project, digest):
    project = project.resolve(strict=True)
    if not project.is_dir() or any(s.casefold() in {"reference", "history", "analysis"} for s in project.parts):
        raise ValueError("--project must be the work folder, outside reference, history and analysis")
    root = project / "analysis"
    if root.is_symlink() or root.resolve() != root:
        raise ValueError("Refusing to write through an analysis directory link")
    root.mkdir(exist_ok=True)
    prefix = datetime.now().strftime("%Y%m%d-%H%M%S-") + digest[:8] + "-"
    return Path(mkdtemp(prefix=prefix, dir=root))


def study(args, data, digest):
    original = read_original(BytesIO(data))

    def area(box):
        return pixel_coords(box, original.size, relative=args.relative, area=True)

    full = [0, 0, *original.size]
    frame = area(args.crop) if args.crop else full
    portion = original if frame == full else original.crop(check_box(original, frame))
    working = reduced(portion, args.max_side)
    space = [0, 0, *working.size]
    targets = []
    for focus in args.focus:
        box = area(focus)
        targets.append(dict(cue="manual", xywh=box, working_xywh=remap(box, frame, space)))
    views, leads, info = analyze(working, args.spots, frame == full, [t["working_xywh"] for t in targets])
    for lead in leads:
        box = lead.pop("xywh")
        targets.append(dict(lead, xywh=remap(box, space, frame), working_xywh=box))
    for number, target in enumerate(targets, 1):
        target["id"] = f"R{number:02d}"
        target.update(sample(original, target["xywh"]))

    if args.rotate or args.zoom != 1:
        turned = working.rotate(args.rotate, Image.Resampling.BICUBIC, expand=True, fillcolor="white")
        dimensions = tuple(max(1, round(v * args.zoom)) for v in turned.size)
        if dimensions[0]*dimensions[1] > Image.MAX_IMAGE_PIXELS:
            raise ValueError("Zoomed preview too large. Use --crop to inspect the detail.")
        views["composition/turned"] = turned.resize(dimensions, Image.Resampling.LANCZOS)

    report = dict(schema=1, source=dict(name=args.image.name, sha256=digest, size=original.size),
                  frame_xywh=frame, working_size=working.size, max_side=args.max_side,
                  rotate=args.rotate, zoom=args.zoom, requested_spots=args.spots,
                  analysis=info, regions=targets, views=[key+".png" for key in views])
    folder = analysis_folder(args.project, digest)
    write_report(folder, report, original, working, views)
    # Publish the manifest last. Only completed runs can be verified.
    (folder / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return dict(folder=str(folder), index="index.md", overview="overview.png",
                regions=len(targets), frame_xywh=frame, working_size=working.size, sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Read-only PNG or JPEG")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--project", type=Path, help="Existing work root. Create analysis/<new run>/ beneath it.")
    mode.add_argument("--verify", type=Path, help="Compare the source SHA-256 with a prior manifest.json, no output files.")
    parser.add_argument("--max-side", type=int, default=1280, help="Working long edge in pixels. 0 keeps native size.")
    parser.add_argument("--spots", type=int, default=6, help="Suggested regions to show, 0 disables suggestions.")
    parser.add_argument("--crop", nargs=4, metavar=("X", "Y", "W", "H"), help="Study this part of the upright source.")
    parser.add_argument("--focus", nargs=4, action="append", default=[], metavar=("X", "Y", "W", "H"),
                        help="Add a region to the contact sheets, in upright source coordinates. Repeat as needed.")
    parser.add_argument("--relative", action="store_true", help="Crop/focus in fractions of the upright source.")
    parser.add_argument("--rotate", type=float, default=0, help="Extra view only, counterclockwise degrees.")
    parser.add_argument("--zoom", type=float, default=1, help="Extra view only, factor relative to the working image.")
    args = parser.parse_args()
    if args.max_side < 0 or args.spots < 0:
        parser.error("Use nonnegative --max-side and --spots")
    if not math.isfinite(args.rotate) or not math.isfinite(args.zoom) or args.zoom <= 0:
        parser.error("Use a finite rotation and a positive finite zoom")
    try:
        data = args.image.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if args.verify:
            metadata = json.loads(args.verify.read_text(encoding="utf-8"))
            if metadata["source"]["sha256"] != digest:
                parser.error("Reference changed: SHA-256 differs from this analysis")
            result = dict(matches=True, sha256=digest)
        else:
            result = study(args, data, digest)
        print(json.dumps(result))
    except (ValueError, OSError, OverflowError, TypeError, KeyError, ImageCms.PyCMSError,
            Image.DecompressionBombError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
