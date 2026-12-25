# ArtLab 与 Krita 的原生集成

`src/krita/` 保存绘画核心。ArtLab 的原生实现、接入补丁和 CMake 配置集中在 [src/artlab/native/](../src/artlab/native/)。两者随项目一起编译和发布。画布控制服务运行在 Krita 进程内，继续使用当前画布、画笔和撤销栈。

## 独立交付

[打包步骤](../tools/native/scripts/package_krita.py)在创建 ZIP 前调用[控制层打包](../tools/native/scripts/portable.py)。`bin/artlab-krita.exe` 与 `bin/artlab-krita-mcp.exe` 使用同包的 CPython 3.13、Pillow 和 `share/artlab` 下的控制层，按自身位置寻找 Krita。Skill 可单独复制。升级嵌入式 Python 时同步检查 DLL、隔离路径配置和 Pillow 的 ABI。

[发布验证](../tests/portable_client.py)使用独立工作目录和只包含 Windows 的系统路径。解压后核对实际程序、MCP 发现、CLI 与 MCP 共用的画布、可编辑蒙版、分层历史与随包 Skill 示例。使用专门打包的 `share/artlab/video/ffmpeg.exe` 分别导出通用与 RGB 无损 MP4，用 `bin/ffprobe.exe` 检查视频流，再解码全部帧。通过验证和原生回归后启用新包，保留旧版。

## 代码位置

| 目录 | 职责 |
| --- | --- |
| [app/](../src/artlab/native/app/) | 普通窗口启动前台服务，离屏启动时解析参数并隔离实例配置 |
| [service/](../src/artlab/native/service/) | 接受本地请求，管理前台绑定与停笔、离屏工作区、原生笔迹、文档、图层、选区、预览和录制 |
| [KisAgentClipping.cpp](../src/artlab/native/service/KisAgentClipping.cpp) 与 [KisAgentTransform.cpp](../src/artlab/native/service/KisAgentTransform.cpp) | 用原生节点命令建立剪贴组，在临时设备验证变换后以单个撤销步骤提交。整层整数平移直接保留设备数据并修改偏移 |
| [KisAgentFilters.cpp](../src/artlab/native/service/KisAgentFilters.cpp) 与 [KisAgentObservation.cpp](../src/artlab/native/service/KisAgentObservation.cpp) | 按原生滤镜 ID 创建专用配置，独立计算后预览整图或提交单层。升级时检查插件可用性、曲线与色阶的虚拟通道顺序，并用[调色实测](../tests/filters.py)核对直方图与图层像素 |
| [engine/](../src/artlab/native/engine/) | 录制与重放使用的随机种子、圆头笔的自定义笔尖适配 |
| [hooks/](../src/artlab/native/hooks/) | 连接到 Krita 内部的少量 C++ 改动，每个补丁以对应的 CMake 目标命名 |

开发新功能时，优先使用已有的 Krita 接口。在现有接口无法满足需求时，只把必要的调用或条件留在补丁中，具体实现放到对应目录。

[KisAgentStudy.cpp](../src/artlab/native/service/KisAgentStudy.cpp) 复用观察用的图层投影，管理参考帧并计算变化区域。[KisAgentStudyViews.cpp](../src/artlab/native/service/KisAgentStudyViews.cpp) 在内存副本上生成面板，不改变画师的缩放、视角和选区。[批量落笔](../src/artlab/painting/batch.py)由客户端依次调用原生笔迹，每次仍经过前台绑定、停笔和历史检查。

## 如何编入 Krita

[项目构建脚本](../tools/native/scripts/build_krita.py)通过 `CMAKE_PROJECT_krita_INCLUDE` 加载 [integrate.cmake](../src/artlab/native/integrate.cmake)。它等到 Krita 定义完编译目标，再向目标加入 ArtLab 的源码和链接依赖。单独配置 `src/krita/` 时不会自动加载 ArtLab。

[补丁工具](../tools/native/scripts/native_overlay.py)只复制接入点涉及的源文件，在临时目录中调用 `git apply`。整组补丁都能应用后，才更新 `build/T001/qt6/obj/artlab/` 中内容变化的文件。CMake 将这些副本替换到对应的编译目标中，保留原文件的头文件搜索路径和 Qt 元对象生成所需的头文件。仓库中不需要另一份 Krita 源码树。

| 目标 | 需要接入的位置 |
| --- | --- |
| `krita` | 应用启动、实例标识、显示配置及服务启动 |
| `kritaui` | 窗口、会话、输入、画布观察、离屏取色和文档切换时的图层更新队列。仅离屏服务跳过隐藏图层面板的空闲缩略图任务，前台仍由 Krita 正常调度 |
| `kritaimage` | 画笔笔迹和笔尖的随机源，以及绘画事务提交、撤销和重做时触及的图层块坐标 |
| `kritadefaultpaintops_static` | 回放时按顺序渲染笔尖并复现随机效果 |
| `kritaroundmarkerpaintop` | 注册支持自定义笔尖的圆头笔工厂 |

## 前台编辑与接管

[前台编辑](../specs/006-foreground-editing/spec.md)在 `kritaui` 中复用原生画布、图层和撤销栈。绑定字段及状态见[前台协议](ipc-protocol.md#前台画布)。

- [KisAgentForeground.cpp](../src/artlab/native/service/KisAgentForeground.cpp) 绑定视图，串行执行编辑。「停止并接管」、Pause 和 `pause` 请求优先停止后续写入。当前操作完成且图像空闲后，`takeover_ready` 才变为真。
- [KisAgentForegroundProjects.cpp](../src/artlab/native/service/KisAgentForegroundProjects.cpp) 校验 KRA 的磁盘基线，备份并发布工程，更新真实文档的保存点。接入与交还的标识由前台服务维护。见[工程与续接](../specs/025-foreground-projects/spec.md)。
- [KisAgentViewing.cpp](../src/artlab/native/service/KisAgentViewing.cpp) 过滤绑定文档的编辑输入，直接调用画布控制器处理缩放和平移。接管就绪或正常断开后释放输入，不修改画师的快捷键和工作区配置。
- [KisAgentForegroundHistory.cpp](../src/artlab/native/service/KisAgentForegroundHistory.cpp) 记录绑定期间提交的撤销命令，逐步核对栈位置、相邻命令与变更计数。无法确认归属时停止沿用旧记录。该机制独立于离屏增量档案。

按 [README 的开发版测试命令](../README.md#按需实测与集中验收)分别验证图层编辑、排队停笔和人工接管。实际验收结果见[进度](../specs/006-foreground-editing/tasks.md)。

## 实验性图层历史

默认使用 Qt 应用本地数据目录下的 `ArtLab/history/`。进程启动前可将 `ARTLAB_TILE_HISTORY_DIR` 设为已有、可写的本地目录绝对路径，或设为 `off` 关闭。独立离屏实例新建、打开或续画文档时建档。前台窗口从 AI 绑定时开始，正常断开或绑定失效后结束，重新绑定时建立新档案。普通手动打开且从未接入的窗口不采集。临时检索和命令回放不另建档。路径和实际启用状态见[前台与离屏协议](ipc-protocol.md#从原生历史续画)。

v6 记录同一已注册色彩配置的静态 RGBA8 颜料层、分组、栅格选区、透明蒙版和[已支持的滤镜蒙版](ipc-protocol.md#可编辑滤镜蒙版)。动画、矢量选区、真像素模式、图层样式、未知滤镜等超出范围的文档不自动建档。恢复时本机需要相应色彩配置与滤镜。档案可能保留后来删除的颜料和图层，保管或清理时请同时考虑这些内容。请另存分层 KRA。

一次 AI 编辑对应一个步骤，撤销和重画也会向前追加。画师接管后按撤销栈变化和图层状态，在空闲时将修改合并为 `artist.edit` 检查点。检查间隔约半秒，不保证捕捉每一笔或来不及稳定的最后一次手工编辑。记录失败会阻止后续 AI 写入，仍可另存 KRA。

后台线程在 SQLite WAL 模式中按步骤提交。队列按 32 MiB 预算限制待写数据，单个更大的步骤会独占队列。收到绘画响应时数据可能仍在队列里。正常结束会排空队列并标记完整。异常中断时请保留原路径下的 `.artlab`、`-wal` 和 `-shm` 文件，避免仅复制主文件遗漏已提交内容。只读恢复不会覆盖来源或修补缺失步骤。

[Python 读取器](../src/artlab/recording/tile_history.py) 的 `frames(path)` 可遍历档案，`frame_at(path, seq)` 按步定位。默认要求正常关闭，显式传 `allow_incomplete=True` 可读 v6 已提交的状态。每 128 步保存一次引用检查点。`tiles` 和 `alpha_tiles` 按设备本地 64 × 64 块分别提供 BGRA8 和 A8 数据。原生端支持通过 [CLI 和 MCP 从指定步骤续画](ipc-protocol.md#从原生历史续画)。旧撤销栈和外部画笔资源不随档案导入。

## 升级和验证

1. 按[来源记录](../THIRD_PARTY.md)核对原始版本。升级时保留本项目对非绘画文件的裁剪，检查目标名称、源文件路径和接口签名。
2. 按 [README](../README.md#测试与验证) 在编译前检查接入补丁和协议定义。工具在临时目录检查补丁，退出时清理临时文件。若有冲突，根据提示检查补丁中的原始上下文和新版本对应实现。
3. 需要调整补丁时，在临时副本里重做最小改动。补丁使用相对于 `src/krita/` 的路径，包含 `diff --git a/… b/…` 文件头。若增减编译目标，同时更新补丁工具的 `TARGETS` 和 CMake 接入。避免直接编辑构建目录的副本。
4. 按[构建与工具](../README.md#构建与工具)重新配置 CMake 并增量编译。若目标消失或文件改由其他目标编译，CMake 会指出失配的位置。通常只改已有 C++ 实现时，直接增量编译即可。
5. 按[分阶段验证](../specs/README.md#分阶段验证)尽早实测高风险改动，集中验收时运行[原生绘画回归](../README.md#测试与验证)。需要启用升级版本时，提交源码后打包并验证，确认 `runtime/active.json` 指向新版本。

补丁能应用只说明接入位置仍能匹配。笔刷渲染次序、事件处理和文档生命周期变化都可能影响绘画结果，升级后仍需用真实笔迹验证。
