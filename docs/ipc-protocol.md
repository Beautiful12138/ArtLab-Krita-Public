# ArtLab · Krita 本地 IPC 协议 3.2

本文描述 ArtLab 客户端和本机 Krita 实例之间的通信。[完整工具清单](index/MCP-tools.csv)中的 62 项直接对应原生方法。客户端负责启动或连接离屏实例、分批落笔、参考图复查、检索历史、导出视频和回放历史会话。CLI 可另行提供专用操作。

[原生字段约束](../src/artlab/native/service/KisAgentMethodSchemas.inc)与[客户端方法定义](../src/artlab/protocol/models.py)共同描述参数。修改协议时按[测试与验证](../README.md#测试与验证)核对两端并进行真实绘画测试。

## 工具发现

MCP 的 `initialize` 在 `capabilities.experimental.artlab` 中报告 `profile`、`groups`、`available_groups` 和 `tool_count`。默认绘画 61 项，启动时通过 `--with-pixel` 选入 5 项像素工具，`--with-recording` 选入 6 项录制与输出工具，二者可组合。`--profile full` 保留完整 72 项。实际参数以本次连接的 `tools/list` 为准。更新后重新连接。未选入的工具以及对应的专用启动和建档参数不会转发给原生端。

前台 `foreground.control` 的查询和绑定结果、离屏 `agent.ping` 中的 `artlab_capabilities` 标识实际运行程序支持的时序格式、画面对照、滤镜蒙版、画布校验、前台绑定、离屏历史恢复、像素模式与录制。字段缺失表示未报告。用 `artlab-krita doctor` 检查本机程序和前台实例，离屏会话加 `--session-id`。写入前核对绑定状态或会话目标。当前文档是否实际建档以 `document.info` 的 `history.enabled` 为准。

## 命令行专用操作

从便携包运行 `bin/artlab-krita.exe`，源码环境可用 `./krita.ps1`。`doctor` 只读检查本地程序、发布提交、Skill 和工具目录，带 `--session-id` 时探测该会话。其他命令详见[操作文件](../specs/017-paint-file/spec.md)和[批量输出](../specs/017-paint-file/bulk.md)。

| 命令 | 作用 |
| --- | --- |
| `paint FILE --session-id ID --progress` | 预检后按序绘制跨层笔迹，逐批向标准错误输出进度，标准输出保留最终 JSON |
| `export-batch DIR --session-id ID --layers Ink --sizes 128 256` | 导出多层或合成图及多种尺寸，拒绝同名输出 |
| `history-analyze FILE` | 统计已提交操作、画笔和图层 |
| `history-export FILE DIR --steps 0,2-5` | 在独立实例中渲染指定步骤的缩略图 |
| `archive 动作 作品目录 [新目录]` | [查询、统计、导出观察图、试验、回放或剪辑资料，整理发布文案](../.agents/skills/artlab-paint/references/archive.md) |

`paint` 和 `export-batch` 必须显式使用 `--session-id` 或 `--binding`，不能同时使用。离屏 `input.stroke` 可同时传 `expected_run_id` 与 `expected_document_generation`，指定 `target_layer` 时还可加 `expected_layer_uuid`。`paint` 在预检时固定这些值，原生端实际写入前比对实例、文档代次与图层身份，失配返回 `-32004`。前台仍校验绑定和目标 UUID。子笔迹不接受这些路由字段。中断时只报告已确认的笔数，不重试、不回退或切换会话。

## 前台画布

普通窗口启动后，项目版 Krita 在当前用户的 `pipe://artlab-foreground-<run_id>` 接受请求。CLI 的 `foreground` 和 MCP 的 `krita_foreground` 共用 `foreground.control`。客户端按需发现进程并核对协议。只有显式 `start` 会尝试启动前台，找不到目标时不会改用离屏实例。

[前台分层编辑与接管](../specs/006-foreground-editing/spec.md)使用协议 `3.2`。同一协议版本的程序可能支持不同操作，连接时按[工具发现](#工具发现)核对目标实例。实测范围见[验收记录](../specs/006-foreground-editing/tasks.md)。

| `action` | 参数和行为 |
| --- | --- |
| `start` | 客户端操作，无其他参数。已有普通实例时只返回列表，否则启动同包主窗口并按 PID 等待窗口就绪。返回 `launched` 和 `instances`，不绑定画布。 |
| `list` | 客户端返回 `instances`，可用 `run_id` 限定进程。每个实例列出窗口和视图、活动状态、名称、尺寸、`path` 和 `modified`。未命名文档路径为空。 |
| `attach` | 默认使用当前画布。可传 `run_id`、`window_id` 或 `view_id` 选择目标。指定其他视图时切换到对应标签页。无法唯一确定时要求选择。 |
| `new` | 在指定或唯一主窗口新建普通文档。必填 `width`、`height`，可传 `name`、`run_id` 和 `window_id`。 |
| `open` | 支持 `foreground_projects` 时传入 KRA 的 `path`。可指定 `run_id`、`window_id`。普通打开会复用唯一对应的视图并保留未保存改动。多个视图用 `attach` 选定。支持 `history_continuation` 时可传 `continue_history` [接续已封存的 v7 时序](#从原生历史续画)，此时拒绝复用已打开的文档。只打开指定磁盘文件，不选择或删除旁边的自动恢复文件。 |
| `reconnect` | 原控制端丢失绑定时，用最新的 `run_id`、`view_id`、`connection_id` 接回未暂停的原标签。不提交或重放任何编辑。 |
| `resume` | 画师明确交还后，用停笔就绪后查询的 `run_id`、`view_id`、`connection_id` 恢复原标签。无需点「结束」。 |
| `status` | 用 `binding` 查询 `state`、`connected`、`paused`、`takeover_ready` 和待处理请求数 `pending`。 |
| `notes` | 用有效 `binding` 读取当前画布待处理批注。暂停期间仍可读取。 |
| `note_done` | 用有效 `binding` 和 `note_id` 确认一条反馈，返回余下批注。暂停期间拒绝，未知或已处理编号报 `-32003`。 |
| `pause` | 用 `binding` 请求停笔，优先于普通队列。画师也可直接点「停止并接管」或按 Pause。 |
| `detach` | 正常完成时用 `binding` 断开，释放编辑权并保留文档和撤销历史。暂停时拒绝远程断开，画师可点「结束」彻底结束本次连接。 |

每个前台进程同一时间只绑定一个视图。`attach`、`new`、`open`、`reconnect` 和 `resume` 返回新 `binding`，由运行标识和本次连接的随机标识组成。每次操作都传入它，与离屏的 `session_id` 互斥。单次 CLI 退出不解除绑定。切换标签、关闭目标或结束连接会让旧绑定失效。重新接入后仍拒绝旧请求。

### 观看与接管

前台启动即显示[观赏桌面](../specs/056-viewing-mode/spec.md)。未绑定时通常为 `idle`，接入后为 `connected`，首次编辑成功后进入 `painting`。观赏期间拦截手绘和编辑快捷键。滚轮缩放，左键或中键拖动平移，双击适应窗口。观看坐标独立于绘画视图。

右侧眼睛仅改变观赏合成，Alt 加单击单独查看一层或一组。「恢复图层显示」回到主稿的实际显隐。临时预览适用于静态颜料层和组，蒙版参与合成。受[临时合成](../specs/048-layer-visibility-preview/spec.md)限制时提示并回到普通观看。预览可以合并中间帧。AI 观察、取色、当前层、保存、撤销和时序均以主稿为准。

原视图未暂停时的 `reconnect` 保留观赏状态。正常 `detach` 释放绑定和批注，窗口继续显示完成的画面，可手动切回 Krita。已连接时通过停笔流程接管，接管就绪才恢复编辑布局。视图失效时丢弃旧绑定及旧画面。对照图、快照、放大镜与本次落笔统计由客户端窗口在本地维护，未增加 MCP 调用、参数或响应字段。

**画布批注。** 支持 `canvas_notes` 的前台可点右上角的批注气泡，用鼠标左键框选，输入意见后按回车，按 Esc 取消。绿色框为草稿，橙色框为已提交的待处理位置。批注按画师看到的画面版本定位，坐标换算回原图。最多同时保留 32 条，每条不超过 400 个 UTF-16 单元。文字框非模态，停笔会取消草稿。批注只存于本次前台会话内存，不写入像素、选区、图层、时序或 KRA，也不会自动暂停绘画。恢复原视图保留已提交的批注，结束连接或失去原稿绑定后清空。

状态的 `pending_notes` 为待处理数，`list` 不含正文。有批注时可在前台观察和落笔回复中看到数量。调用 `notes` 返回 `view_id`、当前宽高、`frame_revision` 与 `notes` 数组。每条含 `note_id`、`text`、框选时的 `frame_revision` 和图像像素坐标 `crop_rect`，旋转视图取框选区域在图像中的轴对齐外框。画面有变化时先重看原处，尺寸变化后核实位置。处理意见后再确认，批注并不授予写权限。

停笔请求生效后 `paused=true`，排队和后续写入均返回 `-32004`。当前一步仍在执行或画布尚未空闲时，`state=stopping`，窗口显示「正在停笔…」。**等到 `state=paused` 且 `takeover_ready=true`，画师才可编辑。** 对应提示为「AI 已暂停 · 可接管」。若画布已空闲，可直接进入此状态。

客户端遇到停笔或绑定失效应停止写入，不重试、不切换到离屏实例。暂停期间可观察和查询状态，等待、切换标签或断开客户端不会触发恢复。**由 Agent 识别画师在对话中的明确交还指令**，例如「继续画」。原生端不读取聊天内容，只执行显式请求并检查以下条件。

- `artlab_capabilities.foreground_recovery=true` 时，CLI/MCP 在接入和恢复时自动传入本机控制端配置的随机 `owner_id`。同一配置可跨客户端进程使用。仅在本机保存控制端标识，不缓存画布绑定。列表不返回 `owner_id` 或 `binding`。
- 从 `list` 的目标实例顶层读取三个标识，可另传 `window_id`。停笔时旧 `connection_id` 作废，接管就绪后生成新值。仅当原视图处于活动状态、无弹窗、无手绘输入、画布空闲、队列无积压时接受恢复。在暂停中切换标签会撤销旧绑定，回到原标签后再查新标识。暂停时 `reconnect` 仍会失败。旧版窗口没有此能力，需手动结束旧连接。
- 成功后旧绑定和本次连接标识均失效，原生时序保持连续，编辑撤销范围和临时对照图重置。先重新读取合成图、图层、选区与时序，再决定下一笔。同一 MCP 的调用记录随绑定迁移。更换 MCP 进程后按需重新开启。已关闭原视图时不能恢复旧绑定。

协议不强制关闭文档或退出前台应用。历史回放跳过前台请求。

### 前台操作

已有图层的 UUID 从 `layer.list` 或 `document.info` 的 `layers[].uuid` 原样取得，保留花括号。目标和参照层都必须属于当前绑定文档。前台用 `target_uuid` 定位已有图层，禁止同时传 `name`。参照层用 `reference_uuid`，不接受 `reference_layer` 和 `above_layer`。CLI 对应 `--target-uuid` 和 `--reference-uuid`。

| 用途 | 携带 `binding` 的可用方法 |
| --- | --- |
| 观察 | `document.info`、`layer.list`、`selection.info`、`canvas.observe`、`brush.get`、`brush.list_presets` 和不改变前景色的 `color.sample`。观察读取当前文档，暂停期间仍可使用。 |
| 试笔 | [`brush.preview`](../specs/007-brush-control/spec.md) 可在独立临时画布或现稿副本上试笔。前台请求禁止传 `output_path`，暂停后也会停止试笔。 |
| 新建 | `layer.create` 仍须传新层的 `name`。默认 `above`。`above`、`below` 省略参照层时使用活动层，`inside` 必须指定组的 `reference_uuid`，`top`、`bottom` 不接受参照层。 |
| 编辑 | `layer.select`、`layer.update`、`layer.duplicate`、`layer.delete` 用 `target_uuid` 指定颜料层或组。改名用 `new_name`。删除后必须保留至少一个颜料层。 |
| 移动 | `layer.reorder` 必填 `target_uuid` 与 `placement`。`above`、`below`、`inside` 必填 `reference_uuid`，其余位置禁止传参照层。 |
| 合并 | `layer.merge_down` 必填上层的 `target_uuid` 和紧邻下层的 `reference_uuid`，两者须是同一父节点下相邻、可见、未锁定的颜料层，且不含锁定的子节点。 |
| [选区与蒙版](#选区和透明蒙版) | 支持矩形、套索、透明度选区、轮廓预览、扩大与收缩、羽化、反选、命名保存与恢复、清除、选区填色和透明蒙版。暂停后可查选区、预览范围和读取蒙版灰度。 |
| [剪贴与变换](#剪贴与变换) | 用 `target_uuid` 指定 `layer.clip` 和 `layer.transform` 的目标。只读的 `layer.blend_modes` 暂停后仍可用。 |
| [调色与光影](#调色与局部光影) | 用 `target_uuid` 指定 `layer.filter_preview` 与 `layer.filter` 的目标。暂停后两者均停止，仍可读 `canvas.histogram`。 |
| [观察与修正](#多视图观察与分批修正) | 允许在同一绑定上用 `canvas.study` 比较修改前后的画面，暂停后仍可读。客户端分批绘画时每笔均受停笔约束。 |
| [时序档案](#从原生历史续画) | 支持的文档默认按前台绑定独立建档，显式接续除外。绑定结果、绑定状态和文档信息中的 `history` 报告记录状态与路径。画师接管后，程序在画面稳定时记录 `artist.edit`，保留合并后的分层改动，无法据此还原画师的每一笔。 |
| [滤镜蒙版](#可编辑滤镜蒙版) | 用 `target_uuid` 指定父层。所有操作受前台停笔约束。 |
| 笔迹 | `input.stroke` 用 `target_uuid` 指定可见且可编辑的颜料层。客户端默认选择 `engine_stroke`，原生请求须明确指定。每笔在画笔副本上应用颜色与参数。 |
| 撤销与重做 | `history.undo`、`history.redo` 只操作本次绑定可确认归属的命令。每次一步，`steps` 省略或填 `1`。越过绑定边界或无法确认归属时返回 `-32004`。 |
| 另存与续存 | `document.save` 带 `binding` 和新 KRA 路径，保存并命名当前标签。续存同一工作稿需显式加 `update_current=true`。 |
| 副本 | `document.export` 或 `document.save(copy_only=true)` 输出新 KRA 或 PNG。已有文件和已打开的文档路径不可作为副本目标。 |

草稿和正式工程均为分层 KRA。支持 `foreground_projects` 的实例可将未命名草稿保存到新路径，也可将草稿另存为正式项目。原生端先暂存快照，再发布文件并更新真实标签的路径和撤销栈保存点。检查返回的 `path`、`modified` 和 `updated`。保存不增加绘画步骤。副本不改变当前文档的路径和修改状态。

前台经 `open` 从磁盘加载或经前台保存的工作文件有已知基线，状态返回 `has_project_baseline`。续存要求当前路径可写且文件内容仍与基线匹配，先在同级 `.artlab-versions/` 备份原文件，再核对并替换，返回 `backup_path`。备份会保留旧作品，请按需管理。画师手动打开的原作、磁盘有变化或无法确认时另存新路径。客户端将路径转换为绝对路径。时序启用时另查[保存记录与提交状态](#保存记录与提交状态)。

图层目标不存在、UUID 不唯一、合并对象不相邻或锁定状态阻止编辑时返回 `-32003`。前台撤销与重做返回的 `can_undo`、`can_redo` 限于本次绑定。`document.info` 的同名字段反映整份文档的撤销栈。

## 离屏会话与工程

- 启动后保存返回的 `instance_id` 和 `session_id`。在同一客户端上存在多个活动会话时，后续操作须显式传入 `session_id`。每条 CLI 命令都是一次新的客户端调用，建议始终传入会话名。
- 默认会话使用实例原名，非默认会话使用 `<instance_id>-<session_id>`。实例名最长 96 个字符，会话名最长 32 个字符，均只允许英文字母、数字、下划线和连字符。显式指定通信端点时，客户端直接连接该端点。
- `agent.set_project` 设置工程名称或根路径。显式指定的归属优先于从文件路径推断的归属，最后才考虑命令行工作目录。归属信息用于识别会话，文档读写由 `document.*` 方法完成。
- `agent.shutdown` 关闭目标实例。存在未保存修改或保存尚未完成时，先检查 `document.info` 并保存工程。`force=true` 可能丢弃修改，只用于明确可丢弃的实例。

## 传输与错误

Windows 离屏实例默认使用命名管道 `pipe://krita-agent-<instance_id>`，也可指定本机回环端点 `tcp://127.0.0.1:<port>`。客户端按显式端点、环境变量 `KRITA_AGENT_ENDPOINT`、默认管道的顺序选择。一次连接处理一组请求和响应，连接、发送与接收共用一次超时预算。同一实例的常规绘画请求依次执行。

每帧是一个 UTF-8 编码的 JSON-RPC 2.0 对象，以 LF 结束。请求 `id` 在响应中原样返回。下面的请求读取实例状态。

```json
{"jsonrpc":"2.0","id":1,"method":"agent.ping","params":{"observer":true}}
```

成功响应包含 `result`，失败响应包含 `error.code` 和 `error.message`。未知方法返回 `-32601`，无效参数返回 `-32602`。当前文档或绘画模式不支持操作时可返回 `-32003`，未保存的修改阻止关闭时返回 `-32004`。发生错误后先读取当前文档和实例状态，再决定是否继续。

## 离屏只读观察和原生预览

`agent.ping` 返回 `run_id`、`pid`、`instance_id`、`protocol_version`、`active_sessions`、`active_mode`、文档名称与尺寸等信息。`active_mode` 为 `none`、`paint` 或 `true_pixel`。在同一 `run_id` 内可以比较以下计数。

| 字段 | 用途 |
| --- | --- |
| `document_generation` | 判断活动文档是否已创建、切换或关闭 |
| `frame_revision` | 判断画面投影是否可能发生变化 |
| `meta_revision` | 判断文档名称、预览状态或工程归属等元数据是否改变 |

`canvas.observe` 返回 PNG、坐标与尺寸、`document_generation` 和 `frame_revision`。主端点上的 `agent.ping` 与无裁剪、图层、网格等选项的 `canvas.observe` 可传 `observer=true` 读取缓存快照。需要局部或图层合成时使用主端点，服务会在绘画线程上处理。

每个实例还有只读管道 `pipe://krita-preview-v1-<run_id>`，只接受 `agent.ping` 和整幅 `canvas.observe`。可选参数限于 `session_id` 和 `observer`。观察操作不会登记绘画会话。

`window.set_preview_visible` 的 `visible` 参数控制原生只读窗口，`preview_mode` 只接受 `normal`。`native_preview_visible` 表示原生预览状态，`interactive_desktop` 表明实例所在桌面是否可交互。关闭预览后仍能离屏绘画和读取画面。预览窗口无法编辑文档。

## 文档、图层、选区与像素画

`mode` 默认 `paint`，`name` 默认 `Untitled`。普通绘画要求正整数像素宽高，默认白色填充、300 PPI。真实像素模式默认透明、72 PPI、`pixel_scale=1`、`indexed_palette=true`、`max_colors=null`。填充值接受 `transparent`、`#RRGGBB` 与 `#RRGGBBAA`。

### 调色与局部光影

[调色工具](../specs/010-color-and-filters/spec.md)提供直方图、滤镜预览和可撤销应用。前台和离屏使用相同的效果参数。

**观察。** `canvas.histogram` 默认读取整幅合成画面。可传 `layer_name` 单独观察一个同名唯一的图层，`crop_rect={x,y,width,height}` 限制区域。按画布边界裁切后最多统计 67,108,864 个像素。返回 `bounds`、`bins` 和 `red`、`green`、`blue`、`luma` 四个等宽分箱数组。`bins` 可选 16（默认）、64、256。亮度为观察图 8 位 RGB 的加权值 `round(0.2126R + 0.7152G + 0.0722B)`。全透明像素单独计入 `transparent`，其余每个像素计一次，各数组的总和均为 `pixels`。不叠加网格或标尺。

**预览与提交。** `layer.filter_preview` 在副本上计算整幅合成 PNG，保留其他层、混合效果及蒙版。预览不修改文档、撤销栈、录制或增量历史。`layer.filter` 按当前画面和传入参数重新执行并写入目标层，占一个撤销步骤，可选 `return_canvas=true`。两者返回 `ok`、`layer_uuid`、`effect` 和处理区域 `bounds`。前台用 `binding` 与 `target_uuid`，离屏用 `name`。下例在指定离屏工程已有的「天空」颜料层上提亮中间调。

```powershell
./krita.ps1 --session-id $id canvas-histogram --layer-name 天空 --bins 64
$settings = @('--name','天空','--scope','layer','--effect','levels','--gamma','1.25','--mix','0.7')
./krita.ps1 --session-id $id layer-filter-preview @settings --out-image sky-preview.png
./krita.ps1 --session-id $id layer-filter @settings
```

必填 `scope` 和 `effect`。范围 `layer` 忽略当前选区，处理该层在画布内的颜料。`selection` 要求有效的全局选区，按选区覆盖率写入，选区与蒙版保持原位。邻域滤镜可以读取边界外的相邻像素，高斯模糊可将颜料扩展到原轮廓外。`mix` 控制混合强度，取 0.01 到 1，默认 1。仅传所选效果对应的字段。

| `effect` | 参数与单位 |
| --- | --- |
| `curves` 曲线 | `points` 为 2 至 32 个 `{x,y}`，输入和输出均为 0 到 1。首末 x 为 0 和 1，递增间隔至少 0.00001。 |
| `levels` 色阶 | `input_black`、`input_white`、`output_black`、`output_white` 均在 0 到 1 之间。各对黑点小于白点，默认 0、1。`gamma` 为 0.1 到 10，默认 1。至少改变一个值。 |
| `hsv` 色相、饱和度和明度 | `hue` 为 −180 到 180 度，`saturation`、`value` 为 −100 到 100。均为整数，至少一项非零。 |
| `color_balance` 色彩平衡 | 指定 `tone`。沿 `cyan_red`、`magenta_green`、`yellow_blue` 各轴偏移 −100 到 100 的整数，正值偏向后一种颜色，至少一项非零。`preserve_luminosity` 默认开启。 |
| `dodge` 减淡、`burn` 加深 | 指定 `tone` 和 `exposure`（0.01 到 1）。 |
| `gaussian_blur` 高斯模糊 | `radius` 为 0.1 到 64 像素，水平和垂直半径相同，包含透明度。 |
| `unsharp` 锐化 | `radius` 同上。可选 `strength`（0.01 到 5，默认 0.5）、`threshold`（整数 0 到 255，默认 0）及 `lightness_only`（默认开启）。 |

曲线和色阶可选 `channel`，取 `rgb`（默认）、`red`、`green`、`blue`。`tone` 可选 `shadows`、`midtones`、`highlights`。

滤镜写入静态 RGBA8 颜料层，需保留跨会话的调整前版本时先复制图层。参数或效果字段不匹配返回 `-32602`。目标隐藏、锁定、通道锁定、选区内无颜料、环绕模式、真像素画布、插件不可用或像素预算超限返回 `-32003`。预算按输入和处理区域、预览时另加全画布的原始像素合计 512 MiB 判定，不含插件的额外内存。验收见[原生滤镜测试](../tests/filters.py)和[直方图测试](../tests/histogram.py)。

### 可编辑滤镜蒙版

`layer.filter_mask`（CLI `layer-filter-mask`，MCP `krita_layer_filter_mask`）在静态 RGBA8 颜料层或组上编辑原生滤镜蒙版，底层颜料保持不变。离屏用 `name` 指定父层，前台用 `binding` 与 `target_uuid`。新建与调参不接受穿透组。创建时复制的选区覆盖率在清除选区、调参和 KRA 重开后保留。每次修改均可撤销。

| `action` | 参数 |
| --- | --- |
| `create` | 新的 `mask_name`、`scope`（`layer` 或 `selection`）、`effect` 和效果参数。局部蒙版要求有效的全局选区。 |
| `update` | `mask_uuid`、`effect` 和完整效果参数。保留蒙版的作用范围。 |
| `visibility` | `mask_uuid` 和布尔值 `visible`。 |
| `remove` | `mask_uuid`。 |

`effect` 沿用[调色与局部光影](#调色与局部光影)的八种效果，强度通过具体效果参数或创建时的选区覆盖率控制，不接受 `mix`。返回父层 `layer_uuid`、`mask_uuid`、`mask_name`、`visible` 和 `action`。使用返回的 UUID 修改此父层下的蒙版。见[真实调用](../tests/filter_masks.py)。

### 剪贴与变换

[剪贴与变换](../specs/009-layer-geometry/spec.md)支持前台和离屏的普通绘画文档。离屏用 `name`，前台用 `binding` 和 `target_uuid`。目标必须可见，目标、祖先及子节点均须解锁。剪贴分组和变换各占一个撤销步骤。

- `layer.blend_modes` 按文档色彩空间返回 `modes`，每项含 `id`、显示名 `name` 与类别 `category`。设置 `blend_mode` 请传 `id`。查询不增加历史步骤。
- `layer.clip` 用两个尚未使用且互不相同的名称 `group_name`、`new_name`，将底层移入原位置的新组，上方新增并激活继承 Alpha 的颜料层。可为新层指定 `opacity`（0 到 1，默认 1）和 `blend_mode`（默认 `normal`）。返回 `ok`、`group_uuid`、新层的 `layer_uuid`。底层须是正常混合的颜料层或普通组，通道全开，不继承 Alpha，无生效的图层样式。
- 显式查询 `layer.list` 时，`paint_bounds` 给出原始颜料在画布坐标中的矩形 `{x,y,width,height}`，无颜料时为 `null`。组取下属颜料边界并集，包括画布外和被剪贴、蒙版或可见性隐藏的颜料。此字段不随每笔的文档信息计算。

`layer.transform` 必须指定 `scope`。返回 `ok`、目标 `layer_uuid`、原参照矩形 `source_bounds`、变换后颜料的外框 `result_bounds` 及参与的非空设备数 `devices`。局部变换的结果外框仅统计移走的颜料。

| 范围 | 参照矩形与行为 |
| --- | --- |
| `layer` | 以原始颜料边界为准。忽略全局选区，变换整个静态颜料层或普通组。隐藏子层和像素透明蒙版使用同一映射。整层及蒙版的默认像素须为透明。 |
| `selection` | 以全局选区的精确外框为准。按选区覆盖率提取并清除单个颜料层的选中内容，变换后按正常方式叠到落点。选区和蒙版留在原位。 |

两种映射方式任选其一。坐标单位为画布像素，向右、向下为正。坐标及平移量绝对值上限为 1,000,000。`interpolation` 默认双线性 `bilinear`，硬边可用最近邻 `nearest`。

1. 先按 `scale_x`、`scale_y` 缩放（默认 1，绝对值不超过 64，负值镜像，不能为零），再按 `angle` 顺时针旋转（−360 到 360 度），最后平移 `dx`、`dy`。旋转和平移默认零。缩放和旋转共用 `pivot={x,y}`，省略时取参照矩形中心。
2. 仅传 `corners` 指定映射，不能同时提供上述仿射参数。按左上、右上、右下、左下顺序给出原矩形四个外角各自的目标点 `{x,y}`，须构成凸四边形。

上述两种变换直接作用于栅格内容。需要保留原始细节时先复制图层。整层整数平移保留原始像素。空操作、退化四角和投影越界返回 `-32602`。不支持的节点或通道锁、环绕模式、无选中颜料、变换后所有颜料均在画布外、源与目标合计像素预算超过 512 MiB 等情况返回 `-32003`。真实调用见[剪贴与变换测试](../tests/layer_geometry.py)。

#### 保留原稿的网格与液化

`layer.transform` 另可设 `scope=layer`、`new_name` 和下列一种局部映射。首次对普通静态 RGBA8 颜料层传 `group_name`。再次调整以该组为目标，改传 `source_uuid` 与 `previous_uuid` 指定隐藏源层和现有可见结果。返回 `group_uuid`、`layer_uuid`、`source_uuid`、`hidden_uuid`、`affected_bounds` 和 `warp`。不传仿射参数、四角或插值方式。要求无全局选区、蒙版、额外可见子层、通道锁或特殊混合。一次撤销整个变形。

- `mesh` 为 9–81 个按行排列的 `{x,y,dx,dy}`。原网格至少三行三列，相邻线间隔至少一像素，外圈不移动，不得翻折。
- `pushes` 为 1–64 个 `{x,y,dx,dy,radius}`。半径为 1–4096 像素，起止点在画布内，位移长度大于零且至多半径的一半。

每次用完整方案从原层重算，保留旧版，KRA 注释与时序保存结果的变形参数。修改源层后需重新提交，详见[工作范围与预算](../specs/034-local-warp/spec.md)。运行时检查 `local_warp`，蒙版绘画、真稿试笔和动态曲线分别检查 `mask_paint`、`canvas_proof`、`stroke_dynamics`。

### 选区和透明蒙版

[全局选区](../specs/008-selection-and-masks/spec.md)限制当前普通画布上的后续笔迹。透明蒙版控制一个颜料层或组的可见范围，两者独立。每次更改可单步撤销。局部选区会覆盖全局选区时，笔迹请求返回 `-32003`。

| 方法 | 参数和效果 |
| --- | --- |
| `selection.rectangle` | 整数 `x,y,width,height`。范围含左上边界，不含右下端点。 |
| `selection.polygon` | 闭合套索。`points` 包含 3 至 4096 个 `{x,y}` 点，坐标允许小数，可达画布宽高。CLI 可用 `--points-file`。默认启用 `antialias`，开启羽化时由羽化处理边缘。曲线见下文。 |
| `selection.preview` | 只读。省略 `points` 看当前选区，提供套索参数看组合后的候选选区。默认 `view=overlay` 粉色覆盖，`mask` 返回黑白灰覆盖率。 |
| `selection.adjust` | `action=grow` 扩大或 `shrink` 收缩当前选区，`radius` 为 1 至 128 的整数像素。裁到画布边缘，结果为空时保留原选区并报错。 |
| `selection.store` | `action=save` 将当前选区复制成静态颜料层下未激活的选区蒙版，`mask_name` 不得重名。`restore` 按同一父层和名字复制回全局选区，保留快照。 |
| `layer.fill` | 对静态颜料层按覆盖率叠色，传 `color=#RRGGBB` 和可选的 `opacity`（大于 0，至多 1）。省略 `points` 时要求有全局选区。传入套索时只填它和已有选区的交集，无已有选区则只填套索。 |
| `selection.alpha` | 取画布内静态颜料层的原始 Alpha，保留 0–255 覆盖率。前台传 `binding` 和 `target_uuid`，离屏传唯一 `name`。忽略显隐、整层不透明度和蒙版，画布内颜料外框最多 67,108,864 像素。空层报错并保留原选区。 |
| `selection.feather` | 对当前选区羽化，`radius` 为 1 至 128 的整数像素。 |
| `selection.invert` | 在画布内反选，覆盖值变为 255 减原值。 |
| `selection.info` | 返回 `active` 和精确外框 `bounds`。传入 1 至 256 个画布内整数像素坐标 `samples` 时，`values` 按同一顺序返回 0 至 255 的选中程度。无选区时 `active=false`，外框为空，采样值均为 0，落笔不受全局选区限制。 |
| `selection.clear` | 取消全局选区，已有透明蒙版保持不变。 |

矩形、套索和透明度选区都支持 `feather`（0 至 128，默认 0），先羽化新形状，再按 `mode` 组合。默认 `replace` 替换，`add` 相加，`subtract` 相减，`intersect` 取较小值。无选区时可以替换或添加。组合和反选仅保留画布内的像素。无效轮廓、空交集或空反选均会被拒绝，原选区不变。

`artlab_capabilities.lasso` 表明原生端支持[扩展套索](../specs/041-lasso/spec.md)。`selection.polygon`、`selection.preview` 和 `layer.fill` 使用相同的轮廓参数。

- `curve=polygon` 为默认值，按顶点直线闭合。`freehand` 按采样顺序以相邻中点平滑闭合。`bezier` 给一个起点，再按「控制点、控制点、终点」成组输入三次曲线。末点与起点不同时直线封口。
- `magnetic` 在当前画布合成图上沿折线附近搜索颜色和透明度边缘。仅此模式可设 `snap_radius`，1 至 24 像素，默认 6。搜索区域至多 33,554,432 像素，路径采样至多 32,768 点。空白处保留手工路径。弱边或相邻多条边可能吸附不准，先检查预览。没有参考图输入。
- 预览返回 PNG、`candidate`、`view`、选区外框 `bounds` 和观察区域 `area`。可用 `crop_rect` 取局部，缩放前至多 33,554,432 像素。`max_side` 默认 1024，范围 32 至 4096，只缩小。预览不进入撤销栈或时序编辑，CLI 可用 `selection-preview --out-image`。
- `selection.store` 和 `layer.fill` 离屏传 `name`，前台传 `binding` 和 `target_uuid`。保存的选区随 KRA 和原生时序恢复。填色不接受 `mode`，保留原选区，一次撤销。已有选区时，用 `mode=intersect` 预览相同套索可查看实际填色范围。填色外框至多 67,108,864 像素。见[套索实测](../tests/lasso.py)。

`layer.mask` 离屏传父层的唯一名称 `name`，前台传 `binding` 与父层的 `target_uuid`。在 `layer.list` 中按 `type=KisTransparencyMask`、`parent_uuid` 和 `uuid` 确认目标。成功返回 `ok`、`mask_name` 和 `mask_uuid`。

- `action=create` 传新的唯一 `mask_name`，复制当前选区作为透明蒙版。选区内白色显示，黑色隐藏，灰度表示部分透明。
- `action=replace` 只传目标蒙版的 `mask_uuid`，用当前选区替换静态像素蒙版的内容，标识不变。
- `action=remove` 传 `mask_uuid`，移除该子蒙版。锁定的蒙版或父层不允许编辑。

创建与替换要求非空选区，保留当前选区，拒绝穿透组。查看或导出带蒙版的图层时指定父层，`layers` 数组不接受独立蒙版。v7 延续 v6 的做法，在时序中保留栅格选区和蒙版的逐像素覆盖率。见[选区与蒙版测试](../tests/selection_edges.py)和[恢复测试](../tests/history_masks.py)。

`action=paint` 传 `mask_uuid`、`value`（整数 0–255）、`size` 和 `points`。黑藏白显。可设置 `preset_name`（默认 `b) Basic-1`）、`opacity`、`flow`、`smooth`、`taper_start` 和 `taper_end`。可见、可编辑的静态像素透明蒙版接受一次原生笔迹，全局选区仍限制笔迹。穿透组不支持。

`action=observe` 传 `mask_uuid`，按需传 `crop_rect` 和 `max_side`（32–4096，默认 1024），直接返回灰度 PNG、`area` 和 `mask_uuid`。不与 `return_canvas=true` 同用。锁定或暂停时允许只读，不增加时序。CLI 可用 `layer-mask --action observe --out-image FILE`。

### 从原生历史续画

分层 KRA 是交接主稿。配套的 [v7 时序](../specs/054-history-v7/spec.md)（`.artlab`）保存真实操作与分层状态。先核对 `artlab_capabilities.tile_history_version=7`。按希望保留的历史选择打开方式。

| 用途 | 打开方式 | 时序结果 |
| --- | --- | --- |
| 普通打开 | 离屏 `document.open` 或前台 `open` 传 `path`，省略 `continue_history` | 支持并启用采集时独立建档，从当前画面第 0 步开始。不会按文件名查找旧时序。 |
| 跨会话继续主稿 | `path` 传工作 KRA，`continue_history` 传匹配的已封存 v7 档案 | 在同一档案末尾追加 `session.begin`，保存这次打开后的完整分层状态，步号连续。 |
| 从历史步骤另起一稿 | 离屏 `document.open` 的 `path` 传 v7 档案，另传 `history_step` | 原档只读，得到未命名的新文档。启用采集时建立独立时序。 |

支持同一已注册色彩配置的静态 RGBA8 颜料层、普通分组、栅格选区、透明蒙版与已支持的滤镜蒙版。恢复时本机须具备对应色彩配置和滤镜。动画、真像素模式、矢量选区、图层样式和未支持的节点超出范围。启动前可将 `ARTLAB_TILE_HISTORY_DIR` 设为已有可写的本地目录绝对路径。默认目录为 Qt 应用本地数据目录下的 `ArtLab/history/`。设为 `off` 会禁用建档与接续，仍可读取历史。

#### 跨会话接续主稿

先用 `history-inspect --versions` 检查末步保存记录。若返回 `next_step`，用它作为下一页的 `--from-step`，直到读完。`$kra` 和 `$archive` 使用本机文件绝对路径。

```powershell
./krita.ps1 history-inspect $archive --versions
```

接续时二选一。离屏传已启动的会话 `$id`，前台指定目标实例 `$run`。

```powershell
./krita.ps1 --session-id $id doc-open $kra --continue-history $archive
```

```powershell
./krita.ps1 foreground --action open --run-id $run --path $kra --continue-history $archive
```

MCP 对应 `krita_doc_open` 或 `krita_foreground(action="open")`。需要 `history_continuation=true`。`continue_history` 只与普通 KRA 打开同用，不能同时传 `history_step`、`history_allow_incomplete`、`mode` 或像素模式参数。KRA 和时序均需是已有文件，不能是符号链接。

原生端检查档案已正常封存、末步登记的 SHA-256 与 KRA 文件字节匹配，并在打开前后复核 KRA。首个接续事务取得独占写权，连同新会话起点记录原 KRA 摘要。该实例已打开同一 KRA、另一写入者正在使用档案、文件外改、图层不支持或缺少末步保存记录时，接续会失败。不要用旧备份强行接续。确需沿用外改后的画稿时，确认画师版本后普通打开，另建时序。

前台暂时中断用 `reconnect`，画师明确交还后用 `resume`，两者保留当前时序。接管就绪以 `takeover_ready` 为准，无需等后台写盘。正常 `detach` 会结束该段采集并保留标签，重新 `attach` 从当前画面独立建档。接续磁盘版本前先保护未保存改动，不能直接舍弃现有标签。

#### 保存记录与提交状态

`document.info`、新建与打开结果的 `document` 以及前台绑定状态均可查看 `history`。`enabled` 指实际采集状态，`reason` 或 `error` 说明未启用或失败原因。

| 字段 | 含义 |
| --- | --- |
| `path`、`version` | 本地档案路径与格式版本 |
| `session_id`、`first_step` | 该段采集的标识和起始步号。`history.session_id` 与离屏请求使用的 `session_id` 分开。 |
| `queued_step`、`committed_step` | 最近入队和最近完成数据库提交的步号。新档首步尚未提交时后者为 `-1`。 |
| `pending_frames`、`pending_bytes` | 等待提交的步骤数与尚未释放的队列字节数。保存记录另行入队，不计入步骤数。 |

对已建档的 KRA，`document.save` 保存到新路径会先在同目录暂存，再发布到未占用的文件名。离屏续存已验证的当前路径时直接传该路径，前台另需 `update_current=true`。普通离屏打开的 KRA 先另存到新路径，显式接续或已通过服务保存的工作稿才有续存基线。两种模式续存时都要核对磁盘内容并在 `.artlab-versions/` 备份旧文件。若提示时序仍在提交，等 `pending_frames=0` 后重新核对目标，只重试保存。

主稿保存不增加绘画步骤。`history_save` 返回 `queued`、`step`、`sha256` 与 `session_id`。`queued=true` 仅表示保存记录已入队。用[版本查询](#查询与对照历史)确认相同步号与摘要已提交，正常结束后再核对 `complete=true`。`document.export` 和 `copy_only=true` 的副本不会登记为主稿。即使主稿已落盘，保存记录也可能因队列或写盘故障缺失。

#### 分层存储与故障恢复

v7 使用 SQLite WAL。每步将事件、可用的笔迹索引、资源和分层像素引用放进同一事务。64 × 64 的 BGRA8 颜料块和 A8 覆盖率块按内容去重，用整数编号引用。相邻版本可存最多四层的异或差分。每 128 步及完整快照处保存分层位置索引，未变的索引可复用。档案可能保留后来擦掉或删层的内容，迁移前先结束写入并确认封存。

后台写入队列的常规预算为 32 MiB，另允许一个超出预算的大步骤。步骤入队等待空间超过 75 毫秒时中断采集。此时画布可能已改变，不能假定失败的调用没有落笔。正常关闭离屏文档或结束前台绑定时会排空队列，成功后标记 `complete=true`。

若 `history.error` 非空，停止 AI 写入，保留当前画布，优先将最新画面另存到未占用的救援 KRA。不要重放未确认的笔迹。若进程已中断，保留档案及同名 `-wal`、`-shm` 文件。显式传 `history_allow_incomplete=true` 可读取活动档案或中断档案里已提交的步骤，不能据此继续追加。恢复到新稿后再与 KRA、备份或自动保存文件比对，优先保留画师修改。

离屏 `document.open` 打开 `.artlab` 时要求 `history_open=true`，必须指定存在的 `history_step`（0 到 2147483647），默认只读正常封存的档案。还可传 `session_id` 和 `return_canvas`。普通 KRA 或 PNG 不接受 `history_step` 和 `history_allow_incomplete`。

以下命令在已支持历史恢复的独立离屏会话中从第 16 步恢复并另存到新文件。MCP 使用 `krita_doc_open`，传入相同的路径和序号。

```powershell
./krita.ps1 --session-id $id doc-open $archive --history-step 16
./krita.ps1 --session-id $id doc-save $newKra
```

恢复成功后，`document.path` 为空、`modified` 为真，原生撤销栈从空开始。跨会话接续主稿也不继承旧撤销栈。

缺少步骤、越界或参数冲突返回 `-32602`。未允许读取未关闭档案、格式不支持或目标块校验失败返回 `-32003`。参数和数据校验在注册新文档之前完成。

**旧档处理。** 当前原生恢复只读 v7。历史 v6 支持按步恢复，带 `mark` 索引的档案还可按部件查询。旧稿请用本机 `runtime/legacy/v6/` 封存的完整便携包，在独立目录解压并使用同包的 Krita 和客户端。旧时序、调用日志及 `observations/` 保持同组。需要继续画时，用旧版把确认的步骤另存为新 KRA，再在新版普通打开建立 v7 时序。不会回写或原地升级旧档。

### 候选稿比较与选择

`krita_history_branch` 和 CLI `history-branch` 共用一套操作。默认 `action=create` 延续原分稿语法，输入源时序、新建目录和已提交步号。其余操作的 `path` 改传该分稿目录，不传 `directory`。分稿时保留源时序首事件、步骤事件和起点文件摘要。兼容 035 的原始目录。只读取磁盘上的已保存稿，不读取任何标签内的未保存改动。

| action | 参数和行为 |
| --- | --- |
| `list` | 返回 `manifest`、按编号排列的 `candidates`、当前选择 `current`、历次登记和选择 `decisions`、版本标识 `revision`。没有选择时 `current` 为空。候选状态包括 `ready`、`changed`、`wrong_size` 和 `unavailable`。 |
| `register` | 用 `candidate` 和 `kra` 更新一个编号。文件须在分稿目录内，支持相对路径。可带说明 `note` 和对应的封存 v7 `history`。登记时核对末步保存记录和 KRA 摘要。登记后修改文件要重新登记。没有登记时直接读取原始 `A.kra` 等文件。 |
| `compare` | 默认起点 `start` 和全部候选。可指定 2–7 个互异 `candidates`，第一项是基准，其他项对它计算变化。可传 `exe`、`crop_rect`、`max_side`（每格长边 32–1024，默认 512）、`columns`（1–7）、`differences`（差异图）。CLI 的 `--out-image` 只允许新 PNG。MCP 直接附图。 |
| `select` | 传刚才的 `review_id`、比较过的 `candidate` 和可选 `note`。在 `decisions/` 新建一份独立的分层 KRA 并追加选择记录。返回的 `current.kra` 是新主稿。再次选择可保留前一次的文件。 |

坐标均以左上角为原点。限制为同尺寸静态 KRA，支持颜料层、组、透明蒙版、选区蒙版和滤镜蒙版。含外链的文件请先在独立工程整理。原生离屏实例从经过校验的临时副本导出，遇到 `document.open` 返回 `document.load_warning=true` 时停止比较。输入每张最多 32 Mi 像素，对照图最多 16 Mi 像素。越界裁切拒绝处理。按原始分辨率逐像素检查 RGBA 四个通道，完全透明像素的 RGB 也参与统计。`changes` 中的 `changed_pixels` 和 `changed_bounds` 对应原画坐标，未变化时边界为空。`panels[].rect` 对应排版后的 PNG 坐标。

复核编号绑定比较过的候选字节、顺序、目录、当前主稿状态和决定版本。提交时若版本过期、文件变动或目录忙，需重新核对。比较局部仍然选择完整文件。当前主稿的 `history` 只标明来源。其 `history_status` 可为 `matched`、`advanced` 或 `unavailable`。原时序继续记录或被移动时，已经选出的 KRA 仍独立可用。目录内的登记路径随目录迁移，外部时序保留绝对路径。

使用本地目录，拒绝链接和路径回退。每次更新用操作系统锁串行核对，`.branch.lock` 可保留。只有连续发布的编号 JSON 才是有效决定。写入中断可能留下未登记的 KRA，保留现场供核对。选择不会自动改写原件、合并图层、切换窗口或取得编辑权。

```powershell
./krita.ps1 history-branch $archive $drafts --history-step 20 --variants 2
# 画完 A 后已在分稿目录另存 A-light.kra
./krita.ps1 history-branch $drafts --action register --candidate A --kra A-light.kra
./krita.ps1 history-branch $drafts --action list
$review = ./krita.ps1 history-branch $drafts --action compare --candidates '["start","A","B"]' --differences --out-image "$drafts/compare.png" | ConvertFrom-Json
# 看过对照图并选定 A 后
$choice = ./krita.ps1 history-branch $drafts --action select --candidate A --review-id $review.review_id --note "保留侧光"
$choice | ConvertFrom-Json | Select-Object -ExpandProperty current
```

### 查询与对照历史

`krita_history_branch` 接受 `path`、`history_step`、新目录 `directory` 和可选 `variants`（1–6，默认 2）、`history_allow_incomplete`、`exe`。CLI 为 `history-branch FILE DIR --history-step N`。客户端从私有离屏进程导出同一步的分层 KRA 与起点图，复制为 A 至 F 中所需的各稿，最后写 `branch.json`。其中 `initial_sha256` 对应初始 KRA，`parent` 和 `history_step` 定位源档。保留主稿和全部历史。只有打开分稿并启用记录后才有各自的新时序，不复制旧撤销栈。磁盘写入失败时保留不完整目录供排查。

客户端工具 `krita_history_inspect`（CLI `history-inspect`）用 `path` 读取档案。默认读取已封存的档案，查活动或中断档案需显式传 `history_allow_incomplete=true`。支持四种互斥查询。

- 列表模式从 `from_step`（默认 0，含该步）开始，按 `method` 可选精确筛选，`limit` 默认 20，范围 1 至 100。继续翻页传回 `next_step`。仅查索引无需运行 Krita。
- v7 指定 `versions=true`，返回 `versions`、`latest_step`、`complete` 和 `next_step`。只可搭配 `from_step`、`limit` 和 `history_allow_incomplete`。每行对应一次会话起点或保存过的步骤，同一步的多个 KRA 摘要合并到 `kra_sha256` 数组。`step` 和 `method` 定位事件，`session_id`、`session_start` 和 `parent_step` 标识所在会话、起点和接续前的末步。仅封存后、末步有已提交的保存记录时，该行 `can_resume=true`。实际打开还要核验所选文件与写入权。
- 指定 `stroke_step` 可读一笔的目标、输入笔刷参数、点数、峰值笔压及最多 24 个等间隔采样点（含首尾）。v7 有记录时另报 `brush` 摘要。原始笔迹保留在时序中。
- 指定 `history_step` 时在独立的临时离屏实例中恢复并返回 PNG。可加 `compare_to` 对比同尺寸的参考步骤，依次显示参考、当前和差异，按原始观察分辨率返回 `changed_pixels` 与 `changed_bounds`。`max_side` 每幅取 32 至 2048，默认 640。`exe` 可指定支持该格式的程序。该模式与分页和筛选互斥，临时实例关闭自动建档。

**笔刷与资源。** 支持 `brush_resources` 且启用采集时，`input.stroke` 保留原始输入。`engine_stroke` 另从落笔前的快照中读取实际笔刷引擎、预设设置、前背景色及色彩空间、尺寸、流量、透明度、混合模式、通道限制、选区范围、镜像和动态曲线。原始点列可直接使用时 `sample_source=params`。平滑、收锋或速度曲线改变采样时，尽量以 `samples_sha256` 引用解析后的 JSON 点列（最多 65,536 点）。`preset_sha256` 引用 Krita 设置 XML。可序列化的链接笔尖、纹理等资源独立保存，按 SHA-256 在同一作品内复用。每笔引用的资源原始字节合计上限 16 MiB。

| `brush` 字段 | 解读 |
| --- | --- |
| `capture` | `resolved` 表示普通 `paintbrush` 的配置已解析。依赖画布资源、其他引擎、采样或资源不全时为 `partial`。`gui_tablet` 或无法采集时为 `unavailable`。 |
| `read_scope`、`selection_scope` | 普通画笔基于目标层绘制。涂抹混色等引擎标为 `unknown`，可能跨层取样。选区另标 `none`、`global` 或 `local`。不能仅凭笔迹外框判断后续是否受影响。 |
| `seed_mode`、`deterministic` | 离屏引擎可记录笔尖与整笔随机源，区分 `captured` 和 `replay`。前台及 GUI 路径为 `native_unobserved`。插件随机性、画布资源及笔尖调度仍可能变化，`deterministic=false`。 |
| `resource_count`、`resource_sha256` | 查询时核验全部引用的长度与摘要，仅返回资源总数及前 8 个键。资源缺失或损坏会使该笔详情查询失败。按步恢复分层像素不依赖重新运行画笔。 |

本期可以追溯笔迹和恢复历史状态，尚未提供替换旧笔、重算后续笔序或动画时间轴的操作。真实时序的步号包含图层调整、接管、撤销和会话起点，不能直接当作笔数或动画帧号。

**按部件查笔迹。** 支持 `history_marks` 且时序启用时，`input.stroke` 和 `layer.fill` 可传 `part`。部件名 1–96 字符，无首尾空白或控制符，建议沿用「人物/左眼/虹膜」这样的完整名称。批次可指定默认部件，组合绘画可在 `paint` 或 `fill` 项指定。单笔有自己的名称时优先使用。未建档时不接受显式命名。画透明蒙版使用 `layer.mask`。

新档每次笔迹、填色有独立的 32 位小写十六进制 `mark_id`。单次调用返回入队标识，带名称的批次或组合回复在 `marks` 中按操作和笔序列出。只有从档案查到事件才说明已经提交。v7 的 `mark` 表与事件同事务写入，跨会话接续后可统一检索。查询结果中 `layer_uuid` 是当时的实际目标，与当前活动层可不同。部件归属保留创作时的意图，不能推断是否仍可见。撤销、重做、画师合并修改均不产生新标识。

列表结果 `mark_index=true` 时，可传 `part` 精确匹配，兼容 `method` 和分页。也可仅传 `mark_id` 查对应事件。两种查询都可以用 `history_allow_incomplete=true` 读取活动档案中已提交的步骤。旧档没有索引时仍可用普通目录和步号，要求部件查询会收到明确错误。

```powershell
./krita.ps1 history-inspect $archive --method input.stroke --limit 20
./krita.ps1 history-inspect $archive --part '人物/左眼/虹膜' --limit 10
./krita.ps1 history-inspect $archive --stroke-step 3
./krita.ps1 history-inspect $archive --versions --history-allow-incomplete
./krita.ps1 history-inspect $archive --history-step 16 --compare-to 0 --out-image comparison.png
```

指定 `history_step` 时可以传原画坐标 `crop_rect`。若同时传 `compare_to`，两幅图取相同区域，差异只统计该区域，边界仍用原画坐标。

### MCP 创作记录

`krita_call_log` 由客户端实现。默认关闭，按当前 MCP 连接与画布分别控制。原生时序照常独立运行。CLI 的 `call-log` 只支持读取。

| action | 输入与结果 |
| --- | --- |
| `start` | 已建档的画布传 `binding` 或 `session_id`。默认在时序旁新建同名 `.calls.jsonl`。可用 `path` 指定已有目录里的新文件。返回日志与原档位置。省略 `mode` 或传 `basic` 只存日志。`full` 加存 PNG、试笔和批注。 |
| `status` | 传原路由查询 `enabled`、已写条数 `calls`、进行中数量 `pending`、步号关联 `linked` 和记录错误 `error`。 完整模式另有 `observations`，包含附件目录、`images`、`notes`、`failures`、`last_error`。 |
| `note` | 完整模式传原路由、`text`（1–800 字）和可选 `kind`（`decision` 默认、`feedback`、`revision`、`review`）。可给本连接的 `call` 或已提交的 `history_step`，两者同传时须互相吻合。省略两者则用最近核对的步骤。 |
| `stop` | 传原路由停止接收新记录。已开始的调用完成后写入。断开绑定、关闭或切换离屏文档、关闭服务也会结束对应记录。 |
| `read` | 只需 `path`，可按 `filter_tool` 精确工具名或 `history_step` 查找。`limit` 为 1–100，默认 20。把返回的 `next_call` 作为下一页的 `from_call`。尾行写入未完成时返回 `incomplete_tail`。 |

每行只选取工具名、相对时间、耗时、结果、观察参数、图层标识摘要和相关步号。`offset_ms` 是从本段记录开始到调用开始的单调时钟毫秒数，旧日志可能缺失。`ms` 是调用耗时。两者可辅助后期定位观察与操作之间的间隔，无法推断每一笔的真实时机或停顿原因。连接检查、控制开关、历史查询、离线图片对照和其他连接的行为不计入。JSONL 不保存图像、点列、绑定、路径、对话和错误原文。当前 MCP 的视觉回包仍可传图。日志与原生时序均可能透露作品信息。

完整记录在日志旁的 `observations/<observation_id>/` 保存 `index.sqlite` 与按 SHA-256 去重的 PNG。完整模式会保留原图对照和可见图片，批注仅收录明确提交的内容。按 `call` 关联时，未确认的步号留空。附件写入失败标记 `attachment=missing`，不重试落笔。操作记录与影像一同迁移，停止后从 [archive](../.agents/skills/artlab-paint/references/archive.md) 读取。

观察看 `at_step`，写入看 `first_step` 至 `last_step`。客户端核对本次操作前后已提交的原生事件类型和数量，依赖同一画布单写者。并发、外部修改或提交滞后导致无法核对时，`unlinked` 表示不能用该条定位时序。批次失败时 `completed` 仅表示已确认笔数，不能重放整批。日志异常不改变画笔结果。详见[调用记录验收](../specs/024-creative-call-log/spec.md)。

### 图层操作

普通绘画模式支持以下图层操作。前台可用范围和 UUID 参数见[前台操作](#前台操作)。离屏编辑已有图层仍传 `name`，不接受 `target_uuid` 和 `reference_uuid`。

MCP 的建层、导入、复制、更新属性、排序、删除和向下合并成功后，默认用 `layer_count` 代替完整 `layers` 数组。新建、导入和复制保留 `layer`，更新和排序能按 UUID 或名称唯一定位时也返回该层。删除、合并后不要推测新目标。需要原有完整回复时传 `include_layers=true`，或用 `krita_layer_list` 查询层级及边界。CLI 默认返回原有完整结果，可用 `--no-include-layers` 精简。此选项只在客户端生效。

1. `layer.create` 支持 `layer_type="group"` 创建图层组。离屏创建时，`above` 和 `below` 可用 `reference_layer` 指定参照层，`inside` 必须指定已有组，`top` 与 `bottom` 不接受参照层。`above_layer` 仅用于 `above`，与 `reference_layer` 互斥。
2. 透明锁定与剪贴：`alpha_locked` 对应 `KisPaintLayer::setAlphaLocked`，`inherit_alpha` 对应 `KisLayer::disableAlphaChannel`，两者在 `layer.create`、`layer.update`、`layer.import_image` 均可配置并接入撤销栈。
3. `layer.import_image` 仅在离屏 `paint` 模式可用。读取图像后转换为 RGBA8，按 `width`/`height` 或 `fit_canvas`（互斥）平滑缩放后按 `offset_x, offset_y` 写入新建颜料层。`layer.duplicate` 与 `layer.merge_down` 各以单步撤销提交。
4. 非破坏性导出：`document.save(copy_only=true)` 与 `document.export` 均不改变主文档的 `path` 与 `modified` 状态。`document.export` 导出 `.png` 时支持 `layer_name`、`layers`（互斥）与 `crop_rect`；导出 `.kra` 时仅允许导出完整文档副本。

真实像素模式沿用协议 2.0 全部不变量：倍率 `S` 表示逻辑格边长像素数；所有像素层维持完全不透明的正常混合与二值透明度；超出 `max_colors` 直接返回 `-32003`；KRA 使用 `krita_agent_true_pixel` 注解持久化网格、调色板及分层绑定；`pixel.palette` 联动改色与各 `pixel.*` 命令均接入撤销栈。

## 观察、深度笔刷、试笔样张、连续笔迹与邻域取色

### 画布观察与局部坐标标尺

`canvas.observe` 支持读取整幅图像投影、单个图层（`layer_name`）或指定图层子集（`layers`，非空数组，与 `layer_name` 互斥）。指定 `layers` 时，服务端在内存离屏中按文档自下而上的栈序临时合成所列图层（即使该层在文档中 `visible=false`，仍按其当前 `opacity` 和 `blend_mode` 合成），不修改主文档可见性及录制流。`crop_rect` 与 `crop_grid_rect` 互斥。

`view_scale` 为 1 至 32 的整数，默认 1。`show_grid` 与 `show_rulers` 在 `paint` 与 `true_pixel` 两种模式下均可用：`paint` 模式下标尺以画布像素坐标编号并自适应挑选不重叠刻度间距，参考网格按 `grid_step_px`（4 至 1000，默认 100）绘制；`true_pixel` 模式下网格与标尺沿用逻辑格坐标并忽略 `grid_step_px`。网格与标尺仅绘制于返回 PNG。

### 按需选择反馈

`krita_review_canvas`、`krita_study_canvas`、`krita_stroke_batch` 和 `krita_paint_sequence` 共用顶层参数 `response_mode`。MCP 默认 `visual`，CLI 用 `--response-mode`，默认 `analysis`。仅改变客户端观察结果。未请求观察的批次或组合仍只回执行结果。

| 模式 | 观察结果 |
| --- | --- |
| `visual` | PNG 和定位信息。每格保留 `source` 与 `rect`，与顶层相同的 `area` 只写一次，倍率由尺寸推算。原图复查跳过统计和热点排序，默认看原图、现稿。有前版时将其放在中间，已指定四格图层组合时保留原图和现稿两格 |
| `analysis` | 原有图文回复。原图复查带色彩、明暗、边缘和分区变化统计。其他多视图保留每格的完整坐标和倍率 |
| `summary` | 无 PNG。复查只取统计，多视图可记住一帧或查询变化范围。不可指定 `out_image`，原图复查省略 `panels` 和 `layer_views`。单层批次须带 `study` 或 `auto_review=true`，组合须含 `review` |

原有 `summary_only=true` 在支持该选项的工具上等价于 `response_mode=summary`，与 `visual`、`analysis` 冲突。仅观察结果随模式改变。无论取图还是取摘要，组合都会停在首个观察点，后续动作不会排队。暂停、报错和部分执行仍返回相应的进度或诊断。

### 局部观察与落笔反馈

**MCP 观察明细。** 只有 `krita_layer_contribution` 和带 `sections` 的 `krita_review_canvas` 会按需展开文字。传 `include_details=true` 可直接读取原有结构。复查的 `response_mode=analysis` 始终返回完整分析。图片、面板、坐标及笔后反馈不变，CLI 和原生接口沿用原有格式。

- 回包有 `detail_id` 时，同一 MCP 连接内调用 `krita_feedback_details`，只传该 ID，可取回当次完整文字。查询不读画布、不重复发图，不参与时序或绘画日志。ID 在换稿后仍可用，断开连接后失效。未知 ID 报参数错误。
- 简版图层贡献用 `stack_count` 表示所列附近图层数，保留 `stack_truncated`、目标层索引和逐点测量。图层列表 `stack` 与逐点 `samples[].stack` 在明细中。
- 简版截线保留各来源的边界数量、歧义、截断和比较结果。明确的单边给出位置、方向及可用的软边宽度，双边给出区间宽度和阈值侧。完整候选 `edges` 和区间 `runs` 在明细中。
- 每条连接为压缩后的原文和条目开销预留最多 32 MiB 预算，无持久化。文字无法缩短、空间不足或保存失败时直接返回原文，不替换已发出的 ID。

普通绘画模式下，前台请求带 `binding`，离屏请求带 `session_id`。坐标以原画布为准。原生 `canvas.focus` 和 `canvas.contribution` 只读，支持暂停期间观察。两者返回文档代次、画面版本、画布尺寸和分格 PNG，`clear` 只返回清除确认。每格 `max_side` 默认 512，范围 32 至 1024，不放大。可用 `summary_only=true` 省略拼图。CLI 输出用新的 `--out-image` PNG 路径。完整调用记录可保存观察图，不保存基准句柄或 Base64 文本。

**持续关注。** [`canvas.focus`](../specs/042-canvas-focus/spec.md)（`krita_focus_canvas`，CLI `focus`，能力 `canvas_focus`）以 `action=set` 和 `regions=[{x,y,width,height},…]` 保存 1 至 4 处原尺寸合成图。区域须在画布内，总面积最多 4,194,304 像素。整图超过 64 × 1024² 像素时仅支持摘要。一个绑定或会话保留一组，工作区最多四组，超出淘汰最早的一组。

- `look`、`rebase`、`clear` 只传 `focus_id` 指定已有区域。`look` 不推进基准，`rebase` 对比旧帧并返回新的标识。成功替换、清除或失去原文档与连接身份后不能沿用旧标识，失效报 `-32003`。
- `regions` 按原顺序列出区域，对比时含 `changed_pixels` 和 `changed_bounds`。预览含整图和各区当前图，对比时另有 `before`、`difference`。`panels[].rect` 是拼图位置，`area` 是画布区域，`region` 从零计。基准版本见 `reference_revision`。
- `krita_stroke_batch` 顶层可用 `focus_id` 替代 `study` 或 `auto_review`。先校验基准，再依次落笔，最后回看整组。错误中的 `completed` 表示已确认笔数。笔后复查失败不会回滚。

**截线。** [`krita_review_canvas`](../specs/043-edge-measurement/spec.md)（CLI `review`）可传 `sections`，最多 8 条。每条含 `start`、`end` 两个不同的 `{x,y}`，可用小数，须在裁片首末像素中心内。`channel` 选 `luma`（默认）、`red`、`green`、`blue`、`alpha`。`levels` 为 1 至 4 个递增整数，范围 1 至 254，默认 `[128]`。红绿蓝和明度在白底合成后读取。各阈值返回 `current`、`reference`、可选 `before` 的边界位置、方向和区间宽度，适用时另报软边宽度。`vs_reference` 与 `vs_before` 从起点向终点为正。候选过多或阈值不明确时标记 `ambiguous`，不强行配对。仅在客户端测量，不生成笔迹。

**图层贡献。** [`canvas.contribution`](../specs/044-layer-contribution/spec.md)（`krita_layer_contribution`，CLI `layer-contribution`，能力 `layer_contribution`）要求唯一 `layer_name` 和画布内的 `crop_rect`，最多 4,194,304 像素。可提供至多 16 个裁片内整数坐标 `samples`。在副本核对合成基准，再排除目标颜料层。四格依次是当前合成、目标自身蒙版后的投影、排除目标的合成和增强差异图。`raw_pixels`、`projected_pixels`、`changed_pixels` 分别统计原始非透明、投影非透明、排除目标会改变合成的像素。附近图层栈至多 17 项，采样点另报蒙版、选区和各层透明度。副本保留完整图层树，受静态节点类型、整图 64 × 1024² 像素、512 节点和 1 GiB 估算数据量等限制。

**笔后反馈。** [`input.stroke`](../specs/045-stroke-feedback/spec.md)（能力 `stroke_feedback`）可选 `feedback=true`，仅限原生 `engine_stroke` 的颜料层。客户端可自动补齐派发方式。原生端最多处理 65,536 个路径采样点，测量区域最多 4,194,304 像素，超过预算起笔前拒绝。`impact` 含 `area`、`target` 和 `visible` 的变化统计、`hidden_pixels`、选区状态、首中尾法向宽度估计和 `touches_edges`。仅比较测量窗，散布等效果可能落在窗外。`available=false` 表示笔后观测失败，笔迹已提交。单层、组合批次和 CLI 绘画文件按笔设置，在 `impacts` 中按零基索引取回已确认笔的结果。未开启时不做额外测量。详见[操作示例](../.agents/skills/artlab-paint/references/perception.md)。

### 多视图观察与分批修正

**观察。** [`canvas.study`](../specs/011-observation-and-revision/spec.md)（MCP `krita_study_canvas`，CLI `study`）从同一时刻的画布生成一张 PNG。默认取整幅合成画面，可用 `layer_name` 隔离一个名称唯一的图层。蒙版请观察其父层。可用顶层 `crop_rect={x,y,width,height}` 限制读取与比较范围，取画布内的交集，最多 67,108,864 个像素。不会改变前台视角、选区、颜料、撤销或录制。

**记住与对照。** `remember=true` 保存此次读取的原尺寸区域，返回 32 位十六进制 `reference_id`。下一次传入 `compare_to` 可直接沿用该区域，或取其中的子区域，也可同时记住新画面。参考帧限同一文档代次、会话或前台绑定，以及同一合成图或图层 UUID。超出范围、跨目标或过期返回 `-32003`。每个工作区最多暂存 4 帧，合计不超过 256 MiB，按存入先后淘汰。切换文档或绑定失效时清空。参考帧仅用于对照，恢复作品用撤销、KRA 或[原生历史](#从原生历史续画)。

**面板。** `views` 可传 1 到 6 项，默认 `[{}]`。`columns` 为 1 到 3，默认四幅排两列，其他情况最多三列。`max_side` 是每幅图的长边上限，取 32 到 4096，默认 640。整张 PNG 最多 16,777,216 个像素。

| 每项参数 | 效果 |
| --- | --- |
| `layers` | 在 `current` 面板指定 1–64 个名称唯一且不重复的图层，沿用 `canvas.observe` 的多层合成。包含显式选择的隐藏层，依照图层栈顺序合成，不改实际显隐。不能与顶层 `layer_name` 或本格 `focus_changes` 同用。各组合裁片合计最多 67,108,864 像素。记忆和变化统计仍针对顶层合成图。 |
| `overrides` | 在完整图层树的副本里[预览临时图层属性](#预览临时图层属性)。每格 1–64 个不同目标。与本格 `layers` 互斥，沿用相同的来源限制与合计裁片预算。 |
| `source` | 默认 `current`。`before` 读取参考，`difference` 显示不透明差异图，两者都需要 `compare_to`。差异图的每个颜色通道取该通道与透明度的绝对变化量中较大的值。 |
| `mode` | 默认 `color` 原色。`grayscale` 取与直方图相同的亮度，`values` 归到最接近的 0、64、128、191、255 五档。`saturation` 显示 HSV 饱和度，`red`、`green`、`blue` 单独显示通道。`alpha` 用黑到白表示透明到不透明，`edges` 突出相邻亮度和透明度的变化，`blur` 缩到约五分之一后放回，便于查看大形。 |
| `mirror`、`view_scale` | 水平镜像只改变该面板。倍率取 1 到 16 的整数，默认 1，受 `max_side` 限制。缩小用平滑采样，放大用最近邻。 |
| `crop_rect` 或 `focus_changes` | 裁片坐标始终是原画布绝对坐标。`focus_changes=true` 需要 `compare_to`，按变化外框加顶层 `padding` 显示，默认 24 像素，可取 0 到 2048。没有变化时显示当前观察区域。 |

返回 `area`、画布尺寸、`document_generation`、`frame_revision` 和 `panels`。完整面板记录来源、模式、镜像状态、原画区域 `area`、拼图位置 `rect`、实际倍率 `scale_x` 和 `scale_y`。精简面板省略 `area` 时用顶层区域。以 `rect.width/area.width` 和 `rect.height/area.height` 分别计算实际横纵倍率。定位面板像素时，令 `i=x-rect.x`，镜像时再取 `i=rect.width-1-i`。对应原画像素中心落于 `area.x+floor((i+0.5)/scale_x)`，纵向同理且不翻转。缩小图只能近似定位。

有参考时另返回 `reference_revision`、`changed_pixels` 和原画坐标下的 `changed_bounds`，无变化时外框为 `null`。比较在生成面板之前逐像素检查原尺寸观察图的四个通道，包含全透明像素中的颜色。版本号只供参考，画面是否改变以实际比较为准。

**分批落笔。** `krita_stroke_batch`（CLI `stroke-batch`）一次接受 1 到 128 笔 `strokes`。离屏指定 `target_layer`，前台指定 `binding` 和 `target_uuid`。每项沿用 `input.stroke` 的 `points` 与笔刷参数，由客户端统一指定目标和 `engine_stroke`。单笔不接受 `session_id`、`binding`、`target_layer`、`target_node`、`target_uuid`、`dispatch_mode` 或 `return_canvas`。可选的 `study` 对象沿用上述观察参数，自动使用同一会话。成功返回 `ok`、`completed`，请求观察时另有 `canvas`。

批次顶层的 `auto_review=true` 与 `study` 二选一。自动模式在落笔前记住合成图，末笔后通过同一目标取整图、修改前局部、当前局部和差异，后面三格自动聚焦变化框并外扩 24 像素，最多放大 2 倍。每格长边最多 384。无变化时回到全图。可将 `canvas.compare_to` 作为下一次观察的参考 ID。会占用一个短期参考帧，离屏自动模式需要原生 `guarded_strokes` 能力。

CLI 用 `--strokes` 传 JSON 数组，或用 `--strokes-file` 读取 UTF-8 文件。`--study` 接受 JSON 对象。`study` 和 `stroke-batch` 均可用 `--out-image` 保存 PNG，后者无自动复查时默认附加 `study={}`。以下是已有离屏会话中的一次只读观察。

```powershell
./krita.ps1 --session-id $id study --remember --views '[{},{"mode":"values","mirror":true},{"mode":"edges"}]' --out-image overview.png
```

客户端先验证整组参数，有参考、图层或裁片时还会小图试读。各笔独立提交、录制和撤销，实际笔刷、画布状态或最终拼图仍可能在执行时失败。执行中断时，错误的 `data` 提供 `phase`（`preflight`、`stroke`、`study` 或 CLI 写预览时的 `output`）、`completed` 和 `requested`。`completed` 只计收到确认的笔数，通信超时时最后一笔可能已落下。预览保存失败时笔画已提交，不能重放。先前笔迹保留，客户端不重试、不自动撤销、不切换实例。历史会话回放按顺序展开成功的离屏批次，跳过观察、前台请求和已标记失败的批次。需要还原中断前的部分笔迹时使用原生录制或历史。

#### 预览临时图层属性

原生能力 `study_overrides`。在 `canvas.study` 的 `views` 或实时 `krita_review_canvas` 的 `layer_views` 中按格传 `overrides`。前者也适用于单层批次的 `study` 和组合绘画的 `review`。每个目标指定唯一的 `layer_name`，并提供至少一个临时属性。每格从实际图层树独立开始，未指定的属性保持原值。

| 属性 | 预览效果 |
| --- | --- |
| `visible` | 布尔值。只改变目标自身的显隐。若父组隐藏，需在同一格另列父组并显出 |
| `opacity` | 0 至 1 的不透明度，按 `layer.update` 的规则舍入到 0 至 255 |
| `blend_mode` | 当前文档支持的混合模式 ID，可由 `layer.blend_modes` 查询 |

以下 `views` 依次查看真实画面、去掉前景、再去掉独立投影和更换叠色。保留图层栈、选区和编辑目标，预览不写入颜料、撤销栈或绘画时序。

```json
{"views":[
  {},
  {"overrides":[{"layer_name":"前景","visible":false}]},
  {"overrides":[{"layer_name":"前景","visible":false},{"layer_name":"影","visible":false}]},
  {"overrides":[{"layer_name":"前景","opacity":0.4,"blend_mode":"multiply"}]}
]}
```

仅普通绘画模式，可选静态颜料层或组。副本按[图层贡献](../specs/044-layer-contribution/spec.md)的文档限制核对静态图层树、蒙版类型、节点数和内存，整图不超过 67,108,864 像素、512 个非虚拟节点和 1 GiB 估算数据。使用多视图的裁片预算。每个临时面板都要复制图层树，减小 `crop_rect` 可降低合成成本，无法绕过文档限制。副本不能复现当前裁片时拒绝返回猜测画面。

响应面板回显本格的 `overrides`。`remember`、变化框、参考帧和原图差异统计只依据实际画布。`source=before`、`source=difference` 或 `focus_changes=true` 请放在其他格，不得在顶层传 `layer_name`。观察不应用临时方案。完整调用记录中按图层名的单向摘要和临时属性区分各格，基础日志仅记录各格临时目标数。

单层离屏批次带临时属性时，试读和末尾观察都校验实例与文档代次，每一笔还校验目标 UUID。组合绘画预检会计入计划新建的层，先核对混合模式。若面板仅引用待建层，尝试用已有唯一名称的层按原显隐试读副本。找不到可用层时，部分副本限制只能在真实观察时核对。运行中止时按回执判断已完成的笔迹，不重放整批。

### 组合绘画与观察点

客户端 `krita_paint_sequence`（CLI `paint-sequence`）在同一普通画布上依次执行 `operations`。明确指定一个前台 `binding` 或离屏 `session_id`。CLI 接受 `--operations` 或 `--operations-file`，内容都是 JSON 数组。可参考[可运行示例](../.agents/skills/artlab-paint/examples/sequence.json)。数组含 1–129 项，最多 128 次编辑，每笔各占一次。

| `op` | 字段与行为 |
| --- | --- |
| `create` | `name` 唯一，在根组顶部建颜料层。可指定 `visible`、`opacity` 和 `blend_mode` |
| `update` | 指定目标颜料层，修改上述三个属性中的一项或多项 |
| `paint` | 指定目标和 `strokes`，与单层批次共用笔迹参数 |
| `alpha` | 指定目标，调用 `selection.alpha`。与下两项均可带 `mode` 和 `feather` |
| `polygon`、`rectangle` | 传套索 `points` 和可选 `curve`、`antialias`、磁性 `snap_radius`，或矩形 `rect={x,y,width,height}` |
| `fill` | 指定目标和 `color`，可带 `opacity`。填当前选区或传套索参数及 `feather` 直接填色。计一次编辑，不计笔迹，保留全局选区 |
| `clear` | 清除全局选区 |
| `review` | 可传 `study`。返回图像或摘要后结束本次调用，后续操作不执行、不排队 |

操作目标三选一。前台已有层传 `target_uuid`，离屏已有层传 `target_layer`，本次新建层传 `created` 和此前的建层名称。已存在选区时，含选区修改的序列默认在写入前拒绝。确认可改后才传 `allow_selection_change=true`。需要清除时显式安排 `clear`。

原生端通过 `selection_alpha`、`study_layers` 和离屏 `guarded_operations` 报告支持情况。离屏客户端给上述写入和观察发送成对的 `expected_run_id`、`expected_document_generation`，按名称寻址的写入另带 `expected_layer_uuid`。前台各步沿用绑定校验。预检覆盖全部动作的参数、图层与观察引用。笔刷资源、动态选区和实际合成仍可能在执行中失败。

返回 `requested`、`completed` 分别指计划和确认的编辑数，`strokes_completed` 单列笔数，`created` 列出新层名称与 UUID。观察返回 `reviewed=true` 和 `canvas`，或用 `out_image` 另存新 PNG 并返回 `preview`。从零起算的 `next_index` 与 `remaining` 指向未执行的数组项。出错时检查 `phase`、已确认进度和可用的 `operation_index`、`stroke_index`。逐项撤销、时序、停笔与单层批次相同。不会自动清选区、重试或回滚。回放只展开成功离屏调用到首个观察点为止。

单层批次、组合绘画和 CLI `paint` 的每笔可设 `bezier=true`。使用画布坐标，首点后接一组或多组「控制点、控制点、端点」。控制点只给 x、y，传感器值和 `dt_ms` 写在端点。每段依弧长分配压力、倾角及该段总时长。细分时控制点离弦段不超过 0.15 像素且弦长至多 3 像素，每笔最多 8192 个采样点。可带笔锋，不叠加 `smooth`。原生端收到一条连续的 `input.stroke`。

### 参考图与局部复查

`krita_review_canvas` 的 `layer_views` 可以追加 1–4 个实时图层组合，和 `panels` 合计最多 6 格。基础面板按[反馈模式](#按需选择反馈)选择，`analysis` 配合图层组合时默认展示 `reference`、`current`。每格在 `layers`（1–64 个图层名）和 [`overrides`](#预览临时图层属性) 中选一项。可选 `mode` 为 `color`、`alpha` 或 `impact`。后者是白底上该格与实际合成的逐通道绝对差。所有画布面板来自同一次 `canvas.study`，按 `layers_0` 起标识新增面板，附原请求层名或临时属性和模式。不能与摘要或 `current_path` 同用。分析模式下统计仍比较原图与实际合成。

以下是客户端选项，原生 RPC 仍使用原有参数。默认保留直接图片。MCP 的 `krita_study_canvas`、`krita_observe_canvas` 和 `krita_review_canvas` 可传 `out_image` 将 PNG 写到本机已有目录中的新路径，只返回路径和元数据。CLI 用 `--out-image`，原有 `observe`、`study` 等命令沿用可更新预览文件的行为，新的 `review` 拒绝覆盖任何已有文件。

`summary_only=true`（CLI `--summary-only`）与图片输出互斥。`study` 或带 `auto_review` / `study` 的批次在顶层传入，原生仅返回小预览给客户端，原尺寸参考、变化框和变化数不受缩放影响。客户端剥离预览。适合记住一帧或检查改动范围。图像仍经本地 IPC，面向 Agent 的响应不带图片数据。

用 `krita_review_canvas`（CLI `review`）做只读对照。文件路径相对运行客户端的目录或用绝对路径。不启动绘画、不对齐缩放、不导入图层。传入 `current_path` 时全程无需 Krita。

| 参数 | 用法 |
| --- | --- |
| `reference_path` | 必填，原图或已导出的基准帧。客户端只缓存最近一张解码后的参考，按路径、文件标识、大小和修改时间刷新 |
| `binding`、`session_id`、`current_path` | 前台绑定、离屏会话、独立文件三选一。省略时沿用默认离屏路由。活跃画布读取合成图 |
| `previous_path` 或 `compare_to` | 可选，上一阶段的全尺寸文件，或同一活动目标的合成参考 ID。后者在一次原生请求内取前后两帧。用局部参考时传入其范围内的 `crop_rect` |
| `crop_rect` | 绝对坐标矩形，须在原画内，长边不超过 4096。有实时前后两帧时原生源拼图（含 4 像素间距）最多 16,777,216 像素。超出时分区读 |
| `panels` | 1 至 6 项，显式指定时使用所选面板。`analysis` 不带图层组合时默认 `["reference","current","difference"]`。可加 `previous`、`edges`、`heatmap`。差异、轮廓和热力图均对照当前与参考。轮廓青色为参考、红色为当前，重合处偏灰白 |
| `max_side`、`summary_only` | 单格上限 32 至 2048，默认 512，不放大。成图总像素上限 16,777,216。只取数据时省略 `panels`，跳过拼图和输出 PNG 编码 |

文件为同尺寸静态 PNG 或 JPEG，每张最多 33,554,432 像素。按 EXIF 方向读取，内嵌可转换的 RGB 配置时转到 sRGB，优先使用 sRGB 8 位导出图。统计基于白底合成后的原尺寸 RGB，在 0 至 255 的数值上计算。`median_rgb` 为逐通道中位数，`mean_luma` 使用 0.2126、0.7152、0.0722 加权。`luma_delta` 为相对参考的有符号明度差，`rgb_mae` 为通道平均绝对差，`edge_mae` 比较向右和向下两种明度差的最大绝对值。

可选 `reference_squint`、`current_squint`、`previous_squint` 面板便于对照大块明暗，前稿仍需 `previous_path` 或 `compare_to`。按白底合成后的明度生成灰度图，对原尺寸裁片做高斯柔化再缩放。面板返回的 `blur_radius` 为裁片长边的 1/180，单位为画布像素。用 `["reference","current","reference_squint","current_squint"]` 将原色和柔化灰度分两行对照。柔化仅用于显示，细线、等明度色边和狭缝可能消失。

观察区最多分为 12 × 12 块。`hotspots` 列出平均色差最大的至多三块。有前一阶段时，`improved` 和 `regressed` 分别列出偏差下降、上升最多的区域，各最多三块。返回的 `area` 均为原画坐标。压缩、颗粒和轮廓错位都会改变这些数值，请回看原色图判断。

```powershell
./krita.ps1 review --reference-path original.jpg --current-path now.png --previous-path earlier.png --summary-only
./krita.ps1 review --binding $binding --reference-path original.jpg --crop-rect '{"x":100,"y":80,"width":160,"height":96}' --panels '["reference","current","edges","heatmap"]' --out-image detail.png
```

### 结构化深度笔刷参数、自定义预设与试笔样张

`brush.set`、`brush.save_preset`、`brush.preview` 与 `input.stroke` 统一支持 14 项结构化深度笔刷参数，`brush.get` 在活动预设引擎支持时以同名键返回当前生效值：

| 参数 | 类型与范围 | 说明 |
| --- | --- | --- |
| `tip_shape` | `"square"` 或 `"circle"` | 自动笔尖几何形状。 |
| `softness` | 数值 `0.0..1.0` | `0.0` 为硬边，`1.0` 为最大羽化软边。 |
| `spacing` | 数值 `0.01..5.0` | 笔尖印迹间距比例。 |
| `auto_spacing` | 布尔值 | 启用或关闭自动间距。 |
| `ratio` | 数值 `0.05..1.0` | 笔尖纵横扁率，`1.0` 为正圆或正方形，小于 `1.0` 为扁平笔锋。 |
| `angle` | 数值 `0.0..360.0` | 笔尖初始角度，单位度。 |
| `follow_drawing_angle` | 布尔值 | 笔尖角度随运笔切线方向旋转。 |
| `pressure_size` | 布尔值 | 压感控制笔刷直径开关。 |
| `pressure_opacity` | 布尔值 | 压感控制不透明度开关。 |
| `smudge_mode` | `"smearing"` 或 `"dulling"` | `colorsmudge` 引擎的涂抹混色模式。 |
| `smudge_length` | 数值 `0.0..1.0` | `colorsmudge` 涂抹拖曳长度。 |
| `color_rate` | 数值 `0.0..1.0` | `colorsmudge` 新颜料混入率，`0.0` 表示无颜料纯混色。 |
| `scatter_x`、`scatter_y` | 数值 `0.0..5.0` | 横向与纵向笔迹散布系数。 |

`brush.save_preset` 基于 `base_preset`（省略时取当前预设）克隆并应用参数覆盖，生成 200×200 预设图标，将 `.kpp` 保存至当前配置目录的笔刷资源库，并按 `activate`（默认真）切换为活动预设。

`brush.preview` 在临时 `KisImage`（默认 `480×200`）上跨三段底色绘制一条 S 形曲线，压感由 `0.10` 升至 `0.95` 再回落至 `0.12`。返回原生 PNG 与 `brush` 元数据。离屏会话可指定 `output_path`。前台传入 `binding` 时，试笔不启动创作、不改活动文档和画师的工具，也不占用撤销或重做历史。

选择材质笔刷时可以先只传预设名、颜色和大小试笔。对预定义笔尖设置 `tip_shape`、`ratio` 或 `softness` 会换成自动笔尖，可能失去原有的笔头纹理。需要单点印迹时传一个点。试混色时应让笔尖划过同层已有的颜料，跨层取色取决于具体预设。

### 真稿试笔与动态曲线

`brush.preview` 传 `points`、`crop_rect` 和目标（离屏 `target_layer` 或前台 `target_uuid`）后在克隆文档试画，使用原画布绝对坐标。裁片最多 16 Mi 像素。不传样张的宽高和 `output_path`。结果含 PNG、裁片、源合成裁片的 `source_sha256`、文档代次、画面修订号和目标 UUID。MCP 和 CLI 另支持 `bezier` 与 `variants`，后者可追加 1–3 组笔刷、颜色或动态参数覆盖。同一条路径在彼此独立的副本中试画，标识不一致时取消比较。多格结果按 `variant` 从 0 编号，合计含间距至多 16 Mi 像素。PNG 只供观察。正式笔迹仍需独立提交。

`input.stroke` 和画稿试笔的 `dynamics` 含 `size`、`opacity`、`flow`、`speed` 中至少一条，分别传 2–32 个等距值。前三项为 0–1 倍率，使用原生距离曲线，覆盖该通道压力映射。速度单位为画布像素/毫秒，范围 0.01–20，覆盖点的速度和时间，改变笔刷感应及 `duration_ms`。返回行程 `stroke_length_px`。仅支持 `paintbrush` 与非零行程。原生笔迹指定 `dispatch_mode=engine_stroke`，客户端在使用曲线时默认选择它。

### 连续笔迹与邻域均值取色

`input.stroke` 可临时覆盖上述笔刷参数，执行完成后保留画师的原笔刷、前景色与活动层。启用 `smooth` 且至少有 3 个点时，对长于 6 像素的线段做向心 Catmull-Rom 样条细分，并插值压感与倾斜。

`taper_start` 与 `taper_end` 各取路径长度的 `0..0.49`，默认均为 0。收锋会衰减原始压力，最低乘数为 0.05。ArtLab 在短于 24 像素的收锋段内补充采样，保留中段压力和总时长。预设决定压力如何影响笔迹。需要笔宽变化时可用 `b) Basic-5 Size`，需要定宽渐淡时可用 `b) Basic-2 Opacity`。预设对笔径、透明度和流量的响应可以各不相同。

`color.sample` 支持 `radius`（整数 `0..64`，默认 `0`）与 `blend`（数值 `0.0..1.0`，默认 `1.0`）。`radius > 0` 在 `paint` 模式下对裁剪于画布内的圆形邻域（`dx*dx + dy*dy <= r*r`）计算按 Alpha 加权的 RGB 均值并在结果中返回 `sampled_pixels`；`true_pixel` 模式下传入 `radius > 0` 返回 `-32602`。启用 `set_foreground=true` 且 `blend < 1.0` 时，新前景色按 `round(old_fg * (1 - blend) + sampled * blend)` 混合写入。

以下命令在已有的独立会话中检查画笔与当前画布。将 `study` 换成创建时返回的会话名。

```powershell
./krita.ps1 --session-id study brush-get
./krita.ps1 --session-id study selection-info
./krita.ps1 --session-id study observe --show-rulers --grid-step-px 64 --out-image .\build\study.png
```

## 录制、过程查看与回放

### 从时序生成过程视频

`video-export` 和录制扩展中的 `krita_video_export` 接受已封存的 v7 `.artlab`，按真实事件顺序导出。将文件路径传给 `recording_dir`，`output_path` 指向新 MP4。全程只读，导出单条无声 H.264 视频流。导出长片推荐 CLI，MCP 由客户端决定超时时间。历史 v4–6 档案沿用旧版便携包，尤其是需要原生恢复合成的步骤。

| 参数 | 时序文件的行为 |
| --- | --- |
| `from_step`、`to_step` | 默认为 0 到末步。首帧基准取起点操作完成态，播放至终点完成态。保留可见的撤销、重做、图层调整和接管改稿。全局选区边框、软件面板和没有改变合成图的操作不入镜。 |
| `substrokes`、`show_cursor` | 默认开。按输入轨迹、笔压和笔宽分段显示本步产生的像素变化，每笔最多 12 段。单点或缺失路径时只显示结果。没有当时每个笔刷印迹的时间和随机状态。光标为位置提示，前后停留不带光标。 |
| `renderer` | 默认 `auto`，常见静态 sRGB 图层按变化块合成，支持普通图层组、透明蒙版和不透明底上的叠加。复杂混合、滤镜蒙版和非零图层偏移等自动调用独立离屏 Krita 恢复。显式 `native` 把所有需合成的步骤交给离屏实例，可能较慢。 |
| `timing_mode`、`fps` | 默认 `adaptive`、60 fps，可设 24–120 fps。默认给每个计划展示的状态一帧并加停留。`target_duration_s` 指定期望时长，可减少笔内帧，保留所有可见完成态。`fixed_rate` 可设 `frames_per_stroke` 或 `strokes_per_second`。`max_duration_s` 与必要帧数冲突时失败。 |
| `framing`、`codec_profile` | 时序默认 `tight`，`studio` 增加边框和笔尖余量。默认 `universal` 为 BT.709 YUV420P，奇数边补齐。可选 `archival_rgb` 无损保存呈现后的 RGB。透明区以棋盘格显示。 |

结果用 `history_strokes`、`visible_strokes`、`visible_operations` 分别统计起点之后的输入笔触、可见笔触与全部可见操作。`reconstructed_intermediates` 是实际采用的笔内中间状态数，`recorded_frames` 在时序模式下含计划的中间状态。`frames` 和 `duration_s` 是最终帧数和秒数。默认验证编码参数、快启和全片解码，`verified` 不表示画面逐像素等同原窗口。

`local_projections` 和 `native_projections` 给出合成次数。颜色取整可能存在细微差异。`effects` 中的 `stable_dissolve` 表示以固定空间阈值近似随机溶解，`native_random_dissolve` 表示离屏重算的颗粒可能随帧跳动。`history_sha256` 对应输入文件，`final_rgba_sha256` 对应最后一步的合成画面，未加光标、边框和棋盘格。交付时请同时抽查关键画面。

### 独立录制包

通过 `recording.start`、`recording.status` 和 `recording.stop` 控制录制。录制包包含 `manifest.json`、基准图 `base_NNNN.png`、操作记录 `events.jsonl` 与像素补丁 `patches.bin`。客户端可通过 `krita_video_export` 合成 MP4。

`recording.inspect` 可以在录制过程中或结束后读取操作记录，按步号重建画面。

| 参数 | 取值及含义 |
| --- | --- |
| `from_op`、`to_op` | 非负整数操作范围，`from_op` 默认 `0`，同时传入时须满足 `from_op <= to_op`。 |
| `layer` | 可选图层名过滤条件。 |
| `limit` | 整数 `1..500`，默认 `100`，限制本次返回的操作条目数。 |
| `at_op` | 可选非负整数步号。服务端刷新当前录制流后，基于基准图与增量补丁重建该操作完成时的画布投影。 |
| `crop_rect`、`output_path`、`return_image` | 均配合 `at_op` 使用。`crop_rect` 裁剪重建画面；`output_path` 以 `.png` 结尾并写出文件；`return_image` 指定 `at_op` 时默认为真，结果在 `canvas` 字段返回原生 PNG。 |

`krita_session_replay` 在独立离屏实例里重新执行历史绘画操作，跳过只读查询、预览切换、项目归属、录制控制与导出等操作。回放 `document.open` 会移除 `continue_history`，不向原时序追加。导入图层时按原会话的路径解析文件。重放结果受笔刷资源、素材和绘画引擎影响。逐像素核对应使用原始录制包或分层时序重建的画面。

回放变形时需保留成功响应的源层与结果层 UUID，后续操作以新会话对应的标识重演。回放跳过分支导出、画面复查、试笔和蒙版观察。

回放包含新建蒙版的调用时，请保留 `layer.mask` 创建成功时返回的 `mask_uuid`。回放器据此将后续替换或移除请求指向本次创建的新蒙版。日志缺少创建结果时保留原 UUID，找不到对应子节点就停止，不按名称推测。
