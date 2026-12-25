# 用存档回看一次创作

## 画之前

确认当前画布、编辑权及原生时序。在正式绘画的 **同一条 MCP 连接** 给 `krita_call_log` 传 `action=start`、`mode=full` 和当前 `binding` 或 `session_id`。检查 `enabled`、`history_path` 与 `observations.directory`。若连接只支持旧版开关，明确告知缺少观察附件。画师只想保留轻量日志时选 `basic`，或按要求关闭记录。

- `.artlab` 保存实际画布变化与笔迹。原生笔迹参数反映当次输入，笔刷动态、选区和遮挡还会影响最终印迹。
- `.calls.jsonl` 记录本连接的调用、范围、耗时与确认步号。只查摘要不会生成图片。独立文件之间的离线比较不属于当前画布。
- 完整模式在日志旁的 `observations/<编号>/` 保存附件索引、批注和实际返回的 PNG，包含试笔多格图、网格、对照、批次末尾的看稿等。相同内容在这次连接里只存一份。试笔图只表示看过方案，采用哪一格要核对后续落笔或当时批注。

## 画的过程中

有值得复看的取舍、画师明确提出的调整或修改结果时，用 `action=note` 和当前路由写一句简短批注。只记可核对的发现、取舍和反馈，避免抄写对话、路径或凭据。没有值得标注的变化时无需逐笔写。

```json
{"action":"note","session_id":"example","kind":"decision","call":12,"text":"第二格的暗边盖过了前景，采用第一格的细笔。"}
```

把示例中的路由和调用号替换为当前记录的实际值。前台使用 `binding`，去掉 `session_id`。用 `status` 查已完成条数，必要时 `read` 核对调用。也可传 `history_step`，两者同时传时必须吻合。只给调用号时关联该次的确认末步，未确认则只关联调用。两者都省略时只接受已核实的当前步。

`kind` 可选 `decision` 当时取舍、`feedback` 画师反馈、`revision` 实际修改、`review` 事后复盘。批注不改变画布和时序。换连接后调用号重新计算，先查状态，重新开启的日志与上一段并存。暂停或绑定失效时优先按[停笔与交还](session.md#停笔与交还)处理。

## 收工与迁移

用 `status` 检查 `pending`、`error` 及 `observations.failures`。附件失败不重画，记录缺口。正常收工用 `stop` 结束本次日志，按[时序与续画](history.md)核对原生时序封存状态。不要为了导出擅自关闭画师窗口。

同一作品的 `history/` 内放各轮已封存的 `.artlab`、对应的 `.calls.jsonl` 和 `observations/` 下相应的编号目录。保留默认名称和相对位置。编号取日志首行的 `observation_id`。自定日志名可用单个时序文件加 `--log 日志文件` 明确选取。不要搬动正在写的档案。

## 画完后按需导出

`$cli` 指向软件包的 `bin/artlab-krita.exe`，`$work` 是作品目录。可先用 `& $cli archive --help` 检查安装版本。查记录和导出图集无需连接画布。仅回放编码需要视频组件，一些图层效果会用独立的离屏 Krita。

```powershell
& $cli archive query $work --query "眼尾" --limit 8
& $cli archive statistics $work
& $cli archive materials $work "$work/video/materials" --with-replay
```

- 来源可以是作品目录、历史目录或单份已封存时序。轮次按最早的日志时间排列，缺日志的排在后面，按文件名排列。同一步号只在同一轮内有效。同一调用号只在同一连接内有效。
- `query` 可查图层名、工具、笔刷预设与批注，可加 `--from-step`、`--to-step`。每类默认列 20 条，最多 100 条。标记为 `nearby` 的图只说明步号相邻。不要据此认定当时采纳了某个方案。查未关联调用时去掉步号范围。
- `statistics` 按落色、擦除和蒙版分别计数。加新目录可保存统计文件。`observations` 导出所有观察和试验，`experiments` 仅导出试笔与滤镜试验。打开 `index.html` 看原尺寸图，`experiments.json` 的 `details.proof` 保留基础参数和变体覆盖值。
- `replay` 导出每轮独立的无声 MP4 与帧表。`materials` 汇总图集、批注、统计、步骤及调用。默认不编码视频，需要帧号时加 `--with-replay`。查看 `steps.csv`、`observations.csv` 和 `manifest.json`。视频帧从 0 开始，`completion_frame` 指该步完整投影首帧。没有独立画面的操作留空。`display_step` 与 `display_frame` 另列该步对应的最近可见画面。`previous_layer` 表示上一笔的目标与本笔不同，不代表有人在界面上点选了图层。笔内过渡按轨迹重建，回放时长与操作耗时分别记录。
- 所有导出都选新目录。旧日志没有图片、仅取摘要、附件丢失或无法关联时如实保留缺口。可以用时序重看当时画布，重建图需明确标为回放。

## 公开资料单独整理

```powershell
& $cli archive publish $work --title "标题" --description-file "$work/video/简介.md" --artist "原作署名" --credit "临摹署名" --music "曲名与作者" --cover "$work/video/封面.png"
```

标题和简介必填。可用 `--description` 直接传文本。署名、配乐和 PNG/JPEG 封面按需指定，`--music` 与 `--credit` 可重复。默认新建 `video/publish/`，已有版本时在作品目录参数后指定新目录。只写入选定的文案、署名清单和封面，不会自动投稿。内部图集可能含原图、删改和画师批注，保留在本地。
