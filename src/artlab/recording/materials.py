"""Portable editing folders, kept separate from explicitly selected public credits."""

from collections import defaultdict
from contextlib import contextmanager
import csv
from html import escape
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from PIL import Image


@contextmanager
def _new_folder(dest):
    if os.path.lexists(dest):
        raise FileExistsError(f"Choose a new folder: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".artlab-export-", dir=dest.parent) as temp:
        stage = Path(temp) / "files"
        stage.mkdir()
        yield stage
        if os.path.lexists(dest):
            raise FileExistsError(f"Output already exists: {dest}")
        stage.rename(dest)


def _json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _cell(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "@", "+", "-")):
        return "'" + value
    return value


def _csv(path, columns, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell(row.get(k)) for k in columns])


def publish(source, output_dir, **fields):
    allowed = {"title", "description", "description_file", "artist", "music", "credit", "cover"}
    if fields.keys() - allowed or not source.is_dir() or source.name == "history":
        raise ValueError("Use an artwork directory and explicit publication fields only")
    title = fields.get("title", "").strip()
    description = fields.get("description", "")
    if "description_file" in fields:
        if "description" in fields:
            raise ValueError("Choose one description source")
        description = Path(fields["description_file"]).read_text(encoding="utf-8-sig")
    if not title or "\n" in title or "\r" in title or not description.strip():
        raise ValueError("Supply --title and --description or --description-file")
    dest = Path(output_dir) if output_dir else source / "video" / "publish"
    credits = dict(original_artist=fields.get("artist"), music=fields.get("music", []),
                   credits=fields.get("credit", []))
    with _new_folder(dest) as stage:
        (stage / "title.md").write_text(title + "\n", encoding="utf-8")
        (stage / "description.md").write_text(description.rstrip() + "\n", encoding="utf-8")
        if "cover" in fields:
            cover = Path(fields["cover"])
            if not cover.is_file():
                raise ValueError("Expected an existing PNG or JPEG cover")
            with Image.open(cover, formats=("PNG", "JPEG")) as image:
                name = "cover.png" if image.format == "PNG" else "cover.jpg"
                image.verify()
            copyfile(cover, stage / name)
            credits["cover"] = name
        _json(stage / "credits.json", credits)
        files = sorted(f.name for f in stage.iterdir())
    return dict(output_dir=str(dest.resolve()), files=files, published=False)


def _replay(stage, take):
    from .video import video_export
    index = {}
    name = f"replay/{take.number:02d}.mp4"
    report = video_export(take.path, stage / name, _frame_index=index, verify=True)
    fields = ("fps", "width", "height", "frames", "duration_s", "history_sha256", "sha256", "verified",
              "stroke_presentation", "reconstructed_intermediates", "final_rgba_sha256")
    for seq, timing in index.items():
        take.steps[seq].update(timing, clip=name, time_s=round(timing["first_frame"]/report["fps"], 6))
    visible = {}
    last = None
    for step in take.steps:
        if "completion_frame" in step:
            last = step["step"]
        visible[step["step"]] = last
    for row in take.calls:
        seq = row.get("at_step", row.get("last_step"))
        display = visible.get(seq)
        if display is not None and not row.get("unlinked"):
            row.update(clip=name, display_step=display, display_frame=index[display]["completion_frame"])
            if display == seq:
                row["completion_frame"] = row["display_frame"]
    return {"clip": name, **{k: report[k] for k in fields}}


_STEP_COLUMNS = ("take", "step", "method", "layer", "layer_id", "previous_stroke_step", "previous_layer",
                 "stroke", "preset_name", "size", "color",
                 "opacity", "flow", "blend_mode", "point_count", "min_pressure", "peak_pressure", "pressure_size",
                 "pressure_opacity", "dynamics", "action", "effect", "mask_name", "visible", "new_name",
                 "calls", "clip", "first_frame", "completion_frame", "last_frame", "time_s")
_VIEW_COLUMNS = ("take", "session", "call", "tool", "status", "at_step", "first_step", "last_step",
                 "unlinked", "offset_ms", "ms", "kind", "crop_rect", "views", "panels", "image", "clip",
                 "completion_frame", "display_step", "display_frame", "digest")
_LABELS = {"not_recorded": "旧日志未附图", "missing": "附件缺失或损坏", "summary": "仅摘要",
           "failed": "调用未完成", "available": "原始返回图"}
_KINDS = {"feedback": "画师反馈", "decision": "绘画决定", "revision": "修改", "review": "复盘"}
_VIEWS = {"krita_brush_preview": "笔刷试验", "krita_layer_filter_preview": "滤镜试验",
          "krita_review_canvas": "原图对照", "krita_study_canvas": "画布观察",
          "krita_layer_mask": "蒙版观察", "krita_selection_preview": "选区预览", "krita_stroke_batch": "批次复查",
          "krita_focus_canvas": "持续关注", "krita_layer_contribution": "图层贡献",
          "krita_paint_sequence": "组合绘画复查", "krita_observe_canvas": "画面查看"}


def _gallery(stage, histories, visuals, notes):
    html = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src 'self' file:;style-src 'unsafe-inline'">
<title>ArtLab · 绘画记录</title>
<style>
body{background:#f6f4ef;color:#302f2c;font:16px/1.6 system-ui,sans-serif;margin:4vw auto;padding:0 4vw;max-width:1440px}
h1{font-size:2.3em;letter-spacing:-.03em;margin:0}h2{margin:2em 0 .7em}a{color:#076560}
header{border-bottom:1px solid #cdc8be;padding-bottom:16px}strong{color:#096b65}small{color:#685c49}
section{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,330px),1fr));gap:18px}
article{background:white;padding:18px;border-radius:8px;overflow-wrap:anywhere}
img{width:100%;height:240px;object-fit:contain;background:#efefee;margin-top:10px}
pre{white-space:pre-wrap;font-size:13px;max-height:18em;overflow:auto}summary{cursor:pointer;color:#096b65}
</style><header><small>ARTLAB　/　绘画档案</small><h1>回看绘画过程</h1>''']
    count = sum(r["status"] == "available" for r in visuals)
    html.append(f'<p>{len(histories)} 轮　·　{count} / {len(visuals)} 张可查看　·　{len(notes)} 条批注</p>')
    links = {"observations.csv": "观察表", "steps.csv": "步骤与笔触", "experiments.json": "试笔参数",
             "statistics.json": "统计", "manifest.json": "完整索引"}
    html.append("　".join(f'<a href="{name}">{label}</a>' for name, label in links.items() if (stage / name).is_file()))
    html.append('</header><p>调用号按连接重新计数。未关联的观察保留原次序。点击图片查看原尺寸，使用浏览器查找文字。</p>')
    by_call = defaultdict(list)
    for note in notes:
        if note["call"] is not None:
            by_call[note["take"], note["session"], note["call"]].append(note)
    for h in histories:
        n = h["take"]
        html.append(f'<h2>第 {n} 轮　<small>{escape(h["history"])}</small></h2>')
        if "video" in h:
            html.append(f'<a href="{h["video"]["clip"]}">查看回放</a>')
        for warning in h["warnings"]:
            html.append(f"<p>{escape(warning)}</p>")
        for note in notes:
            if note["take"] == n:
                where = f'第 {note["step"]} 步' if note["step"] is not None else "步号未关联"
                link = f' · #{note["call"]}' if note["call"] else ""
                html.append(f'<p><strong>{_KINDS.get(note["kind"], "批注")}</strong>　'
                            f'连接 {note["session"]}{link} · {where}　{escape(note["text"])}</p>')
        html.append('<section>')
        for row in visuals:
            if row["take"] != n:
                continue
            step = row.get("at_step", row.get("last_step"))
            where = f'第 {step} 步' if step is not None and not row.get("unlinked") else "步号未关联"
            what = _VIEWS.get(row["tool"], "观察")
            html.append(f'<article><strong>{what}　{where}</strong><br><small>连接 {row["session"]} · '
                        f'#{row["call"]}　{escape(row["tool"])}</small>')
            if "image" in row:
                html.append(f'<a href="{row["image"]}"><img loading="lazy" alt="{what}" src="{row["image"]}"></a>')
            else:
                html.append(f'<p>{_LABELS[row["status"]]}</p>')
            if "display_frame" in row:
                html.append(f'<small>回放第 {row["display_frame"]} 帧 · 画面来自第 {row["display_step"]} 步</small>')
            for note in by_call.get((n, row["session"], row["call"]), ()):
                html.append(f'<p><strong>{_KINDS.get(note["kind"], "批注")}</strong>　{escape(note["text"])}</p>')
            detail = escape(json.dumps(row.get("details", row), ensure_ascii=False, indent=2))
            html.append(f'<details><summary>查看参数</summary><pre>{detail}</pre></details></article>')
        html.append("</section>")
    (stage / "index.html").write_text("\n".join(html) + "</html>\n", encoding="utf-8")


def export(takes, action, dest, with_replay, statistics):
    include_steps = action in ("materials", "replay")
    gallery = action in ("materials", "observations", "experiments")
    histories, visuals, notes = [], [], []
    with _new_folder(dest) as stage:
        for take in takes:
            entry = take.describe()
            histories.append(entry)
            if with_replay or action == "replay":
                entry["video"] = _replay(stage, take)
            if gallery:
                take.check_images(stage, experiments=action == "experiments")
                visuals.extend(dict(r, take=take.number) for r in take.calls if "kind" in r
                               and (action != "experiments" or r["kind"] == "experiment"))
            elif action == "statistics":
                take.check_images()
            if action == "materials":
                notes.extend(dict(r, take=take.number) for r in take.notes)
        manifest = dict(format="artlab.materials/1", selection=action, histories=histories)
        if include_steps:
            manifest["steps"] = [dict(r, take=t.number) for t in takes for r in t.steps]
            _csv(stage / "steps.csv", _STEP_COLUMNS, manifest["steps"])
        if action in ("statistics", "materials"):
            _json(stage / "statistics.json", statistics(takes))
        if action == "materials":
            manifest["calls"] = [dict(r, take=t.number) for t in takes for r in t.calls]
            manifest["notes"] = notes
        elif gallery:
            manifest["observations"] = visuals
        if gallery:
            _csv(stage / "observations.csv", _VIEW_COLUMNS, visuals)
            _json(stage / "experiments.json", [r for r in visuals if r["kind"] == "experiment"])
        _json(stage / "manifest.json", manifest)
        if gallery:
            _gallery(stage, histories, visuals, notes)
        (stage / "README.md").write_text(
            "# ArtLab · 本地剪辑资料\n\n轮次按首份日志的开始时间排列，缺少日志的时序按文件名列在末尾。"
            "请用轮次、连接和调用号联合定位，步骤号仅在本轮有效。未关联的记录留空。"
            "普通画笔、擦除和蒙版分开统计。同名图层按名称汇总，步骤保留可识别的图层 ID。\n\n"
            "offset_ms 和 ms 是连接内的调用起点和耗时。MP4 从第 0 帧开始，逐轮计时。"
            "first_frame 到 last_frame 含两端，completion_frame 为完整投影首次出现的帧。"
            "空帧号表示没有独立展示帧或未导出视频。display_step 和 display_frame 单列观察时最近的已呈现状态。"
            "previous_stroke_step 和 previous_layer 仅在前后落笔目标切换时填写，无法据此判断界面焦点。"
            "笔迹中间帧由路径模拟，视频时间不代表实际绘画耗时。\n\n"
            "观察图是当次工具返回的画面，可能包含参考图。批注为主动记录的文字。"
            "未附图、仅摘要和附件损坏分别标记。此目录供内部剪辑使用。\n", encoding="utf-8")
    return dict(output_dir=str(dest.resolve()), histories=histories, visual_calls=len(visuals),
                available=sum(r["status"] == "available" for r in visuals), notes=len(notes))
