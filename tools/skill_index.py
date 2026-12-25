"""Render the portable tool reference from the two public catalogs."""

from pathlib import Path

from artlab.adapters.cli import FILE_COMMANDS
from artlab.protocol.catalog import CLI_TOOLS, GROUPS, mcp_tools

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/artlab-paint"


def render():
    lines = ["# ArtLab 工具索引", "",
             "根据发布接口生成。工具参数以本次连接提供的声明为准。前台列的「支持」表示接受绑定，具体操作仍受文档、图层和停笔状态约束。",
             "在 CLI 中运行 `artlab-krita 子命令 --help` 可查参数。", ""]
    catalog = mcp_tools("full")
    titles = {"paint": "日常绘画", "pixel": "像素画扩展", "recording": "录制、回放与视频扩展"}
    for group, names in GROUPS.items():
        lines += [f"## {titles[group]}（{len(names)} 项）", "",
                  "| MCP | CLI | 前台 | 用途 |", "| --- | --- | --- | --- |"]
        for name in sorted(names):
            spec = catalog[name]
            cli = f"`{CLI_TOOLS[name].cli}`" if name in CLI_TOOLS else "—"
            fg = "支持" if "binding" in spec.schema["properties"] else "—"
            lines.append(f"| `{name}` | {cli} | {fg} | {spec.description} |")
        lines.append("")
    lines += ["## 命令行专用", "", "用法见[文件与批处理](../references/batch.md)和[创作存档](../references/archive.md)。", ""]
    lines += [f"- `{command}` {description}" for command, description in FILE_COMMANDS.items()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    target = SKILL / "tools/index.md"
    target.parent.mkdir(exist_ok=True)
    target.write_text(render(), encoding="utf-8", newline="\n")
