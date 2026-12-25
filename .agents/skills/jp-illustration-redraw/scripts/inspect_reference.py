"""Measure colours, landmarks, line relationships and value sections on a reference."""

# /// script
# dependencies = ["Pillow>=10"]
# ///

import argparse
from bisect import bisect_right
from fractions import Fraction
from io import BytesIO
from itertools import groupby
import json
import math
from statistics import median

try:
    from PIL import Image, ImageCms, ImageOps, ImageStat
except ImportError:
    Image = None


def read_original(path):
    with Image.open(path, formats=("JPEG", "PNG")) as source:
        if getattr(source, "is_animated", False) or source.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            raise ValueError("Expected a single 8-bit RGB, grayscale or indexed image")
        image = ImageOps.exif_transpose(source).convert("RGBA")
        profile = source.info.get("icc_profile")
        if profile:
            image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(BytesIO(profile)),
                                              ImageCms.createProfile("sRGB"), outputMode="RGBA")
    # Match ArtLab's white display matte. The source file is never written.
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=image.getchannel("A"))
    return rgb


def pixel_coords(values, size, *, relative, area=False):
    """Map positions on the upright image to pixels, covering the full area."""
    if not relative:
        return [int(v) for v in values]
    try:
        x, y, a, b = (Fraction(v) for v in values)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("Expected relative coordinates as decimals or fractions") from exc
    if not all(0 <= v <= 1 for v in (x, y, a, b)):
        raise ValueError("Relative coordinates must be in 0..1")
    w, h = size
    if area:
        if not a or not b or x + a > 1 or y + b > 1:
            raise ValueError("Expected a nonempty rectangle inside the image")
        left, top = math.floor(x * w), math.floor(y * h)
        return [left, top, math.ceil((x + a) * w) - left, math.ceil((y + b) * h) - top]
    # A point on the right or bottom edge belongs to the last pixel.
    return [min(math.floor(v * n), n - 1) for v, n in zip((x, y, a, b), (w, h, w, h))]


def check_box(image, box):
    x, y, w, h = box
    if not (0 <= x < x+w <= image.width and 0 <= y < y+h <= image.height):
        raise ValueError(f"Invalid sample area {box}")
    return x, y, x+w, y+h


def sample(image, box):
    stats = ImageStat.Stat(image.crop(check_box(image, box)))
    return dict(xywh=box, median_rgb="#%02X%02X%02X" % tuple(stats.median))


def measure(image, line, levels, min_run, raw=False):
    x0, y0, x1, y1 = line
    dx, dy = x1-x0, y1-y0
    if not all(0 <= x < image.width and 0 <= y < image.height for x, y in ((x0, y0), (x1, y1))):
        raise ValueError(f"Outside original {line}")
    if dx == dy == 0:
        raise ValueError("Choose two distinct landmarks")
    result = dict(xyxy=line, length=round(math.hypot(dx, dy), 1),
                  angle_deg=round(math.degrees(math.atan2(dy, dx)), 1))
    if not levels:
        return result

    def band(x, y):
        values = []
        radius = 0 if raw else 1
        for j in range(max(0, y-radius), min(image.height, y+radius+1)):
            for i in range(max(0, x-radius), min(image.width, x+radius+1)):
                r, g, b = image.getpixel((i, j))
                values.append(.2126*r + .7152*g + .0722*b)
        return bisect_right(levels, round(median(values)))

    # Only report stable stretches along the selected section. Leave gaps explicit.
    # One sample per major-axis pixel. Round absolute positions so reversing a
    # diagonal visits exactly the same pixels, including half-integer ties.
    length = max(abs(dx), abs(dy))
    bands = (band(round((x0*length + i*dx)/length), round((y0*length + i*dy)/length))
             for i in range(length+1))
    runs = []
    start = 0
    for index, group in groupby(bands):
        width = sum(1 for _ in group)
        if width >= min_run:
            runs.append([start, width, index])
        start += width
    return result | dict(runs=runs, step_px=round(math.hypot(dx, dy)/length, 6))


def compare_axes(image, first, second):
    """Compare AB and CD across a possible gap BC. Never extrapolate a contour."""
    a, b, c, d = complex(*first[:2]), complex(*first[2:]), complex(*second[:2]), complex(*second[2:])
    for line in (first, second):
        measure(image, line, None, 1)

    def cross(u, v):
        return u.real*v.imag - u.imag*v.real

    ab, cd = b-a, d-c
    det = cross(ab, cd)
    dot = ab.real*cd.real + ab.imag*cd.imag
    point = None
    if det:
        intersection = a + ab * (cross(c-a, cd) / det)
        point = [round(intersection.real, 2), round(intersection.imag, 2)]
    return dict(ab=first, cd=second, gap_px=round(abs(c-b), 2),
                turn_deg=round(math.degrees(math.atan2(det, dot)), 2),
                c_to_ab_px=round(abs(cross(ab, c-b))/abs(ab), 2),
                b_to_cd_px=round(abs(cross(cd, c-b))/abs(cd), 2),
                intersection_xy=point)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Still PNG or JPEG, read only (requires Pillow)")
    parser.add_argument("--relative", action="store_true",
                        help="Measure in fractions (0..1) of upright width and height. Results use pixels.")
    parser.add_argument("--area", nargs=4, action="append", default=[], metavar=("X", "Y", "W", "H"),
                        help="Sample a rectangle. Relative bounds round outwards.")
    parser.add_argument("--line", nargs=4, action="append", default=[], metavar=("X0", "Y0", "X1", "Y1"),
                        help="Measure two landmarks. Coordinates default to integer pixels.")
    parser.add_argument("--pair", nargs=8, action="append", default=[], metavar="XY",
                        help="Compare two axes AB and CD (eight coordinates), including off-frame intersections.")
    parser.add_argument("--levels", type=int, nargs="+", help="Increasing luma boundaries for a value section")
    parser.add_argument("--min-run", type=int, default=4, help="Minimum consecutive samples per reported band")
    parser.add_argument("--raw", action="store_true", help="Use single pixels instead of 3x3 medians for --levels")
    args = parser.parse_args()
    if Image is None:
        parser.error("Image measurements require Pillow 10 or newer with ImageCms support. You can also compare visually.")
    if args.levels and (not args.line or not 0 < min(args.levels) <= max(args.levels) <= 255
                        or args.levels != sorted(set(args.levels))):
        parser.error("Use --levels with --line and increasing boundaries in 1..255")
    if args.min_run < 1:
        parser.error("--min-run must be positive")
    if args.raw and not args.levels:
        parser.error("--raw requires --levels")
    try:
        image = read_original(args.image)
        areas = [pixel_coords(box, image.size, relative=args.relative, area=True) for box in args.area]
        lines = [pixel_coords(line, image.size, relative=args.relative) for line in args.line]
        data = dict(size=image.size, areas=[sample(image, box) for box in areas],
                    lines=[measure(image, line, args.levels, args.min_run, args.raw) for line in lines])
        if args.pair:
            def coords(v):
                return pixel_coords(v, image.size, relative=args.relative)
            data["pairs"] = [compare_axes(image, coords(pair[:4]), coords(pair[4:])) for pair in args.pair]
        if args.levels:
            data.update(levels=args.levels, min_run=args.min_run, raw=args.raw,
                        run_fields=["offset", "width", "band"])
        print(json.dumps(data, ensure_ascii=False))
    except (ValueError, OSError, ImageCms.PyCMSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
