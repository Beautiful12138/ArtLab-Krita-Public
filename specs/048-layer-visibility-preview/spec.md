# 048 · 临时显隐与联合观察

在同一次 `study_canvas.views` 或 `review_canvas.layer_views` 调用中对照真实合成、图层子集和完整图层树的临时显隐。每个临时面板用 `overrides` 提供 1 至 64 个不同的唯一 `layer_name` 和临时属性，`visible` 为布尔值。与同一格的 `layers`、非当前来源及顶层单层观察互斥。沿用原有格数和坐标。

在独立文档中核对隐藏与显示、组与蒙版、选区、同位置原图对照及面板顺序。重复、歧义、无属性及非法目标应失败。成功与失败均不改变工作文档、活动层、选区、撤销、基准和时序。原有调用保持兼容。实现与 049 共用[方案](plan.md)。

## 验证结果

开发版 [layer_previews](../../tests/layer_previews.py) 核对真实合成、独立副本、透明蒙版、选区、重做、时序和名称歧义通过。[perception](../../tests/perception.py) 前台暂停前后预览一致，暂停中拒绝写入，离屏重开工程与历史通过。原有 study、review_branches、sequence 回归通过。两份 Skill 及原生协议检查纳入常规测试。
