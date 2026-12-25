"""Fit an extended drawing into the same canvas and map a few landmarks."""

import argparse
from fractions import Fraction
import json
import math


def layout(width, height, extend, main=(), study=()):
    left, top, right, bottom = extend
    full_w, full_h = width + left + right, height + top + bottom
    # Centre the extended rectangle, not the original crop. Keep one scale.
    scale = min(Fraction(width, full_w), Fraction(height, full_h))
    x0 = (width - full_w * scale) / 2 + left * scale
    y0 = (height - full_h * scale) / 2 + top * scale
    w, h = width * scale, height * scale

    def coordinate(value, limit):
        # Snap only round-off at a border. Rounding intermediate points would
        # otherwise magnify the error when converting back from a small study.
        if abs(value) < 1e-9:
            return 0
        return limit if abs(value - limit) < 1e-9 else float(value)

    def landmark(x, y, u, v):
        x, y = coordinate(x, width), coordinate(y, height)
        u, v = coordinate(u, width), coordinate(v, height)
        return dict(main=[x, y], study=[u, v],
                    in_frame=0 <= x <= width and 0 <= y <= height,
                    in_study=0 <= u <= width and 0 <= v <= height)

    points = [landmark(x, y, x0 + scale * x, y0 + scale * y) for x, y in main]
    points.extend(landmark((u - x0) / scale, (v - y0) / scale, u, v) for u, v in study)
    # Only the integer viewing rectangle rounds outwards.
    x, y = math.floor(x0), math.floor(y0)
    crop = dict(x=x, y=y, width=math.ceil(x0 + w) - x, height=math.ceil(y0 + h) - y)
    return dict(size=[width, height], extend=extend, scale=float(scale),
                frame_xywh=list(map(float, (x0, y0, w, h))), study_crop=crop, landmarks=points)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    parser.add_argument("--extend", nargs=4, type=int, required=True, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="Extra room in original canvas units, before fitting")
    parser.add_argument("--main", nargs=2, type=float, action="append", default=[], metavar=("X", "Y"),
                        help="Original frame to study, including off-frame points")
    parser.add_argument("--study", nargs=2, type=float, action="append", default=[], metavar=("U", "V"),
                        help="Study back to original frame")
    args = parser.parse_args()
    if min(args.width, args.height) <= 0 or min(args.extend) < 0:
        parser.error("Use positive dimensions and non-negative extensions")
    if not all(math.isfinite(n) for pair in args.main + args.study for n in pair):
        parser.error("Use finite landmark coordinates")
    try:
        print(json.dumps(layout(**vars(args)), allow_nan=False))
    except (OverflowError, ValueError):
        parser.error("Values too large for the coordinate calculation")


if __name__ == "__main__":
    main()
