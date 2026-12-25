"""Read-only threshold crossings on short, directed sections of aligned crops."""

from itertools import pairwise
from math import ceil, copysign, floor, hypot, sqrt

from PIL import Image

from .review_analysis import _luma, _visible


_MAX_EDGES = 8


def _section(area, section):
    if not isinstance(section, dict) or section.keys() - {"start", "end", "channel", "levels"}:
        raise ValueError("Invalid section")
    channel = section.get("channel", "luma")
    levels = section.get("levels", [128])
    if channel not in ("luma", "red", "green", "blue", "alpha"):
        raise ValueError("Invalid section channel")
    if (not isinstance(levels, list) or not 1 <= len(levels) <= 4
            or any(type(v) is not int or not 1 <= v <= 254 for v in levels)
            or any(a >= b for a, b in pairwise(levels))):
        raise ValueError("Expected 1 to 4 strictly increasing section levels in 1..254")

    start, end = section.get("start"), section.get("end")
    for point in (start, end):
        if (not isinstance(point, dict) or point.keys() != {"x", "y"}
                or any(type(v) not in (int, float) for v in point.values())
                or not area["x"] <= point["x"] <= area["x"] + area["width"] - 1
                or not area["y"] <= point["y"] <= area["y"] + area["height"] - 1):
            raise ValueError("Section endpoints must lie within the crop's pixel centers")
    if start == end:
        raise ValueError("Section endpoints must be different")
    dx, dy = end["x"] - start["x"], end["y"] - start["y"]
    return dict(start=start.copy(), end=end.copy(), channel=channel, length_px=hypot(dx, dy),
                levels=[dict(level=v) for v in levels])


def _profile(plane, area, section):
    """Split the bilinear profile at grid crossings and extrema into monotone arcs."""
    start, end = section["start"], section["end"]
    x, y = start["x"] - area["x"], start["y"] - area["y"]
    dx, dy = end["x"] - start["x"], end["y"] - start["y"]
    length = section["length_px"]
    knots = {1.}
    for origin, delta in ((x, dx), (y, dy)):
        low, high = sorted((origin, origin + delta))
        for i in range(floor(low) + 1, ceil(high)):
            knots.add((i - origin) / delta)

    pixels = plane.load()

    def sample(t):
        u, v = x + t * dx, y + t * dy
        i, j = int(u), int(v)
        right, bottom = min(i + 1, plane.width - 1), min(j + 1, plane.height - 1)
        top = pixels[i, j] + (u - i) * (pixels[right, j] - pixels[i, j])
        base = pixels[i, bottom] + (u - i) * (pixels[right, bottom] - pixels[i, bottom])
        return round(top + (v - j) * (base - top), 9)

    previous = 0.
    profile = [(0., sample(0), 0.)]
    for t in sorted(knots):
        # Both axes may hit one pixel center at slightly different floating-point times.
        if t - previous < 1e-12:
            continue
        a, b = profile[-1][1], sample(t)
        # Along one cell, value(u) = a + (b-a)*u + q*u*(u-1) for u in [0, 1].
        # A diagonal can enter and leave a thin band inside that same cell.
        q = 2 * (a + b - 2 * sample((previous + t) / 2)) if dx and dy else 0.
        if abs(q) < 1e-8:
            q = 0.
        if abs(b - a) < abs(q):
            u = .5 * (1 - (b - a) / q)
            peak = round(a - q * u * u, 9)
            if peak != a and peak != b:
                profile.append((length * (previous + (t - previous) * u), peak, q * u * u))
                q *= (1 - u) ** 2
        profile.append((length * t, b, q))
        previous = t
    return profile


def _interpolate(a, b, level):
    """Solve on one monotone arc, using the root with the observed slope sign."""
    x, low, _ = a
    y, high, q = b
    slope, delta = high - low - q, level - low
    root = sqrt(max(0., slope * slope + 4 * q * delta))
    return x + (y - x) * (2 * delta) / (slope + copysign(root, high - low))


def _softness(profile, left, right):
    """Estimate the 10–90% width of the local monotone ramp containing this crossing."""
    sign = 1 if profile[left][1] < profile[right][1] else -1
    while left and sign * (profile[left][1] - profile[left-1][1]) > 0:
        left -= 1
    while right + 1 < len(profile) and sign * (profile[right+1][1] - profile[right][1]) > 0:
        right += 1
    first, last = profile[left][1], profile[right][1]

    def position(fraction):
        level = first + fraction * (last - first)
        i = left
        while sign * (profile[i+1][1] - level) < 0:
            i += 1
        return _interpolate(profile[i], profile[i+1], level)

    return position(.9) - position(.1)


def _measure(profile, level):
    edges, runs = [], []
    count = 0
    prior = None
    ambiguous = False
    previous_offset = None
    for i, (_, value, _) in enumerate(profile):
        if value == level:
            # A touch, end point or plateau cannot fix a unique crossing.
            if i in (0, len(profile)-1) or profile[i-1][1] == level:
                ambiguous = True
            continue
        left, prior = prior, i
        if left is None:
            continue
        if (profile[left][1] < level) == (value < level):
            if i > left + 1:
                ambiguous = True
            continue
        count += 1
        if count > _MAX_EDGES:
            continue
        if i == left + 1:
            offset = _interpolate(profile[left], profile[i], level)
        else:
            offset = (profile[left+1][0] + profile[i-1][0]) / 2
        direction = "rise" if value > level else "fall"
        edge = dict(offset_px=round(offset, 3), direction=direction)
        if i <= left + 2:
            edge["softness_px"] = round(_softness(profile, left, i), 3)
        if previous_offset is not None:
            runs.append(dict(side="above" if direction == "fall" else "below",
                             width_px=round(offset - previous_offset, 3)))
        previous_offset = offset
        edges.append(edge)

    result = dict(edge_count=count, edges=edges, runs=runs, ambiguous=ambiguous or count > 2,
                  truncated=count > _MAX_EDGES)
    if not count:
        result["side"] = "equal" if prior is None else "above" if profile[prior][1] > level else "below"
    return result


def _compare(current, other):
    if current["ambiguous"] or other["ambiguous"]:
        return dict(status="ambiguous")
    now, then = current["edges"], other["edges"]
    if not now:
        return dict(status="lost" if then else "no_edges")
    if not then:
        return dict(status="appeared")
    if [e["direction"] for e in now] != [e["direction"] for e in then]:
        return dict(status="mismatch")
    shifts = [round(a["offset_px"] - b["offset_px"], 3) for a, b in zip(now, then)]
    result = dict(status="matched", edge_shifts_px=shifts)
    if len(now) == 2:
        result["width_delta_px"] = round(current["runs"][0]["width_px"] - other["runs"][0]["width_px"], 3)
    return result


def measure_sections(images, area, sections):
    """Measure 1–8 user-defined segments. Report signed changes in canvas pixels."""
    if not isinstance(sections, list) or not 1 <= len(sections) <= 8:
        raise ValueError("Expected 1 to 8 sections")
    if (not isinstance(area, dict) or any(type(area.get(k)) is not int for k in ("x", "y", "width", "height"))
            or min(area["x"], area["y"]) < 0 or min(area["width"], area["height"]) < 1):
        raise ValueError("Expected a nonempty section crop in canvas coordinates")
    if not isinstance(images, dict) or "current" not in images or images.keys() - {"current", "before", "reference"}:
        raise ValueError("Expected current and optional before and reference crops")
    size = area["width"], area["height"]
    if any(not isinstance(im, Image.Image) or im.mode != "RGBA" or im.size != size for im in images.values()):
        raise ValueError("Expected aligned RGBA crops matching the section area")

    results = [_section(area, section) for section in sections]
    for label, image in images.items():
        visible = None
        for channel in dict.fromkeys(s["channel"] for s in results):
            if channel == "alpha":
                plane = image.getchannel("A")
            else:
                if visible is None:
                    visible = _visible(image)
                plane = _luma(visible) if channel == "luma" else visible.getchannel(channel[0].upper())
            for section in results:
                if section["channel"] == channel:
                    profile = _profile(plane, area, section)
                    for level in section["levels"]:
                        level[label] = _measure(profile, level["level"])
    for section in results:
        for level in section["levels"]:
            for label in ("before", "reference"):
                if label in images:
                    level["vs_" + label] = _compare(level["current"], level[label])
    return results
