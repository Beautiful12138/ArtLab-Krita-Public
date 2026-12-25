# 编辑与参数组合

操作已有图层时，前台用 `binding` 和 `target_uuid`，离屏用 `session_id` 和唯一 `name`。笔迹和[组合绘画](batch.md#组合绘画与观察点)离屏目标改用 `target_layer`。裁片、标尺和镜像只用于观察，落笔前先[换回原画布坐标](review.md#从拼图找到画布位置)。

## 图层与选区

- 用 `krita_layer_create` 在 `placement=top` 新建颜料层，前台后续用 `layer.uuid`。插到组内用 `inside`，指定参照层用前台 `reference_uuid` 或离屏 `reference_layer`。混合模式从 `krita_layer_blend_modes` 取 `id`。前台向下合并还要给下层的 `reference_uuid`。
- MCP 建层、导入、复制、更新、排序、删除或向下合并时默认返回 `layer_count`，能明确定位时还会给出 `layer`。需要同次返回完整图层表时传 `include_layers=true`。另查层级、蒙版 UUID 或原始颜料范围用 `krita_layer_list`。后者的 `paint_bounds` 也计入画布外或隐藏的颜料。
- 只想限制接下来的几笔，用 `krita_selection_polygon` 或 `krita_selection_rectangle`。从自绘静态颜料层取轮廓用 `krita_selection_alpha`，保留软边，忽略显隐、整层不透明度和蒙版。三者都先按 `feather` 羽化，再按 `mode` 组合。默认替换。用 `krita_selection_info` 的 `samples` 查整数坐标处的选中程度。只清除本次建立且已用完的选区。
- 想随底层轮廓变化且允许重组时，用 `krita_layer_clip` 指定不同的 `group_name` 和 `new_name`。底层须正常混合且未继承 Alpha。工具会移动底层到新组，新增继承 Alpha 的颜料层。随后检查图层树和合成图。

## 套索与填色

在普通画布上先查 `krita_selection_info`。选区决定能改动的范围，图层顺序和蒙版决定前后遮挡。先确认要改的对象在哪一层。要保留前层遮挡时，在它下方的目标层工作，完成后看合成图。

1. 用 `krita_selection_preview` 看当前选区。带 `points` 时改为预览拟建范围，默认用粉色标出，可传 `crop_rect` 放大接缝。`view=mask` 中白色全选、黑色保护、灰色部分选中。预览不会改变画布。暂停时也能看。
2. 若要在范围内多次运笔，用相同参数调用 `krita_selection_polygon`。已有选区时先确认能否变更。`mode` 支持 `replace`、`add`、`subtract`、`intersect`，默认替换。边界需要留量时可用 `krita_selection_adjust` 的 `grow` 或 `shrink`，`radius` 为 1 到 128 像素。调整后再看覆盖率。
3. 只需一次填色就用 `krita_layer_fill`，按图层地址传 `color`（如 `#584966`）和可选 `opacity`。省略 `points` 填当前选区。也能直接传套索，已有选区时自动取交集，保留原选区。这种情况预览用 `mode=intersect`，填色时去掉 `mode`。两种范围都没有时会拒绝。
4. 反复用到的范围可用 `krita_selection_store`，传静态颜料层地址、`action=save` 和唯一 `mask_name`。它随分层 KRA 保存。用相同父层和名字传 `action=restore` 会替换当前全局选区。它只存当时的覆盖范围，不会随对象自动移动。

套索 `points` 用原画布坐标，按轮廓顺序给点。`curve` 默认 `polygon` 直线闭合。`freehand` 平滑连接手工采样点。`bezier` 用一个起点，后接每段的两个控制点和终点，未接回起点则直线封口。下面是两段相接的曲线，可放在预览请求里，另加会话或绑定。

```json
{"curve":"bezier","points":[{"x":24,"y":64},{"x":68,"y":22},{"x":112,"y":30},{"x":164,"y":64},{"x":118,"y":51},{"x":72,"y":55},{"x":24,"y":64}]}
```

`curve=magnetic` 适合画稿上已有清晰边缘的地方。沿目标给出大致路径，`snap_radius` 默认 6 像素，可设 1 到 24。多条边紧挨时缩小半径或改用曲线。只在当前作品合成图上吸附，不把参考图放进画布寻边。预览后若合成图有变化，提交前重新核对。

## 在画稿副本试笔

`krita_brush_preview` 默认使用固定色带。要检查细笔和底色、上层遮挡的实际关系，确认程序支持 `canvas_proof`，给一个可见颜料层的 `target_layer` 与 `session_id`，或前台 `target_uuid` 与 `binding`。带上画布坐标的 `points` 和观察区域 `crop_rect`。笔迹受选区限制，裁片只控制观察范围。不要传样张宽高或 `output_path`。

- 想试几种画法时，`variants` 再给一到三组覆盖参数。每组替换同名字段，曲线对象整组替换。第 0 格为基础设置，其余依次排列。画布或目标在试笔中变化时，重新观察后再决定。
- 可在独立空白的 192 × 128 测试工程运行[组合示例](../examples/sequence.json)，随后把[四版试笔](../examples/proof.json)的对象作为参数，补同一个 `session_id`。示例的 `Base` 上方还有另一层笔迹，留意交界处的遮挡。
- 确认所选效果后，拿同样的路径和选中的笔刷参数去画。贝塞尔曲线用 `krita_stroke_batch`，普通单笔给 `krita_stroke` 传 `dispatch_mode=engine_stroke`。预览中擦除用 `eraser=true`，正式笔迹用 `pointer_type=eraser`。正式落笔要重新观察，尤其是带随机纹理的笔刷。试笔不会写入图层、撤销或时序。

## 让线条粗细和浓淡分别变化

支持 `stroke_dynamics` 时，在 `paintbrush` 引擎的非零长度笔迹内传 `dynamics`。每条曲线有 2–32 个等距值。例如 `{"size":[0.1,1,0.15],"opacity":[0.2,1],"flow":[0.4,0.8],"speed":[0.5,2]}` 让笔宽先增后减、颜色逐渐加深。前三项是 0–1 倍率，接管相应通道的压感，不指定的通道保留预设。速度为每毫秒 0.01–20 画布像素，控制事件时间与速度感应。观察笔迹判断预设是否合适。

材质笔刷先只给预设名、颜色和大小。给 `tip_shape`、`ratio` 或 `softness` 可能换掉纹理笔尖。扁笔用 `angle` 定角度，`follow_drawing_angle` 可让笔尖随笔路旋转。`pressure_size` 和 `pressure_opacity` 分别控制压感映射。`colorsmudge` 在同层已有颜料上试，`smudge_mode` 选 `smearing` 或 `dulling`，用 `smudge_length` 调拖曳长度，`color_rate=0` 只混色。

## 调整一条遮挡边

透明蒙版调可见范围。向 `krita_layer_mask` 传父层地址，`action=create` 配 `mask_name`，`replace` 配 `mask_uuid`，两者都复制当前选区，操作后选区仍生效。

确认支持 `mask_paint` 后，在同一父层给 `action=paint`、`mask_uuid`、`points`、`size` 和整数 `value`。0 隐藏，255 显露，128 约显露一半。可加 `opacity`、`flow` 和预设。只读灰度用 `action=observe`，仅传父层地址、蒙版 UUID 和可选的 `crop_rect`、`max_side`。再看父层和实际合成图。停笔后只能观察。

## 局部调色和滤镜

静态 RGBA8 颜料层先用 `krita_layer_filter_preview` 预览。`scope=layer` 忽略选区，`scope=selection` 按选中程度生效。直接用 `krita_layer_filter` 会修改原层。预览和直接应用均可用 `mix` 调强度。

要保留底稿，在颜料层或非穿透组上用 `krita_layer_filter_mask`。仅创建时传 `scope` 和 `mask_name`，调参时传 `mask_uuid` 和完整效果，保留覆盖范围，不传 `mix`。见[局部调整示例](../examples/painting.md#只调整选中区域的光影)。

| `effect` | 只传该效果的参数 |
| --- | --- |
| `curves` | `points` 给归一化的 x、y。x 从 0 到 1 递增，最小间隔 0.00001。可选 `channel` |
| `levels` | 改 `gamma` 或输入输出黑白点，如 `input_black`。同组黑点小于白点。可选 `channel` |
| `hsv` | `hue`、`saturation`、`value` 至少一项非零 |
| `color_balance` | `tone` 和至少一项非零的 `cyan_red`、`magenta_green`、`yellow_blue` |
| `gaussian_blur`、`unsharp` | `radius` 用像素。锐化可调 `strength` 和 `threshold` |
| `dodge`、`burn` | `tone` 和 `exposure` |

## 移动与透视

`krita_layer_transform` 设 `scope=layer` 变换整层或组。设 `scope=selection` 只移动颜料层选中内容，选区和蒙版留在原位。这两种操作会改原像素，需保留时先复制。

- 仿射先按非零 `scale_x`、`scale_y` 缩放，再按 `angle` 顺时针旋转，最后按 `dx`、`dy` 平移。缩放和旋转共用 `pivot`，默认在范围中心。
- 透视单用 `corners`，依次给左上、右上、右下、左下的目标坐标，组成凸四边形。

## 从原层微调造型

确认 `local_warp`。使用无蒙版、普通混合、可编辑的静态 RGBA8 颜料层。需要无全局选区。不擅自清除画师的选区。用 `krita_layer_transform`，指定目标、`scope=layer`、新组名 `group_name`、结果名 `new_name`。不传常规变换参数或插值方式。小幅推动示例为 `"pushes":[{"x":80,"y":51,"dx":0,"dy":7,"radius":22}]`。位移不超过半径的一半。也可以用 `mesh` 按行给至少 3 × 3、最多 81 个矩形网格点 `{x,y,dx,dy}`，外圈位移为零。

再调时以组为目标，去掉 `group_name`，传隐藏原层的 `source_uuid`、当前结果层的 `previous_uuid`、新的结果名和完整参数。查图层列表中结果的 `warp` 取回参数。只显示要替换的旧结果。程序从原层重算，新结果与旧结果各自独立，旧版上的补画不会自动带入。
