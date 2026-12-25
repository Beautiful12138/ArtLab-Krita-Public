# 源码来源与归属

| 目录 | 来源及版本 | 原始许可与署名 |
| --- | --- | --- |
| [src/krita](src/krita/) | [KDE Krita](https://invent.kde.org/graphics/krita) `6.1.0-prealpha`，源码提交 `ad7c7bf6a9f78d9c44ca473a2584ae0c388a5c8b`，保留绘画核心及其源文件 | [COPYING](src/krita/COPYING)、[AUTHORS](src/krita/AUTHORS)、[LICENSES](src/krita/LICENSES/)、[CMake 脚本许可](src/krita/COPYING-CMAKE-SCRIPTS) |
| [ArtLab 控制层及原生扩展](src/artlab/)、[原生构建工具](tools/native/)及[绘画测试](tests/) | 基于 [VVittgenstein/krita-mcp v0.6.0](https://github.com/VVittgenstein/krita-mcp/tree/v0.6.0) 改造，上游提交 `5a53115380d7243dbfe85617759a949c59e26885` | [LICENSE](src/artlab/LICENSE)、[上游说明](https://github.com/VVittgenstein/krita-mcp/blob/v0.6.0/README.zh-CN.md) |

根目录 [LICENSE](LICENSE) 是两份上游源码共同附带的 GNU GPL 第 3 版全文。保留各组件和具体文件的原始许可、版权声明及例外。第三方库、字体、画笔、测试素材和新作品的归属应分别查看对应来源。

便携控制层复用软件包随附的 CPython 3.13，许可见包内 `python/LICENSE.txt`。Pillow 版本由 [requirements.txt](requirements.txt) 固定，原始许可和第三方组件声明随其 `.dist-info/licenses` 一起复制到 `share/artlab/`。控制层原始许可保留在 `share/artlab/artlab/LICENSE`。

录制视频的两种 H.264 编码使用 [imageio-ffmpeg 0.6.0](https://pypi.org/project/imageio-ffmpeg/0.6.0/) 的 Windows x64 包中的 FFmpeg 7.1 essentials。构建时核对可执行文件的 SHA-256。程序保留在 `share/artlab/video/`，随附来源、GPLv3 全文及 imageio 声明。探测视频使用 KDE 随包提供的 `bin/ffprobe.exe`。

## 原生控制来源及对照样本

[原生扩展](src/artlab/native/)最初集成了五份 [Agent 补丁](https://github.com/VVittgenstein/krita-mcp/tree/v0.6.0/src/krita_patch)，对应的 Krita 提交为 `a8eaf00ac567434390489f249c9a3890d4bcb7e4`。ArtLab 在此基础上加入可撤销的全局选区操作，裁剪了共享画布、多人审阅和 WebUI。ArtLab 将原生实现和接入补丁独立维护，构建时只修改[编译用副本](docs/native-integration.md)。当前接口见 [ArtLab 协议](docs/ipc-protocol.md)。

[对照样本](tests/fixtures/reference/)保留上述提交的 `libs/ui/agent/KisAgentMethodSchemas.inc` 和 [Windows 便携包下载地址、提交及 SHA-256](tests/fixtures/reference/package.json)。这些资料只供开发者复核共同的绘画能力。

需要对照时，先在仓库根目录执行 `./setup.ps1`，再执行 `./tests/upstream.ps1 -Pattern 'test_layers.py'`。省略 `-Pattern` 可运行全部通用原生测试，部分测试会短暂显示预览。脚本按需下载、校验并并排安装对照包，仅为本次测试指定可执行文件，保留现有 `runtime/active.json`。

## 构建依赖

[依赖清单](tools/native/locks/)记录 KDE 构建脚本和包来源。原 Qt 下载已失效，实际构建用 [tools/fetch.py](tools/fetch.py) 和 [tools/qt_fetch.py](tools/qt_fetch.py) 明确指定同分支的替代包及摘要。LLVM-MinGW、构建用 Python 和 KDE 依赖在本地下载校验。Python 客户端的依赖版本见 [requirements.txt](requirements.txt)。

[原生开发资料](docs/reference/)来自对应版本的 KDE Krita 源码。[本地协议文档](docs/ipc-protocol.md)部分绘画参数说明沿用并改写自 krita-mcp v0.6.0。

发布二进制包前，另行核对实际打包的依赖、许可文件、对应源码及发布说明。
