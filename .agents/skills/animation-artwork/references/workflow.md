# 原生拆件

在 ArtLab · Krita 仓库根目录用 PowerShell 7 运行。脚本通过本仓库的 stdio MCP 操作当前启用的 Krita。脚本仅适用独立离屏副本，画师正在编辑的画布遵循前台协议。输出总是用新目录。指定自己的动画项目位置，勿覆盖原画。要换目录，先修改变量。

```powershell
$py = '.venv/Scripts/python.exe'
$s = '.agents/skills/animation-artwork/scripts'
$project = 'artworks/作品/animation'
$original = 'artworks/作品/main.kra'
& $py -B -X utf8 "$s/artwork.py" $original --out "$project/read-01"
```

查看 `source.png` 和 `inventory.json`。层名按列表原样写，保留空格、编号与大小写。SHA-256 指原始 KRA 或输入 PNG 的文件哈希，与预览 PNG 不同。原稿有重复层名时，请在单独工作副本中先消除歧义。平面图以同尺寸静态 PNG 输入。可单独运行[本地分割](models.md)，无需为已有原生层重新抠图。

## 编写部件清单

在动画项目中建立 UTF-8 的 `parts.json`。示例的层名、坐标和哈希应按本次盘点替换。坐标为原尺寸像素，向右和向下为正。外部路径相对清单所在目录。每个部件的修边层在上，补底层在下。

```json
{
  "sha256": "填写 inventory.json 中的 sha256",
  "overlay": true,
  "parts": [
    {"name":"前发","layers":["发尖亮线","前发颜色"],"move":[0,-18]},
    {"name":"袖结","layers":["两处绳结"],"cuts":[
      {"name":"发结","rect":[100,40,62,50],"move":[12,0]}
    ]},
    {"name":"背景余区","layers":["混合区域"],"patch":"补画/被遮挡的海面.png","cuts":[
      {"name":"翅膀","alpha":"wing/mask-2.png","move":[-24,0]}
    ]}
  ]
}
```

- `layers` 从上到下列出同一段连续的普通、可见、未锁定的顶层颜料层。图层仍在原栈位置。不要把不同深度的片段合并。跨组、剪贴、已有复杂蒙版与特殊混合效果用原生面板单独判断。重组会改变叠色的计算顺序，检查整图差异。原图层未列入时仍留在 KRA，不包含在部件 PSD 中。
- `cuts` 可省略。只在一个颜料层内切出一个或多个独立区域，按从前至后列出。每项选用 `rect`（左、上、宽、高）或 `alpha`（全画幅 RGBA 或 LA PNG，透明度仅 0 和 255）。区域互不重叠。程序给每件加可编辑蒙版，用并集的反选遮住余区。沿原有透明空隙拆开时保留原生半透明度。矩形不可横切画面中的可见笔触。硬选区只作为精修起点。需要透光叠色的物体应先保留原生 Alpha 或另外重建前景与背景。
- `overlay` 可省略。默认导入锁定、隐藏的 35% 对位层，按需打开看轮廓，查看成品前关闭。设为 false 可不建此层。
- `patch` 可省略。只接受画布同尺寸、透明区之外仅含授权补画的 PNG。补在会被露出的下层，例如翅膀移走时缺少海水，将海水补到背景组。若要覆盖已有底色，请在组内单独处理遮挡。用 `move` 指定一次移位的横纵像素数，优先试动画里最危险的位置。
- 全画只有一个背景层的 PNG 可用一项 `parts`，把人物等作为其 `cuts`。余区是未选区域。人物背后没有真实的背景像素，要补齐后再检查。复杂重叠处先分离可见像素，另画延伸部分。不要把同一张完整图复制到每件下面。

```powershell
& $py -B -X utf8 "$s/artwork.py" $original --plan "$project/parts.json" --out "$project/work-01"
```

检查 `animation.kra`、`source.png`、`preview.png`、`reopened.png`、`move-*.png`、`part-*.png` 及 `review.json`。工具在重开后分别试移、撤销并验证复原，试移不回写保存稿。失败目录可能只有中间件，修复原因后选择新目录。原生记录在 `history/`，清单中的路径对应建稿。保留最初的清单和它引用的外部素材，输出中的清单副本只记录配置。

## 在 Krita 精修

以动画副本为准。原稿的隐藏结构不可靠时，区分要保留的边光和会随物体离开的轮廓。查看相邻块的暗部与窄缝。先调透明蒙版，再在补底层延伸被挡住的部件。原稿眼神、嘴角和表情优先保留。分离眉、睫毛、高光时看整张脸，避免只凭单层轮廓判断。

用 [原生套索、蒙版、剪贴和变换](../../artlab-paint/references/editing.md) 辅助着色。对位层用于定位和比色，构造完毕时关闭。色块和笔触分别处理，蒙版上黑色隐藏、白色显示。试移时，`alpha_loss_pixels` 只统计原本更不透明的像素，可能包含合理的外轮廓变化，也无法发现底色实心的残影。静止差异在预乘颜色和透明度上测量。两项都必须回到图像判断。

## 导出与复核

修改过 KRA 后请先保存，再独立导出需要的可见顶层普通组。逐个指定要交付的组，真实栈序优先于参数顺序。组外的全局光效、其他组和未归组层不自动导出。确认 `untouched_layers`、原画光影、组内显隐与完整合成，避免将局部 PSD 当成可直接绑定的整图。有隐藏草稿的组会拒绝重新导出，因为当前原生子集合成可能包含隐藏层。用工作副本把草稿留在导出组外。

导出 PSD 时请先激活带有 Pillow 和 psd-tools 的环境。最后两行仅用于可选的 Zipzi 导入，需要另备 `import_psd.py` 和相应的 `.venv`，并将 `ZIPZI_2D_HOME` 设为它们所在的目录。

```powershell
& $py -B -X utf8 "$s/artwork.py" "$project/work-01/animation.kra" --export-group 前发 --export-group 发结 --out "$project/export-01"
$psd = 'python'  # 使用已安装 Pillow 和 psd-tools 的环境
& $psd -B -X utf8 "$s/psd.py" pack "$project/export-01/review.json" "$project/parts-01.psd"
$z = $env:ZIPZI_2D_HOME
& "$z/.venv/Scripts/python.exe" -B -X utf8 "$z/import_psd.py" "$project/parts-01.psd" "$project/parts-01.zipzi"
```

未改动的构建结果也可从 `work-01/review.json` 直接打包。PSD 每件为一张带透明通道的普通层，写出后逐一校验名称、位置、RGBA 及重复蒙版。保留 KRA 供后续修改。Zipzi 指令仅在委托需要时执行，检查重开后的贴图数和画面。绑定、物理参数与动作要另做。
