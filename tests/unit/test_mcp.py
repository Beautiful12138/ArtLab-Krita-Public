import base64
import contextlib
import io
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from artlab import __version__
from artlab.adapters.images import mcp_content
from artlab.session.config import Config
from artlab.session.launcher import Launcher
from artlab.adapters.mcp import Server
from artlab.protocol.messages import frame

from tests.unit.mock_krita import TcpMock, png
from tests.unit.support import LineProcess, environment, service, tempdir


class McpPeer(LineProcess):
    def __init__(self, endpoint, installed=False, flags=()):
        if installed:
            argv = [str(Path(sys.executable).with_name("artlab-krita-mcp" + (".exe" if sys.platform == "win32" else "")))]
        else:
            argv = [sys.executable, "-B", "-m", "artlab.adapters.mcp"]
        super().__init__([*argv, *flags], environment(endpoint))
        self.sequence = 0

    def send_json(self, msg):
        self.send((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))

    def request(self, method, params=None):
        self.sequence += 1
        req_id = f"r{self.sequence}"
        self.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        reply = json.loads(self.line())
        if reply["id"] != req_id:
            raise AssertionError(f"Expected MCP response {req_id}, received {reply['id']}")
        return reply

    def initialize(self, version="2025-03-26"):
        reply = self.request("initialize", {"protocolVersion": version, "capabilities": {},
                                            "clientInfo": {"name": "fixture", "version": "1"}})
        self.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply["result"]

    def tool(self, name, args):
        return self.request("tools/call", {"name": name, "arguments": args})


class McpTests(unittest.TestCase):
    def test_stdio_executes_distinct_launches_concurrently(self):
        gate = threading.Barrier(3)
        def launch(instance, **options):
            gate.wait(timeout=4)
            return {"launched": True, "instance_id": instance.client.config.instance_id}

        messages = [{"jsonrpc": "2.0", "id": sid, "method": "tools/call",
                     "params": {"name": "krita_launch", "arguments": {"session_id": sid}}}
                    for sid in ("exp1", "exp2a", "exp2b")]
        sink = io.BytesIO()
        with tempdir() as directory, patch.dict(os.environ, {}, clear=True), patch.object(Launcher, "launch", launch), \
                patch("artlab.session.launcher.default_profile", side_effect=lambda name: Path(directory, name)):
            server = Server(Config.load("shared"))
            server.initialized = True
            server.serve(io.BytesIO(b"".join(map(frame, messages))), sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertCountEqual([reply["id"] for reply in replies], ["exp1", "exp2a", "exp2b"])
        for reply in replies:
            data = json.loads(reply["result"]["content"][0]["text"])
            self.assertEqual((data["client_id"], data["instance_id"], data["auto_assigned_session"]),
                             ("shared", "shared-" + reply["id"], False))

    def test_exact_tool_inventory_and_flat_object_schemas(self):
        names = """launch foreground ping set_preview_visible set_project shutdown
                   selection_info selection_clear selection_rectangle selection_polygon selection_alpha selection_feather selection_invert
                   selection_preview selection_adjust selection_store layer_fill
                   doc_create doc_open doc_save export doc_close doc_info
                   observe_canvas study_canvas focus_canvas layer_contribution feedback_details review_canvas canvas_histogram set_color sample_color list_presets get_brush set_brush
                   brush_save_preset brush_preview
                   layer_list layer_blend_modes layer_filter layer_filter_preview layer_filter_mask layer_clip layer_transform layer_mask
                   layer_create layer_select layer_update layer_reorder layer_delete
                   layer_import_image layer_duplicate layer_merge_down
                   undo redo stroke stroke_batch paint_sequence pixel_palette pixel_stroke pixel_line pixel_rect pixel_fill
                   record_start record_status record_stop inspect_process video_export session_replay history_inspect history_branch call_log""".split()
        with service() as address, contextlib.closing(McpPeer(address, flags=("--profile", "full"))) as mcp:
            hello = mcp.initialize()
            self.assertEqual(hello["serverInfo"]["version"], __version__)
            tools = mcp.request("tools/list")["result"]["tools"]
            self.assertCountEqual([t["name"] for t in tools], ["krita_" + n for n in names])
            self.assertEqual(len(tools), 72)
            for entry in tools:
                schema = entry["inputSchema"]
                self.assertEqual(set(schema), {"type", "properties", "required", "additionalProperties"})
                self.assertEqual((schema["type"], schema["additionalProperties"]), ("object", False))
            for retired in ("click", "press_key", "type_text", "set_value", "get_window_state", "raw_rpc"):
                self.assertEqual(mcp.tool("krita_" + retired, {})["error"]["code"], -32602)

    def test_doc_open_history_schema_and_forwarding(self):
        with TcpMock() as server, contextlib.closing(McpPeer(server.endpoint)) as mcp:
            mcp.initialize()
            tools = mcp.request("tools/list")["result"]["tools"]
            entry = next(t for t in tools if t["name"] == "krita_doc_open")
            self.assertEqual(entry["inputSchema"]["properties"]["history_step"],
                             {"type": "integer", "minimum": 0, "maximum": 2147483647})
            for args in ({"path": "drawing.artlab"}, {"path": "drawing.kra", "history_step": 0}):
                self.assertEqual(mcp.tool("krita_doc_open", args)["error"]["code"], -32602)
            self.assertEqual(server.world.calls, [])
            args = {"path": "drawing.artlab", "history_step": 0, "session_id": "ink", "return_canvas": True}
            server.world.files[args["path"]] = {"width": 64, "height": 48}
            result = mcp.tool("krita_doc_open", args)["result"]
            self.assertFalse(result["isError"])
            self.assertEqual(result["content"][1]["type"], "image")
            self.assertEqual(server.world.last, {"method": "document.open", "params": args})

    def test_pinned_endpoint_launch_and_ambiguity_before_rpc(self):
        with TcpMock() as server, contextlib.closing(McpPeer(server.endpoint)) as mcp:
            mcp.initialize()
            for args, sid in [({}, "default"), ({"session_id": "2A"}, "2A")]:
                result = mcp.tool("krita_launch", args)["result"]
                data = json.loads(result["content"][0]["text"])
                self.assertEqual([data[k] for k in ("client_id", "instance_id", "session_id",
                                                    "auto_assigned_session", "launched")],
                                 ["default", "default", sid, False, False])
            last = server.world.last
            for name in ("krita_doc_info", "krita_ping", "krita_shutdown"):
                result = mcp.tool(name, {})["result"]
                self.assertTrue(result["isError"])
                error = json.loads(result["content"][0]["text"])["error"]
                self.assertEqual(error["code"], -32602)
                self.assertIn("2A, default", error["message"])
                self.assertIs(server.world.last, last)
            self.assertEqual(mcp.tool("krita_launch", {"session_id": "bad id"})["error"]["code"], -32602)
            explicit = mcp.tool("krita_ping", {"session_id": "Z_7"})["result"]
            self.assertEqual(json.loads(explicit["content"][0]["text"])["active_sessions"], ["2A", "Z_7", "default"])

    def test_direct_and_attached_native_canvas_images(self):
        with service() as address, contextlib.closing(McpPeer(address)) as mcp:
            mcp.initialize()
            for name, args, dimensions in [
                ("doc_create", {"width": 64, "height": 48, "return_canvas": True}, (64, 48)),
                ("observe_canvas", {"crop_rect": {"x": 8, "y": 12, "width": 14, "height": 20}}, (14, 20))]:
                result = mcp.tool("krita_" + name, args | {"session_id": "ink"})["result"]
                self.assertFalse(result["isError"])
                text, image = result["content"]
                self.assertNotIn("base64", text["text"])
                data = json.loads(text["text"])
                canvas = data.get("canvas", data)
                self.assertEqual((canvas["width"], canvas["height"]), dimensions)
                self.assertEqual(image["type"], "image")
                self.assertEqual(image["mimeType"], "image/png")
                self.assertEqual(base64.b64decode(image["data"]), png(*dimensions, 0, canvas["origin_x"], canvas["origin_y"]))

    def test_image_extraction_preserves_input(self):
        original = {"mimeType": "image/png", "url": "data:image/png;base64,YQ==", "base64": "YQ==", "width": 8}
        for result in (original, {"ok": True, "canvas": original}):
            text, image = mcp_content(result)
            self.assertEqual(image["data"], original["base64"])
            self.assertNotIn("url", text["text"])
            self.assertNotIn("base64", text["text"])
        self.assertEqual(len(mcp_content({"ok": True, "canvas": None})), 1)

    def test_invalid_arguments_and_service_errors(self):
        with TcpMock() as server, contextlib.closing(McpPeer(server.endpoint)) as mcp:
            mcp.initialize()
            for args in ({"points": []}, {"points": [{"x": 1, "y": 1, "pressure": 2}]},
                         {"points": [{"x": 1, "y": 1, "dt_ms": -0.1}]}):
                self.assertEqual(mcp.tool("krita_stroke", args)["error"]["code"], -32602)
            self.assertEqual(server.world.last, {})
            self.assertEqual(mcp.tool("unlisted", {})["error"]["code"], -32602)
            self.assertEqual(mcp.tool("krita_ping", [])["error"]["code"], -32602)
            result = mcp.tool("krita_doc_open", {"path": "missing.kra"})["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(json.loads(result["content"][0]["text"])["error"]["code"], -32003)
            self.assertEqual(mcp.request("ping")["result"], {})

    def test_handshake_versions_batches_notifications_and_recovery(self):
        with TcpMock() as server, contextlib.closing(McpPeer(server.endpoint, installed=True)) as mcp:
            self.assertIn("error", mcp.request("tools/list"))
            self.assertEqual(mcp.request("initialize", {"protocolVersion": "2025-03-26"})["error"]["code"], -32602)
            mcp.send(b"\xff\n")
            self.assertEqual(json.loads(mcp.line())["error"]["code"], -32700)
            mcp.send_json([])
            self.assertEqual(json.loads(mcp.line())["error"]["code"], -32600)
            self.assertEqual(mcp.initialize("2099-01-01")["protocolVersion"], "2025-03-26")
            mcp.send_json([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                           {"jsonrpc": "2.0", "method": "notifications/cancelled"},
                           {"jsonrpc": "2.0", "id": "2", "method": "unknown"}])
            batch = json.loads(mcp.line())
            self.assertEqual([r["id"] for r in batch], [1, "2"])
            self.assertEqual(batch[1]["error"]["code"], -32601)
        with TcpMock() as server, contextlib.closing(McpPeer(server.endpoint)) as mcp:
            self.assertEqual(mcp.initialize("2024-11-05")["protocolVersion"], "2024-11-05")
            self.assertIn("tools", mcp.request("tools/list")["result"])
