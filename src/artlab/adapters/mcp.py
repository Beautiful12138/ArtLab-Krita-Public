"""MCP stdio service for structured Krita tools and native canvas images."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys
import threading

from .. import __version__
from ..session.config import Config, add_connection_options
from ..painting.tools import PaintingTools
from ..protocol.catalog import DETAIL_VIEWS, FEEDBACK_DETAILS, GROUPS, group_for, mcp_tools
from ..protocol.models import TOOLS
from ..protocol.messages import ProtocolError, RpcError, diagnostic, frame, loads
from ..protocol.validation import check
from .feedback import ObservationDetails
from .images import mcp_content

VERSIONS = ("2025-03-26", "2024-11-05")


def error_reply(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class Server:
    def __init__(self, config, profile="paint", extensions=()):
        self.catalog = mcp_tools(profile, extensions)
        self.discovery = {
            "profile": profile,
            "groups": [group for group, names in GROUPS.items() if names <= self.catalog.keys()],
            "available_groups": list(GROUPS),
            "tool_count": len(self.catalog),
        }
        self.tools = PaintingTools(config, compact=True)
        self.details = ObservationDetails()
        self.version = None
        self.initialized = False

    def _request(self, method, params):
        if method == "initialize":
            version = params.get("protocolVersion")
            info = params.get("clientInfo")
            if (not isinstance(version, str) or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(info, dict) or not isinstance(info.get("name"), str)
                    or not isinstance(info.get("version"), str)):
                raise RpcError(-32602, "Expected protocolVersion, capabilities and clientInfo with name and version")
            if self.version is not None:
                raise RpcError(-32600, "This connection has already negotiated initialization")
            self.version = version if version in VERSIONS else VERSIONS[0]
            return {"protocolVersion": self.version,
                    "capabilities": {"tools": {"listChanged": False}, "experimental": {"artlab": self.discovery}},
                    "serverInfo": {"name": "artlab-krita", "version": __version__}}
        if method == "ping":
            return {}
        if not self.initialized:
            raise RpcError(-32002, "Complete MCP initialization before calling tools")
        if method == "tools/list":
            if params.get("cursor") is not None:
                raise RpcError(-32602, "Unknown tools/list cursor")
            return {"tools": [{"name": spec.tool, "description": spec.description, "inputSchema": spec.schema}
                              for spec in self.catalog.values()]}
        if method != "tools/call":
            raise RpcError(-32601, f"Unknown MCP method {method!r}")
        name = params.get("name")
        if not isinstance(name, str) or name not in self.catalog:
            if isinstance(name, str) and (group := group_for(name)):
                raise RpcError(-32602, f"Tool {name!r} is disabled. Start MCP with --with-{group} or --profile full")
            raise RpcError(-32602, f"Unknown tool {name!r}")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "Tool arguments must be an object")
        try:
            # The dispatcher validates the shared schema. Check tightened MCP
            # inputs before dispatch without walking large stroke lists twice.
            if self.catalog[name] is not TOOLS.get(name):
                check(self.catalog[name].schema, arguments)
            if name == FEEDBACK_DETAILS.tool:
                text = self.details.read(arguments["detail_id"])
                return {"content": [{"type": "text", "text": text}], "isError": False}
            compact = False
            if name in DETAIL_VIEWS:
                arguments = arguments.copy()
                compact = (not arguments.pop("include_details", False)
                           and arguments.get("response_mode") != "analysis"
                           and (name == "krita_layer_contribution" or "sections" in arguments))
            result = self.tools.call(name, arguments)
            content = mcp_content(result)
            if compact:
                content[0]["text"] = self.details.compact(name, content[0]["text"])
            return {"content": content, "isError": False}
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc
        except (RpcError, OSError, ProtocolError) as exc:
            message = json.dumps({"error": diagnostic(exc)}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": message}], "isError": True}

    def handle(self, message):
        if isinstance(message, list):
            if not message or self.version != "2025-03-26":
                return error_reply(None, -32600, "Batch requires an initialized 2025-03-26 connection")
            replies = [self._message(item) for item in message]
            return [reply for reply in replies if reply is not None] or None
        return self._message(message)

    def _message(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return error_reply(None, -32600, "Expected a JSON-RPC 2.0 object")
        request_id = message.get("id")
        if "id" in message and type(request_id) not in (int, str):
            return error_reply(None, -32600, "MCP request id must be an integer or string")
        method = message.get("method")
        if not isinstance(method, str):
            if "id" in message and ("result" in message) != ("error" in message):
                return None
            return error_reply(request_id, -32600, "Expected a method name")
        params = message.get("params", {})
        if "id" not in message:
            if method == "notifications/initialized" and self.version is not None and isinstance(params, dict):
                self.initialized = True
            return None
        if not isinstance(params, dict):
            return error_reply(request_id, -32602, "MCP params must be an object")
        try:
            result = self._request(method, params)
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except RpcError as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": exc.as_dict()}

    def serve(self, source, sink):
        output_lock = threading.Lock()

        def write(reply):
            if reply is not None:
                data = frame(reply)
                with output_lock:
                    sink.write(data)
                    sink.flush()

        def call_tool(message):
            try:
                reply = self.handle(message)
            except Exception as exc:
                reply = error_reply(message.get("id"), -32603, str(exc))
            write(reply)

        with closing(self.tools), closing(self.details), ThreadPoolExecutor() as workers:
            for line in source:
                try:
                    if not line.endswith(b"\n"):
                        raise ValueError("Missing LF at the end of the MCP frame")
                    message = loads(line)
                except (ValueError, RecursionError) as exc:
                    write(error_reply(None, -32700, str(exc)))
                    continue
                if self.initialized and isinstance(message, dict) and message.get("method") == "tools/call":
                    workers.submit(call_tool, message)
                else:
                    write(self.handle(message))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="artlab-krita-mcp")
    add_connection_options(parser)
    parser.add_argument("--profile", choices=("paint", "full"), default="paint",
                        help="Painting tools (default) or the full compatibility catalog")
    for group in ("pixel", "recording"):
        parser.add_argument("--with-" + group, action="append_const", dest="extensions", const=group,
                            help=f"Also expose the {group} tools")
    try:
        args = vars(parser.parse_args(argv))
        profile = args.pop("profile")
        extensions = args.pop("extensions") or ()
        config = Config.load(**args)
        Server(config, profile, extensions).serve(sys.stdin.buffer, sys.stdout.buffer)
        return 0
    except BrokenPipeError:
        return 0
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
