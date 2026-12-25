# 全幅观察和记录

随 Skill 复制整个目录。离线工具只需 Python 3.11+、Pillow 10.1+ 和 ImageCms。命令从 Skill 目录运行，替换大写路径。脚本以 JSON 返回结果。可以只用目视方法，不需要连接 Krita。只读讨论不运行写文件的命令。

## 准备原图

```text
python -IB scripts/study.py scan SOURCE --project WORK
python -IB scripts/study.py scan SOURCE --project WORK --grid 4 3 --margin 0.18
```

任选一种。SOURCE 为单帧 8 位 JPEG 或 PNG。WORK 指已有作品根目录。每次在其 `analysis/` 下新建 `study-…`，返回的 `folder` 就是下文 RUN。自动按原像素每边约 1024 分区，也可指定列数、行数。每区向四边各扩自身宽高的 12%，可指定 0 到 1。坐标按 EXIF 摆正后的原图，左上角为零，顺序为 x、y、宽、高，右和下边界不含。透明底按白色查看。

- 先看 `whole.png` 的整幅原色，再按 `map.png` 和 `index.md` 的区号打开图。A1 是首行首列，A2 在其右，B1 在其下。每区 `core` 用于定位，`view` 带相邻区域。扩边像素不重复计入其他区的已看范围。
- `tiles/A1.png` 是带邻域的原尺寸原色视图。`tiles/A1-study.png` 将原色、提亮、灰度、局部反差排在一起。提亮曲线全图相同，局部灰度拉伸仅适合辨形。细线、失焦暗形和起疑的接缝回原尺寸看。换区重看同一形时，先从两边寻找它的连续走向。
- 每次只打开能实际看完的一小组。看完立刻写入 RUN 的 `review.json`，不动 `manifest.json`。生成视图或在定位图上扫过不等于已经观察。`audit` 只能检查笔记，不能证明观察者看过图。

## 记录看见的内容

使用 UTF-8 JSON，保留 `manifest_sha256` 和所有原始区号。`whole` 写全图关系。`tiles` 里空字符串表示没看，非空写可回查的画面事实，包括有意义的空白。不要批量填“已看”。存疑的形写入 `objects`。如下是一项对象的示例，放入 `objects`，编号和内容随图更换。

```json
{
  "P1": {
    "name": "水面与桥下倒影",
    "box": [580, 430, 660, 290],
    "evidence": "桥脚下的竖形被横向波纹切断，水线往右仍连通。",
    "confidence": "likely",
    "check": "查看另一座桥墩下是否也有反向延续，排除岸边立柱。",
    "plan": "先连通水面，分开处理桥脚与倒影，合看时检查横纹能否切断竖形。"
  }
}
```

- 编号用大写英文字母开头，后续可用大写字母、数字、连字符和下划线。框可以跨格，按一个完整形或一组关系选取。脚本会查出涉及的所有分区并整框外扩取景。
- `confidence` 为 `clear` 可辨、`likely` 倾向或 `open` 存疑，后两者写 `check`。随新证据修订。即使形清楚，也允许身份未知。`plan` 是准备怎样画或检验。
- 有实际图层再给对象增加 `"layers": ["桥与河岸", "水纹"]`，逐字使用层名。多个对象可共用图层。提供已存 KRA 时统计同名数量，0 或重名需重新核对。层名不能证明该层画了什么，必要时在有权观察时看实际显隐结果。

## 查漏与接续

```text
python -IB scripts/study.py audit SOURCE RUN
python -IB scripts/study.py audit SOURCE RUN --report
python -IB scripts/study.py audit SOURCE RUN --draft DRAFT --report
```

不带 `--report` 只读。检查来源与网格、全图笔记、未看分区、待辨对象、未安排画法、尚无图层及各项复核状态。无对象时清单仍为空，不能据此断言没有遗漏。原图换版后重新扫描，保留旧记录。换电脑可以移动整个工程，使用新路径。`missing_views` 列出缺少的取景文件，已有笔记仍保留。找回缺失文件或另建一轮观察后再核对。

加 `--report` 在 RUN 内另建 `report-…`，打开其中的 `index.md`。看覆盖图和每个对象跨区联看的原色与增强面板。报告保留当时的记录快照，后续始终编辑 RUN 根下的 `review.json`。在作品 `study.md` 内记下有效轮次、关键编号和仍需辨认之处。

DRAFT 可用同取景同尺寸的 JPEG、PNG 或已存 KRA。KRA 读取保存时的合成图和图层名。先确认构图与方向，未保存的改动需看实际画布。看 `whole-pair.png` 和逐项的 `compare-编号.png`。左原画、右本版，上排原色，下排用同一曲线提亮。面板长边最多 950 像素，精细处再看原尺寸。看过本版的某一项后，在该对象内增加 `review`，将下例的指纹替换为这次返回的 `draft_sha256`。

```json
{
  "review": {
    "sha256": "填入本次核对稿本的64位小写指纹",
    "status": "partial",
    "note": "桥脚位置正确，水面横纹被盖住，倒影读成了实柱。"
  }
}
```

`present` 保留、`partial` 弱化或不完整、`missing` 遗漏、`intentional` 有意省略，均写明依据。没对照不写 `review`。再次运行核对，未提供稿本时旧结论列为 `unverified`，文件指纹变化时列为 `stale`。逐项重看后更新，勿批量替换旧指纹。已核对的结论仅适用于同一对象与取景，改变对象范围或推翻原判断时撤下该项旧结论。
