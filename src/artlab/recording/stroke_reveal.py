"""Approximate the motion inside a history step without repainting its pixels."""

from dataclasses import dataclass
import math

from PIL import Image, ImageDraw


@dataclass
class StrokePlan:
    points: list[tuple[float, float]]
    size: float
    length: float
    parts: int
    distances: list[float]
    radii: list[float]


def _number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError("Invalid stroke sample")
    return float(value)


def _samples(params, subdivide):
    # Canvas coordinates are essential. Never guess a path from a bounding box.
    raw = params["points"]
    if not isinstance(raw, list) or not 1 <= len(raw) <= 65536 or params.get("coord_space", "canvas") != "canvas":
        raise ValueError("No canvas path")
    coords = [complex(_number(p["x"], -1e6, 1e6), _number(p["y"], -1e6, 1e6)) for p in raw]
    pressure = [_number(p.get("pressure", 1), 0, 1) for p in raw]
    smooth = params.get("smooth") and len(raw) > 2
    yield coords[0], pressure[0]
    for i, (b, c) in enumerate(zip(coords, coords[1:])):
        if b == c:
            continue
        varying = subdivide or pressure[i] != pressure[i+1]
        count = math.ceil(abs(c-b)/6) if smooth or varying else 1
        if smooth:
            # Same centripetal Catmull-Rom tangents and sample spacing as
            # strokePoints in KisAgentInput.cpp. Cubics already arrive flattened.
            a = coords[i-1] if i else 2*b-c
            d = coords[i+2] if i+2 < len(raw) else 2*c-b
            ab, bc, cd = (math.sqrt(abs(v)) for v in (a-b, b-c, c-d))
            m0 = (b-a)*(bc/ab) - (c-a)*(bc/(ab+bc)) + c-b if ab else c-b
            m1 = c-b - (d-b)*(bc/(bc+cd)) + (d-c)*(bc/cd) if cd else c-b
        for j in range(1, count):
            t = j / count
            point = b + (c-b)*t
            if smooth:
                point = b + (c-b)*t*t*(3-2*t) + (m0*(1-t) - m1*t)*t*(1-t)
            yield point, pressure[i] + (pressure[i+1] - pressure[i])*t
        yield c, pressure[i+1]


def plan_stroke(params):
    """Use one step for taps, short marks and paths we cannot safely locate."""
    try:
        size = _number(params.get("size", 1), .1, 5000)
        start = _number(params.get("taper_start", 0), 0, .49)
        end = _number(params.get("taper_end", 0), 0, .49)
        curve = [_number(v, 0, 1) for v in params.get("dynamics", {}).get("size", [])]
        points, distances, pressures = [], [], []
        length = 0.
        for point, pressure in _samples(params, curve or start or end):
            xy = point.real, point.imag
            if points:
                length += math.dist(points[-1], xy)
            if len(points) >= 65536 or length > 1e6:
                raise ValueError("Oversized path")
            points.append(xy)
            distances.append(length)
            pressures.append(pressure)
    except (AttributeError, KeyError, TypeError, ValueError):
        return StrokePlan([], 1., 0., 1, [], [])

    # Only the *extent of the reveal* is estimated. Colour, opacity, texture
    # and erasure come from the stored composite, even for irregular brushes.
    radii = []
    for distance, pressure in zip(distances, pressures):
        u = distance / length if length else 0.
        if curve:
            pos = u*(len(curve)-1)
            i = int(pos)
            scale = curve[i] + (curve[min(i+1, len(curve)-1)] - curve[i])*(pos-i)
        elif params.get("pressure_size", True):
            t = u/start if u < start else (1-u)/end if 1-u < end else 1.
            scale = pressure * max(.05, t*t*(3-2*t))
        else:
            scale = 1.
        radii.append(1.5 + size * .5 * scale)
    return StrokePlan(points, size, length, max(1, min(12, math.ceil(length/24))), distances, radii)


def reveal(before, after, box, plan, fractions):
    """Sweep an accumulating binary mask along the tip. Caller emits the final frame."""
    if not plan.length:
        return
    mask = Image.new("L", before.size)
    draw = ImageDraw.Draw(mask)
    x0, y0 = box[:2]
    last = None

    def sweep(point, radius):
        nonlocal last
        x, y = round(point[0]-x0), round(point[1]-y0)
        r = round(radius)
        if last:
            draw.line((last[:2], (x, y)), fill=255, width=last[2]+r+1)
        draw.ellipse((x-r, y-r, x+r, y+r), fill=255)
        last = x, y, r

    sweep(plan.points[0], plan.radii[0])
    i = 1
    for fraction in fractions:
        distance = fraction * plan.length
        while plan.distances[i] < distance:
            sweep(plan.points[i], plan.radii[i])
            i += 1
        t = (distance - plan.distances[i-1]) / (plan.distances[i] - plan.distances[i-1])
        tip = tuple(a + (b-a)*t for a, b in zip(plan.points[i-1], plan.points[i]))
        sweep(tip, plan.radii[i-1] + (plan.radii[i] - plan.radii[i-1])*t)
        yield Image.composite(after, before, mask), tip
