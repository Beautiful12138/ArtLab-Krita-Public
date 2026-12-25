# 临摹作品

**一幅作品一个目录，续画和精修都回到这里。** 打开 `main.kra` 继续画，打开 `preview.png` 看最近一次导出的全图。画师指定了已有工程时，沿用它的路径和文件名。

作品目录用简短、好认的名字，重名时再加日期。下面是一幅经过几轮精修的作品示例，文件夹用到时再建。

```text
artworks/
└── 海边来信/
    ├── main.kra                 当前分层主稿
    ├── preview.png              主稿预览
    ├── study.md                 原画观察要点、绘画构建方案、进度和待查位置
    ├── reference/               只读参考图，保留原文件名
    ├── analysis/                按需保留独立的原画研究，按轮次分目录
    ├── versions/                值得回看的阶段
    │   ├── 01-线稿/
    │   ├── 02-初次上色/
    │   └── 03-眼睛精修/
    │       ├── main.kra         这一版的分层副本
    │       ├── preview.png      同一版的全图
    │       └── 眼睛-前后.png     需要保留的局部对照
    ├── history/                 原生时序、调用日志和 observations/ 附件
    └── video/                   按需建立
        ├── materials/           剪辑用图集、参数、步骤及回放
        └── publish/             单独选取的标题、简介、署名与封面
```

## 读画笔记与绘画构建方案

复杂临摹用 `study.md` 记下整图关系、易漏对象、存疑处及其验证办法。使用[精读分区工具](../.agents/skills/reference-study/references/atlas.md)时，在这里用相对路径指向本轮 `analysis/study-…/`，按对象编号引用即可。只续写这一轮根下的 `review.json`。`report-…/` 留存当时的快照，换稿后重新核对。

[原画研究](../.agents/skills/jp-illustration-redraw/references/analysis.md)可在画布建立前独立进行。每轮在 `analysis/` 下另存，打开该轮的 `index.md` 看总览、局部和分析图。用 `manifest.json` 核对原图指纹、取景和比例。研究图可能包含原图裁片，留作内部资料，勿混入正式图层、时序、交付或发布素材。临时验证放在 `build/` 的独立目录。

正式临摹日系插画时，在作品根目录维护一份 `study.md`。读过原图、尚未落笔时，在作品信息下写一节[绘画构建方案](../.agents/skills/jp-illustration-redraw/references/construction.md)。续画和精修在原处修订，注明采用的画法、改变判断的依据和下一处待查关系。用相对路径关联已有图像或时序，区分主稿与试稿。跨会话按[读画和接续方法](../.agents/skills/jp-illustration-redraw/references/reading.md)核对最新委托和实际版本。

## 下一轮精修怎么接

1. **认准主稿。** 先核对参考图、主稿和前台画布，确认画师的最新修改。参考图已有固定位置时可直接只读使用，无需搬动原件。
2. **保留重要版本。** 画师认可一版或准备大改时，在 `versions/` 下按顺序建一个「编号-内容」目录。用 `copy_only=true` 留下分层副本，配上同版预览和必要的局部对照。日常小改直接续存主稿。
3. **沿用同一主稿。** 例如眼睛改好后要修头发，继续编辑作品根目录的 `main.kra`，保留 `03-眼睛精修/` 原样。下次值得留版时再建 `04-头发精修/`。更新根目录预览时先导出到新文件，核对无误后再替换旧预览。

## 实验资料

[插画视觉批改实验](../experiments/README.md)的历史资料留在相应作品的 `review/` 内。常规临摹无需创建此目录。若明确委托复测，按轮次注明来源版本、想保护的画面关系和建议取舍。生成的示意图标明来源，与实际画稿、原生时序分开存放。

## 绘画记录

同一工作稿可以在下一次打开时用 `continue_history` 指定已经封存的 v7 时序。先查 `versions` 确认匹配末步保存记录。一个档案可对应多份调用日志，每次都保留相应的日志和观察图。旧档、救援稿和主稿分别存放。

原生时序按实际会话保留，一轮精修可以跨多次连接。首笔前核对 `history.path` 并在同一 MCP 连接开启 `mode=full`。正常结束后，确认时序已完整关闭、日志已停写，再将对应的 `.artlab`、`.calls.jsonl` 及日志头 `observation_id` 指向的 `observations/<编号>/` 成组收进 `history/`，保留原名。不要移动正在写入的档案。自动生成的 `.artlab-versions/` 留在原处。

参阅[创作存档](../.agents/skills/artlab-paint/references/archive.md)从历史按需导出。试笔、观察图可能包含原图、删改和画师批注，作为内部资料保留。再次导出选新目录，例如 `video/materials-02/`。

临时试笔统一放在 `artworks/_scratch/`。整个 `artworks/` 只有这份 README 纳入 Git，作品和参考资料请另行备份。
