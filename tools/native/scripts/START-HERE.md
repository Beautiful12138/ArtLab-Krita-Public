# ArtLab · Krita

解压整个目录。保留 `bin`、`python`、`share`、`plugins` 和 `skills` 的相对位置。打开 `bin/krita.exe` 可以观看 AI 用原生画笔从空白画布逐步临摹参考图。

1. 给 Agent 安装完整的 `skills/artlab-paint` 文件夹。
2. 将本地 MCP 服务器设为 stdio，命令使用此目录下 `bin/artlab-krita-mcp.exe` 的绝对路径。无需额外参数。也可用 `bin/artlab-krita.exe` 加参数 `mcp`。两个入口选一个。
3. 默认提供日常绘画。需要像素画时加 `--with-pixel`，需要录制、回放与视频时加 `--with-recording`，完整兼容模式用 `--profile full`。修改启动参数或升级后重新连接并核对工具列表。
4. 提供只读参考图，告诉 Agent 要新建同尺寸草稿，或打开哪份临摹 KRA。原图与工作稿分开。观看期间可缩放、平移。点「停止并接管」或按 Pause，等待「可接管」后编辑。回到原标签后在对话里说「继续画」即可交还，点「结束」则断开连接。

下面的命令从解压目录运行。终端仅用于诊断、批处理或直接调用 CLI。

```powershell
./bin/artlab-krita.exe doctor
./bin/artlab-krita.exe foreground --action list
./bin/artlab-krita.exe paint --help
```

请另存分层 KRA。支持的普通工程会在接入后自动记录时序，`doc-info` 的 `history.path` 给出位置。档案可能保留后来删除的内容。分享作品前检查分享范围。
