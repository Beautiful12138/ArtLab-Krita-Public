# Krita 项目的轻量化规格驱动开发（SDD）

当前主线是 [028 · 从空白画布高精度临摹](028-reference-painting/spec.md)。规格描述开发需求，每张临摹作品无需另写规格。既有编号保持稳定，已归档的编号不复用。接口现状以[能力审计](../docs/capability-audit.md)和[协议](../docs/ipc-protocol.md)为准。

## 按任务查阅

| 任务 | 相关规格 |
| --- | --- |
| 画师只看画布、缩放和临时显隐图层 | [056 观赏模式设计稿](056-viewing-mode/spec.md) |
| 保留同源候选、局部比较与选择主稿 | [055 候选稿比较与选择](055-candidate-review/spec.md) |
| 跨会话续画、保存版本、时序存储和故障恢复 | [054 作品时序 v7](054-history-v7/spec.md) |
| 按部件找笔迹、在画布上指明修改处 | [053 笔迹归属与画布批注](053-parts-and-notes/spec.md) |
| 动画原画、部件与遮挡补全 | [052 动画原画辅助](052-animation-artwork/spec.md) |
| 观察参考图、发现和修正差异 | [051 原画精读](051-reference-study/spec.md) · [050 原画研究](050-reference-analysis/spec.md) · [011 多视图](011-observation-and-revision/spec.md) · [020 原图与局部复查](020-visual-review/spec.md) |
| 换稿、隔离遮挡与叠色比较 | [047 工作视图](047-redraw-working-views/spec.md) · [048 临时显隐](048-layer-visibility-preview/spec.md) · [049 不透明度与叠色](049-layer-composite-preview/spec.md) |
| 控制 MCP 回复与按需分析 | [036 MCP 日常反馈](036-mcp-feedback/spec.md) |
| 绘画时序与 MP4 | [037 过程视频](037-history-video/spec.md) |
| 观察、试笔和剪辑 | [038 完整记录](038-observation-archive/spec.md) · [039 查询与导出](039-archive-export/spec.md) · [040 剪辑与发布资料](040-edit-materials/spec.md) |
| 跨层运笔、选区与方案对照 | [029 组合绘画与停看](029-paint-sequence/spec.md) |
| 套索、预览与局部填色 | [041 套索与选区复用](041-lasso/spec.md) |
| 观察与落笔反馈 | [042 持续关注](042-canvas-focus/spec.md) · [043 截线测量](043-edge-measurement/spec.md) · [044 图层贡献](044-layer-contribution/spec.md) · [045 实际笔触](045-stroke-feedback/spec.md) · [046 观察明细](046-mcp-observation-details/spec.md) |
| 精细控制与分层验证 | [030 蒙版绘画](030-mask-paint/spec.md) · [031 联合观察](031-layer-review/spec.md) · [032 真稿试笔](032-live-proof/spec.md) · [033 笔触动态](033-stroke-dynamics/spec.md) · [034 局部变形](034-local-warp/spec.md) · [035 从历史建立分支](035-history-branches/spec.md) |
| 使用原生笔刷和图层 | [007 笔刷](007-brush-control/spec.md) · [008 选区与蒙版](008-selection-and-masks/spec.md) · [009 图层与变换](009-layer-geometry/spec.md) · [010 调色](010-color-and-filters/spec.md) · [015 滤镜蒙版](015-filter-masks/spec.md) |
| 前台观看、接管和保存 | [003 前台接入](003-foreground-canvas/spec.md) · [006 停止接管](006-foreground-editing/spec.md) · [025 草稿与续接](025-foreground-projects/spec.md) |
| 记录与回看过程 | [004 增量采集](004-tile-history/spec.md) · [005 恢复](005-history-restore/spec.md) · [012 蒙版时序](012-history-masks/spec.md) · [013 建档](013-history-lifecycle/spec.md) · [014 历史对照](014-history-inspect/spec.md) · [024 MCP 调用记录](024-creative-call-log/spec.md) |
| 接入与交付 | [001 绘画接口](001-painting-interface/spec.md) · [002 原生边界](002-native-boundary/spec.md) · [016 工具发现](016-tool-profiles/spec.md) · [017 操作文件](017-paint-file/spec.md) · [018 操作 Skill](018-portable-skill/spec.md) · [019 便携包](019-portable-release/spec.md) |

## 什么时候拆分

先找已有需求。新增独立需求时，在 `specs/<编号>-<简短名称>/` 下以 `spec.md` 为入口。按技术决策的难度和执行步骤的多少分别判断是否拆出 Plan 和 Tasks。

| 实际情况 | 建议写法 |
| --- | --- |
| 修正文档、内部整理、修复已明确预期的小问题 | 直接修改并验证，必要时更新已有规格 |
| 目标明确，方案和步骤都很短 | 一份 `spec.md`，把做法和检查项写在一起 |
| 有技术取舍或兼容风险，执行步骤少 | `spec.md` + `plan.md` |
| 方案明确，但需分批实施、跨模块协调或交接 | `spec.md` + `tasks.md` |
| 技术决策和执行安排都复杂 | `spec.md` + `plan.md` + `tasks.md` |

从最简写法开始，开发中再按需拆分或合并。拆出文件后从 `spec.md` 链接过去，同一项内容只维护一处，不预建空文件。

## 文档维护原则

项目公共文档只维护当前有效的信息。具体需求的验收标准和结果归入对应的规格目录。每项结论只记录一次，公共文档中不逐次追加开发过程和测试结果。

- 通用测试命令和注意事项集中在 [README](../README.md#测试与验证)。具体检查逻辑由 [tests/](../tests/) 维护。
- 验收标准写入 `spec.md`，结论和未验证项随对应任务写入 `tasks.md`。未拆分 Tasks 时，在 `spec.md` 中简要记录即可。
- 测试产物和运行日志保存在本地 `build/`，不提交到仓库。规格中可引用对应的测试或提交。
- 新增或修改绘画操作时，同时核对时序记录与分层恢复。写入类操作验证编辑、撤销和恢复后的图层与画面，观察和预览不增加步骤。对无法完整记录的功能，说明支持边界及档案状态，避免误报完整。

## 各自写什么

- **Spec** 说明谁在什么场景下需要什么能力、本次范围和可观察的验收条件。明确哪些行为应当保持不变。
- **Plan** 记录已查证的 Krita 原生能力、选定方案和关键取舍。按风险补充接口兼容、测试与回退办法。
- **Tasks** 用勾选清单记录顺序、依赖和进度。把任务对应到验收条件，附验证结果或证据位置。受阻时写清原因和下一步。

## 从需求到验收

1. 查阅现有规格、能力审计和相关源码，确认当前行为。新增或改变对外行为时，先写好对应的验收条件。
2. 按能独立验证的步骤实施。实现方式变化时更新方案，需求范围变化时同步更新规格并说明原因。测试失败时保留原验收条件，排查差异。
3. 按[分阶段验证](#分阶段验证)安排测试。关联需求可以共用一次真实场景验收，各自保留可独立判断的验收条件。
4. 逐项核对结果。功能已实现、仍缺真实验证时，标为「已实现，待验收」，写明待测场景。验收通过后再标记完成。可参考[绘画接口的验收条件](001-painting-interface/spec.md#验收)。

## 分阶段验证

| 时机 | 验证方式 |
| --- | --- |
| 日常开发，编译前 | 按改动选择文档检查、单元测试、模拟调用、协议约束和接入补丁检查。修改接口时同步编写真实调用测试。Python 改动直接测试。 |
| 原生功能需要联调时 | 优先增量编译受影响的 C++ 目标。涉及原作丢失或覆盖、误写其他画布、停笔失效等风险时，尽早用临时工程实测对应场景，不等集中验收。 |
| 关联功能可以一起使用时 | 在同一构建上集中验证真实调用，检查 Krita 中的画面、图层和交互，并运行完整回归。涉及持久化时保存并重开 KRA。 |
| 需要启用新版本时 | 完整打包并验证交付版本，核对实际启用的程序。已在同一版本、同一条件下通过的检查可复用结果。 |

集中验收的范围按功能关联性和风险决定，不要求每个 Spec 单独打包或跑全量回归。具体命令见[测试与验证](../README.md#测试与验证)。
