"""Command line interface for ArtLab painting tools."""

import argparse
from contextlib import closing
import json
import sys
from pathlib import Path

from ..session.config import Config, add_connection_options
from ..painting.observation import output_path
from ..painting.tools import PaintingTools
from ..protocol.catalog import CLI_TOOLS
from ..protocol.messages import ProtocolError, RpcError, diagnostic, loads
from .images import save_canvas


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


_POSITIONALS = {"doc-open": ("path",), "doc-save": ("path",), "export": ("path",), "history-inspect": ("path",),
                "history-branch": ("path", "directory"),
                "layer-import": ("path",), "record-start": ("output_dir",),
                "video-export": ("recording_dir", "output_path"), "session-replay": ("source_path", "recording_dir")}


def _add_fields(parser, spec):
    fields = spec.schema["properties"]
    positional = _POSITIONALS.get(spec.cli, ())
    for name in positional:
        parser.add_argument("arg_" + name, metavar=name, nargs="?", default=argparse.SUPPRESS,
                            type=str)
    for name, schema in fields.items():
        if name == "session_id":
            continue
        if name == "visible" and spec.cli == "preview":
            parser.add_argument("preview_action", choices=("show", "hide"))
            continue
        if name in ("points", "strokes", "operations"):
            group = parser.add_mutually_exclusive_group(required=name in spec.schema.get("required", ()))
            group.add_argument("--" + name, type=loads, help=f"JSON array of {name}")
            group.add_argument("--" + name + "-file", type=Path, help="UTF-8 JSON file containing the array")
            continue
        arg = "--" + name.replace("_", "-")
        options = {"required": name in spec.schema.get("required", ()) and name not in positional}
        kind = schema["type"]
        kind = kind[0] if isinstance(kind, list) else kind
        if kind == "boolean":
            parser.add_argument(arg, action=argparse.BooleanOptionalAction, **options)
        elif kind == "array":
            parser.add_argument(arg, type=loads, help="JSON array", **options)
        elif name == "max_colors":
            parser.add_argument(arg, type=lambda s: None if s == "null" else int(s), **options)
        else:
            parser.add_argument(arg, type={"integer": int, "number": float, "object": loads}.get(kind, str),
                                choices=schema.get("enum"), **options)
    if spec.cli in ("stroke-batch", "layer-mask", "brush-preview", "layer-filter-preview", "selection-preview", "inspect-process",
                    "history-inspect", "history-branch", "focus", "layer-contribution"):
        parser.add_argument("--out-image", type=Path, help="Write the canvas PNG and print metadata")


FILE_COMMANDS = {
    "archive": "Search or export a work's local drawing history, proofs and publication materials.",
    "paint": "Execute an ordered JSON painting file with per-stroke stop checks.",
    "history-analyze": "Summarize committed steps, brushes and layers in a .artlab file.",
    "history-export": "Render selected history steps in a private instance.",
    "export-batch": "Export layers or the composite at one or more sizes.",
    "doctor": "Check the local installation and available instances without opening a canvas.",
}


def _file_commands(commands, connection):
    for name, description in FILE_COMMANDS.items():
        sub = commands.add_parser(name, parents=[connection], help=description,
                                  description=description, argument_default=argparse.SUPPRESS)
        sub.set_defaults(command=name)
        if name == "archive":
            sub.add_argument("action", choices=("query", "statistics", "observations", "experiments",
                                                "replay", "materials", "publish"))
            sub.add_argument("source", type=Path, help="Artwork folder, history folder or a sealed .artlab")
            sub.add_argument("output_dir", type=Path, nargs="?", help="New export folder")
            sub.add_argument("--log", type=Path, help="Explicit .calls.jsonl for a single .artlab")
            sub.add_argument("--query", help="Layer, method, tool, preset or note text")
            sub.add_argument("--from-step", type=int)
            sub.add_argument("--to-step", type=int)
            sub.add_argument("--limit", type=int, help="Maximum results per category in query")
            sub.add_argument("--with-replay", action="store_true", help="Also encode verified MP4 clips for materials")
            sub.add_argument("--title")
            sub.add_argument("--description")
            sub.add_argument("--description-file", type=Path)
            sub.add_argument("--artist", help="Original artwork credit")
            sub.add_argument("--credit", action="append", help="Additional credit, repeatable")
            sub.add_argument("--music", action="append", help="Music credit, repeatable")
            sub.add_argument("--cover", type=Path, help="Explicit PNG or JPEG cover")
        if name in ("paint", "history-analyze", "history-export"):
            sub.add_argument("path", type=Path)
        if name in ("paint", "export-batch"):
            sub.add_argument("--binding", help="Foreground binding. Otherwise supply --session-id explicitly.")
        if name == "paint":
            sub.add_argument("--progress", action="store_true", help="Write batch confirmations as JSON lines on stderr")
        if name.startswith("history-"):
            sub.add_argument("--history-allow-incomplete", action="store_true",
                             help="Read only committed steps in a live or interrupted v7 history")
        if name in ("history-export", "export-batch"):
            sub.add_argument("output_dir", type=Path)
        if name in ("history-export", "doctor"):
            sub.add_argument("--exe", help="Path to the ArtLab-Krita executable")
        if name == "history-export":
            sub.add_argument("--steps", required=True, help="Step numbers or inclusive ranges, e.g. 0,1,4-8")
            sub.add_argument("--max-side", type=int, help="Thumbnail long edge, 32..2048")
        if name == "export-batch":
            sub.add_argument("--layers", nargs="+", help="Unique layer names. Omit for the composite.")
            sub.add_argument("--sizes", nargs="+", type=int, help="Long edge sizes. Omit for original resolution.")


def _file_call(command, config, args):
    if command in ("paint", "export-batch"):
        if ("binding" in args) == ("session_id" in args):
            raise ValueError("Pass exactly one of --binding or --session-id")
        with closing(PaintingTools(config, caller_cwd=Path.cwd())) as tools:
            if command == "paint":
                from ..painting.paint_file import paint_file
                if args.pop("progress", False):
                    args["progress"] = _progress
                return paint_file(tools, **args)
            from ..recording.bulk import export_batch
            return export_batch(tools, **args)
    if command == "doctor":
        from .doctor import doctor
        return doctor(config, **args)
    if "session_id" in args:
        raise ValueError("History files do not use --session-id")
    if command == "archive":
        from ..recording.archive import archive
        return archive(**args)
    from ..recording.bulk import history_analyze, history_export
    return {"history-analyze": history_analyze, "history-export": history_export}[command](**args)


def _progress(event):
    sys.stderr.buffer.write((json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
    sys.stderr.buffer.flush()


def make_parser():
    connection = Parser(add_help=False)
    add_connection_options(connection)
    connection.add_argument("--session-id", default=argparse.SUPPRESS, help="Drawing session returned by launch")
    parser = Parser(prog="artlab-krita", parents=[connection], epilog="Start the stdio server with artlab-krita mcp --help.")
    commands = parser.add_subparsers(required=True)
    _file_commands(commands, connection)
    for spec in CLI_TOOLS.values():
        sub = commands.add_parser(spec.cli, parents=[connection], help=spec.description,
                                  description=spec.description, argument_default=argparse.SUPPRESS)
        sub.set_defaults(tool=spec.tool)
        _add_fields(sub, spec)
    return parser


def run(argv=None):
    args = vars(make_parser().parse_args(argv))
    config = Config.load(**{name: args.pop(name) for name in ("instance_id", "endpoint", "timeout") if name in args})
    if "command" in args:
        return _file_call(args.pop("command"), config, args)
    tool = args.pop("tool")
    if tool == "krita_call_log" and args.get("action") != "read":
        raise ValueError("Use MCP to start, check or stop a live log. CLI supports --action read")
    for name in _POSITIONALS.get(CLI_TOOLS[tool].cli, ()):
        if "arg_" + name in args:
            if name in args:
                raise ValueError(f"{name} was supplied twice")
            args[name] = args.pop("arg_" + name)
    if "preview_action" in args:
        args["visible"] = args.pop("preview_action") == "show"
    for name in ("points", "strokes", "operations"):
        if name + "_file" in args:
            args[name] = loads(args.pop(name + "_file").read_text(encoding="utf-8-sig"))
    # Preserve the existing CLI exporter for scripts that refresh a preview.
    # The new review command keeps its own no-replace guard for reference files.
    output = None
    if "out_image" in args and tool not in ("krita_review_canvas", "krita_paint_sequence"):
        output = Path(args.pop("out_image"))
    if output is not None and (args.get("summary_only") or args.get("response_mode") == "summary"):
        raise ValueError("--out-image cannot be used with a summary")
    if output is not None and tool == "krita_stroke_batch":
        if not output.parent.is_dir() or output.is_dir() or output.suffix.lower() != ".png":
            raise ValueError("Batch preview requires a .png file in an existing directory")
        if not args.get("auto_review") and "focus_id" not in args:
            args.setdefault("study", {})
    if output is not None and tool == "krita_layer_mask" and args.get("action") != "observe":
        raise ValueError("Mask image output requires observe")
    if output is not None and tool == "krita_history_branch" and args.get("action") != "compare":
        raise ValueError("--out-image requires --action compare")
    exclusive = tool in ("krita_focus_canvas", "krita_layer_contribution", "krita_history_branch") or "focus_id" in args
    if output is not None and exclusive:
        if args.get("action") == "clear":
            raise ValueError("This operation returns no preview")
        output = output_path({"out_image": output})
    if output is not None and tool == "krita_history_inspect":
        if "history_step" not in args:
            raise ValueError("--out-image requires --history-step")
        if output.suffix.lower() != ".png":
            raise ValueError("History thumbnail output must be a .png file")
    with closing(PaintingTools(config, caller_cwd=Path.cwd())) as tools:
        result = tools.call(tool, args)
    if output is None:
        return result
    try:
        return save_canvas(result, output, exclusive=exclusive)
    except (OSError, ValueError, ProtocolError) as exc:
        if tool != "krita_stroke_batch":
            raise
        data = dict(phase="output", completed=result["completed"], requested=len(args["strokes"]))
        raise RpcError(-32004, f"Batch completed but its preview could not be saved: {exc}", data) from exc


def _print(stream, value):
    data = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    stream.buffer.write(data.encode("utf-8", errors="backslashreplace"))
    stream.buffer.flush()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "mcp":
        from .mcp import main as serve
        return serve(argv[1:])
    try:
        _print(sys.stdout, run(argv))
        return 0
    except (ValueError, OSError, ProtocolError, RpcError) as exc:
        _print(sys.stderr, {"error": {"code": -32602, "message": str(exc)} if isinstance(exc, ValueError) else diagnostic(exc)})
        return 2 if isinstance(exc, ValueError) else 1


if __name__ == "__main__":
    raise SystemExit(main())
