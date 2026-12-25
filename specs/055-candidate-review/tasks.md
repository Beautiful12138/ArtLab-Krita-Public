# 开发与验收

- [x] 分支清单、登记与追加记录。旧版分稿目录仍可读，版本 2 记录分支身份和来源摘要。
- [x] 候选比较、选稿与入口说明。见 [CLI 和 MCP](../../docs/ipc-protocol.md#候选稿比较与选择)。
- [x] [文件保护](../../tests/unit/test_branch_files.py)、[像素比较](../../tests/unit/test_branch_compare.py)、[选择与失败恢复](../../tests/unit/test_branch_review.py)。覆盖 Windows 目录链接、并发抢锁、进程退出、磁盘写入失败、过期与跨目录提交。
- [x] [真实分稿](../../tests/review_branches.py)与[候选重开](../../tests/review_candidates.py)。临时工程验证整份 KRA 独立、同坐标变化、另一未保存画布和原档不变。另验前台项目、备份及外改保护。

原开发基线在切换文档后出现过一次离屏进程访问违规。转储定位到图层面板的后台缩略图工作线程。通过 ArtLab 接入补丁仅对离屏服务跳过该任务。重编译后运行 `tests.review_candidates --exe build/T001/qt6/prefix/bin/krita.exe --cycles 30`，连续 30 次重开、切换、新建图层成功。未确定 Krita 内部像素块失效的根因。

交付时用 [便携包测试](../../tests/portable_client.py)检查随包 CLI、MCP 比较图和主稿选择。发布脚本只在测试及选区重开通过后切换默认版本。
