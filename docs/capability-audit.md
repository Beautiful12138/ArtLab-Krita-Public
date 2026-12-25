# ArtLab · Krita 原生控制能力审计

本文描述 ArtLab 的接口范围。源码工作区的默认程序由 `runtime/active.json` 指定。用 `artlab-krita doctor` 核对实际程序和前台实例，检查离屏会话时加 `--session-id`。操作前查看实例报告的 `artlab_capabilities`，当前文档是否实际建档以 `document.info` 的 `history.enabled` 为准。验证方法见 [README](../README.md#测试与验证)。

[临摹目标](../specs/028-reference-painting/spec.md)的成品与过程需要逐图验收。下表只说明工具支持范围。

## 如何查阅

- [MCP-tools.csv](index/MCP-tools.csv) 列出完整模式下的 72 个工具。默认绘画组 61 项，见[工具发现](ipc-protocol.md#工具发现)。另有[批量命令和本机诊断](ipc-protocol.md#命令行专用操作)。按前台绑定或离屏会话变化的必填条件见[前台操作](ipc-protocol.md#前台操作)。
- [完整创作记录](ipc-protocol.md#mcp-创作记录)可选存返回的 PNG、试笔参数和主动批注。CLI 的 [archive](../.agents/skills/artlab-paint/references/archive.md) 读取封存时序，按需导出剪辑资料或单独整理公开文案。
- [Krita-actions.csv](index/Krita-actions.csv) 从 .action 文件提取 719 条声明，共 709 个不同的动作 ID。部分 ID 在多个文件中出现。动态注册项不在统计内。
- [LibKis-slots.csv](index/LibKis-slots.csv) 从 libkis 头文件静态提取 621 个公开槽声明，带源文件和行号。重载分开计数。实际 Python 绑定仍受 SIP、构建和对象上下文影响。
- [Krita-plugins.csv](index/Krita-plugins.csv) 收录 171 份服务元数据，其中有 41 个文件过滤器、34 个图像滤镜、15 个绘画引擎服务和 15 个工具服务。具体可用项取决于加载情况。一项服务可以注册多个工具。
- 重新生成可执行 `.venv\Scripts\python.exe tools\inventory.py`。上面四项统计的单位不同，不能相除来估算覆盖率。

## 绘画控制边界

| 领域 | 已有接口 | 缺口与对应源码 |
|---|---|---|
| 文档 | 建立、读取、另存、导出、关闭、状态，离屏[按历史步骤恢复](ipc-protocol.md#从原生历史续画) | 增量历史支持同一色彩配置的静态 RGBA8 颜料层、分组、栅格选区和支持的蒙版。画布裁切、旋转与色彩空间转换可查 libs/libkis/Document.h |
| 图层 | 颜料层和组的新增、命名、排序、复制、合并、导入与透明度调整。可查询混合模式、设置 Alpha 继承、建立独立剪贴组 | 当前 layer_type 仅接受 paint、group。克隆、文件、填充、滤镜等专用图层须补参数与保存测试。可查 libs/libkis/Node.h |
| 原生画笔 | 预设检索、试笔、设置、保存预设、压感、倾斜、平滑、收锋和混色。批次和操作文件支持手工给定三次贝塞尔控制点。[前台试笔](../specs/007-brush-control/spec.md)使用临时画布 | 支持在副本上对比最多四版笔迹，独立距离曲线限 `paintbrush`。预设专属曲线、纹理和采样源仍需逐类验证，见 [笔迹实测](../tests/brush_control.py) |
| 画面观察 | 合成、单层、多层、裁片、网格放大、前景及邻域取色。可查询整幅或单层的 RGB 与亮度直方图 | 直方图按观察图的 8 位数值统计。尚无通用浮点通道、色域或蒙版数据接口 |
| 观察与修正 | [多视图观察](ipc-protocol.md#多视图观察与分批修正)可把同一画面的多种视图拼在一起，记住修改前的合成图或单层，分批落笔后定位变化、比较和逐笔撤销 | 比较使用原尺寸 RGBA8 观察图。参考帧仅存于内存，不能恢复图层或跨文档取用。停笔会保留先前已完成的笔迹 |
| [临时图层预览](ipc-protocol.md#预览临时图层属性) | 同一视野比较完整合成、指定图层子集及临时显隐、不透明度和混合模式。保留画布实际状态 | 普通绘画模式，唯一名称的静态颜料层或组。临时合成须能在副本中复现基准，沿用图层贡献的文档上限。预览不产生绘画时序步骤 |
| [局部观察与落笔反馈](ipc-protocol.md#局部观察与落笔反馈) | 同时关注整图和至多四个局部，按指定截线比对边界和间距。可检查单层对合成图的贡献，按笔比较落色与可见结果 | 关注基准在内存中，图层对照需要能复制的静态文档。观测按请求返回，无法据此自动认定遮挡原因、在笔中纠偏或替画师验收 |
| 组合绘画 | [同批建层、跨层绘画与选区](ipc-protocol.md#组合绘画与观察点)，按指定层组合并排观察，支持隐藏层 | 仅普通画布。按序逐项确认，观察点结束当前调用。不能自动回滚，也没有连续视觉流 |
| 原图与精修复查 | [参考图与局部复查](ipc-protocol.md#参考图与局部复查)对照原图、当前合成画面或文件、修改前的画面，默认展示原色，[按需取分析或摘要](ipc-protocol.md#按需选择反馈)，可指定轮廓和热力图。可选择批次自动反馈，联合比较指定图层组合、透明度与相对当前合成的差异 | 外部参考需同尺寸、同构图。误差基于白底合成的 8 位颜色，不能代表审美质量。保留或撤销由创作者决定 |
| 全局选区 | [选区工具](ipc-protocol.md#选区和透明蒙版)支持矩形、多边形、徒手、贝塞尔、磁性套索和自绘层透明度。可预览、扩大、收缩、组合、反选、羽化、采样、清除、命名保存、恢复和填色。[时序档案](../specs/012-history-masks/spec.md)记录逐像素覆盖率 | 仅普通绘画模式。磁性吸附取当前合成图，历史不支持矢量选区 |
| 蒙版 | 从选区创建、替换或移除透明蒙版，支持[可编辑滤镜蒙版](ipc-protocol.md#可编辑滤镜蒙版)。隔离观察和导出父层时应用蒙版 | 可在静态透明蒙版上运笔、读取灰度。仍缺滤镜蒙版运笔、蒙版单独变换和局部选区蒙版接口。对应 libs/libkis/*Mask.h |
| 变换 | 可读取颜料边界，使用[变换工具](ipc-protocol.md#剪贴与变换)对整层、组或选区内颜料平移、缩放、镜像、旋转或做四角透视。整层或整组可带像素透明蒙版 | 网格与液化使用保留源层的分层版本，可重新提交参数。暂未开放实时变换蒙版 |
| 滤镜与色彩 | [调色与局部光影](ipc-protocol.md#调色与局部光影)支持曲线、色阶、HSV、色彩平衡、减淡、加深、高斯模糊与锐化。[可编辑滤镜蒙版](../specs/015-filter-masks/spec.md)可保留底层笔迹并反复调参 | 仅静态 RGBA8，未开放任意插件参数、软打样和 ICC 设置 |
| 矢量与文字 | 笔迹可以沿采样路径落笔 | 可编辑形状和文字排版需要独立对象接口。可查 libs/libkis/VectorLayer.h、Shape.h、plugins/tools/svgtexttool |
| 绘画过程视频 | 独立录制包或[已封存的时序](ipc-protocol.md#从时序生成过程视频)可导出 MP4，支持按步节选、轨迹展示和解码校验 | 笔内变化和溶解颗粒属于近似重建。关键帧、时间轴、洋葱皮与动画渲染是另一组功能。可查 libs/libkis/Document.h、Node.h、libs/image/animation |
| 像素画 | 独立网格、索引调色板、像素线、矩形和填充 | 与普通笔刷模式分开，矩形像素绘制和矩形选区是两个不同动作 |
| 前台、预览与交接 | 普通窗口发现、视图绑定、原生落笔、前台分层编辑、[仅观看与停止接管](../specs/006-foreground-editing/tasks.md)。离屏实例支持原生只读预览 | 尚未提供交还后自动识别修改意图的功能 |
| [候选稿](../specs/055-candidate-review/spec.md) | 从同一历史步骤分出 1–6 份稿，登记保存的 KRA，按整图或同坐标局部比较，选择整份方案作为新主稿 | 只读已保存的独立静态分层文件。保留其他候选和旧主稿，不自动合并局部或切换标签 |
| [作品时序 v7](../specs/054-history-v7/spec.md) | 已封存的时序和末步 KRA 匹配时可显式续写。按步恢复图层和选区，查询会话、保存摘要和笔刷资源 | 不自动迁移旧档，画师接管保留稳定画面。查询笔刷配置不能保证重算后的像素一致 |
| [部件与批注](../specs/053-parts-and-notes/spec.md) | 新档可按显式部件名或单笔 ID 查笔迹与填色。观看时可框选位置、输入意见，AI 按绑定读取和确认 | 旧档不推断部件，尚不能直接改写旧笔。批注仅在当前连接中保留，鼠标框选 |
| 历史与重放 | 支持的前台和离屏文档默认[自动建档](../specs/013-history-lifecycle/spec.md)，支持已提交步骤的中断恢复。[时序检索](../specs/014-history-inspect/spec.md)提供索引、缩略图、对照与变化范围 | 人工修改按稳定状态记录。命令回放受画笔与版本影响。可从已提交步骤分出独立 KRA，恢复后不继承旧撤销栈 |
| 辅助工具与资源 | 画笔资源、标尺和网格观测 | 透视辅助尺、吸附、参考图对象、图案和渐变库需要进一步开放 |
| 第三方插件 | 未做通用适配 | 各插件的自身依赖、参数模型、可撤销性单独评估 |

## 前台操作范围

- [草稿、工程与续接](../specs/025-foreground-projects/spec.md)支持从 MCP 或 CLI 启动普通窗口、按路径打开 KRA、将当前标签存成工程、备份后续存，以及同一控制端恢复连接。画师在对话中明确交还后可直接恢复原画布，沿用时序并重新划定撤销范围。见[前台协议](ipc-protocol.md#前台画布)。
- 绑定普通画布后，AI 可新建颜料层和组，用 UUID 选择、修改、移动、复制、向下合并或删除图层，编辑全局选区和透明蒙版，执行[剪贴与变换](../tests/layer_geometry.py)。撤销和重做每次一步，限本次绑定。图片导入仍限离屏。
- [前台观赏](../specs/056-viewing-mode/spec.md)从启动一直保留到正常结束后，支持独立缩放、平移、局部放大、临时图层显隐、参考及快照对照和本次落笔统计。见[观赏桌面测试](../tests/watch_desktop.py)。未绑定可以手动切回编辑。已连接时点「停止并接管」或按 Pause，等「AI 已暂停 · 可接管」后再手绘。AI 保持只读。状态与限制见[观看与接管](ipc-protocol.md#观看与接管)。
- [前台编辑测试](../tests/foreground.py)检查图层、选区、撤销边界和排队停笔。[接管测试](../tests/foreground_takeover.py)检查缩放、平移、Delete 键和接管前后的鼠标拖动，支持分别测试停止按钮和 Pause 键。数位笔和触控输入需要单独验证。

## 原生代码路径

ArtLab 的 C++ 实现集中在 [native/](../src/artlab/native/)。[原生集成说明](native-integration.md)列出它与启动、画布、输入及笔刷引擎的接入位置。

1. [CLI 和 MCP](../src/artlab/adapters/) 通过[绘画工具](../src/artlab/painting/tools.py)调用[会话管理](../src/artlab/session/manager.py)。两种入口共用[方法定义](../src/artlab/protocol/models.py)与[本地协议](ipc-protocol.md)。
2. [客户端传输](../src/artlab/protocol/transport.py)对接 [运行在 Krita 进程内的原生服务](../src/artlab/native/service/)。`KisAgentTransport.cpp` 收发消息，`KisAgentService.cpp` 管理离屏队列和通用绘画分发，[KisAgentForeground.cpp](../src/artlab/native/service/KisAgentForeground.cpp) 管理前台绑定、停笔和可用操作。`KisAgentMethodSchemas.inc` 定义字段约束。
3. `KisAgentInput.cpp` 可通过 Qt 数位板事件或原生 FreehandStrokeStrategy 落笔。后者创建 KisResourcesSnapshot，依赖图层和图像的活动选区。实际限制范围需要跨选区边界画一笔再检查。
4. `KisAgentLayers.cpp` 接入图像的 undoAdapter。`KisAgentSelection.cpp` 用 KisSetGlobalSelectionCommand 提交选区。`KisAgentMask.cpp` 使用 Krita 的节点命令和像素事务编辑透明蒙版。
5. `KisAgentObservation.cpp` 生成画布结果，`KisAgentObserver.cpp` 维护独立预览快照。导出图像不含选区边框。用 `selection.preview` 看覆盖范围，`selection.info` 查指定像素的选中程度，再检查实际笔画或填色结果。见[套索实测](../tests/lasso.py)。

## 能力边界

[选区测试](../tests/selection.py)覆盖普通画布上的全局矩形选区。[边界测试](../tests/selection_edges.py)检查复杂选区覆盖值、透明蒙版和成图。目标颜料层的局部选区与全局选区冲突时拒绝笔迹。人机协作的目标和交接条件见[项目定位与主动交接](project-vision-and-handoff.md)。
