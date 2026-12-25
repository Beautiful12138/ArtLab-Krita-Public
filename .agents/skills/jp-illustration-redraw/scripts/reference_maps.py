"""Diagnostic raster views and spatially diverse leads. All coordinates here
belong to the working image. No inference about objects or drawing operations.
"""

import math
from collections import defaultdict

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps


def reduced(image, side):
    if not side or max(image.size) <= side:
        return image
    size = tuple(max(1, round(d * side / max(image.size))) for d in image.size)
    return image.resize(size, Image.Resampling.LANCZOS)


def boost(band, factor, center=0):
    return band.point([min(255, max(0, round(center + (i-center)*factor))) for i in range(256)])


def derivatives(band):
    # Symmetric differences, replicating the boundary instead of wrapping.
    for dx, dy in ((1, 0), (0, 1)):
        left, right = band.copy(), band.copy()
        left.paste(band, (dx, dy))
        right.paste(band, (-dx, -dy))
        yield ImageChops.subtract(right, left, scale=2, offset=128)


def gradient(band):
    x, y = derivatives(band)
    magnitude = [min(255, abs(i-128)*2) for i in range(256)]
    return ImageChops.lighter(x.point(magnitude), y.point(magnitude))


def two_signals(warm, cool):
    """Warm and cool for single signals, near white for coincident signals."""
    return Image.merge("RGB", (
        ImageChops.add(warm, boost(cool, .18)),
        ImageChops.add(boost(warm, .55), boost(cool, .8)),
        ImageChops.add(cool, boost(warm, .18)),
    ))


def color_regions(rgb):
    """Separate disconnected patches even when they share a palette entry."""
    sample = reduced(rgb, 384).filter(ImageFilter.GaussianBlur(1.5))
    indexed = sample.quantize(16, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
    indexed = indexed.filter(ImageFilter.ModeFilter(5))
    width, height = indexed.size
    minimum = max(1, round(width*height / 10000))
    labels = bytearray(indexed.tobytes())
    colors = bytearray(len(labels))
    count = 0
    for seed, label in enumerate(labels):
        if label == 255:
            continue
        queue = [seed]
        patch = []
        labels[seed] = 255
        while queue:
            p = queue.pop()
            patch.append(p)
            x = p % width
            for n in (p-width, p+width, p-1 if x else p, p+1 if x+1 < width else p):
                if 0 <= n < len(labels) and labels[n] == label:
                    labels[n] = 255
                    queue.append(n)
        if len(patch) >= minimum:
            count += 1
            for p in patch:
                colors[p] = (count * 97) % 251 + 1
    regions = Image.frombytes("P", indexed.size, bytes(colors))
    regions.putpalette([40 if not i else 48 + (i*k % 184) for i in range(256) for k in (53, 97, 139)])
    return regions.convert("RGB").resize(rgb.size, Image.Resampling.NEAREST), count


def direction_grid(channels, grid):
    """Local structure tensors across luma and chroma. Axes are undirected."""
    nx, ny = grid
    moments = [[0, 0, 0] for _ in range(nx*ny)]
    for channel in channels:
        plane = reduced(channel, 576)
        w, h = plane.size
        dx, dy = (g.tobytes() for g in derivatives(plane))
        columns = [x*nx//w for x in range(w)]
        for y in range(h):
            row = (y*ny//h)*nx
            start = y*w
            for i, col in enumerate(columns, start):
                u, v = dx[i]-128, dy[i]-128
                m = moments[row+col]
                m[0] += u*u
                m[1] += v*v
                m[2] += u*v
    for xx, yy, xy in moments:
        if xx + yy == 0:
            yield None, 0
            continue
        tangent = (90 + math.degrees(math.atan2(2*xy, xx-yy))/2) % 180
        yield tangent, math.hypot(xx-yy, 2*xy)/(xx+yy)


def survey(channels, fine, coarse, stable, chroma_only, grain, full_frame):
    """Competing cues catch boundaries that any one contrast ranking can miss."""
    light = channels[0]
    w, h = light.size
    step = max(1, max(w, h)/32)
    nx, ny = grid = (max(1, round(w/step)), max(1, round(h/step)))
    maps = [m.resize(grid, Image.Resampling.BOX).tobytes() for m in (fine, coarse, stable, chroma_only, grain)]
    directions = light.point(lambda v: 20 + v*.32).convert("RGB")
    draw = ImageDraw.Draw(directions)
    leads = defaultdict(list)
    for i, (angle, coherence) in enumerate(direction_grid(channels, grid)):
        row, col = divmod(i, nx)
        x, y = (col+.5)*w/nx, (row+.5)*h/ny
        edge, soft, broad, chroma, high = (m[i] for m in maps)
        if angle is not None and coherence >= .42 and edge >= 3:
            a = math.radians(angle)
            radius = step * (.18 + .23*coherence)
            u, v = radius*math.cos(a), radius*math.sin(a)
            draw.line((x-u, y-v, x+u, y+v), (255, 217, 145), max(1, round(step/17)))
        scores = {
            "chroma": chroma,
            "turn": edge*(1-coherence),
            "fine": max(0, edge-soft) + high/3,
            "broad": broad,
            "aligned": edge*coherence,
        }
        if full_frame and (col in (0, nx-1) or row in (0, ny-1)):
            scores["frame"] = max(edge, soft)
        for cue, strength in scores.items():
            if strength >= 3:
                leads[cue].append((strength, x, y, angle, coherence))
    return directions, leads


def select_regions(leads, size, count, manual):
    """Rotate cues and favour uncovered parts without filling blank space."""
    width, height = size
    side = min(max(width, height)*.19, min(width, height)*.33)
    rw, rh = max(1, round(side)), max(1, round(.84*side))

    def sector(x, y):
        return int(3*x/width), int(3*y/height)

    covered = {sector(a+dw/2, b+dh/2) for a, b, dw, dh in manual}

    def priority(item):
        strength, (col, row) = item[:2]
        # A weaker signal away from earlier hits can be more informative.
        # Keep strong signals eligible even if they share a row or column.
        if any(c == col for c, _ in covered):
            strength *= .5
        if any(r == row for _, r in covered):
            strength *= .5
        return strength

    pools = {}
    for cue in ("chroma", "broad", "turn", "aligned", "fine", "frame"):
        choices = []
        for strength, x, y, angle, coherence in leads.get(cue, ()):
            if any(a <= x < a+dw and b <= y < b+dh for a, b, dw, dh in manual):
                continue
            left = max(0, min(round(x-rw/2), width-rw))
            top = max(0, min(round(y-rh/2), height-rh))
            choices.append((strength, sector(x, y), left, top, angle, coherence))
        pools[cue] = choices
    selected = []
    while len(selected) < count:
        start = len(selected)
        for cue, options in pools.items():
            options.sort(key=priority)
            while options:
                _, cell, left, top, angle, coherence = options.pop()
                if any(math.hypot(left-a, top-b) < .78*side for a, b in selected):
                    continue
                selected.append((left, top))
                covered.add(cell)
                yield dict(cue=cue, xywh=[left, top, rw, rh], coherence=round(coherence, 3),
                           axis_deg=round(angle, 1) if angle is not None and coherence >= .42 else None)
                break
            if len(selected) == count:
                return
        if start == len(selected):
            return


def analyze(rgb, count, full_frame, manual=()):
    light = rgb.convert("L", (.2126, .7152, .0722, 0))
    _, cb, cr = rgb.convert("YCbCr").split()
    chroma = Image.merge("YCbCr", (Image.new("L", rgb.size, 128),
                                  boost(cb, 2, 128), boost(cr, 2, 128))).convert("RGB")
    # Retain fine boundaries in either signal. A coarser pass suppresses grain.
    lum_edge = gradient(light)
    color_edge = ImageChops.lighter(gradient(cb), gradient(cr))
    fine = ImageChops.lighter(lum_edge, color_edge)
    sigma = max(1.5, max(rgb.size)/320)
    coarse = Image.new("L", rgb.size)
    for channel in (light, cb, cr):
        blurred = channel.filter(ImageFilter.GaussianBlur(sigma))
        coarse = ImageChops.lighter(coarse, gradient(blurred))
    # True gradual transitions retain their slope under smoothing. A halo
    # around a sharp edge or striped detail can otherwise win this cue.
    stable = boost(ImageChops.subtract(coarse, ImageChops.difference(fine, coarse)), sigma*2)
    coarse = boost(coarse, sigma*1.3)
    fine = boost(fine, 2)
    color_only = boost(ImageChops.subtract(color_edge, lum_edge), 3)

    radius = max(3, max(rgb.size)/60)
    mass = light.filter(ImageFilter.GaussianBlur(radius))
    middle = light.filter(ImageFilter.GaussianBlur(1.2))
    grain = ImageChops.difference(light, middle)
    axes, leads = survey((light, cb, cr), fine, coarse, stable, color_only, boost(grain, 4), full_frame)
    regions, components = color_regions(rgb)
    r, g, b = rgb.split()
    brightest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    darkest = ImageChops.darker(ImageChops.darker(r, g), b)
    views = {
        "composition/mirror": ImageOps.mirror(rgb),
        "lighting/luma": light,
        "lighting/mass": mass,
        "lighting/values": mass.point([round(255*(i*5//256)/4) for i in range(256)]),
        "color/chroma": chroma,
        "color/spread": ImageChops.subtract(brightest, darkest),
        "structure/regions": regions,
        "structure/directions": axes,
        "edges/contrast": two_signals(boost(color_edge, 3), boost(lum_edge, 2)),
        "edges/scales": two_signals(fine, coarse),
        "texture/middle": boost(ImageChops.subtract(middle, mass, offset=128), 2, 128),
        "texture/fine": boost(ImageChops.subtract(light, middle, offset=128), 5, 128),
    }
    info = dict(mass_radius_px=round(radius, 3), edge_radius_px=round(sigma, 3),
                components=components)
    return views, list(select_regions(leads, rgb.size, count, manual)), info
