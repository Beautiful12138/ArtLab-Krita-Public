"""Compact overview for discovery, aligned contact sheets for inspection."""

from PIL import Image, ImageDraw, ImageFont

from inspect_reference import check_box


CUES = {
    "manual": ("Selected", "手选。回到上下文核查最初的判断。"),
    "chroma": ("Chroma", "色度变化比明度明显。灰度下丢了哪道边？"),
    "turn": ("Crossing", "局部方向分散。是纹理、转折还是两条边在此交会？"),
    "fine": ("Fine detail", "细节随缩小减弱。是关键细线还是材料颗粒？"),
    "broad": ("Soft edge", "较宽的过渡。形体转了面，还是光、雾或投影改变？"),
    "aligned": ("Direction", "方向较集中。沿途遇到遮挡时，哪条边仍连续？"),
    "frame": ("Frame", "变化靠近画框。出框的形能否从别处接回？"),
}

VIEWS = {
    "composition/mirror": ("Mirror", "镜像检查重心与留白。"),
    "composition/turned": ("Turned", "单独旋转、放大的观察副本。按原方向定位。"),
    "lighting/luma": ("Luma", "分析尺寸下的明度，检查去色后消失的形。"),
    "lighting/mass": ("Light masses", "低频明暗，检查整体光色分组。"),
    "lighting/values": ("Five values", "大明暗分五档。分界线随阈值而变。"),
    "color/chroma": ("Chroma", "固定亮度，增强冷暖与色度差异。"),
    "color/spread": ("RGB spread", "RGB 最大通道减最小通道，越亮差距越大。"),
    "structure/regions": ("Connected areas", "邻接色域用假色分开。色号会复用，灰黑处省略小碎片。"),
    "structure/directions": ("Local direction", "短线表示局部优势方向，疏密受对比度影响，无箭头。"),
    "edges/contrast": ("Edge signals", "橙为色度边，青为明度边，两者都强时偏白。"),
    "edges/scales": ("Edge scales", "橙为细尺度边，青为较宽尺度边，两者重合时偏白。"),
    "texture/middle": ("Mid frequencies", "中频起伏增强，观察转面和成组的痕迹。"),
    "texture/fine": ("High frequencies", "高频明暗增强，含纸纹、细线和压缩噪声。"),
}

INK, PAPER, MUTED, ACCENT = "#142029", "#F6F3EE", "#526575", "#006D68"


def label(page, xy, text, size=16, color=INK, anchor="la"):
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # Pillow 10.0
        font = ImageFont.load_default()
    ImageDraw.Draw(page).text(xy, text, fill=color, font=font, anchor=anchor)


def fit(page, image, xy, size):
    scale = min(size[0]/image.width, size[1]/image.height)
    thumb = image.resize(tuple(max(1, round(v*scale)) for v in image.size), Image.Resampling.LANCZOS)
    x = xy[0] + (size[0]-thumb.width)//2
    y = xy[1] + (size[1]-thumb.height)//2
    page.paste(thumb, (x, y))
    return x, y, thumb.width/image.width, thumb.height/image.height


def overview(working, views, report):
    page = Image.new("RGB", (1200, 1180), PAPER)
    label(page, (26, 22), "REFERENCE   /   VISUAL STUDY", 21, ACCENT)
    x, y, w, h = report["frame_xywh"]
    label(page, (1170, 26), f"Source window   {x}, {y}    /    {w} x {h} px", 16, MUTED, "ra")
    rows = ["source", "lighting/values", "color/chroma",
            "structure/regions", "edges/contrast", "edges/scales",
            "structure/directions", "texture/middle", "texture/fine"]
    draw = ImageDraw.Draw(page)
    for i, key in enumerate(rows):
        px, py = 25 + 388*(i%3), 66 + 370*(i//3)
        draw.rounded_rectangle((px, py, px+374, py+354), radius=9, fill="white")
        title = "Source" if not i else VIEWS[key][0]
        label(page, (px+12, py+12), f"{i+1:02d}   {title}", 17)
        fit(page, working if not i else views[key], (px+10, py+42), (354, 300))
    return page


def locations(working, targets):
    width, height = working.size
    size = tuple(max(1, round(s * 960/max(width, height))) for s in (width, height))
    page = working.resize(size, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(page)
    for item in targets:
        x, y, w, h = item["working_xywh"]
        left, top = round(x*size[0]/width), round(y*size[1]/height)
        right, bottom = round((x+w)*size[0]/width), round((y+h)*size[1]/height)
        accent = "#FFCF78" if item["cue"] == "manual" else "#76F5DA"
        draw.rectangle((left, top, right, bottom), outline=INK, width=4)
        draw.rectangle((left, top, right, bottom), outline=accent, width=2)
        left, top = max(0, min(left, size[0]-48)), max(0, min(top, size[1]-24))
        draw.rectangle((left, top, left+47, top+23), fill=INK)
        label(page, (left+5, top+3), item["id"], 16, accent)
    return page


def sheet(original, views, items):
    page = Image.new("RGB", (1200, 64+202*len(items)), PAPER)
    keys = ["edges/contrast", "edges/scales", "texture/fine"]
    for i, title in enumerate(["Source"]+[VIEWS[key][0] for key in keys]):
        label(page, (192+250*i, 20), title, 17, MUTED)
    for i, item in enumerate(items):
        y = 56+202*i
        x0, y0, w, h = item["xywh"]
        label(page, (20, y+28), item["id"], 24, ACCENT)
        label(page, (20, y+68), CUES[item["cue"]][0], 17)
        label(page, (20, y+108), f"at {x0}, {y0}", 15, MUTED)
        label(page, (20, y+132), f"{w} x {h} px", 15, MUTED)
        fit(page, original.crop(check_box(original, item["xywh"])), (192, y), (238, 190))
        for j, key in enumerate(keys, 1):
            image = views[key]
            fit(page, image.crop(check_box(image, item["working_xywh"])), (192+250*j, y), (238, 190))
    return page


def write_report(folder, report, original, working, views):
    for key, image in views.items():
        path = folder / (key+".png")
        path.parent.mkdir(exist_ok=True)
        image.save(path)
    overview(working, views, report).save(folder / "overview.png")
    source = report["source"]
    regions = report["regions"]
    lines = [
        "# 原画研究", "",
        f"摆正后原图 {original.width} × {original.height}，研究范围 `{report['frame_xywh']}`，"
        f"分析尺寸 {working.width} × {working.height}。范围均按原图左上角的 x、y、宽、高记录。",
        f"原件 SHA-256 `{source['sha256']}`，参数和定位见 [manifest.json](manifest.json)。", "",
        "![原画与八种观察视图](overview.png)", "",
        "## 回到原色核对", "",
        "橙和青在边缘对照中分别表示色度与明度，在尺度对照中分别表示细与宽。"
        "区域仅提示值得回看的差异，方向无正反，分区不代表物体或图层。", "",
    ]
    if regions:
        locations(working, regions).save(folder / "composition/locations.png")
        (folder / "composition/regions").mkdir()
        lines += ["![区域定位](composition/locations.png)", "",
                  "点区域编号查看摆正后的原尺寸局部。对照表会缩放，细线以原尺寸为准。", ""]
        for i in range(0, len(regions), 6):
            items = regions[i:i+6]
            name = f"composition/details-{i//6+1:02d}.png"
            sheet(original, views, items).save(folder / name)
            lines += [f"![同一位置的原色与分析图]({name})", ""]
            for item in items:
                item["detail"] = f"composition/regions/{item['id']}.png"
                original.crop(check_box(original, item["xywh"])).save(folder / item["detail"])
                lines.append(f"- [{item['id']}]({item['detail']}) `{item['xywh']}` {CUES[item['cue']][1]}")
            lines.append("")
    else:
        lines += ["本次没有列出局部。仍可自选位置回看原图。", ""]
    lines += ["## 分项查看", ""]
    for key in views:
        title, note = VIEWS[key]
        lines.append(f"- [{title}]({key}.png)　{note}")
    lines += ["", "这些视图仅供研究。改变画法的判断和反证另记在作品的 study.md。", ""]
    (folder / "index.md").write_text("\n".join(lines), encoding="utf-8")
