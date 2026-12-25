# 观察与局部复查

按当前工具声明传参，实时请求带已核对的 `binding` 或 `session_id`。只看一张合成图、单层或网格可用 `krita_observe_canvas`。需要原图对照用 `krita_review_canvas`。同一画布的多视图、短期留帧用 `krita_study_canvas`。

相邻轮廓容易混淆时，先看同坐标原色局部。需要跨几批盯住一处、验证薄边、核对遮挡或确定上一笔实际落在哪里，见[局部观察与落笔反馈](perception.md)。

## 先看图，按需取数据

原图对照、多视图、附观察的 `krita_stroke_batch` 和含 `review` 的 `krita_paint_sequence` 支持在请求**顶层**传 `response_mode`。有观察点的组合操作即使只取摘要也会停下。

| 模式 | 何时选用 |
| --- | --- |
| `visual`（MCP 默认） | 看 PNG 和必要的定位信息。判断轮廓、遮挡、色彩和笔触时优先用它 |
| `analysis` | 看同一画面与完整元数据。原图对照另有颜色、明度、边缘和局部差异统计 |
| `summary` | 不返回图片。记住一帧、找变化范围或查原图对照数据。省略 `out_image`、`panels`、`layer_views` |

需要本地文件且工具提供 `out_image` 时，指定新 PNG 路径，再用能访问它的工具看图。旧版支持 `summary_only=true` 时可用它取摘要，不与 `response_mode` 混传。CLI 对应 `--response-mode`，默认 `analysis`。

### 从拼图找到画布位置

`panels` 中的 `rect` 是格子在拼图中的位置，`area` 是画布原坐标。视觉模式下，格子没有 `area` 时沿用顶层 `area`。从格内横坐标 `i=x-rect.x` 出发，镜像格先取 `i=rect.width-1-i`，对应画布像素为 `area.x+floor((i+0.5)*area.width/rect.width)`。纵坐标同理，无需镜像。缩略图定位后再看原尺寸裁片。

## 什么时候看

确认原图画幅和方向。可用独立脚本全图扫描、批量测量和寻找遗漏。在[同尺寸、同构图的临摹](#同尺寸同构图的临摹)中用原图作基准，修改前的现稿用于判断改动得失。研究报告若有原图坐标，先核对原件版本、方向、裁切和缩放，再取同位置观察。旋转图、假色图或缩略图不得直接作原色差异基准。

| 想判断的问题 | 优先看的证据 |
| --- | --- |
| 起稿和结构能否对齐 | 对照大形、关键转折和负形。先单看被挡住的结构，再叠看轮廓，隐藏辅助层检查视角与遮挡 |
| 整体结构是否成立 | 全图、小尺寸明暗或镜像。缩小后看不清主体时先处理大关系 |
| 改动是否只影响了预期部位 | 批次前后的变化框和差异图，带上相邻轮廓，再看整体 |
| 精修是否值得保留 | 将修改前后放到同一尺度，检查目标部位和原本满意的部位。加入同坐标原图，比较线条轻重、明暗边界和纹理方向 |
| 快收笔时还有什么遗漏 | 看最终合成图，回看焦点和易受牵连的相邻区域。确认导出效果与保留的版本 |

批次按需要判断的变化拆分。尚未确认的轮廓先试一小段。重复笔触可适当合并。别等所有小区域都画完才做第一次对照。

## 查看现稿与前后变化

一次 `krita_study_canvas` 同时看整体、邻近关系和细节。例中裁片仅示范绝对坐标，按实际尺寸换算。

```json
{
  "max_side": 420, "columns": 2,
  "views": [
    {}, {"mode": "values", "mirror": true},
    {"crop_rect": {"x": 680, "y": 240, "width": 500, "height": 400}},
    {"crop_rect": {"x": 840, "y": 350, "width": 205, "height": 145}, "view_scale": 2}
  ]
}
```

- 一小批试画在 `krita_stroke_batch` 顶层加 `"auto_review":true`，省去手动取前帧。返回整图、变化局部的修改前、修改后和差异。想改布局时用 `study` 参数代替 `auto_review`。
- 多版试画用 `krita_study_canvas` 或组合操作中的 `review`。例如 `{"views":[{},{"layers":["底稿","试画甲"]},{"layers":["底稿","试画乙"]}]}`，依次看实际画面和两种组合。可在顶层加同一 `crop_rect`。每格按图层栈顺序合成指定的唯一名称，包括隐藏层，不切换画布显隐。组合只用于当前视图，不与 `layer_name` 或本格 `focus_changes` 混用。记住的参考帧仍是实际合成图。
- 需要跨批次比较时，试画前用 `krita_study_canvas` 传 `{"remember":true,"response_mode":"summary"}`，保留 `reference_id`。随后传 `compare_to` 和 `views`，例如 `[{},{"source":"before","focus_changes":true},{"focus_changes":true},{"source":"difference","focus_changes":true}]`。只记住局部时另看整图。短期参考会过期，重要节点用分层副本和[时序](history.md)保留。
- 无变化时先核对图层可见性、选区和实际合成效果。带 `compare_to` 时，`changed_bounds` 定位变化范围。要从局部追查影响，留意观察范围外的相邻形体。

## 在画布内看画外小稿

当裁切妨碍判断时，保留原画布尺寸。仅在允许作画且有编辑权时，在独立辅助层等比缩小取景框，给出画的部分留位置。用自绘小稿接出必要结构。只读复查用已有稿件，不能凭有越界的笔触坐标推断已经看过画外内容。

下例假设原画布为 1200 × 1600，缩小后的框左上角为 (100, 200)，宽 600、高 800。替换为真实层名和位置，用 `krita_study_canvas` 在同次观察里看完整推演与框内裁切。每格单独取景，勿加顶层裁切。

```json
{
  "max_side": 640, "columns": 2,
  "views": [
    {"layers":["纸","结构小稿","小取景框"]},
    {"layers":["纸","结构小稿"],"crop_rect":{"x":100,"y":200,"width":600,"height":800}}
  ]
}
```

核对两处出框方向和框内留白。小框中的位置减去左上角再除以缩放比例，才回到主稿坐标。这里的 (400, 600) 对应原尺寸 (600, 800)。非整数框可以向外取整供观察，保留实际偏移和比例用于换算。图层组合只改变观察结果，返回的拼图不改变画布。

原尺寸稿用单独的结构层。将缩小稿和小框留在隐藏层，核对实际合成后，再用[联合观察](#联合观察)比较原图、原尺寸结构与正稿。禁止把小框裁片当成对齐的整幅参考。只读时若现场小稿可见，用[临时预览](#临时预览图层属性)或已有阶段图，不改现场显隐。

## 同尺寸、同构图的临摹

用 `krita_review_canvas` 看已对齐的原图和当前合成图。参考路径位于运行工具的主机，图像不会导入作品。MCP 默认按原图、现稿并排，有前版时放在两者中间。明确指定 `panels` 可换布局。局部先选能看到邻近标志点的范围，再缩小区域检查内部颜色。

```json
{
  "reference_path":"D:/Art/reference.jpg", "response_mode":"analysis",
  "crop_rect":{"x":840,"y":350,"width":260,"height":160},
  "panels":["reference","current","edges","heatmap"]
}
```

轮廓图中青色表示参考，红色表示当前，重合处偏灰白。边缘错位时先看形状，两边同一坐标可能落在不同的物体上。颜色在同一材质内部取小块，看 `median_rgb`、`luma_delta` 和原色图。热力图中噪点、压缩和有意变化也会发亮。

### 取回同一次观察的明细

图层贡献和带截线的原图复查可能返回 `detail_id`。在同一 MCP 连接中调用 `krita_feedback_details`，只传 `detail_id`，可读取当时完整的文字数据。原图面板仍在上一次返回中。改画或换稿后取回的仍是旧观察，落笔前另看当前画布。不要重画一笔来补查数据。

需要直接看到逐层数据或全部候选边时，若工具声明支持，观察时传 `include_details=true`。复查的 `response_mode=analysis` 也保留完整分析。没有 ID 时按原字段读取。连接关闭后 ID 失效。

### 看清大片明暗

在 `panels` 支持 `*_squint` 时，下例第一排是原图与现稿，第二排是相同区域的柔化灰度。用来检查细线和颗粒减弱后能否看清主要明暗交界。判断细缝、彩色边缘和线条断点仍看第一排。旧连接只传前两项。

```json
{
  "reference_path":"D:/Art/reference.jpg",
  "crop_rect":{"x":960,"y":155,"width":399,"height":568},
  "panels":["reference","current","reference_squint","current_squint"]
}
```

有前稿时用 `["reference","previous","current","reference_squint","previous_squint","current_squint"]`。同一裁片的柔化半径随原尺寸长边变化，面板的 `blur_radius` 以画布像素计。改变 `max_side` 只改变显示尺寸。分析模式仍按原色图统计。

### 比较修改前后

要判断精修得失，加入试画前合成图的 `compare_to`，可用自动复查返回的 `canvas.compare_to`。或用 `previous_path` 指向同尺寸的早期导出图。面板可加 `previous`。传 `current_path` 查看已导出的成图时，省略绑定、会话和 `compare_to`。需要定位时用 `response_mode=summary` 替代 `panels`，分别看 `improved`、`regressed` 的区域，再回到原色裁片确认。误差大小不能判断审美。

一处变好、一处变差时可试调独立图层、蒙版或仅重画受影响的局部。不要因为总误差上升就整批撤销。只有仍有编辑权、能确认最近一步时才撤销。停笔或失去绑定时立即停止写入。

## 联合观察

用 `krita_review_canvas` 传活动画布地址、只读的 `reference_path` 和可选的 `crop_rect`。`layer_views` 追加在普通面板之后。视觉模式默认显示原图、可用的前版和现稿，超出总格数时省略前版。指定 `panels` 可自行取舍。所选图层即使隐藏也会按真实顺序合成，画布显隐保持不动。示例使用三层自绘内容。

```json
{"layer_views":[{"layers":["底色","结构"]},{"layers":["底色","结构","前景"]},{"layers":["前景"],"mode":"alpha"},{"layers":["底色","结构"],"mode":"impact"}]}
```

换成实际的唯一层名。各格沿用同一个时刻和区域。`alpha` 显示组合透明度。`impact` 显示白底上该组合与实际合成的差异。想判断只移去一层的影响，优先用下方的完整合成预览。差异还可能来自混合关系。要看蒙版本身，另用 `krita_layer_mask` 的 `observe`。追加最多四格，总共最多六格。不能与摘要模式或文件现稿合用。

## 临时预览图层属性

要看指定几层，用 `layers`。想保留周围所有层、组和蒙版，只试显隐、不透明度或混合模式，用 `overrides`。先核对工具声明和实例的 `study_overrides` 能力。旧版可用已有阶段图或图层子集辅助判断，精确合成无法验证时说明限制。只读观察不切换现场图层。

在 `krita_study_canvas` 中，下面依次看真实合成、移去前景、只把前景调淡、相同不透明度下换叠色。各格从当前画布独立出发。保留第一格作为对照，必要时在顶层加同一 `crop_rect` 查看交界。

```json
{
  "columns": 2,
  "views": [
    {},
    {"overrides":[{"layer_name":"前景","visible":false}]},
    {"overrides":[{"layer_name":"前景","opacity":0.35,"blend_mode":"normal"}]},
    {"overrides":[{"layer_name":"前景","opacity":0.35,"blend_mode":"multiply"}]}
  ]
}
```

要和原图直接比较，给 `krita_review_canvas` 的实时请求加下面的参数。先看前景自身的覆盖，再分别拿走前景和它的投影。最后一格只显示同时移去两者产生的差异。统计仍对应原图和真实现稿。

```json
{
  "panels":["reference","current"],
  "layer_views":[
    {"layers":["前景"],"mode":"alpha"},
    {"overrides":[{"layer_name":"前景","visible":false}]},
    {"overrides":[{"layer_name":"前景","visible":false},{"layer_name":"投影","visible":false}]},
    {"overrides":[{"layer_name":"前景","visible":false},{"layer_name":"投影","visible":false}],"mode":"impact"}
  ]
}
```

- 换成实际的唯一层名。每格可指定 1 至 64 个静态颜料层或组，每层只列一次。至少给一项属性，`visible` 为布尔值，`opacity` 为 0 到 1 的不透明度，`blend_mode` 用 `krita_layer_blend_modes` 核对。隐藏的父组也要在同格中显出，调高子层不透明度不会打开父组。
- `overrides` 只用于当前合成。不要与同格的 `layers`、`focus_changes`、前帧或差异来源混用，也不要传顶层 `layer_name`。面板间不继承属性。完整副本受图层类型和内存预算限制。
- `remember` 记住真实画面。预览不应用属性，不产生绘画时序步骤。若确实决定采用某个方案，先核对编辑权、当前版本和目标层，另行修改后再看普通合成。
