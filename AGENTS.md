# ArtLab · Krita

## 当前主线

先读[项目定位与主动交接](docs/project-vision-and-handoff.md)。只要求讨论、整理或开发时不动笔。原件只读，画师叫停和交接约定适用于两种模式。

- **动画原画辅助**。画师明确要求制作动画原画、从授权素材拆件、补全遮挡或准备绑定时，按 [animation-artwork](.agents/skills/animation-artwork/SKILL.md) 的混合流程在独立工程操作。可在委托范围内使用对位参考、部件像素、分割蒙版、局部补画和原生绘制，保留来源。不得回写原件或临摹主稿。只谈动画、检查分层或导出绘画过程视频不自动获得拆画授权。
- **日常临摹**。按[临摹验收](specs/028-reference-painting/spec.md)及下列要求从空白逐步绘制。以画师指定的参考图为准。未指定可辨认的参考图时先确认，不擅自改成原创或接续旧练习。动画原画的素材权限不用于临摹。

## 高精度临摹

- 各题材正式临摹先按 [reference-study](.agents/skills/reference-study/SKILL.md) 单独精读原画。先看整幅，再带相邻区域巡视全图。复杂画面起稿前核对漏看区，检查暗部、边角、次要形体与跨区遮挡，分清所见与推测。把影响构建的对象、关系和疑点带到草稿、覆盖前后与收笔复查。简单画面可目视简记，局部委托按范围观察。
- [artlab-paint](.agents/skills/artlab-paint/SKILL.md) 负责软件操作。日系插画临摹、复查和精修配合 [jp-illustration-redraw](.agents/skills/jp-illustration-redraw/SKILL.md)，其他题材沿用通用临摹约定。当前能力见[项目说明](README.md)与[能力审计](docs/capability-audit.md)。不加载归档的画种指导、训练库或盲评任务。
- 临摹或复查人物时，先读动作。遇到透视缩短、裁切、衣装遮挡或形体与光影难分，起稿前按需配合 [figure-structure](.agents/skills/figure-structure/SKILL.md)。用相邻体块和露出的肢端互相验证。必要时在辅助层做[画外结构小稿](.agents/skills/figure-structure/references/frame.md)，回原尺寸核对。头像结构素描、切面与明暗的专项委托或复盘沿用其中的[头像方法](.agents/skills/figure-structure/references/portrait.md)，专项限制不套到普通临摹。
- 原件只读。允许主动做[全图与局部研究](.agents/skills/jp-illustration-redraw/references/analysis.md)，自由缩放、裁切、转向观察副本，用代码批量测量、分离边缘、色彩、光影与纹理，寻找遗漏并推演空间。分析的先后和密度由画面决定。研究资料按需独立存入作品的 `analysis/`。禁止把参考像素或分析图写进画布、蒙版或绘画时序，禁止贴图描边、自动转笔迹、分块拼色还原和外部生图代画。
- [实验区](experiments/README.md)与日常绘画分开。仅在画师明确点名某项实验时读取对应指引。插画视觉批改仅用于独立的原创稿实验。生成批改示意仍需画师明确委托，示意和提示词单独保存，不写入画布或绘画时序。
- 从独立空白画布逐步构建。先看全图、比例和空间，再按原画选择线稿、色面或混合画法。关键遮挡先画通，覆盖前观察，叠看结构和正式画面后关掉辅助层复查。
- 用原图与现稿的整图、同坐标局部和修改前后对照指导下一步。分别判断成品还原度与过程是否可信，说明剩余差异。工具误差值只辅助定位。

## 工程与交接

- 画师未指定存放位置时，按[作品目录约定](artworks/README.md)整理。一幅作品一个目录，续画和精修沿用同一份主稿，重要版本在作品内留存。
- 复杂临摹在作品根目录的 `study.md` 记下有效观察轮次、关键关系和下一处待查位置。日系插画正式临摹起稿前在同一文件写下[绘画构建方案](.agents/skills/jp-illustration-redraw/references/construction.md)，随试画结果就地修订。上下文压缩或换会话后，先核对最新委托，按[接续方法](.agents/skills/jp-illustration-redraw/references/reading.md#上下文压缩或换会话后)重看原图、实际版本和待查局部。以当前画布及画师修改为准，笔记不授权续画。
- 通过 `krita_artlab`、`./krita.ps1` 或项目 stdio 入口操作画布。先核对目标实例、参考图和工作文档，不强制关闭其他会话，不覆盖原作。首笔前核对原生时序。使用 MCP 正式临摹时在同一连接开启[完整调用记录](.agents/skills/artlab-paint/references/archive.md)（`mode=full`），画师另有要求时按其选择。
- 正常完成时核对分层 KRA、可查看的 PNG、原生时序和操作记录。换会话先核对画师最新指令、工程版本和实际画布，不自动续画。记录不可用时明确说明。
- 画师指定前台或当前画布时，按[前台协议](docs/ipc-protocol.md#前台画布)接入，已有作品默认新建颜料层。新稿默认与原图同尺寸，尽早将工作标签另存为分层 KRA 草稿。收到停笔或绑定失效的响应后停止写入，不重放旧操作或改用离屏实例。
- 画师在对话中明确交还后，用 `resume` 自主恢复原画布，无需再请画师点「结束」。客户端中断且原任务仍有效、原连接未暂停时，可用 `reconnect`。核对原视图与本次连接，接回后先复查画面、图层和选区，保留画师修改再续画。

## 开发与验证

- 遵循[轻量化 SDD](specs/README.md)。按实际复杂度组织 Spec、Plan 和 Tasks。内部整理可直接修改并验证。
- 从仓库根目录开发、构建和测试。构建与验证命令见 [README](README.md#日常开发)。
- [Krita 核心](src/krita/)保留原始源码。ArtLab 的 C++ 实现和接入补丁放在 [native](src/artlab/native/)，Python 控制层在 [src/artlab](src/artlab/)。修改接入点或升级核心时遵循[原生集成说明](docs/native-integration.md)。
- 按[分阶段验证](specs/README.md#分阶段验证)先做编译前检查，C++ 按需增量编译。关联功能集中实测和回归，涉及作品安全或停笔的改动尽早单独实测。未实测的行为标明待验收，仅在需要启用新版本时完整打包。
- 真实测试使用独立临时工程，核对所测程序路径。测试已启用版本时以 `runtime/active.json` 为准。
- 修改原生接口时同步 C++ 约束、Python 定义、[协议说明](docs/ipc-protocol.md)、[工具清单](docs/index/MCP-tools.csv)和真实调用测试。
- 相关实现、测试和规格一起提交。保留用户修改、原始署名和[许可信息](THIRD_PARTY.md)。
