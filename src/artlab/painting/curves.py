"""Convert authored cubic paths into samples for a single native brush stroke."""

from math import dist


def _mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _flat(a, b, c, d):
    # Measure against the finite chord. A line-distance test alone erases
    # collinear reversals and loops whose endpoints coincide.
    dx, dy = d[0] - a[0], d[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 > 9:
        return False
    if not length2:
        return max(dist(a, b), dist(a, c)) <= .15
    for x, y in (b, c):
        u = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / length2))
        if dist((x, y), (a[0] + u * dx, a[1] + u * dy)) > .15:
            return False
    return True


def _flatten(a, b, c, d, depth=0):
    if _flat(a, b, c, d):
        yield d
        return
    if depth >= 24:
        raise ValueError("Cubic path exceeds the subdivision limit")
    ab, bc, cd = _mid(a, b), _mid(b, c), _mid(c, d)
    left, right = _mid(ab, bc), _mid(bc, cd)
    split = _mid(left, right)
    yield from _flatten(a, ab, left, split, depth + 1)
    yield from _flatten(split, right, cd, d, depth + 1)


def expand_stroke(stroke):
    if "bezier" not in stroke:
        return stroke
    stroke = stroke.copy()
    if not stroke.pop("bezier"):
        return stroke
    points = stroke["points"]
    if stroke.get("smooth") or stroke.get("coord_space", "canvas") != "canvas":
        raise ValueError("Use canvas coordinates and no smooth with bezier")
    if len(points) < 4 or (len(points) - 1) % 3:
        raise ValueError("Expected a start and one or more control, control, end triples")
    for i, point in enumerate(points):
        if i % 3 and point.keys() - {"x", "y"}:
            raise ValueError("Set sensors and dt_ms on anchors, not control points")
        if max(abs(point["x"]), abs(point["y"])) > 1_000_000:
            raise ValueError("Cubic coordinate exceeds limit")
    result = [points[0]]
    for i in range(0, len(points) - 1, 3):
        anchors = points[i:i+4]
        start, end = anchors[0], anchors[-1]
        channels = (start.keys() | end.keys()) - {"x", "y", "dt_ms"}
        coords = [(p["x"], p["y"]) for p in anchors]
        previous = coords[0]
        length = 0.
        section = []
        for xy in _flatten(*coords):
            if len(result) + len(section) >= 8192:
                raise ValueError("Cubic stroke exceeds 8192 samples. Split the path")
            length += dist(previous, xy)
            section.append((xy, length))
            previous = xy
        # Interpolate dynamics by distance so short, tightly curved sections
        # do not acquire extra time or pressure just because they need samples.
        last = 0.
        for (x, y), travelled in section:
            u = travelled / length if length else 1.
            elapsed = u * end.get("dt_ms", 8)
            point = dict(x=x, y=y, dt_ms=elapsed-last)
            for key in channels:
                default = 1 if key == "pressure" else 0
                point[key] = (1-u) * start.get(key, default) + u * end.get(key, default)
            result.append(point)
            last = elapsed
    return stroke | {"points": result}
