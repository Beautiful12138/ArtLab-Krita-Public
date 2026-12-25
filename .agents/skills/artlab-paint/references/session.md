# 接入与交接

## 入口与能力

通常沿用已连接的 MCP。安装时在 Agent 中将 stdio 命令指向软件的 `bin/artlab-krita-mcp.exe`，也可用 `bin/artlab-krita.exe` 加首参数 `mcp`。默认绘画组包含前台、观察和历史。启动参数 `--with-pixel` 和 `--with-recording` 可分别或同时加入扩展，`--profile full` 提供完整兼容模式。只在用户允许且没有活跃作画任务时更换配置。升级后重新连接并核对工具列表。

已连接的工具仅代表客户端入口。用 `krita_foreground` 的 `list` 或离屏 `krita_ping` 的 `artlab_capabilities` 确认实例能力，缺少字段时视为未知。若有终端，可用同包的 `artlab-krita doctor` 定位程序，加 `--session-id` 检查指定离屏实例。示例中的 `artlab-krita` 可替换为安装包内该程序的绝对路径。

## 前台画布

调用 `krita_foreground`，传 `{"action":"list"}`。结合进程、窗口、活动视图、尺寸与名称确认目标。`active` 表示该窗口内的活动标签，多个窗口可能各有一个。找不到指定画布时保留现场，不新建空白替代品。候选无法区分时请画师指明。

需要前台且没有窗口时，用 `krita_foreground` 的 `start` 启动同包主窗口，核实返回的进程和窗口。旧工具没有 start 时可在桌面打开同包的 `bin/krita.exe`。`krita_launch` 提供的离屏预览仅供查看。

- 已有画布用 `attach`，同名时用 `run_id` 和 `view_id`。新作品用 `new` 并给出尺寸。先用 `list` 确定窗口，多窗口时指定 `window_id`。已知工程或草稿的 KRA 路径时，确认 `foreground_projects=true`，用 `open`、`run_id` 和 `path`。已打开时复用该标签，以内存中的最新画面为准。
- 保存返回的 `binding`，每次前台调用都传它，不传 `session_id`。用 `doc-info`、`layers` 和 `selection-info` 核对文档及编辑范围。把目标层的 `uuid` 传给 `target_uuid`，参照层的 `uuid` 传给 `reference_uuid`，保留花括号。新层用 `layer-create --name`，后续用结果的 `layer.uuid`。
- 用实际笔迹参数设置笔刷，保留画师的画笔设置。保存成功且正常收工才 `detach`，原文档保持打开。只读查看结束也可释放自己新建且未暂停的绑定。

前台 MCP 示例见 [前台临摹与独立试笔](../examples/painting.md)。跨入口时沿用同一绑定，避免并行写入。切勿把绑定值写入可复用的绘画文件。

## 画布批注

支持 `canvas_notes` 的前台在仅观看时，画师点「批注」可用鼠标框选、输入意见、回车提交。再次点批注可看待处理的橙框。Esc 取消草稿。遇到 `pending_notes` 有待处理项时或收工前，使用当前 `binding` 和 `krita_foreground` 的 `action=notes` 读取。先按 `crop_rect` 复查指定位置和邻域，结合 `text` 和最新画面判断。批注不会主动唤醒模型，不替代对话中的授权、叫停或交还。确认已经处理后用 `action=note_done` 和 `note_id` 消除对应条目。暂停时只读。断开后批注清空。

## 草稿与工程

两者都用分层 KRA。前台调用 `krita_doc_save` 时带 `binding` 和 `path`，先核对实例支持 `foreground_projects`。

- 新建后尽早用未占用的路径保存草稿，正常保存会给当前标签命名。进入正式稿或另起版本时，用新的 KRA 路径另存，保留之前的文件。`doc-info` 应返回目标 `path` 和 `modified=false`。
- 继续保存自己的同一工作稿时，确认 `status` 中的路径和 `has_project_baseline=true`，沿用路径并传 `update_current=true`。保留返回的前版 `backup_path`。磁盘冲突时保留画布，改用新路径。画师提供的原作默认保留，另存新的工作稿。
- 需要保持当前标签路径、只输出副本时用 `copy_only=true`，PNG 预览用 `krita_export`。均选新路径。仅支持副本的旧窗口不能消除未保存标记，应说明实际状态。

## 停笔与交还

画师在聊天叫停时，立即停止派发新笔。若仍持有有效的创作绑定，用 `foreground --action pause --binding $binding` 请求停笔。若画师已在窗口停笔，不重复请求。正在执行的一步可能安全收尾。仅在有效绑定上用 `status` 查询，`state=paused` 且 `takeover_ready=true` 才能告知画师可编辑。

暂停期间只观察和讨论。用 `list` 复核实例、当前标签、路径和尺寸。实例支持 `foreground_recovery` 时，按下面的情况选择。两个恢复动作都传最新的 `run_id`、实例顶层的 `view_id` 和 `connection_id`，仅用于同一控制端的原画布。

- **画师停笔后在对话里明确说「继续画」**，且 `state=paused`、`takeover_ready=true`，用 `resume` 交还。无需再点「结束」。沉默、讨论和计时不代表同意。切到别的标签时保持停笔，回到原标签后重新核对。
- **客户端重启或丢失连接信息**，原任务仍有效且原视图仍为 `connected` 或 `painting`，可用 `reconnect`。不要接管其他任务。状态不符、操作结果不明或绑定失效时先核实，禁止重放旧笔迹。
- **正常断开后**，确认所需画布，按 `attach` 或 `open` 重新接入。旧版不支持恢复时，暂停后仍需画师在窗口点「结束」再交还。

恢复后只使用新 `binding`。先看 `doc-info`、图层、选区和合成图，对照[时序](history.md)中交接前后的变化。保留人工修改，从当前状态重排下一笔。若无法判断修改意图，先讨论有风险的部分。同一时序继续记录，跨 MCP 进程时检查并按需重新开启调用记录。

## 独立离屏

已有会话用其返回的 `session_id`。新工程调用 `krita_launch`，保留返回的 `instance_id` 和 `session_id`。后续操作传同一 `session_id`。跨入口时核对进程和文档，使用相同的实例配置。`show_preview=true` 提供只读预览。

新建用 `doc-create`，打开文件用 `doc-open`。已有图层操作按唯一名称定位，笔迹用 `target_layer`。保存到新 KRA 后再导出 PNG。仅关闭自己创建、已确认保存且无后续用途的会话。保存失败保持进程，先查 `doc-info`，避免强制退出。
