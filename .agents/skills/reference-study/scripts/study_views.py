"""Image views for offline inspection. All rectangles use upright source x, y, width, height."""

from io import BytesIO
from math import ceil

from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps


def upright(data):
    with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as im:
        if getattr(im, "is_animated", False) or im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            raise ValueError("Expected one 8-bit RGB, grayscale or indexed image")
        rgba = ImageOps.exif_transpose(im).convert("RGBA")
        if profile := im.info.get("icc_profile"):
            src = ImageCms.ImageCmsProfile(BytesIO(profile))
            rgba = ImageCms.profileToProfile(rgba, src, ImageCms.createProfile("sRGB"), outputMode="RGBA")
    rgb = Image.new("RGB", rgba.size, "white")
    rgb.paste(rgba, mask=rgba.getchannel("A"))
    return rgb


def pad(box, size, fraction):
    x, y, w, h = box
    dx, dy = ceil(w * fraction), ceil(h * fraction)
    left, top = max(0, x-dx), max(0, y-dy)
    return [left, top, min(size[0], x+w+dx)-left, min(size[1], y+h+dy)-top]


def crop(im, box):
    x, y, w, h = box
    return im.crop((x, y, x+w, y+h))


def intersects(a, b):
    return all(a[k] < b[k] + b[k+2] and b[k] < a[k] + a[k+2] for k in (0, 1))


def row_name(i):
    name = ""
    while i >= 0:
        i, digit = divmod(i, 26)
        name = chr(65 + digit) + name
        i -= 1
    return name


def tiles(size, grid, margin):
    width, height = size
    cols, rows = grid
    if not (type(cols) is int and type(rows) is int and
            1 <= cols <= width and 1 <= rows <= height and cols*rows <= 1024):
        raise ValueError("Use positive columns/rows within the image, at most 1024 tiles per scan")
    if not 0 <= margin <= 1:
        raise ValueError("Use a margin fraction from 0 to 1")
    result = {}
    for j in range(rows):
        for i in range(cols):
            x, y = i*width//cols, j*height//rows
            area = [x, y, (i+1)*width//cols-x, (j+1)*height//rows-y]
            result[f"{row_name(j)}{i+1}"] = {"core": area, "view": pad(area, size, margin)}
    return result


def thumbnail(im, side):
    if max(im.size) <= side:
        return im.copy()
    size = tuple(max(1, round(n*side/max(im.size))) for n in im.size)
    return im.resize(size, Image.Resampling.LANCZOS)


def locator(original, layout, notes=None):
    view = thumbnail(original, 1500)
    draw = ImageDraw.Draw(view)
    font = ImageFont.load_default(size=17)
    for key, record in layout.items():
        x, y, w, h = record["core"]
        x0, x1 = (v*view.width//original.width for v in (x, x+w))
        y0, y1 = (v*view.height//original.height for v in (y, y+h))
        if x1 <= x0 or y1 <= y0:
            continue
        color = "#fce9be" if notes is None else ("#63ede1" if notes[key].strip() else "#ff895c")
        draw.rectangle((x0, y0, x1-1, y1-1), outline=color, width=1)
        if x1-x0 >= 14*len(key)+10 and y1-y0 >= 27:
            draw.rectangle((x0+1, y0+1, x0+14*len(key)+7, y0+24), fill="#132030")
            draw.text((x0+5, y0+2), key, fill=color, font=font)
    return view


def local_values(gray):
    # Bound the gain even when isolated hot pixels inflate the tonal range.
    histogram = gray.histogram()
    cutoff = gray.width * gray.height * .005

    def tail(bins):
        total = 0
        for i, count in enumerate(bins):
            total += count
            if total > cutoff:
                return i

    low, high = tail(histogram), 255 - tail(reversed(histogram))
    gain = min(4, 255 / max(1, high-low))
    stretch = gray.point(lambda i: (i-low)*gain) if high > low else gray
    residual = ImageChops.subtract(gray, gray.filter(ImageFilter.GaussianBlur(18)), offset=128)
    detail = ImageChops.add(gray, residual, scale=1, offset=-128)
    return Image.blend(stretch, detail, 0.55)


def panels(items, columns):
    w, h = items[0][1].size
    width = max(170, w)
    out = Image.new("RGB", (columns*width, (h+26)*ceil(len(items)/columns)), "#121c25")
    draw = ImageDraw.Draw(out)
    font = ImageFont.load_default(size=15)
    for i, (label, view) in enumerate(items):
        x, y = (i % columns)*width, (i // columns)*(h+26)
        draw.text((x+6, y+4), label, fill="#f6ead6", font=font)
        out.paste(view, (x, y+26))
    return out


def shadow_lift(im):
    # One curve for every region and for both sides of a comparison.
    return im.point([round(255*(i/255)**0.53) for i in range(256)]*3)


def inspect_view(im, side=760):
    im = thumbnail(im, side)
    gray = im.convert("L")
    return panels([("Source", im), ("Shadow lift", shadow_lift(im)), ("Values", gray),
                   ("Local contrast", local_values(gray))], 2)


def compare(original, draft):
    a, b = thumbnail(original, 950), thumbnail(draft, 950)
    return panels([("Source", a), ("Draft", b),
                   ("Source / lift", shadow_lift(a)), ("Draft / lift", shadow_lift(b))], 2)
