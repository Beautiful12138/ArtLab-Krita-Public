# 时序与续画

## 先分清要保留什么

- `.kra` 保存可编辑作品。`.artlab` 记录线性历史，撤销、重做和大幅调整也会向前增加步骤。档案可能包含后来删除的内容。单独分享成图时不要附送完整历史。
- 支持的静态 RGBA8 工程在前台绑定或离屏创建、打开时默认自动建档。通过 `doc-info` 的 `history` 或前台绑定结果核实。`record-start` 是独立的录制功能，无需为时序另开录制。记录关键决策和交接时的档案路径即可，不必手抄每一笔。
- 未启用时看 `reason` 或 `error`，核对实际版本、画布模式、图层类型和 `ARTLAB_TILE_HISTORY_DIR`。遇到写入错误，保留画布，仍有合法编辑权时优先另存新 KRA。不可宣称历史完整。画师接管后的修改按稳定状态合并，未必逐笔记录。

## 按部件找笔迹

实例支持 `history_marks` 且时序已启用时，给需要单独精修的笔迹、填色传稳定的 `part` 名，如 `人物/左眼/虹膜`。批次顶层和组合绘画的 paint、fill 项可设默认名，单笔可覆盖。跨层时沿用同名。画师接管的合并修改和旧档没有推测归属。

用 `krita_history_inspect` 带档案 `path` 和精确的 `part`，按 `next_step` 继续翻页。或用 `mark_id` 单独查一笔。尚未封存时加 `history_allow_incomplete=true`，只认查到的已提交步骤。拿到步号再查笔压或复看前后画面。结合最新图层和合成判断，不能凭旧笔迹推断当前可见性。

## 按需记录 MCP 创作操作

希望以后找回看过哪里、哪几笔属于同一批时，在接入画布并核对原生时序后，向 `krita_call_log` 传 `action=start` 和当前 `binding` 或 `session_id`。正式临摹另传 `mode=full`，按[创作存档](archive.md)核对附件和批注。默认在原生时序旁新建 `.calls.jsonl`，也可指定新的绝对 `path`。只记录这条 MCP 连接。按需用同一路由查询 `status`、结束 `stop`。停笔或绑定失效时优先遵守交接约定。CLI 只读取已有记录。

换会话后，传 `action=read`、日志 `path` 和可选的 `filter_tool`（例如 `krita_study_canvas`）或 `history_step`。通过 `next_call` 继续查下一页。观察的 `at_step`、写入的 `first_step` 和 `last_step` 对应原档步号。跳过 `unlinked` 的定位，不猜补。中断后只认已确认笔数。JSONL 只存索引。完整模式的图片、试笔轨迹和批注存放在同级 `observations/`。

将查到的 `crop_rect` 和 `history_step` 传给 `krita_history_inspect`，可加 `compare_to` 回看同一局部。单独传档案 `path` 和 `stroke_step` 可读笔刷、峰值笔压与最多 24 个采样点。只有日志无法还原画面，保留同一轮的时序。

## 用户只想看某一步

用 `krita_history_inspect` 或 `history-inspect` 读取档案。步骤 0 是初始状态，`latest_step` 是已提交的末步。步号包含建层、撤销等操作，第几笔与第几步可能不同。给定 `path` 后，三种查询分开调用。

| 目标 | 参数 |
| --- | --- |
| 在目录定位 | 可传起点 `from_step`、条数 `limit` 和精确原生方法名 `method`。将 `next_step` 用作下一页的 `from_step` |
| 查看笔压与预设 | `stroke_step` 选一笔的时序步号 |
| 查看画面 | `history_step` 选一步。可加 `crop_rect`、`max_side`，`compare_to` 传同尺寸的另一**步号** |

例如在 MCP 中以 `{"path":"D:/Art/sea.artlab","method":"input.stroke","limit":20}` 读前 20 笔。要比较第 8 笔和第 20 笔，取各自行的 `step` 值。若为 12、27，再传 `{"path":"D:/Art/sea.artlab","history_step":27,"compare_to":12}`。目录参数和缩略图参数分开使用。

以下 CLI 示例假设 `$archive` 是已关闭档案，`$step` 和 `$before` 是查到的两个同尺寸步骤，`$newPng` 是新路径。逐条核对结果。

```powershell
artlab-krita history-inspect $archive --method input.stroke --limit 20
artlab-krita history-inspect $archive --history-step $step --compare-to $before --out-image $newPng
```

对照图依次显示参考、当前、差异。看原画坐标下的 `changed_bounds`，再看两张画面。图层结构变化未必改变合成像素。目录查询不启动 Krita，缩略图使用独立临时实例，不切换主画布。

## 同一主稿接着记录

v7 可以让一次正常结束的会话和下次续画共用一份时序。先用 `krita_history_inspect` 传档案 `path`、`versions=true`，按 `next_step` 翻页。确认末步 `can_resume`、主稿版本和画师委托。对尚未打开的工作稿，给 `krita_foreground` 的 `action=open` 或离屏 `krita_doc_open` 传 KRA 的 `path` 和时序的绝对路径 `continue_history`。重新核对返回的 `history.path`、`session_id`、`first_step` 和画面。新连接单独开调用记录。普通打开仍独立建档。

主稿保存后核对 `history_save.queued`、`step` 和 `sha256`。关闭后再查 `versions` 确认保存已记入。副本不登记。遇到文件被改、写入竞争、未封存或保存记录缺失时保留双方原件，按下面的办法恢复新稿。不要为续写强行关闭画师标签或改库。查 `stroke_step` 可看画笔配置、依赖与采样摘要，混色、GUI 与画师接管不能据此承诺精确重算。

旧 v6 由本机 `runtime/legacy/v6` 的冻结版读取，解压到独立位置，按包旁说明使用。保留旧 KRA 和时序原件。

## 用户要从旧步骤继续画

在独立离屏会话用 `krita_doc_open` 传 `session_id`、档案 `path` 与 `history_step`。核对图层、选区和投影。恢复后文档没有保存路径，旧撤销栈不继承。另存新 KRA，核对新时序路径，原档案保持只读。若要求前台观看，先将恢复副本交给指定主窗口，核对新绑定再落笔。不要在离屏恢复实例里代画。

活跃或意外中断的 v7 档案只在明确需要时传 `history_allow_incomplete=true`（CLI 加 `--history-allow-incomplete`）读取已提交步骤。保持 `.artlab` 和同名 `-wal`、`-shm` 文件在一起。不要移动、改写或删除这些文件。正常完成并关闭文档或释放绑定后，用 `krita_history_inspect` 核实 `complete` 和末步，再报告档案状态。

## 从已封存时序导出过程视频

用 `artlab-krita video-export "D:/Art/sea.artlab" "D:/Art/process.mp4"` 从整段历史生成无声视频。指定新的输出路径。大工程优先用 CLI，导出可能超过 MCP 调用时限。启用录制扩展时也可调 `krita_video_export`，沿用 `recording_dir` 传入档案文件，`output_path` 传入 MP4。前台时序不必提前开独立录制。

- 可用 `--from-step 20 --to-step 100` 从第 20 步完成后的状态演示至第 100 步。保留可见修改和回退。导出前考虑草稿和被删内容是否适合分享。
- 默认沿存档轨迹展示笔内变化。用 `--no-substrokes` 只显示各步完成态，`--no-show-cursor` 隐去光标，`--target-duration-s 240` 设置期望时长。实际时长以返回的 `duration_s` 为准。
- 核对 `verified`、步号、`effects` 和关键阶段的画面。中间帧属于路径演示，单点或接管时合并保存的改动没有连续轨迹。`stable_dissolve` 表示重新计算了固定颗粒，`native_random_dissolve` 表示离屏合成时颗粒可能跳动。不要把视频描述为实时录屏。

## 从同一步分出几份稿

需要试不同的完整方案时，先在 `krita_history_inspect` 确认起点。向 `krita_history_branch` 传 `path`、`history_step` 和当前作品内尚不存在的目录 `directory`。默认两份，`variants` 可以选 1–6。仍在写入的 v7 历史如需读取，显式传 `history_allow_incomplete=true`，只选已提交步骤。

独立分稿有 `A.kra`、`B.kra` 等，`start.png` 供回看起点，`branch.json` 记录来源。没有该清单时先排查输出是否完整。创建分稿不会改变前台或编辑权。获准试画后打开选定分稿，重新核对目标、时序、选区和图层。每份各自建档，不自动改写主稿。

## 比较和选择已保存的候选稿

继续用 `krita_history_branch`，下面各操作的 `path` 都传分稿目录。只比较保存过的文件。未保存的画师改动仍留在标签内。

1. 分稿另存到同一分支目录内，如 `A-light.kra`。用 `action=register`、`candidate=A`、`kra=A-light.kra` 登记，可传 `note` 说明尝试方向。如果有封存且末步匹配的 v7 时序，可传 `history` 记录来源。重新保存登记文件后要再登记。
2. 用 `action=list` 查 `candidates`、`current` 和 `decisions`。用 `action=compare` 取并排 PNG，默认起点加全部候选。用 `candidates=["A","B"]` 直接比较两稿，第一项是基准。可加 `crop_rect` 复看同坐标局部，加 `differences=true` 标出变化。差异面积只用于定位。先判断整图空间、光色和动作，再比较最影响表达的局部。
3. 画师选择或委托你定稿后，用 `action=select`、`candidate`、刚才的 `review_id` 和可选 `note` 选择整份稿。过期时重看比较图。以返回的 `current.kra` 为新主稿路径，重新打开前核对目标与交接。保留旧稿、分支清单、决定记录和时序。来源时序不自动续写。
