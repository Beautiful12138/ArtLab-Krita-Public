"""Prepare or audit an offline reference study. The reviewer supplies all visual judgements."""

# /// script
# requires-python = ">=3.11"
# dependencies = ["Pillow>=10.1"]
# ///

import argparse
from collections import Counter
from datetime import datetime
from hashlib import file_digest, sha256
import json
from math import ceil
from pathlib import Path
import re
import sys
from tempfile import mkdtemp
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

if __name__ == "__main__" and (sys.flags.isolated or getattr(sys.flags, "safe_path", False)):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from PIL import Image, ImageCms
    from study_views import compare, crop, inspect_view, intersects, locator, pad, thumbnail, tiles, upright
except ImportError:
    sys.exit("Install Pillow >= 10.1 with ImageCms for the optional study views.")


def fingerprint(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def source_image(path):
    data = path.read_bytes()
    image = upright(data)
    return image, dict(sha256=sha256(data).hexdigest(), size=list(image.size))


def draft_image(path):
    if path.suffix.lower() != ".kra":
        image, info = source_image(path)
        return image, info["sha256"], None
    with path.open("rb") as file:
        with ZipFile(file) as kra:
            root = ET.fromstring(kra.read("maindoc.xml"))
            names = Counter(layer.get("name") for layer in root.iter() if layer.tag.split("}")[-1] == "layer")
            merged = upright(kra.read("mergedimage.png"))
        file.seek(0)
        digest = file_digest(file, "sha256").hexdigest()
    return merged, digest, names


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key in study records: {key}")
        result[key] = value
    return result


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return data


def check_directory(path):
    # Keep new studies and reports outside all protected artwork directories.
    if path.is_symlink() or path.resolve() != path or not path.is_dir():
        raise ValueError(f"Expected a regular directory: {path}")
    if any(part.casefold() in {"reference", "history", ".artlab-versions", "versions"}
           for part in path.parts):
        raise ValueError("Choose the work root outside reference, history and versions")


def new_folder(parent, prefix):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(mkdtemp(dir=parent, prefix=f"{prefix}-{stamp}-"))


def scan(args, image, source):
    grid = args.grid or [ceil(n/1024) for n in image.size]
    layout = tiles(image.size, grid, args.margin)
    project = args.project.absolute()
    check_directory(project)
    if any(part.casefold() == "analysis" for part in project.parts):
        raise ValueError("Choose the project above analysis")
    root = project / "analysis"
    root.mkdir(exist_ok=True)
    check_directory(root)
    run = new_folder(root, "study")
    manifest = dict(schema=1, source=source, grid=grid, margin=args.margin, tiles=layout)
    (run/"tiles").mkdir()
    thumbnail(image, 1600).save(run/"whole.png")
    locator(image, layout).save(run/"map.png")
    lines = ["# 原画精读", "", f"原图 {image.width} × {image.height}，SHA-256 `{source['sha256']}`。",
             "", "[全图](whole.png) · [分区定位](map.png) · [观察记录](review.json) · [取景坐标](manifest.json)",
             "", "下表是取景索引，实际进度按观察记录复核。坐标依次为左、上、宽、高。扩边只供观察。",
             "", "| 区域 | 负责范围 | 含邻域的取景 | 放大观察 |", "|---|---|---|---|"]
    for key, entry in layout.items():
        part = crop(image, entry["view"])
        part.save(run/f"tiles/{key}.png")
        inspect_view(part).save(run/f"tiles/{key}-study.png")
        lines.append(f"| {key} | {entry['core']} | {entry['view']} | "
                     f"[原色](tiles/{key}.png) · [四视图](tiles/{key}-study.png) |")
    (run/"index.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    write_json(run/"manifest.json", manifest)
    write_json(run/"review.json", dict(manifest_sha256=fingerprint(run/"manifest.json"), whole="",
                                      tiles=dict.fromkeys(layout, ""), objects={}))
    return dict(folder=str(run), grid=grid, index="index.md", unread=list(layout), source=source)


def load_run(path, source):
    run = path.absolute()
    if run.parent.name != "analysis" or not run.name.startswith("study-"):
        raise ValueError("Use the study directory returned by scan")
    check_directory(run)
    manifest = read_json(run/"manifest.json")
    review = read_json(run/"review.json")
    if manifest["schema"] != 1 or manifest["source"] != source:
        raise ValueError("Reference, dimensions or schema changed. Start a new study.")
    if review["manifest_sha256"] != fingerprint(run/"manifest.json"):
        raise ValueError("Review belongs to another layout or manifest has changed")
    layout = tiles(source["size"], manifest["grid"], manifest["margin"])
    if layout != manifest["tiles"] or not isinstance(review["tiles"], dict) or review["tiles"].keys() != layout.keys():
        raise ValueError("Mismatched tile layout")
    if not all(isinstance(s, str) for s in [review["whole"], *review["tiles"].values()]):
        raise ValueError("Whole and tile observations must be text")
    if not isinstance(review["objects"], dict):
        raise ValueError("objects must map IDs to observations")
    return run, layout, review


def require_text(obj, field):
    if not isinstance(obj.get(field), str) or not obj[field].strip():
        raise ValueError(f"Expected non-empty {field}")


def validate(key, obj, size):
    if not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,39}", key) or not isinstance(obj, dict):
        raise ValueError("Use short uppercase alphanumeric IDs for object entries")
    require_text(obj, "name")
    require_text(obj, "evidence")
    box = obj["box"]
    if not isinstance(box, list) or len(box) != 4 or not all(type(n) is int for n in box):
        raise ValueError(f"{key} needs integer box [x,y,width,height]")
    if not all(0 <= box[i] < box[i]+box[i+2] <= size[i] for i in (0, 1)):
        raise ValueError(f"{key} is outside the upright source")
    if obj["confidence"] not in ("clear", "likely", "open"):
        raise ValueError(f"{key} confidence must be clear, likely or open")
    for field in ("check", "plan"):
        if field in obj:
            require_text(obj, field)
    if obj["confidence"] != "clear":
        require_text(obj, "check")
    layers = obj.get("layers", [])
    if not isinstance(layers, list) or any(not isinstance(v, str) or not v.strip() for v in layers):
        raise ValueError(f"{key} layers must list exact names")
    if "review" in obj:
        result = obj["review"]
        if not isinstance(result, dict) or result.get("status") not in ("present", "partial", "missing", "intentional"):
            raise ValueError(f"{key} review needs present, partial, missing or intentional")
        require_text(result, "note")
        if not re.fullmatch("[0-9a-f]{64}", result.get("sha256", "")):
            raise ValueError(f"{key} needs the SHA-256 of the visually reviewed draft")


def classify(obj, draft_hash):
    if "review" not in obj:
        return "unreviewed"
    if not draft_hash:
        return "unverified"
    result = obj["review"]
    return result["status"] if result["sha256"] == draft_hash else "stale"


def audit(args, original, source):
    run, layout, notes = load_run(args.run, source)
    draft, digest, names = draft_image(args.draft) if args.draft else (None, None, None)
    if draft and draft.size != original.size:
        raise ValueError("The draft must have the same upright dimensions as the source")
    if digest == source["sha256"]:
        raise ValueError("The source cannot serve as the draft")
    unread = [k for k in layout if not notes["tiles"][k].strip()]
    views = ["index.md", "whole.png", "map.png"]
    views.extend(f"tiles/{k}{suffix}" for k in layout for suffix in (".png", "-study.png"))
    results = {s: [] for s in ("unreviewed", "unverified", "stale", "missing", "partial", "intentional", "present")}
    summary = dict(whole_read=bool(notes["whole"].strip()), unread=unread, objects=len(notes["objects"]),
                   uncertain=[], unplanned=[], unassigned=[], layer_issues={}, draft_sha256=digest,
                   layer_names_checked=names is not None, results=results,
                   missing_views=[name for name in views if not (run / name).is_file()])
    links = {}
    for key, obj in notes["objects"].items():
        validate(key, obj, original.size)
        links[key] = [k for k, item in layout.items() if intersects(item["core"], obj["box"])]
        if obj["confidence"] != "clear":
            summary["uncertain"].append(key)
        if not obj.get("plan"):
            summary["unplanned"].append(key)
        if not obj.get("layers"):
            summary["unassigned"].append(key)
        elif names is not None:
            for layer in obj["layers"]:
                if names[layer] != 1:
                    summary["layer_issues"].setdefault(key, {})[layer] = names[layer]
        results[classify(obj, digest)].append(key)
    summary["tiles_by_object"] = links
    if args.report:
        folder = new_folder(run, "report")
        write_report(folder, notes, layout, original, draft, summary)
        summary["report"] = str(folder/"index.md")
    return summary


STATUS = {"unreviewed": "待对照", "unverified": "未指定稿本", "stale": "稿本有变",
          "missing": "遗漏", "partial": "弱化或不完整", "intentional": "有意省略", "present": "本版保留"}
CONFIDENCE = {"clear": "可辨", "likely": "推测", "open": "存疑"}


def write_report(folder, notes, layout, original, draft, summary):
    write_json(folder/"review.json", notes)
    write_json(folder/"audit.json", summary)
    locator(original, layout, notes["tiles"]).save(folder/"coverage.png")
    digest = summary["draft_sha256"]
    overview = "[本版记录](review.json) · [核对清单](audit.json)"
    missing = set(summary["missing_views"])
    if not missing:
        overview = "[全图](../whole.png) · [原色与分区](../index.md) · " + overview
    if draft:
        compare(original, draft).save(folder/"whole-pair.png")
        overview += " · [整幅对照](whole-pair.png)"
    lines = ["# 原画观察与复核", "", notes["whole"].strip() or "全图待看", "", overview,
             "", "![分区观察记录](coverage.png)", "",
             "青色有观察笔记，橙色待看。分区记录齐全也可能漏识对象。",
             "", "待看分区　" + (", ".join(summary["unread"]) or "无"),
             "", "稿本 SHA-256　" + (digest or "未指定，旧结论待验"),
             "", "## 内容复核", ""]
    if missing:
        lines.extend(["原分区资料不完整，缺少的文件见核对清单 missing_views。请找回资料或另建观察轮次。", ""])
    if draft:
        lines.extend(["对照图左为原画，右为本版。上排原色，下排用同一曲线提亮。层名匹配后仍需看实际画面。", ""])
    if not notes["objects"]:
        lines.append("尚未登记对象或关系。")
    for field, label in (("uncertain", "待辨认"), ("unplanned", "尚无构建安排"), ("unassigned", "未关联图层")):
        if summary[field]:
            lines.append(f"- {label}　{', '.join(summary[field])}")
    for status, keys in summary["results"].items():
        if keys:
            lines.append(f"- {STATUS[status]}　{', '.join(keys)}")
    for key, obj in notes["objects"].items():
        box = pad(obj["box"], original.size, .14)
        part = crop(original, box)
        inspect_view(part).save(folder/f"object-{key}.png")
        links = f"[原色与增强](object-{key}.png)"
        if draft:
            compare(part, crop(draft, box)).save(folder/f"compare-{key}.png")
            links += f" · [原画与本版](compare-{key}.png)"
        cells = ", ".join(summary["tiles_by_object"][key])
        lines.extend(["", f"### {key} · {obj['name']}（{CONFIDENCE[obj['confidence']]}）", "",
                      f"{cells}　原图 {obj['box']}　{links}", "", obj["evidence"], ""])
        for field, label in (("check", "待辨"), ("plan", "构建")):
            if field in obj:
                lines.append(f"- {label}　{obj[field]}")
        lines.append("- 图层　" + ("、".join(obj.get("layers", [])) or "未关联"))
        for name, n in summary["layer_issues"].get(key, {}).items():
            lines.append(f"- 层名待查　{name} 匹配 {n} 层")
        state = classify(obj, digest)
        result = obj.get("review", {})
        note = result.get("note", "")
        if state in ("stale", "unverified"):
            note = f"旧记录（{STATUS[result['status']]}，待重新核对）{note}"
        lines.append(f"- {STATUS[state]}　{note}")
    lines.extend(["", "## 逐区观察", ""])
    for key, note in notes["tiles"].items():
        view = f"tiles/{key}-study.png"
        cell = f"{key}（四视图缺失）" if view in missing else f"[{key}](../{view})"
        lines.append(f"- {cell}　{note.strip() or '待看'}")
    (folder/"index.md").write_text("\n".join(lines)+"\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("scan", help="Make an independent set of views in PROJECT/analysis")
    start.add_argument("image", type=Path)
    start.add_argument("--project", type=Path, required=True)
    start.add_argument("--grid", nargs=2, type=int, metavar=("COLUMNS", "ROWS"))
    start.add_argument("--margin", type=float, default=.12, help="Extra context on each side, fraction of core")
    check = commands.add_parser("audit", help="Read-only unless --report is supplied")
    check.add_argument("image", type=Path)
    check.add_argument("run", type=Path)
    check.add_argument("--draft", type=Path, help="Same-frame PNG, JPEG or saved KRA")
    check.add_argument("--report", action="store_true", help="Add a new illustrated report to this study")
    args = parser.parse_args()
    try:
        image, source = source_image(args.image)
        result = (scan if args.command == "scan" else audit)(args, image, source)
        print(json.dumps(result))
    except (ValueError, OSError, TypeError, KeyError, OverflowError, ImageCms.PyCMSError,
            BadZipFile, ET.ParseError, Image.DecompressionBombError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
