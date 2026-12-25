# 局部观察与落笔反馈

先看原图和画稿，选清楚最想确认的关系。下例是参数片段，坐标、图层名和阈值仅作示意。实时请求仍须带当前 `binding` 或 `session_id`。所有位置均按原画布像素填写，不用拼图上的位置。接管后只观察，绑定失效时按[交接规则](session.md)处理。

## 同时看改动处和希望保留的地方

当两处相隔很远，或者一处细节需要跨多批保持，调用 `krita_focus_canvas`。例如想检查轮廓有没有碰到旁边的高光，同时保留另一端的收笔。

```json
{"action":"set","regions":[{"x":80,"y":40,"width":72,"height":56},{"x":320,"y":200,"width":64,"height":96}]}
```

- 用返回的 `focus_id` 请求 `action=look`。看整图，再看每处的基准、当前和差异。`panels[].region` 从 0 开始。差异图只用来指路。想先问哪里有变，可传 `summary_only=true`。
- 单层 `krita_stroke_batch` 顶层也可传 `focus_id`，与 `auto_review`、`study` 三选一。它对比的是设定时刻。想只看刚才一批的变化，可改用 `auto_review`。
- 认可新状态后再用 `rebase`，这次仍返回与旧基准的比较，下次用新标识。`clear` 释放。重新设置、画布变化或交接可能使标识失效。先检查当前画面再重设。不能用 `reference_id` 代替。

## 核对一条窄缝或一条边

在 `krita_review_canvas` 的原图对照中增加 `sections`。选一条短线尽量垂直穿过想看的边界，起点和终点都放在比较区域内。若还要看修改前的画面，另传同区域的 `compare_to` 或 `previous_path`。

```json
{"crop_rect":{"x":80,"y":40,"width":72,"height":56},"sections":[{"start":{"x":90,"y":52},"end":{"x":114,"y":63},"channel":"luma","levels":[128]}]}
```

先看原图的明暗顺序，再核对 `sections[].levels[]` 中原图、前版和现稿的 `edge_count`。简版单边看 `offset_px` 与 `direction`，双边看 `width_px` 与 `side`。需要逐条比较 `edges`、`runs` 或软边宽度时[取回明细](review.md#取回同一次观察的明细)。`vs_reference` 和 `vs_before` 的正偏移表示朝截线终点移动。出现 `lost`、`ambiguous` 或候选太多时，回看原色局部，可换方向、缩短截线或选更能分开两侧的通道。斜切会让宽度变大。数值相近仍可能是不同的轮廓。

## 画上去了，为何看不到

先核对目标层、选区和可见性。需要区分遮挡和蒙版时，用 `krita_layer_contribution`。

```json
{"layer_name":"底色","crop_rect":{"x":80,"y":40,"width":72,"height":56},"samples":[{"x":96,"y":56},{"x":105,"y":60}]}
```

依次看合成图、目标层自身投影、排除该层的合成图和差异图。要查具体是哪一层遮住目标，直接传 `include_details=true` 或[取回明细](review.md#取回同一次观察的明细)，将 `samples[].stack` 与 `stack` 对照。`stack_count` 只统计列出的附近图层，留意 `stack_truncated`。检查采样点的原始透明度、蒙版后透明度、上层覆盖和选区。原始颜料还在、投影也在、排除目标却没有变化时，可能有前层遮盖，也可能与底色相同。换邻近点交叉检查，避免反复加深。图层对照会建立临时副本，复杂工程优先用[联合观察](review.md#联合观察)缩小问题范围。

## 下一笔是否要调整

在 `krita_stroke` 或批次、组合绘画中需要检查的单个笔触内加 `"feedback":true`。查看 `impact.target` 和 `impact.visible`，批次按 `impacts[].stroke_index` 找回相应笔，组合绘画和 CLI 绘画文件另看 `operation_index`。`sections.middle.width_px` 是路径中点处连续变化的宽度，会受旧色和选区影响。点按没有方向，宽度可以为空。

若测量窗触边、细节未显现或反馈不可用，先看实际画稿。`hidden_pixels` 仅说明目标变化没有体现在同处的合成图。笔后观测失败时笔迹可能已经提交。需要逐笔判断的地方拆成单笔或短批，读完反馈再决定，禁止整批重放。
