# 006 · 进度

- [x] 新参数、路由、原生校验和工具索引已同步。80 项自动化测试通过，核对 43 个方法和 23 个原生接入点。
- [x] [前台编辑测试](../../tests/foreground.py)通过。同名画布可按视图区分。验证 UUID 图层操作、锁定和隐藏层保护、选区裁切及绑定内撤销和重做。64 笔排队测试中 1 笔完成，63 笔被拒绝。暂停后仍能观察。报告见本地 `build/tests/foreground-12e7a056ec/checks.json`。
- [x] [接管测试](../../tests/foreground_takeover.py)分别通过窗口按钮和 Pause 键停笔。创作中滚轮缩放和中键平移生效，Delete 键和手绘拖动未改动画面。接管后同一拖动能绘制新笔迹，AI 写入被拒绝。报告见本地 `build/tests/foreground-takeover-61a517fc23/` 和 `build/tests/foreground-takeover-62aaec6e3b/`。
- [x] 前台用原生笔刷完成 900 × 1080 分层插画《海风》。初稿后调整发丝、轮廓与高光，第二版共 331 笔。分层工程在独立实例重开后图层顺序一致，合成图与输出 PNG 逐像素一致。工程、阶段预览及操作记录仅存本地 `artworks/006-studio/sea-5a6941e7/`。
- [x] [离屏选区、录制和绘画](../../tests/selection.py)与[历史恢复续画](../../tests/history_restore.py)回归通过。

2026-12-13 使用增量构建的 `build/T001/qt6/prefix/bin/krita.exe` 验收，未切换日常启用版本。数位笔、触屏、空格加左键平移和同一文档的多窗口交接未做实机验收。精简观赏布局留待后续。
