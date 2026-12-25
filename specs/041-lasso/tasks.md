# 041 实施与验收

- [x] 核对原生接口、MCP、CLI 和组合绘画，更新使用说明与索引。
- [x] 用[独立画布](../../tests/lasso.py)对比预览与实际覆盖率，检查吸附半径、选区增减、锁定和填色约束。
- [x] 验证前台暂停、撤销、重开 KRA 和时序恢复，回归[选区边缘](../../tests/selection_edges.py)与[蒙版历史](../../tests/history_masks.py)。
- [x] 将 CLI 与 MCP 的同一曲线预览对照加入[启用前验收](../../tests/portable_client.py)。

交付时用 `tools/publish.py` 验证便携包，再按 `runtime/active.json` 定位已启用程序，用 `-m tests.lasso --exe` 指向该程序复测。
