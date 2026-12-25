# 前台临摹与独立试笔

以下示例仅使用 MCP。替换示例中的路径、图层和标识符，逐条检查返回值。用户只要求观察时跳过写入。主窗口绘画与独立离屏二选一。

## 从参考图新建临摹稿

核对参考图的实际像素尺寸和方向。假设原图为 1500 × 1500，先用 `krita_foreground` 的 `list` 确认目标窗口，在该窗口用 `new` 新建同尺寸空白画布。工作文件另存为新 KRA。核对时序后在同一连接开启[调用记录](../references/history.md)，再开始起稿。

原图路径只交给[只读对照](../references/review.md)。以脸部为例，先比脸形和眼鼻位置，隐去辅助层后再比眼睑线条与发束遮挡。修正后回到整图，核对视线和表情。画师要求停在某个阶段时，不继续深入。

## 修改当前画布

1. `krita_foreground` 传 `{"action":"list"}`。根据用户所指窗口与视图，传 `{"action":"attach","run_id":"实例标识","view_id":"选中视图标识"}`。要在已打开的主窗口里新建画布，可用 `action=new`、`run_id`、`width`、`height` 和对应 `window_id`。
2. 保留返回的 `binding`。后续每步附上它。用 `krita_doc_info`、`krita_layer_list`、`krita_selection_info` 和 `krita_study_canvas` 查看画布与时序。`remember=true` 返回 `reference_id`。
3. `krita_layer_create` 传 `name` 和 `placement=top`，或根据画面确定层级。将返回的 `layer.uuid` 作为 `krita_stroke_batch` 的 `target_uuid`。例子中的点是原画布像素，需根据实际区域调整。

```json
{
  "binding": "本次绑定",
  "target_uuid": "刚创建的颜料层 UUID",
  "strokes": [
    {"size": 12, "color": "#245464", "points": [{"x": 51, "y": 72}, {"x": 95, "y": 86}]}
  ],
  "study": {
    "compare_to": "先前的 reference_id",
    "views": [{"source": "before"}, {}, {"source": "difference", "focus_changes": true}]
  }
}
```

4. 观看返回图，核查变化范围。用 `krita_doc_save` 传新 KRA 路径保存当前标签，续存自己的工作稿时按[草稿与工程](../references/session.md#草稿与工程)核对并传 `update_current=true`。用 `krita_export` 导出新 PNG。正常完成并验证后用 `krita_foreground` 的 `detach`。停笔或失效时跳过这一切，遵循[交接规则](../references/session.md#停笔与交还)。

## 只调整选中区域的光影

保留画师原选区。用 `krita_selection_info` 确认选区有效。先在颜料层用 `krita_layer_filter_preview` 预览 `scope=selection`、`effect=levels`、`gamma=1.15`。如需保留原始笔迹，用 `krita_layer_filter_mask` 传同一目标、范围和效果参数，并加 `action=create`、`mask_name`。后续传 `action=update`、返回的 `mask_uuid` 和新的完整效果参数。更新保留原范围，不再传 `scope` 或 `mask_name`。用 `action=visibility`、`mask_uuid` 和 `visible` 对照显隐。每一步前台传父层 `target_uuid` 与 `binding`，离屏传父层 `name` 与 `session_id`。

## 独立离屏试笔

调用 `krita_launch` 创建独立会话。确认 `launched` 和实例身份，后续带返回的 `session_id`。调用 `krita_doc_create` 传 `width=320`、`height=200`，确认 `document.history.enabled` 后用 `krita_layer_create` 建立 `Ink` 颜料层。用 `krita_stroke_batch` 传 `target_layer=Ink` 和 [示例文件](ink.json) 中的 `strokes` 数组，附 `study={}` 即可查看结果。不传 `binding` 或 `target_uuid`。用 `krita_doc_save`、`krita_export` 分别保存新文件，成功时才关闭自己的会话。用 [时序检索](../references/history.md) 查看档案。
