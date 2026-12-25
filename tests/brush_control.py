"""Native brush controls on real paint layers. Run from the root with -m tests.brush_control."""
import argparse
import base64
import io
import json
from pathlib import Path
from uuid import uuid4

from PIL import Image

from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.tile_history import DEV, session


INK = "#202842"
ROUND = "b) Basic-5 Size"
SMEAR = "k) Blender Smear"
SIZE = dict(width=760, height=660, name="Brush control")


def exercise(call, output, interactive):
    original = call("doc_info")
    assert (original["width"], original["height"]) == (SIZE["width"], SIZE["height"])
    layer = call("layer_create", name="Proof")["layer"]
    target = dict(target_uuid=layer["uuid"]) if interactive else dict(target_layer=layer["name"])

    def stroke(points, size=30, brush=ROUND, color=INK, **kw):
        samples = [dict(x=p[0], y=p[1], pressure=p[2] if len(p) > 2 else 1) for p in points]
        call("stroke", **target, dispatch_mode="engine_stroke", preset_name=brush, color=color,
             size=size, points=samples, **kw)

    # One variable per row. Observe the transparent layer, not the white backdrop.
    for y, pressure, overrides in [
        (45, (1, 1, 1), {}),
        (105, (.2, 1, .2), {}),
        (165, (1, 1, 1), dict(taper_start=.30, taper_end=.30)),
        (225, (.2, 1, .2), dict(pressure_size=False, pressure_opacity=True)),
    ]:
        params = dict(pressure_size=True, pressure_opacity=False) | overrides
        stroke(list(zip((30, 190, 350), (y,)*3, pressure)), **params)

    for i, level in enumerate((.25, .5, .75, 1)):
        stroke([(60 + i*85, 291)], opacity=level, pressure_size=False, pressure_opacity=False)
    for i, level in enumerate((.25, .5, .75, 1)):
        stroke([(60 + i*85, 345)], flow=level, pressure_size=False, pressure_opacity=False)

    for i, length in enumerate((5, 6, 7, 12, 24)):
        x = 50 + 64*i
        stroke([(x, 396), (x + length, 396)], size=5, pressure_size=True, taper_start=.3, taper_end=.3)
    for i, params in enumerate(({}, {"taper_start": .3}, {"taper_end": .3})):
        x = 406 + 110*i
        stroke([(x, 396), (x+3, 396), (x+32, 396)], size=10, pressure_size=True, **params)

    for i, brush in enumerate((ROUND, "g) Dry Textured Creases", "h) Chalk Soft", "y) Texture Hair")):
        y = 54 + 86*i
        stroke([(423, y + 8), (550, y - 12), (710, y + 10)], size=55, brush=brush, smooth=True)

    # The baseline and three variants have identical opaque pigment on this layer.
    for i, mode in enumerate((None, "smearing", "dulling", "smearing")):
        y = 458 + i*55
        stroke([(47, y), (392, y)], size=42, color="#143767")
        stroke([(380, y), (716, y)], size=42, color="#FB9945")
        if mode:
            stroke([(207, y), (540, y)], size=30, brush=SMEAR, color="#3EC273", smudge_mode=mode,
                   smudge_length=.90, color_rate=1 if i == 3 else 0, pressure_size=False,
                   pressure_opacity=False, opacity=1)

    png = call("observe_canvas", layer_name="Proof")
    (output / "raw.png").write_bytes(png)
    call("export", path=str(output / "sheet.png"))
    after = call("doc_info")
    assert after["brush"] == original["brush"] and after["foreground_color"] == original["foreground_color"]
    assert [v for v in after["layers"] if v["active"]][0]["uuid"] == layer["uuid"]

    rgba = Image.open(io.BytesIO(png)).convert("RGBA")
    alpha = rgba.getchannel("A")

    def thickness(x, y, threshold=64):
        return sum(alpha.getpixel((x, yy)) >= threshold for yy in range(y - 20, y + 21))

    metrics = {
        "width": [[thickness(x, y) for x in (43, 190, 337)] for y in (45, 105, 165)],
        "pressure_alpha": [alpha.getpixel((x, 225)) for x in (43, 190, 337)],
        "opacity": [alpha.getpixel((x, 291)) for x in (60, 145, 230, 315)],
        "flow": [alpha.getpixel((x, 345)) for x in (60, 145, 230, 315)],
        "short": [thickness(x, 396) for x in (52, 117, 181, 248, 318)],
        "one_sided": [[thickness(x + dx, 396) for dx in (1, 16, 31)] for x in (406, 516, 626)],
        "coverage": [],
        "smudge": [[rgba.getpixel((x, y))[:3] for x in (330, 372, 395, 425)] for y in (458, 513, 568, 623)],
        "end_red": [rgba.getpixel((543, y))[0] for y in (513, 568)],
    }
    for y in (54, 140, 226, 312):
        hist = alpha.crop((451, y-39, 682, y+39)).histogram()
        metrics["coverage"].append([sum(hist[:8]), sum(hist[8:248]), sum(hist[248:])])
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print(output.name, metrics, flush=True)
    return metrics


def verify(m):
    flat, pressure, taper = m["width"]
    assert min(flat) >= 28 and max(flat) - min(flat) <= 2, flat
    for widths in (pressure, taper):
        assert max(widths[0], widths[2]) < widths[1] / 2 and widths[1] >= 27, widths
    assert min(m["short"]) >= 3, m["short"]  # Both tapers must leave a visible body, even below 6 px.
    full, start, end = m["one_sided"]
    assert min(full) >= 8 and min(start[1:]+end[:2]) >= 8 and max(start[0], end[2]) < 5, m["one_sided"]
    a, b, c = m["pressure_alpha"]
    assert max(a, c) < 160 and b >= 240, m["pressure_alpha"]
    for name in ("opacity", "flow"):
        assert all(abs(v - expected) <= 3 for v, expected in zip(m[name], (64, 128, 191, 255))), m[name]
    # Count partly covered pixels, without freezing the exact random texture.
    hard, dry, chalk, hair = m["coverage"]
    assert min(dry[1], chalk[1], hair[1]) > 2 * hard[1], m["coverage"]
    solid, smear, dull, mixed = m["smudge"]
    assert solid[0][0] < 50 and solid[-1][0] > 230
    assert max(smear[-1][0], dull[-1][0]) < 180, m["smudge"]
    # Same path, pigment and size. The two smudge modes differ at the trailing edge.
    assert abs(m["end_red"][0] - m["end_red"][1]) > 80, m["end_red"]
    assert mixed[-1][1] > mixed[-1][0] + 40, mixed


def run(exe, mode):
    output = ROOT / "build/tests" / ("brush-control-" + uuid4().hex[:9])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    results = []
    if mode != "foreground":
        sub = output / "offscreen"
        sub.mkdir()
        with session(exe) as k:
            k.call("doc_create", **SIZE)

            def offscreen(name, /, **params):
                result = k.call(name, **params)
                return k.images[0] if name == "observe_canvas" else result

            results.append(exercise(offscreen, sub, False))
    if mode != "offscreen":
        sub = output / "foreground"
        sub.mkdir()
        with window(exe, sub) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["run_id"] == run_id and bound["pid"] == proc.pid
            methods = {"stroke": "input.stroke", "doc_info": "document.info", "layer_create": "layer.create",
                       "observe_canvas": "canvas.observe", "export": "document.export"}

            def call(name, /, **params):
                result = execute(methods[name], dict(binding=bound["binding"], **params), 60)
                return base64.b64decode(result["base64"]) if name == "observe_canvas" else result

            results.append(exercise(call, sub, True))
            execute("foreground.control", dict(action="detach", binding=bound["binding"]), 10)
    for measures in results:
        verify(measures)
    for key in ("width", "pressure_alpha", "opacity", "flow", "short", "one_sided"):
        assert results[0][key] == results[-1][key], (key, results)
    print("Native brush controls OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
