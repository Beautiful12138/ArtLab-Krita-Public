"""Build editable animation parts on a private Krita copy. Run from the ArtLab repository."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops

from atelier import session

REF = "对位参考 · 导出隐藏"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def record(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def require(condition, text):
    if not condition:
        raise ValueError(text)


def mask_alpha(path, size):
    with Image.open(path) as im:
        require(im.format == "PNG" and im.size == size and "A" in im.getbands(),
                f"Need a full-size PNG with alpha: {path}")
        alpha = im.getchannel("A")
    hist = alpha.histogram()
    require(hist[0] and hist[255] and sum(hist[1:255]) == 0,
            f"Split by nonempty hard alpha only. Preserve existing soft edges on the paint layer: {path}")
    return alpha


def validate(plan, layers, size, base):
    """Never silently restack interleaved layers or assign pixels twice."""
    require(isinstance(plan, dict) and set(plan) <= {"parts", "sha256", "overlay"}, "Unknown plan field")
    require(isinstance(plan.get("parts"), list) and plan["parts"], "Empty parts plan")
    require(type(plan.get("overlay", True)) is bool, "overlay must be boolean")
    original = {n["name"]: n for n in layers}
    names = set(original)
    require(len(names) == len(layers), "Ambiguous layer names. Rename duplicates in a working copy")
    used = set()

    def reserve(name):
        require(isinstance(name, str) and name.strip() and name not in names, f"Duplicate or empty name: {name}")
        names.add(name)

    def part(p, keys):
        require(isinstance(p, dict) and set(p) <= keys | {"name", "move", "patch"}, "Unknown part field")
        name = p["name"]
        reserve(name)
        reserve(name + " · 补底")
        reserve(name + " · 修边")
        if "patch" in p:
            with Image.open(base / p["patch"]) as patch:
                require(patch.format == "PNG" and patch.size == size and "A" in patch.getbands()
                        and patch.getchannel("A").getextrema()[0] == 0 and patch.getchannel("A").getbbox(),
                        "Use a registered full-canvas transparent PNG with just the authorized patch")
        if "move" in p:
            m = p["move"]
            require(isinstance(m, list) and len(m) == 2 and any(m) and
                    all(type(v) is int and abs(v) < limit for v, limit in zip(m, size)), "Invalid move")
    if plan.get("overlay", True):
        reserve(REF)
    for p in plan["parts"]:
        part(p, {"layers", "cuts"})
        ids = p["layers"]
        require(isinstance(ids, list) and ids and all(i in original for i in ids), "Missing source layers")
        require(len(set(ids)) == len(ids) and not used.intersection(ids), "Repeated source layer")
        used.update(ids)
        for i in ids:
            n = original[i]
            require(not n["parent_uuid"] and not n["locked"] and n["visible"] and not n["inherit_alpha"]
                    and n["blend_mode"] == "normal" and n["type"] == "KisPaintLayer",
                    f"Group manually in a copy to preserve dependencies: {i}")
        roots = [n for n in layers if n["parent_uuid"] is None]
        pos = [n["name"] for n in roots].index(ids[0])
        require([n["name"] for n in roots[pos:pos + len(ids)]] == ids, "Use adjacent layers, top to bottom")
        require(not pos or not roots[pos-1]["inherit_alpha"], "Would change alpha inheritance above group")
        if "cuts" in p:
            require(len(ids) == 1 and isinstance(p["cuts"], list) and p["cuts"], "Cut only a single paint layer")
            union = Image.new("L", size)
            for c in p["cuts"]:
                part(c, {"alpha", "rect"})
                reserve(c["name"] + " · 原色")
                require(("alpha" in c) != ("rect" in c), "Use one alpha PNG or one rectangle per cut")
                if "rect" in c:
                    x, y, w, h = c["rect"]
                    require(all(type(v) is int for v in c["rect"]) and 0 <= x < x+w <= size[0] and
                            0 <= y < y+h <= size[1], "Rectangle outside canvas")
                    alpha = Image.new("L", size)
                    alpha.paste(255, (x, y, x+w, y+h))
                else:
                    alpha = mask_alpha((base / c["alpha"]).resolve(), size)
                require(ImageChops.darker(union, alpha).getbbox() is None, "Overlapping cut masks")
                union = ImageChops.lighter(union, alpha)
            require(union.histogram()[0] > 0, "No area left for remainder")


def assemble(call, plan, base, out):
    def edit(tool, **kwargs):
        return call(tool, return_canvas=False, **kwargs)

    def wrap(part, layers):
        name = part["name"]
        edit("layer_create", name=name, layer_type="group", placement="above", reference_layer=layers[0])
        patch = dict(name=name + " · 补底", placement="inside", reference_layer=name)
        if "patch" in part:
            edit("layer_import_image", path=str((base / part["patch"]).resolve()), **patch)
        else:
            edit("layer_create", **patch)
        for layer in reversed(layers):
            edit("layer_reorder", name=layer, placement="inside", reference_layer=name)
        edit("layer_create", name=name + " · 修边", placement="inside", reference_layer=name)

    def select(carrier, mode="replace"):
        if isinstance(carrier, str):
            edit("selection_alpha", name=carrier, mode=mode)
        else:
            x, y, width, height = carrier
            edit("selection_rectangle", x=x, y=y, width=width, height=height, mode=mode)

    for i, p in enumerate(plan["parts"]):
        carriers = []
        source = p["layers"][0]
        cuts = p.get("cuts", [])
        for j, cut in enumerate(cuts):
            if "rect" in cut:
                carriers.append(cut["rect"])
                continue
            path = (base / cut["alpha"]).resolve()
            carrier = f"临时选区 {i}-{j}"
            carriers.append(carrier)
            edit("layer_import_image", path=str(path), name=carrier, visible=False, placement="top")
        # Duplicate the unmasked layer before making the inverse selection for the remainder.
        for c, carrier in zip(cuts, carriers, strict=True):
            name = c["name"]
            piece = name + " · 原色"
            edit("layer_duplicate", name=source, new_name=piece)
            select(carrier)
            edit("layer_mask", name=piece, action="create", mask_name=name + " · 边界")
            edit("selection_clear")
            wrap(c, [piece])
        if carriers:
            for j, carrier in enumerate(carriers):
                select(carrier, mode="add" if j else "replace")
            edit("selection_invert")
            edit("layer_mask", name=source, action="create", mask_name=p["name"] + " · 余区")
            edit("selection_clear")
            for carrier in carriers:
                if isinstance(carrier, str):
                    edit("layer_delete", name=carrier)
        wrap(p, p["layers"])
    if plan.get("overlay", True):
        edit("layer_import_image", path=str(out / "source.png"), name=REF, placement="top",
             opacity=0.35, visible=False, locked=True)
    edit("layer_select", name=plan["parts"][0]["name"] + " · 修边")


def compare(before, after):
    with Image.open(before) as a, Image.open(after) as b:
        # Premultiply to ignore the undefined RGB of totally transparent pixels.
        delta = ImageChops.difference(a.convert("RGBa"), b.convert("RGBa"))
        peak = max(hi for _, hi in delta.getextrema())
        combined = Image.new("L", a.size)
        for ch in delta.split():
            combined = ImageChops.lighter(combined, ch)
        return dict(peak=peak, changed=sum(combined.histogram()[1:]), bounds=combined.getbbox())


def selected_groups(layers, export_groups):
    """Group subset export explicitly includes hidden nodes. Avoid leaking hidden drafts."""
    selected = set(export_groups)
    require(len(selected) == len(export_groups), "Repeated group name")
    groups = [g for g in layers if g["name"] in selected and not g["parent_uuid"] and g["group"]
              and g["visible"] and g["blend_mode"] == "normal" and not g["inherit_alpha"]]
    require(len(groups) == len(selected) == len({g["name"] for g in groups}),
            "Select visible, uniquely named normal root groups")
    descendants = {g["uuid"] for g in groups}
    for node in layers:  # Native layer lists place parents before children.
        if node["parent_uuid"] in descendants:
            descendants.add(node["uuid"])
            if node["group"] or node["type"].endswith("Layer"):
                require(node["visible"], f"Move hidden draft outside the export group in a copy: {node['name']}")
    return groups


def verify(call, plan, out):
    """All tests run on a new opening, after saving, never saved back."""
    layers = call("layer_list")["layers"]
    groups = {g["name"]: g for g in layers if g["group"] and g["parent_uuid"] is None}
    parts = {c["name"]: c for p in plan["parts"] for c in [*p.get("cuts", []), p]}
    require(not parts.keys() - groups.keys(), "Missing saved groups")
    for p in plan["parts"]:
        order = [c["name"] for c in p.get("cuts", [])] + [p["name"]]
        require([name for name in groups if name in order] == order, "Unexpected cut stacking order")
        expected = [p["name"] + " · 修边", *p["layers"], p["name"] + " · 补底"]
        require([n["name"] for n in layers if n["parent"] == p["name"]] == expected,
                "Source stack changed inside group")
    if plan.get("overlay", True):
        ref = next(n for n in layers if n["name"] == REF)
        require(ref["locked"] and not ref["visible"], "Unsafe reference")
    restored = out / "reopened.png"
    call("export", path=str(restored))
    require(compare(out / "preview.png", restored)["peak"] == 0, "Saved projection changed on reopen")
    reports = []
    for i, name in enumerate((k for k in groups if k in parts), 1):
        target = out / f"part-{i:03}.png"
        call("export", layers=[name], path=str(target))
        with Image.open(target) as im:
            alpha = im.convert("RGBA").getchannel("A")
            box = alpha.getbbox()
        require(box, f"Empty part: {name}")
        part = dict(name=name, texture=target.name, bounds=box)
        if "move" in parts[name]:
            x, y = parts[name]["move"]
            call("layer_transform", name=name, scope="layer", dx=x, dy=y, interpolation="nearest",
                 return_canvas=False)
            moved = out / f"move-{i:03}.png"
            call("export", path=str(moved))
            with Image.open(restored) as a, Image.open(moved) as b:
                lost = ImageChops.subtract(a.convert("RGBA").getchannel("A"), b.convert("RGBA").getchannel("A"))
                part.update(probe=moved.name, move=[x, y], difference=compare(restored, moved),
                            alpha_loss_pixels=sum(lost.histogram()[1:]), alpha_loss_bounds=lost.getbbox())
            undo = call("undo", steps=1, return_canvas=False)
            require(undo["undone"] == 1, "Failed to undo movement")
            with TemporaryDirectory(dir=out) as folder:
                check = Path(folder) / "restored.png"
                call("export", path=str(check))
                require(compare(restored, check)["peak"] == 0, "Move did not reverse")
        reports.append(part)
    return reports


def run(source, output, recipe=None, export_groups=None):
    source = source.resolve(strict=True)
    out = output.resolve()
    require(source.suffix.lower() in {".kra", ".png"}, "Expected an authorized PNG or KRA")
    fingerprint = digest(source)
    plan = None
    require(not (recipe and export_groups), "Choose build or export")
    if recipe:
        plan = json.loads(recipe.read_text(encoding="utf-8-sig"))
        require(plan.get("sha256") == fingerprint, "The source differs from the inspected file")
    out.mkdir(parents=True)
    with TemporaryDirectory(dir=out) as folder:
        # Only the disposable copy ever enters the editor.
        private = Path(folder) / ("input" + source.suffix)
        shutil.copyfile(source, private)
        require(digest(private) == fingerprint, "Source changed during copy")
        with session(out) as call:
            call("doc_open", path=str(private), return_canvas=False)
            info = call("doc_info", return_canvas=False)
            size = (info["width"], info["height"])
            layers = call("layer_list")["layers"]
            call("export", path=str(out / "source.png"))
            initial = dict(source=source.name, sha256=fingerprint, size=size, layers=layers)
            record(out / "inventory.json", initial)
            if export_groups:
                groups = selected_groups(layers, export_groups)
                entries = []
                for i, group in enumerate(groups, 1):
                    texture = out / f"part-{i:03}.png"
                    call("export", layers=[group["name"]], path=str(texture))
                    with Image.open(texture) as im:
                        bounds = im.convert("RGBA").getchannel("A").getbbox()
                    require(bounds, "Empty group " + group["name"])
                    entries.append(dict(name=group["name"], texture=texture.name, bounds=bounds))
                report = dict(size=size, source_sha256=fingerprint, parts_top_to_bottom=entries,
                              untouched_layers=[n["name"] for n in layers if n["parent_uuid"] is None
                                                and n["name"] not in export_groups])
            elif plan is not None:
                require(info["history"]["enabled"], "Enable native history for editable copies")
                validate(plan, layers, size, recipe.parent)
                record(out / "plan.json", plan)
                assemble(call, plan, recipe.parent, out)
                target = out / "animation.kra"
                call("doc_save", path=str(target), return_canvas=False)
                call("export", path=str(out / "preview.png"))
                delta = compare(out / "source.png", out / "preview.png")
                call("doc_close", force=False, return_canvas=False)
                call("doc_open", path=str(target), return_canvas=False)
                parts = verify(call, plan, out)
                report = dict(source_sha256=fingerprint, history=info["history"]["path"],
                              size=size, original_difference=delta, parts_top_to_bottom=parts,
                              untouched_layers=[n["name"] for n in layers if n["parent"] is None and
                                                not any(n["name"] in p["layers"] for p in plan["parts"])])
    require(digest(source) == fingerprint, "Input changed during run")
    if plan is not None or export_groups:
        record(out / "review.json", report)
        return report
    return dict(sha256=fingerprint, layers=len(layers), size=size)



def import_plates(call, manifest, path):
    """Read See-through's normal RGBA layer inventory. All files live next to the manifest."""
    w, h = manifest["size"]
    plates = manifest["plates_bottom_to_top"]
    require(plates and len(set(p["name"] for p in plates)) == len(plates), "Empty or repeated plate names")
    call("doc_create", width=w, height=h, fill_color="transparent", return_canvas=False)
    initial = call("doc_info", return_canvas=False)
    require(initial["history"]["enabled"], "Native history unavailable")
    blanks = initial["layers"]
    for i, entry in enumerate(plates, 1):
        file = path.parent / f"plate-{i:03}.png"
        require(file.resolve().parent == path.parent and digest(file) == entry["sha256"], "Stale plate")
        with Image.open(file) as im:
            x, y = entry["offset"]
            require(im.format == "PNG" and "A" in im.getbands() and
                    0 <= x <= w - im.width and 0 <= y <= h - im.height, "Invalid plate geometry")
        call("layer_import_image", path=str(file), placement="top", name=entry["name"], offset_x=x,
             offset_y=y, visible=entry["visible"], opacity=entry["opacity"] / 255, return_canvas=False)
    for blank in blanks:
        if blank["locked"]:
            call("layer_update", name=blank["name"], locked=False, return_canvas=False)
        call("layer_delete", name=blank["name"], return_canvas=False)
    return initial["history"]["path"]


def load_plates(path, output):
    path = path.resolve(strict=True)
    manifest = json.loads(path.read_text(encoding="utf8"))
    out = output.resolve()
    out.mkdir(parents=True)
    with session(out) as call:
        history = import_plates(call, manifest, path)
        target = out / "animation.kra"
        call("doc_save", path=str(target), return_canvas=False)
        call("export", path=str(out / "preview.png"))
        call("doc_close", force=False, return_canvas=False)
        call("doc_open", path=str(target), return_canvas=False)
        call("export", path=str(out / "reopened.png"))
        layers = call("layer_list")["layers"]
        require([p["name"] for p in manifest["plates_bottom_to_top"]] ==
                [n["name"] for n in reversed(layers)], "Layer order changed")
        require(compare(out / "preview.png", out / "reopened.png")["peak"] == 0, "Changed on reopen")
        result = dict(history=history, source_sha256=manifest["psd_sha256"], layers=layers)
        record(out / "inventory.json", result)
    return dict(verified=len(layers), path=str(target))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--out", type=Path, required=True, help="New output folder")
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--export-group", action="append", help="Re-export a named, edited KRA group. Repeatable")
    modes.add_argument("--plan", type=Path, help="Omit to inspect only")
    modes.add_argument("--plates", action="store_true", help="Read plates.json from the See-through bridge")
    args = cli.parse_args()
    if args.plates:
        print(json.dumps(load_plates(args.source, args.out), ensure_ascii=False))
        return
    print(json.dumps(run(args.source, args.out, args.plan, args.export_group), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
