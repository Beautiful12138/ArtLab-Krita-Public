# ArtLab · Krita

**ArtLab 支持从零临摹与独立的动画原画辅助。** AI 使用原生画笔和图层逐步绘制，画师可以在主窗口观看、随时叫停并接手同一份工程。也可选择独立离屏绘制。详见[项目定位与主动交接](docs/project-vision-and-handoff.md)。

## 动画原画辅助

例如「用 [`$animation-artwork`](.agents/skills/animation-artwork/SKILL.md) 把这份授权插画拆成前发、头部、身体和背景，试移后只补会露出的区域」。入口位于本仓库的 Skill 与脚本，使用已启用的 ArtLab 版本，无需安装新的界面插件。当前便携包没有附带这套工作流。

可[盘点、重组、补底和导出部件](.agents/skills/animation-artwork/references/workflow.md)，或用[本地模型](.agents/skills/animation-artwork/references/models.md)提出可修改的分割候选。把动画工作稿、蒙版与模型输入输出留在独立工程。普通临摹仍按下节执行。

## 一次临摹怎样进行

给出参考图片或本机文件路径即可。例如「用 `$artlab-paint` 在前台从空白画布临摹这张图，画到结构稿先停下给我看」。

正式临摹先用 [`$reference-study`](.agents/skills/reference-study/SKILL.md) 单独精读原画，适用于各类题材。也可只要求「先看这张原图，重点找出暗部、边缘和前后遮挡里容易漏的内容，先不画」。只讨论时保持只读。

在本仓库临摹日系插画时，配合 `$jp-illustration-redraw` 使用。例如「临摹这张日系插画，先画到正式线稿，重点对照眼神和发束间的留白」。独立便携包只附带操作 Skill，另需日系临摹指引时可单独复制[完整 Skill 目录](.agents/skills/jp-illustration-redraw/)。

遇到强透视、遮挡或身体伸出画框，可配合 [`$figure-structure`](.agents/skills/figure-structure/) 推敲人体。需要时在同一画布内做[缩小的结构稿](.agents/skills/figure-structure/references/frame.md)，再回到原画幅核对动作和遮挡。该 Skill 也可整目录单独复制。

1. **读图起稿。** 原图只读。可先做[离线原画研究](.agents/skills/jp-illustration-redraw/references/analysis.md)，从全图发现容易忽略的交界，核对原色与空间。新建独立画布，按原图画幅确定大形、比例与遮挡，尽早保存分层草稿。
2. **逐步深入。** 根据参考图决定是否整理线稿、怎样铺色和塑形。用原生笔触表现边缘、光影与材质。禁止复制原图像素、自动描摹、拼色块还原和外部生图。
3. **对照精修。** 看整图和同坐标局部，对比修改前后，修正偏差。正常完成后核对 KRA、PNG、[绘画时序与操作记录](#绘画历史与可编辑调色)。

精修时可以在[真实画面副本试笔、调节笔触、画透明蒙版和局部变形](.agents/skills/artlab-paint/references/editing.md#在画稿副本试笔)，对照[同一处的原图和不同层次](.agents/skills/artlab-paint/references/review.md#联合观察)。想试整套新画法时，可以[从已提交步骤建立独立方案](.agents/skills/artlab-paint/references/history.md#从同一步分出几份稿)。

[成品和绘画过程分别验收](specs/028-reference-painting/spec.md)。任意题材都可作为临摹目标，实际效果逐图判断。前台支持[分层编辑与停止接管](specs/006-foreground-editing/spec.md)。画师的改动可以通过时序回看，自动理解修改意图仍待开发。

## 开始使用

本仓库发布 Windows x64 源码和构建说明。下文提到的便携包需自行构建。画稿、模型权重和本机配置不随源码分发。源码来源、许可与署名见 [THIRD_PARTY.md](THIRD_PARTY.md)。

使用构建好的 Windows 包时，解压整个目录，打开 `bin/krita.exe`。在 AI 客户端把 stdio 命令指向同包 `bin/artlab-krita-mcp.exe` 的绝对路径，并安装 `skills/artlab-paint` 整个文件夹。详见[包内使用说明](tools/native/scripts/START-HERE.md)。以下构建步骤面向开发者。

支持 Windows x64。准备 Git、PowerShell 7.3 或更新版、Python 3.13、Windows SDK 和 7-Zip。在仓库根目录运行以下命令。

```powershell
./setup.ps1
./build.ps1
./krita.ps1 --help
```

- 安装脚本创建本地虚拟环境，以可编辑方式安装控制层，检查两端的协议定义。首次运行会生成 `.codex/config.toml`，已有配置会保留。迁移目录后请核对其中的绝对路径。
- 首次构建需要联网下载并校验工具链与依赖。默认 12 路并行，可用 `./build.ps1 -Jobs 6` 调整。安装目录与解压后的便携包均通过导出测试，再在新版本上验证实际绘画，最后切换 `runtime/active.json`。系统安装的 Krita 保持原样。

### 在主窗口里画

打开项目版 Krita 后，提供参考图，让 AI 新建画布，或指定要继续修改的临摹工程。原生服务随普通窗口启动，无需点击邀请。CLI 和 MCP 按需连接。下面的命令从仓库根目录打开当前安装的版本。

```powershell
$version = (Get-Content -Raw runtime/active.json | ConvertFrom-Json).name
& "./runtime/$version/bin/krita.exe"
```

仓库通过 `runtime/active.json` 选择当前版本。用 `./krita.ps1 doctor` 确认实际程序和已打开的前台实例。便携包从解压目录运行 `./bin/artlab-krita.exe doctor`。升级后重新连接 MCP，核对工具列表和目标实例报告的能力。

1. 前台启动即显示 [ArtLab 观赏桌面](specs/056-viewing-mode/spec.md)，连接后直接显示画布。正常结束后仍可继续看。未连接或绘画已结束时，点右上角的 **切换到 Krita** 回到编辑布局，点菜单栏的 **观赏** 可再进入。
   滚轮围绕指针缩放，左键或中键拖动平移，双击适应窗口。点左下角的百分比回到 100%。右侧的局部观察、图层、画笔与用色可以分别折叠，拖分隔线调整大小。点眼睛临时开关一层或一组。按住 Alt 单击单独查看，再次 Alt 单击同一行可还原。点「恢复图层显示」重新跟随主稿。即使你隐藏了当前层，AI 仍能在上面继续画。
2. 要动笔时点 **停止并接管** 或按 **Pause**。正在执行的一步可以收尾，排队和后续写入被拒绝。等窗口显示「AI 已暂停 · 可接管」（`takeover_ready=true`）再编辑，AI 此时只能观察。
3. 在原标签上对 AI 说 **继续画** 即可交还，AI 可以自行恢复，先看你的修改再动笔。点 **结束** 则断开连接，文档和撤销历史保留。

按 **Tab** 切换纯净观赏。按 **P / C / H** 分别开关笔尖、最近落笔范围和热力图。点左下角的笔数查看本次观赏的画笔、用色和各层笔数。

原创时，点 **对照 → 固定当前画面** 留下草稿，继续画一会儿再选 **左右同步** 或 **滑动分割** 比较修改。按住 **B** 暂看旧稿或上一幅显示的画面。临摹时可按住 **R** 暂看参考图。KRA 同级的 `reference/` 中只有一张支持的图片时会自动读取。也可拖入本地图片作参考，按住 Shift 拖入作旧稿。这些显示和统计均在本机完成，无需 AI 另行调用工具。

要指明一处修改，可以点右上角的 **批注气泡**，鼠标左键框选，写下意见后按回车。Esc 取消。再次点批注可看待处理的橙框。批注在本次连接内有效，随交还保留，断开后清空。处理意见前仍可随时停笔。见[观看与接管](docs/ipc-protocol.md#观看与接管)。

没有窗口时用 `./krita.ps1 foreground --action start` 启动。下面的命令在已打开的窗口中新建画布，绘制一笔，保存为草稿后断开。要在当前画布上画，把 `--action new --width 960 --height 640` 换成 `--action attach`。多份文档可先用 `foreground --action list` 查看，再用 `--view-id` 指定。

```powershell
$canvas = ./krita.ps1 foreground --action new --width 960 --height 640 | ConvertFrom-Json
$binding = $canvas.binding
$ink = ./krita.ps1 layer-create --binding $binding --name "试笔" | ConvertFrom-Json
./krita.ps1 stroke --binding $binding --target-uuid $ink.layer.uuid --size 22 --color "#236878" --points '[{"x":100,"y":380},{"x":500,"y":180}]'
$scratch = New-Item -ItemType Directory -Force -Path "artworks/_scratch"
$draft = Join-Path $scratch.FullName "草稿-$([guid]::NewGuid().ToString('N')).kra"
./krita.ps1 doc-save $draft --binding $binding
./krita.ps1 foreground --action detach --binding $binding
```

MCP 使用 `krita_foreground`，将返回的 `binding` 传给后续前台工具。用 `open` 和 `path` 打开 KRA，已打开时回到原标签。`krita_doc_save` 将标签保存到新 KRA。续存自己的工作文件可传 `update_current=true`，前版保存在同级 `.artlab-versions/`。临时副本用 `copy_only=true`。打开、存盘与交还详见[前台协议](docs/ipc-protocol.md#前台画布)。

客户端中断后，先 `list` 查看实例顶层的 `run_id`、`view_id` 和 `connection_id`，确认目标后用这三个标识请求 `reconnect`。处于暂停时，等画师明确交还后用 `resume`。两者均返回新绑定，旧指令失效。前台绘画时用每笔的参数选择预设、颜色与笔刷尺寸。编辑已有图层时，用 `target_uuid` 指定目标、`reference_uuid` 指定参照层。

### 建立离屏测试工程

在 Codex 中使用 `krita_artlab`，或从命令行调用相同的绘画工具。下面的练习在独立会话中画出一笔并保存分层工程。需要观看过程时，在 `launch` 后加 `--show-preview`。示例产生的工程和图片仅供本地练习，不参与项目构建或验收。

```powershell
$id = "study-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
$dir = New-Item -ItemType Directory -Force -Path "artworks/_scratch/$id"
./krita.ps1 --session-id $id launch
./krita.ps1 --session-id $id doc-create --width 1200 --height 800
./krita.ps1 --session-id $id brush-set --preset-name "b) Basic-5 Size" --size 32
./krita.ps1 --session-id $id stroke --dispatch-mode engine_stroke --color "#236878" --points '[{"x":160,"y":560},{"x":600,"y":240},{"x":1040,"y":440}]'
./krita.ps1 --session-id $id doc-save "$($dir.FullName)/练习.kra"
./krita.ps1 --session-id $id export "$($dir.FullName)/练习.png"
./krita.ps1 --session-id $id shutdown
```

MCP 默认公开 61 个绘画工具。`--with-pixel` 和 `--with-recording` 分别增加 5 个和 6 个，`--profile full` 提供[完整 72 项](docs/index/MCP-tools.csv)。CLI 保留已有命令，另提供 [6 个命令行专用入口](docs/ipc-protocol.md#命令行专用操作)。已有多个离屏会话时，请明确使用目标 `session_id`。保存失败时保留进程，先检查 `doc-info`。

图层贡献和带截线的原图复查可[按需展开明细](docs/ipc-protocol.md#局部观察与落笔反馈)。已有 MCP 脚本需要直接读取 `stack`、`edges` 或 `runs` 时传 `include_details=true`。

### 绘画与观察

还没开画布也可以研究原图。从仓库根目录运行下例，替换为现有作品目录和原图。结果写到 `analysis/` 下的新目录，先看 `index.md`。扫描、分区和任意方向的[截线测量](.agents/skills/jp-illustration-redraw/references/reading.md#可选的原图测量)在本机完成，不占用 MCP 连接，不写入绘画记录。

```powershell
.venv/Scripts/python.exe -IB .agents/skills/reference-study/scripts/study.py scan "artworks/作品/reference/原图.png" --project "artworks/作品"
.venv/Scripts/python.exe -IB .agents/skills/reference-study/scripts/study.py audit "artworks/作品/reference/原图.png" "artworks/作品/analysis/study-本轮目录" --draft "artworks/作品/main.kra" --report
.venv/Scripts/python.exe -IB .agents/skills/jp-illustration-redraw/scripts/analyze_reference.py "artworks/作品/reference/原图.png" --project "artworks/作品"
```

按需要选用。`scan` 生成带邻域的全幅分区。逐区看过后按[观察记录说明](.agents/skills/reference-study/references/atlas.md)填写 `review.json`，用 `audit` 查看尚未检查的区域与对象。把命令中的本轮目录换成 `scan` 返回的 `folder`。没有稿本时省略 `--draft` 及其路径，只检查记录时省略 `--report`。`analyze_reference.py` 可另外推荐局部和分析边缘、光色与纹理。

[局部观察与落笔反馈](docs/ipc-protocol.md#局部观察与落笔反馈)能同时关注整图和几处细节，沿指定方向检查轮廓和间距，在副本上排除某层查看遮挡，或按笔查看实际落色和最终可见的变化。用法见[复查示例](.agents/skills/artlab-paint/references/perception.md)。

[选区和透明蒙版](docs/ipc-protocol.md#选区和透明蒙版)支持用自由轮廓限制后续笔迹，也可以把选区保存为独立透明蒙版，随时调整已有颜料的可见范围。前台和离屏都可用。

[剪贴与变换](docs/ipc-protocol.md#剪贴与变换)可查询混合模式，沿底色轮廓分层画光影。能对整层、整组或选区内的颜料做平移、缩放、镜像、旋转和四角透视调整。每次剪贴分组或变换均可一步撤销。

[调色与局部光影](docs/ipc-protocol.md#调色与局部光影)可测量亮暗和颜色分布，在整幅画的副本上预览调色。普通 RGBA8 颜料层支持曲线、色阶、HSV、色彩平衡、减淡、加深、高斯模糊和锐化。可以只调整选区，保留羽化边缘。

[多视图观察与分批修正](docs/ipc-protocol.md#多视图观察与分批修正)可用 `krita_study_canvas` 并排看全图、局部、镜像和明暗等视图。试画前记住当前画面，用 `krita_stroke_batch` 在同一层画几笔，按需回看前后对照和实际变化位置。每笔都能单独撤销，前台可中途停笔。

需要分清前景和投影时，可在 `krita_study_canvas` 或 `krita_review_canvas` 中[预览临时图层属性](docs/ipc-protocol.md#预览临时图层属性)。同屏比较真实现稿、隐去前景、连同投影一起隐去或改变不透明度与混合模式的效果。每个方案只在副本中合成，画师看到的画布保持原状。

[组合绘画](docs/ipc-protocol.md#组合绘画与观察点)用 `krita_paint_sequence` 串联建层、从自绘层透明度取选区、跨层落笔和试画对照。遇到 `review` 就返回画面，后续动作不会排队。单层和多层批次都可用三次贝塞尔曲线控制笔路。见[独立画布上的双方案示例](.agents/skills/artlab-paint/examples/sequence.json)。

[套索与填色](docs/ipc-protocol.md#选区和透明蒙版)支持多边形、平滑徒手、贝塞尔和当前画布的磁性吸附。用 `krita_selection_preview` 看候选范围，再建选区或直接填色。选区可以扩大、收缩，也可以命名保存到 KRA，供精修时恢复。

试画时给批次加 `auto_review=true`，可以直接查看整体、变化局部的前后和差异。临摹时用 [`krita_review_canvas`](docs/ipc-protocol.md#参考图与局部复查) 对照同尺寸原图、当前画面和可选的历史帧。MCP 默认显示原色对照图和必要坐标。需要统计时用 `response_mode=analysis`，只查数据用 `summary`。临摹原图不会加入绘画图层。详见[按需选择反馈](docs/ipc-protocol.md#按需选择反馈)。

旧脚本若依赖每个面板的完整位置、倍率和统计，可显式选 `analysis`。图层编辑后需要整张图层表时传 `include_layers=true`，也可单独查 `krita_layer_list`。CLI 默认保留详细回复。

### 绘画历史与可编辑调色

**接着记录同一份作品**。v7 将多次会话保存在同一份时序里。保存工作稿后，关闭文档或释放绑定，用 `./krita.ps1 history-inspect $archive --versions` 核对末步的 `can_resume` 和保存摘要。下次打开尚未加载的工作稿时，给 `krita_foreground` 的 `action=open` 或离屏 `krita_doc_open` 同时传入 KRA 的 `path` 与时序的绝对路径 `continue_history`。若工程已被改动、未正常封存或有其他写入者，续接会被拒绝。新会话完整记录打开时的状态，原步号和笔迹标识保留。

**旧稿和救援**。旧版时序用冻结的 v6 便携包读取。本机封存在 `runtime/legacy/v6`，见 [054 验证记录](specs/054-history-v7/tasks.md)。中断的 v7 时序只允许显式读取已提交的步骤，恢复后另存新稿。先保留原档及同名 WAL 与 SHM 文件。

在前台接入画布或离屏新建、打开支持的静态 RGBA8 工程时，默认自动记录独立的 `.artlab` 档案。查看 `doc-info` 返回的 `history.enabled` 和 `history.path` 确认状态与位置。启动 Krita 之前可以设置 `ARTLAB_TILE_HISTORY_DIR` 指定本地目录，设为 `off` 可关闭记录。档案会保存原画和后来删除的内容，请按作品的保密要求管理。仍需另存可编辑的 KRA。

- [时序检索与续画](docs/ipc-protocol.md#从原生历史续画)可按操作查询、对比两个历史步骤，或把某一步恢复成独立画布。画师接管后按稳定状态合并记录。未关闭或中断的档案只能显式读取已提交的步骤。
- 给笔迹和填色传 `part`，如 `人物/左眼/虹膜`。同一部件可以分在多个图层，之后用 [history-inspect](docs/ipc-protocol.md#查询与对照历史) 的 `--part` 找回相关步骤，或用 `--mark-id` 查单笔。旧档仍按步号查询。
- [可编辑滤镜蒙版](docs/ipc-protocol.md#可编辑滤镜蒙版)可对图层、组或选区调整光影、色彩和清晰度。打开保存的 KRA 后还能重新调参、隐藏或移除蒙版。
- [MCP 创作记录](docs/ipc-protocol.md#mcp-创作记录)按画布选择开启。正式临摹用 `krita_call_log` 的 `action=start`、`mode=full` 保存实际观察图、试笔参数和主动批注。用 `krita_history_inspect` 看同一局部的前后变化或单笔笔压。
- [从存档整理剪辑资料](.agents/skills/artlab-paint/references/archive.md)可用 `./krita.ps1 archive materials 作品目录 新目录`。打开输出的 `index.html` 查看图集。加 `--with-replay` 同时生成分轮回放和逐步帧号。发布用的文案、署名和封面另存。

### 同源分稿和选稿

从已提交的历史步骤创建 1–6 份独立分层稿。打开各稿试画，另存到分稿目录内后用 `register` 登记。用 `compare` 并排看起点与各稿。指定 `crop_rect` 可核对同一位置的改动。选定后，`select` 生成一份可重开的新主稿 KRA，保留原件、候选和历次选择。文件改动后需重新比较。

CLI 和 MCP 共用 `history-branch` 与 `krita_history_branch` 的[分稿操作说明和完整示例](docs/ipc-protocol.md#候选稿比较与选择)。可用 `.venv/Scripts/python.exe -B -m tests.review_candidates --cycles 30` 在临时工程验证比较、选稿、重开和连续切换文档。

### 从时序导出绘画过程

画完并确认时序已封存后，直接指定一个新的 MP4 路径。前台绘画无需提前开启独立录制。以下示例假设 `$archive` 指向本次的 `.artlab`，第二条演示节选。

```powershell
./krita.ps1 video-export $archive .\process.mp4 --fps 60 --target-duration-s 240
./krita.ps1 video-export $archive .\detail.mp4 --from-step 40 --to-step 160 --no-show-cursor
```

视频保留每次可见变化，按存档路径逐段展示长笔触。笔内画面是重建的，播放时间与实际作画时间不同。加 `--no-substrokes` 可只看每步完成态。用 [视频选项与边界](docs/ipc-protocol.md#从时序生成过程视频)核对实际时长、颗粒效果和解码校验。公开前请检查有没有不宜展示的草稿和删改。

## 工作区

| 位置 | 用途 |
| --- | --- |
| [src/krita/](src/krita/) | 绘画引擎、主界面、画笔与插件，保留 Krita 的源码结构 |
| [src/artlab/](src/artlab/) | ArtLab 的原生扩展与 Python 控制层。命令行和 MCP 共用绘画工具与会话管理 |
| [artlab-paint](.agents/skills/artlab-paint/SKILL.md) | 操作 Skill，负责画布、笔刷、[参考图对照](.agents/skills/artlab-paint/references/review.md)、交接与历史回看 |
| [reference-study](.agents/skills/reference-study/SKILL.md) | 原画精读，按需[分区观察、跨区辨形和对照稿本](.agents/skills/reference-study/references/atlas.md)，记录未决项与遗漏 |
| [jp-illustration-redraw](.agents/skills/jp-illustration-redraw/SKILL.md) | 日系插画临摹 Skill，指导拟定[绘画构建方案](.agents/skills/jp-illustration-redraw/references/construction.md)、试画与[局部返修](.agents/skills/jp-illustration-redraw/references/comparison.md) |
| [figure-structure](.agents/skills/figure-structure/SKILL.md) | 人体结构与空间构建，按需推敲[躯干与光影](.agents/skills/figure-structure/references/body.md)、[四肢与手脚](.agents/skills/figure-structure/references/limbs.md)及[头像结构素描](.agents/skills/figure-structure/references/portrait.md) |
| [artworks/](artworks/README.md) | 本地临摹作品。每幅作品的主稿、精修版本和绘画记录放在一起 |
| [临摹复盘](docs/research/painting/README.md) | 个案中的局部比较与修正经验，按需查阅 |
| [实验区](experiments/README.md) | 暂停的插画视觉批改实验、提示词和复测方法。日常绘画不加载 |
| [tools/](tools/) | 入口、索引、[原生构建](tools/native/)、打包与安装 |
| [tests/](tests/) | 单元测试、入口检查和真实绘画测试。测试程序创建自己的临时工程 |
| [docs/](docs/) | [项目定位与主动交接](docs/project-vision-and-handoff.md)、[能力审计](docs/capability-audit.md)、[原生集成](docs/native-integration.md)与[通信协议](docs/ipc-protocol.md) |
| [specs/](specs/) | [轻量化规格驱动开发](specs/README.md)与具体需求 |
| `build/`、`runtime/` | 本机的编译缓存、测试产物和已安装的便携版 |

### ArtLab 代码结构

| 目录 | 职责 |
| --- | --- |
| [native/](src/artlab/native/) | C++ 启动、[画布控制服务](src/artlab/native/service/)和画笔适配。构建时编入 Krita，接入位置见[原生集成说明](docs/native-integration.md) |
| [adapters/](src/artlab/adapters/) | 接收命令行和 MCP 请求，把结果转换为文本、图片或文件 |
| [painting/](src/artlab/painting/) | 两个入口共用的绘画操作与工具分发 |
| [session/](src/artlab/session/) | 选择、启动和关闭实例，确定当前绘画工程归属 |
| [protocol/](src/artlab/protocol/) | 方法定义、参数校验、JSON-RPC 消息和本地传输 |
| [recording/](src/artlab/recording/) | 读取录制包、重建画面、重放历史会话和导出视频 |

## 日常开发

### 测试与验证

动画原画的离线检查运行 `.venv/Scripts/python.exe -B -m unittest tests.unit.test_animation_artwork`，真实副本、混合选区、遮挡与重开验证运行 `.venv/Scripts/python.exe -B -X utf8 -m tests.animation_artwork`。详见 [052](specs/052-animation-artwork/spec.md)。

从仓库根目录运行。按[分阶段验证](specs/README.md#分阶段验证)选择检查项。真实测试自行创建临时工程，无需准备个人作品。

#### 编译前快速验证

日常开发可以先测受影响的模块，例如 `.venv/Scripts/python.exe -B -m unittest tests.unit.test_foreground -v`。下表第一条命令覆盖单元测试、模拟调用、入口、补丁和协议检查，无需编译或启动 Krita。后两条用于单独排查。

| 任务 | 命令 |
| --- | --- |
| 运行[单元测试](tests/unit/)、[入口检查](tests/test_workspace.py)和[原生集成检查](tests/test_native_integration.py) | `.venv/Scripts/python.exe -B -m unittest discover -s tests -v` |
| 检查原生接入补丁是否仍然适用 | `.venv/Scripts/python.exe -B tools/native/scripts/native_overlay.py` |
| 核对 Python 与 C++ 的方法、字段和参数约束 | `.venv/Scripts/python.exe -B tests/selection.py --schema` |
| 变更工具后同步独立 Skill 的[工具索引](.agents/skills/artlab-paint/tools/index.md) | `.venv/Scripts/python.exe -B tools/skill_index.py` |

#### 按需实测与集中验收

提前验证高风险改动时只跑相关场景。集中验收时核对所测版本，合并重复场景并运行原生回归。

| 任务 | 命令 |
| --- | --- |
| 验证[真实笔迹、选区、录制、撤销和工程重开](tests/selection.py) | `.venv/Scripts/python.exe -B tests/selection.py` |
| 验证 [MCP 观察明细](tests/feedback_details.py)的图片一致性、跨画布取回、笔后反馈与时序 | `.venv/Scripts/python.exe -B -m tests.feedback_details` |
| 验证[套索、预览、填色、命名选区与历史恢复](tests/lasso.py)，默认使用开发版的独立前台和离屏工程 | `.venv/Scripts/python.exe -B -m tests.lasso` |
| 验证[跨层操作文件与停笔](tests/paint_file.py)、[批量导出和时序统计](tests/bulk.py) | `.venv/Scripts/python.exe -B -m tests.paint_file` 和 `.venv/Scripts/python.exe -B -m tests.bulk` |
| 在独立环境[验证整合发布包](tests/portable_client.py)的两个入口、Skill、绘画和恢复 | `.venv/Scripts/python.exe -B tests/portable_client.py <解压目录>` |
| 在独立主窗口[验证随包 MCP 和 CLI](tests/portable_foreground.py)共用前台画布、批量导出途中停笔 | `.venv/Scripts/python.exe -B -m tests.portable_foreground <解压目录>` |
| 验证开发版[前台图层、选区、撤销边界、排队停笔和离屏重开](tests/foreground.py) | `.venv/Scripts/python.exe -B tests/foreground.py --exe build/T001/qt6/prefix/bin/krita.exe` |
| 验证[前台工程和跨客户端续接](tests/foreground_projects.py)。省略路径并加 `--packaged` 验证已启用包的 MCP | `.venv/Scripts/python.exe -B tests/foreground_projects.py --exe build/T001/qt6/prefix/bin/krita.exe` |
| 验证暂停期间切换标签、人工修改和交还后的时序 | `.venv/Scripts/python.exe -B tests/foreground_takeover.py --manual-clear --pause-key --switch-tabs --history --exe build/T001/qt6/prefix/bin/krita.exe` |
| 验证开发版[仅观看、停止按钮和手绘接管](tests/foreground_takeover.py) | `.venv/Scripts/python.exe -B tests/foreground_takeover.py --exe build/T001/qt6/prefix/bin/krita.exe` |
| [开发版笔刷对照](tests/brush_control.py)检查前台与离屏的压感、收锋、纹理和混色。可加 `--mode foreground` 或 `--mode offscreen` 单独运行 | `.venv/Scripts/python.exe -B -m tests.brush_control` |
| [开发版选区和蒙版](tests/selection_edges.py)检查真实笔迹、隔离观察、录制、撤销、KRA 重开与停笔。也可按模式单独运行 | `.venv/Scripts/python.exe -B -m tests.selection_edges` |
| [开发版剪贴与变换](tests/layer_geometry.py)检查叠色、蒙版联动、选区与透视、撤销、录制和 KRA 重开。可加 `--mode foreground` 或 `--mode offscreen` | `.venv/Scripts/python.exe -B -m tests.layer_geometry` |
| [开发版调色与滤镜](tests/filters.py)检查直方图、原生滤镜的预览与应用、停笔、录制和 KRA 重开。可加 `--mode foreground` 或 `--mode offscreen` | `.venv/Scripts/python.exe -B -m tests.filters` |
| [组合绘画](tests/sequence.py)验证原生透明度选区、跨层曲线、方案观察、停笔与分层恢复 | `.venv/Scripts/python.exe -B -m tests.sequence` |
| [开发版观察与修正](tests/study.py)检查多视图、参考帧隔离、批次反馈、逐笔撤销和中途停笔。可加 `--mode foreground` 或 `--mode offscreen` | `.venv/Scripts/python.exe -B -m tests.study` |
| [临时图层预览](tests/layer_previews.py)核对合成像素、蒙版、原图对照、参考帧和历史。[前台检查](tests/perception.py)覆盖暂停后只读预览 | `.venv/Scripts/python.exe -B -m tests.layer_previews` 与 `.venv/Scripts/python.exe -B -m tests.perception --mode foreground` |
| [局部观察与落笔反馈](tests/perception.py)检查前台和离屏画布、局部差异、图层遮挡、笔宽和记录恢复 | `.venv/Scripts/python.exe -B -m tests.perception` |
| [创作记录](tests/call_log.py)检查当前启用版本的批次关联、观察范围、跨连接查询和局部时序对照 | `.venv/Scripts/python.exe -B -m tests.call_log` |
| [完整记录与剪辑导出](tests/archive.py)检查隔离画布的试笔、观察、迁移、图像校验及 MP4 帧号 | `.venv/Scripts/python.exe -B -m tests.archive` |
| [时序视频](tests/history_video.py)对照实际落笔、撤销重做、图层显隐、滤镜蒙版与解码帧 | `.venv/Scripts/python.exe -B -m tests.history_video` |
| 用独立工程[验证 MCP 三种反馈和组合停看](tests/feedback.py) | `.venv/Scripts/python.exe -B -m tests.feedback` |
| 用已启用程序的[独立工程](tests/visual_review.py)核对自动复查、局部改善与退步、只读时序 | `.venv/Scripts/python.exe -B -m tests.visual_review` |
| 对照 KRA 验证[开发版增量历史](tests/tile_history.py)，另加 `--benchmark 160` 单独计时 | `.venv/Scripts/python.exe -B -m tests.tile_history` |
| 验证开发版[历史节点恢复、另存与续画](docs/ipc-protocol.md#从原生历史续画) | `.venv/Scripts/python.exe -B -m tests.history_restore` |
| 验证[历史中的选区与蒙版](tests/history_masks.py)、[可编辑滤镜蒙版](tests/filter_masks.py) | `.venv/Scripts/python.exe -B -m tests.history_masks` 和 `.venv/Scripts/python.exe -B -m tests.filter_masks` |
| [前台接管和中断恢复](tests/foreground_takeover.py)。可用 `--layer-click` 验证显隐，或 `--manual-clear` 验证键盘清除 | `.venv/Scripts/python.exe -B tests/foreground_takeover.py --exe build/T001/qt6/prefix/bin/krita.exe --history --manual-clear` |
| [观赏模式对照测试](tests/watch_stress.py)检查原稿逐层像素、隐藏后续画、内存和停笔响应 | `.venv/Scripts/python.exe -B tests/watch_stress.py --exe build/T001/qt6/prefix/bin/krita.exe` |
| [观赏桌面测试](tests/watch_desktop.py)检查启动、对照、统计、绘画结束及切回编辑 | `.venv/Scripts/python.exe -B -m tests.watch_desktop --exe build/T001/qt6/prefix/bin/krita.exe` |
| 验证[时序检索与对照](tests/history_inspect.py)，另有[合成检索压力测试](tests/history_query_benchmark.py) | `.venv/Scripts/python.exe -B -m tests.history_inspect` 和 `.venv/Scripts/python.exe -B -m tests.history_query_benchmark` |
| 验证 v7 [跨会话](tests/v7_sessions.py)、[笔刷资源](tests/v7_brush.py)及[故障恢复](tests/v7_integrity.py) | `.venv/Scripts/python.exe -B -m tests.v7_sessions`、`.venv/Scripts/python.exe -B -m tests.v7_brush` 和 `.venv/Scripts/python.exe -B -m tests.v7_integrity` |
| [跨层部件查询与批注交接](tests/parts_and_notes.py)，默认测试开发版，会打开独立临时窗口 | `.venv/Scripts/python.exe -B -m tests.parts_and_notes`，可用 `--exe` 指定程序或 `--only notes`、`--only marks` 分开测试 |
| [原生存储压力测试](tests/history_writer.py)使用开发工具链写入 5 万次模拟块变化，逐步校验并用 Krita 抽查恢复 | `.venv/Scripts/python.exe -B -m tests.history_writer` |
| 运行[图层与画笔测试](tests/native/test_layers.py)及[端到端回归](tests/native/test_e2e_krita.py) | `.venv/Scripts/python.exe -B -m unittest discover -s tests/native -v` |

省略 `--exe` 时，`tests/foreground.py` 和 `tests/foreground_takeover.py` 使用 `runtime/active.json` 指向的版本，`tests.brush_control` 默认使用开发版。验收新功能时请确认被测程序包含对应改动。`./build.ps1` 在切换版本前依次运行 `tests/portable_client.py` 和 `tests/selection.py`，同一次验收无需重复运行这两项。前台测试和完整原生回归另行运行。测试工程和录制包保存在 `build/tests/`。

精修工具使用独立测试工程。开发版安装后，分别运行 `.venv/Scripts/python.exe -B -m tests.mask_paint`、`-m tests.paint_dynamics`、`-m tests.local_warp`、`-m tests.local_warp --mode replay` 和 `-m tests.review_branches`。前三项会新开临时前台窗口。可用 `--exe` 指定要验证的项目版。

打包前可在已有构建目录上执行以下命令，再运行表中的相关测试。首次引入新增编译单元时，先运行 `.venv/Scripts/python.exe -B tools/build.py configure`。安装到开发目录不会切换当前启用的版本。

```powershell
./build.ps1 -Dev
.venv/Scripts/python.exe -B tools/build.py install
```

前台测试会打开独立配置的普通窗口，按进程和视图标识选择临时画布。接管测试默认短暂置顶测试窗口，把鼠标移到画布上，用户未移动时恢复原位。若画布被遮挡，测试会在移动鼠标前退出。加 `--layer-click` 可独立验证图层可见性开关，无需置顶或移动指针。两种测试只向测试窗口发送鼠标和按键消息，默认点「停止并接管」，加 `--pause-key` 可改测 Pause。离屏回归中部分用例会短暂显示只读预览并检查前台窗口，手动切换窗口可能影响结果。

### 构建与工具

| 任务 | 命令 |
| --- | --- |
| 重新生成[源码与工具索引](docs/index/) | `.venv/Scripts/python.exe tools/inventory.py` |
| 增量编译原生 UI 库 | `./build.ps1 -Dev -Target kritaui` |
| 增量编译所有受影响的目标 | `./build.ps1 -Dev` |
| 修改 CMake 配置或新增编译单元后重新配置 | `.venv/Scripts/python.exe tools/build.py configure` |
| 安装、验证、打包并启用项目版 | `./build.ps1` |

修改 Python 后重启相应客户端即可。开发编译只更新 `build/T001/qt6/obj/`。其中 `artlab/` 是临时编译输入，修改原生功能请编辑 `src/artlab/native/`。完整构建的 ZIP 和元数据位于 `build/T001/qt6/dist/`，日志位于 `build/T001/logs/`。打包前提交源码改动，确保版本号对应主仓库提交。

[源码来源、原始署名与许可](THIRD_PARTY.md)
