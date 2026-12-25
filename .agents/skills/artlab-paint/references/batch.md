# 批量落笔与停看

同一颜料层的 1–128 笔可以放进 `krita_stroke_batch` 的 `strokes`。目标写在顶层，前台给 `binding` 和 `target_uuid`，离屏给 `session_id` 和 `target_layer`。逐笔指定路径与笔刷。要看结果，加 `study` 或 `auto_review=true`，见[观察方式](review.md#查看现稿与前后变化)。

## 组合绘画与观察点

当选区已经明确，后面几步无需再看图就能决定时，把建选区、画几笔、清掉本次选区放在一次 `krita_paint_sequence` 中。若需要先确认底稿或选区覆盖范围，就在那一步停下复查。操作按顺序生效，各自可撤销。旧连接没有组合工具时，先核对原选区，再分次执行并逐项检查结果。

下面在独立的 192 × 128 空白画布上试一笔，检查两端是否被选区截住。先核对没有已有选区。把数组作为 `operations`，同级传 `binding` 或 `session_id`。示例会改动画布，不在正式作品上试跑。

```json
[
  {"op":"create","name":"Ink"},
  {"op":"polygon","points":[{"x":40,"y":32},{"x":164,"y":48},{"x":132,"y":96},{"x":20,"y":80}]},
  {"op":"paint","created":"Ink","strokes":[
    {"preset_name":"b) Basic-5 Size","color":"#245464","size":14,"points":[{"x":8,"y":64},{"x":184,"y":64}]}
  ]},
  {"op":"clear"},
  {"op":"review","study":{"views":[{},{"crop_rect":{"x":116,"y":40,"width":60,"height":56},"view_scale":2}]}}
]
```

成功后应有 `completed=4`、`strokes_completed=1`、`selection_active=false`、`reviewed=true`。两格分别看全图和右端局部。若截断位置不合适，先查画布坐标与原定边界，再决定是改选区还是调整笔路。

- `create` 用唯一 `name` 在根组顶部建颜料层。同批中用 `created` 填该名称，跨批用返回的 `created` 中的 UUID（前台 `target_uuid`）或唯一层名（离屏 `target_layer`）。`update` 可以调整 `visible`、`opacity`、`blend_mode`。在隐藏层落笔前先显示它。
- `alpha` 取自绘颜料层的原始透明度，`rectangle` 给 `rect`，`polygon` 给 `points`。三者都可加 `mode` 和 `feather`。已有选区默认受保护，确认允许改变时才在顶层加 `allow_selection_change=true`。只对本次用完的选区安排 `clear`。
- `polygon` 可传[套索](editing.md#套索与填色)的 `curve`、`antialias`，磁性套索还可带 `snap_radius`。`fill` 使用与 `paint` 相同的目标地址，传 `color` 和可选 `opacity`。默认填当前选区。直接给套索 `points` 时可带 `curve` 和 `feather`，自动受已有选区限制，省略 `mode`。
- `paint` 接受与单层批次相同的 `strokes`。每一笔、每次填色、建层、属性或选区改动各算一次编辑，合计最多 128 次。填色不计入 `strokes_completed`。
- 首个 `review` 结束本次调用。要看局部或合成层，在该项的 `study` 中传观察参数。需要切换反馈时，`response_mode` 放在请求顶层。`remaining` 是未执行的操作项数，后续动作不会排队。看过画面再决定从哪里继续。
- 出错时查 `phase`、从 0 开始的 `operation_index` 与 `stroke_index`、已确认的编辑数与笔数。观察失败时笔迹可能已经生效。仍有编辑权时先查看实际画面和选区，不整批重发。停笔或失去绑定时遵循[交接规则](session.md#停笔与交还)，不补做 `clear`。

要在同一底稿上比较两种方案，可在另一张同尺寸空白画布用[双方案示例](../examples/sequence.json)替换上述数组。它保留共用底稿，把两种试画放在不同图层，分别合成到同一观察板，隐藏的试画层也能参与。看过差异后再决定留哪层。

## 曲线笔路

需要控制起落方向和转弯的长线时，在 `stroke-batch`、组合绘画或 `paint` 文件的单笔内设 `bezier=true`。用自行设计的画布坐标，从起点接两枚控制点和一个端点。延长时再接三点。控制点只填 x、y。力度写在端点，终点的 `dt_ms` 是这一段的总时间。按距离平滑过渡。试着改变控制点离端点的距离，检查转折和收锋。允许 `taper_start`、`taper_end`，不同时开 `smooth`。一条曲线仍是一笔。每笔最多细分到 8192 个采样点。

## 文件与批处理

有终端权限且安装了软件时可用随包 CLI。下文 `$cli` 是软件 `bin/artlab-krita.exe` 的绝对路径，`$id` 是已核对的离屏会话，`$archive` 是已关闭档案。输出路径均选新位置。

调用组合示例时，`$file` 指向操作数组文件，`$png` 指向新的 PNG 路径。长路径也可用 `stroke --points-file`，单层批次用 `stroke-batch --strokes-file`。

```powershell
& $cli paint-sequence --session-id $id --operations-file $file --out-image $png
```

## 执行绘画文件

以 [ink.json](../examples/ink.json) 为例，先在独立的 320 × 200 画布建好名为 `Ink` 的可编辑颜料层。`$file` 指向示例文件。文件只存有序笔迹，每个操作可以选不同的已有图层。离屏用唯一的 `target_layer`。前台另做副本，将每个目标字段换成当前的 `target_uuid`，将命令中的 `--session-id $id` 换成 `--binding $binding`。不要把两个地址一起使用。

```powershell
& $cli paint $file --session-id $id --progress
```

离屏执行要求目标实例报告 `artlab_capabilities.guarded_strokes=true`。预检时确认同一实例、文档和目标图层，切换画布或替换同名层会中断后续写入。标准输出是最终 JSON，进度在标准错误中逐行返回。收到错误时查 `phase`、`completed`、从 0 开始的 `operation_index` 和 `stroke_index`。前面成功的笔迹仍在画面中。不要根据进度猜测断点后自动续跑。停笔或失去绑定时遵循 [交接规则](session.md#停笔与交还)。

## 导出与复查

```powershell
& $cli export-batch $newFolder --session-id $id --layers Ink --sizes 128 256
& $cli history-analyze $archive
& $cli history-export $archive $newThumbs --steps 0,1-3 --max-side 640
```

省略 `--layers` 导出合成图，省略 `--sizes` 保留原尺寸。时序导出按实际档案步号选择，先查末步与已提交状态。核对返回的文件路径和图像，已有同名输出时另选目录。
