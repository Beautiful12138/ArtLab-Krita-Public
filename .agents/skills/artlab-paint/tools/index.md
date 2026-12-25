# ArtLab 工具索引

根据发布接口生成。工具参数以本次连接提供的声明为准。前台列的「支持」表示接受绑定，具体操作仍受文档、图层和停笔状态约束。
在 CLI 中运行 `artlab-krita 子命令 --help` 可查参数。

## 日常绘画（61 项）

| MCP | CLI | 前台 | 用途 |
| --- | --- | --- | --- |
| `krita_brush_preview` | `brush-preview` | 支持 | Preview a swatch or a detached proof with points, crop_rect and target_layer (binding + target_uuid in foreground). With binding omit output_path and stop on pause. Bezier and variants require a proof. |
| `krita_brush_save_preset` | `brush-save` | — | Clone and save a custom brush preset (.kpp) with structured parameter overrides. |
| `krita_call_log` | `call-log` | 支持 | Log one MCP canvas. Start mode=full to keep separate PNGs, proofs and explicit notes. Read JSONL by path. |
| `krita_canvas_histogram` | `canvas-histogram` | 支持 | Read a canvas or layer histogram in canvas pixels. |
| `krita_doc_close` | `doc-close` | — | Close the active document. |
| `krita_doc_create` | `doc-create` | — | Paint requires width and height. True pixel accepts grid dimensions or canvas dimensions divisible by pixel_scale. |
| `krita_doc_info` | `doc-info` | 支持 | Read the document, brush, layers and pixel palette. |
| `krita_doc_open` | `doc-open` | — | Open a KRA or PNG. Annotated KRA restores its grid. An explicit true_pixel import requires uniform blocks and binary alpha. Restore an .artlab step into a new unsaved document using history_step (0 for the initial state). Use history_allow_incomplete only for committed steps of live or interrupted v7 archives. With a KRA, continue_history selects the matching sealed v7 .artlab to append a session. Omit mode and pixel options when restoring. Review the KRA manually if document.load_warning is true. |
| `krita_doc_save` | `doc-save` | 支持 | Save KRA. Foreground uses a new path, update_current with backup, or copy_only for a detached KRA/PNG. |
| `krita_export` | `export` | 支持 | Non-destructively export the merged canvas, one layer, or a layer subset to PNG or a full copy to KRA. |
| `krita_feedback_details` | — | — | Read original observation metadata by detail_id on this MCP connection. No canvas access or redraw. |
| `krita_focus_canvas` | `focus` | 支持 | Set 1-4 regions on a paint document. Look, rebase or clear by focus_id. Compare whole and local views. |
| `krita_foreground` | `foreground` | 支持 | Use start to launch the GUI if absent. List, open, create or attach a view. Use binding to edit, pause or detach. Reconnect a lost client. Read artist feedback with notes, acknowledge with note_done and note_id. On open, continue_history appends only to a sealed v7 history matching the saved KRA. Resume a paused view only after explicit handback, then recheck edits. |
| `krita_get_brush` | `brush-get` | 支持 | Read the effective brush preset and structured settings. |
| `krita_history_branch` | `history-branch` | — | Create forks from .artlab path + history_step + new directory (default). For other actions path is the fork directory. List candidates, register a saved kra for candidate A-F with optional sealed history, compare saved candidates (first is baseline, default start and all), or select a candidate with the returned review_id to publish a new layered master. Never switches an open document. |
| `krita_history_inspect` | `history-inspect` | — | List .artlab steps, filter by exact part or mark_id, render history_step privately or sample pressure at stroke_step. Use versions=true to list v7 sessions and saved KRA hashes, or stroke_step for a stored brush recipe. Incomplete v7 supports committed steps only. |
| `krita_launch` | `launch` | — | Start or attach to an isolated Krita session. Keep its session_id for subsequent calls. |
| `krita_layer_blend_modes` | `layer-blend-modes` | 支持 | List blend mode IDs supported by the current paint document. |
| `krita_layer_clip` | `layer-clip` | 支持 | Group the target with a new paint layer inheriting its alpha. Use distinct names. Use name offscreen or binding + target_uuid. |
| `krita_layer_contribution` | `layer-contribution` | 支持 | Compare the composite with and without one uniquely named paint layer on a private copy. Set include_details for unabridged metadata. |
| `krita_layer_create` | `layer-create` | 支持 | Insert and select a uniquely named layer. Inside a foreground group, pass its reference_uuid. |
| `krita_layer_delete` | `layer-delete` | 支持 | Delete a layer while retaining at least one paint layer. Use name offscreen or binding + target_uuid. |
| `krita_layer_duplicate` | `layer-duplicate` | 支持 | Duplicate a layer right above itself in one undo step. Use name offscreen or binding + target_uuid. |
| `krita_layer_fill` | `layer-fill` | 支持 | Fill current selection or a closed lasso (points) clipped to it if active. Use name offscreen or binding + target_uuid. Optional part names a component in active history (history_marks). |
| `krita_layer_filter` | `layer-filter` | 支持 | Apply a paint layer filter in one undo step. Only supply parameters for the selected effect. Use name offscreen or binding + target_uuid. |
| `krita_layer_filter_mask` | `layer-filter-mask` | 支持 | Create a filter mask with mask_name, scope and effect. Use mask_uuid for other actions. Use name offscreen or binding + target_uuid. |
| `krita_layer_filter_preview` | `layer-filter-preview` | 支持 | Preview a paint layer filter as a composite PNG without changing the document. Only supply parameters for the selected effect. Use name offscreen or binding + target_uuid. |
| `krita_layer_import_image` | `layer-import` | — | Import an external image file as a new paint layer with optional placement, scaling and opacity. |
| `krita_layer_list` | `layers` | 支持 | List layers from top to bottom. |
| `krita_layer_mask` | `layer-mask` | 支持 | Create/replace transparency from selection. Use mask_uuid after creation. Paint with points, size, value (0 hide, 255 reveal). Use name offscreen or binding + target_uuid. |
| `krita_layer_merge_down` | `layer-merge-down` | 支持 | Merge into the paint layer directly below in one undo step. Use name offscreen or binding + target_uuid. With binding, also supply reference_uuid for the lower layer. |
| `krita_layer_reorder` | `layer-reorder` | 支持 | Move a layer. Relative moves need reference_layer or foreground reference_uuid. Use name offscreen or binding + target_uuid. |
| `krita_layer_select` | `layer-select` | 支持 | Select a layer. Use name offscreen or binding + target_uuid. |
| `krita_layer_transform` | `layer-transform` | 支持 | Scale, rotate clockwise, then translate. Or map to convex corners clockwise from top left. Warp via mesh or pushes with new_name and group_name (source_uuid + previous_uuid on update). Use name offscreen or binding + target_uuid. |
| `krita_layer_update` | `layer-update` | 支持 | Update layer properties in one undo step. Use name offscreen or binding + target_uuid. |
| `krita_list_presets` | `presets` | 支持 | Search installed brush presets by name and paint engine. |
| `krita_observe_canvas` | `observe` | 支持 | Read the projection, one layer, or a layer subset as PNG. Supports crop_rect, view_scale, show_grid and show_rulers in paint and true_pixel modes; crop_grid_rect requires true_pixel. out_image writes a new PNG. |
| `krita_paint_sequence` | `paint-sequence` | 支持 | Run up to 128 edits per binding or session_id. Target created (new name), target_uuid or offscreen target_layer. First review stops execution and discards the tail. Earlier edits persist on failure. Paint and fill accept part. |
| `krita_ping` | `ping` | — | Read instance identity, readiness and active document mode. |
| `krita_redo` | `redo` | 支持 | Redo up to the requested number of commands. With binding, redo one step per call. |
| `krita_review_canvas` | `review` | 支持 | Compare a same-size PNG/JPEG with a live canvas or current_path. Add previous_path or live compare_to. Each live layer_views entry requires layers or temporary overrides. impact shows the difference from current. MCP defaults to visual. Choose analysis for metrics with PNG, summary for data only. sections measure edge positions along canvas lines. Set include_details for unabridged metadata. |
| `krita_sample_color` | `color-sample` | 支持 | Supply x/y or gx/gy. Supply layer_name when source is layer. Supports circular neighborhood radius averaging and foreground blend. |
| `krita_selection_adjust` | `selection-adjust` | 支持 | Grow or shrink the current selection in canvas pixels. |
| `krita_selection_alpha` | `selection-alpha` | 支持 | Select raw static paint alpha inside the canvas, ignoring layer opacity and masks. Use name offscreen or binding + target_uuid. |
| `krita_selection_clear` | `selection-clear` | 支持 | Remove the global paint selection. Undoable when active. |
| `krita_selection_feather` | `selection-feather` | 支持 | Soften the active global selection with a radius in canvas pixels. |
| `krita_selection_info` | `selection-info` | 支持 | Read global selection status, exact bounds and optional coverage samples at integer canvas pixels. |
| `krita_selection_invert` | `selection-invert` | 支持 | Invert the active global selection within the canvas. |
| `krita_selection_polygon` | `selection-polygon` | 支持 | Closed lasso. Bezier: start then control/control/end triples. Magnetic snaps to this canvas only. |
| `krita_selection_preview` | `selection-preview` | 支持 | Show current selection or proposed lasso (points) without editing. Default overlay. |
| `krita_selection_rectangle` | `selection-rectangle` | 支持 | Select an in-bounds pixel rectangle, feathering before combination. |
| `krita_selection_store` | `selection-store` | 支持 | Save or restore a named inactive selection mask under a layer. Use name offscreen or binding + target_uuid. |
| `krita_set_brush` | `brush-set` | — | Select a preset and set standard or structured deep brush properties. |
| `krita_set_color` | `color-set` | — | Set foreground or a palette slot, background, or both foreground and background. |
| `krita_set_preview_visible` | `preview` | — | Show or hide the native read-only preview of this session. |
| `krita_set_project` | `set-project` | — | Identify the project associated with this session. |
| `krita_shutdown` | `shutdown` | — | Shut down Krita and wait for its process to exit. |
| `krita_stroke` | `stroke` | 支持 | Draw a pressure stroke. Foreground needs binding + target_uuid. Optional feedback measures actual paint and visible changes with engine_stroke. Optional part names a component in active history (history_marks). |
| `krita_stroke_batch` | `stroke-batch` | 支持 | Draw on target_layer or binding + target_uuid. Review with study, auto_review or focus_id. Interrupted batches can leave marks. Per-stroke part overrides the batch default. Optional part names a component in active history (history_marks). |
| `krita_study_canvas` | `study` | 支持 | Inspect absolute crops. Current views can show a layers subset (including hidden layers) or preview overrides on the full stack. Each override needs a unique layer_name and at least one property. Use remember then compare_to for before/difference views. out_image writes a new PNG. Use summary for IDs or changes without PNG. |
| `krita_undo` | `undo` | 支持 | Undo up to the requested number of commands. With binding, undo one step per call. |

## 像素画扩展（5 项）

| MCP | CLI | 前台 | 用途 |
| --- | --- | --- | --- |
| `krita_pixel_fill` | `pixel-fill` | — | Fill connected or all matching cells using a layer or merged sample. |
| `krita_pixel_line` | `pixel-line` | — | Draw an integer line between logical grid coordinates. |
| `krita_pixel_palette` | `pixel-palette` | — | Get the palette, add a color, set an index and color, or remove an unused index. Indexed recoloring is one undo step. |
| `krita_pixel_rect` | `pixel-rect` | — | Draw a filled or outlined logical rectangle. |
| `krita_pixel_stroke` | `pixel-stroke` | — | Draw a discrete path in logical grid cells. |

## 录制、回放与视频扩展（6 项）

| MCP | CLI | 前台 | 用途 |
| --- | --- | --- | --- |
| `krita_inspect_process` | `inspect-process` | — | Inspect live or completed recording operations and optionally reconstruct canvas state at an operation index. |
| `krita_record_start` | `record-start` | — | Arm recording or capture the current document baseline. |
| `krita_record_status` | `record-status` | — | Read recorder state, dimensions, counts and bytes. |
| `krita_record_stop` | `record-stop` | — | Flush and seal the current recording bundle. |
| `krita_session_replay` | `session-replay` | — | Replay historical drawing calls in a private offscreen instance. |
| `krita_video_export` | `video-export` | — | Encode a recording directory or sealed .artlab file to MP4. History only: inclusive steps, approximate path reveal (substrokes), auto or offscreen native renderer. Use a new output for history. |

## 命令行专用

用法见[文件与批处理](../references/batch.md)和[创作存档](../references/archive.md)。

- `archive` Search or export a work's local drawing history, proofs and publication materials.
- `paint` Execute an ordered JSON painting file with per-stroke stop checks.
- `history-analyze` Summarize committed steps, brushes and layers in a .artlab file.
- `history-export` Render selected history steps in a private instance.
- `export-batch` Export layers or the composite at one or more sizes.
- `doctor` Check the local installation and available instances without opening a canvas.
