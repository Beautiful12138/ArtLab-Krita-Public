"""Exercise profile discovery and dispatch without launching a Krita window."""

import unittest
from unittest.mock import patch

from artlab.adapters.mcp import Server
from artlab.protocol.catalog import CLI_TOOLS, GROUPS, MCP_TOOLS, group_for, mcp_tools
from artlab.protocol.models import TOOLS
from artlab.session.config import Config
from tests.test_workspace import discover


class CatalogTests(unittest.TestCase):
    def test_entrypoints_report_their_own_selected_groups(self):
        for flags, profile, groups, size in [
            ((), "paint", ["paint"], 61),
            (("--with-pixel",), "paint", ["paint", "pixel"], 66),
            (("--with-recording",), "paint", ["paint", "recording"], 67),
            (("--with-recording", "--with-pixel"), "paint", list(GROUPS), 72),
            (("--profile", "full"), "full", list(GROUPS), 72),
        ]:
            with self.subTest(flags=flags):
                catalog, replies = discover(*flags)
                caps = replies[0]["result"]["capabilities"]
                self.assertFalse(caps["tools"]["listChanged"])
                self.assertEqual(caps["experimental"]["artlab"], {
                    "profile": profile, "groups": groups, "available_groups": list(GROUPS), "tool_count": size,
                })
                self.assertEqual(len(catalog), size)
                self.assertEqual(catalog.keys(), set().union(*(GROUPS[g] for g in groups)))
                self.assertTrue({"krita_foreground", "krita_study_canvas", "krita_review_canvas", "krita_layer_filter_mask",
                                 "krita_history_inspect", "krita_stroke_batch", "krita_history_branch", "krita_selection_alpha", "krita_paint_sequence"} <= catalog.keys())
                if size == 72:
                    self.assertEqual(catalog, {name: spec.schema for name, spec in MCP_TOOLS.items()})

    def test_selection_does_not_mutate_other_surfaces(self):
        full = mcp_tools("full")
        paint = mcp_tools()
        self.assertEqual(sum(len(names) for names in GROUPS.values()), len(full))
        self.assertEqual(CLI_TOOLS, TOOLS)
        self.assertEqual(full.keys() - CLI_TOOLS.keys(), {"krita_feedback_details"})
        for name, spec in CLI_TOOLS.items():
            if name in ("krita_review_canvas", "krita_layer_contribution"):
                props = spec.schema["properties"]
                self.assertNotIn("include_details", props)
                self.assertEqual(full[name].schema, spec.schema | {
                    "properties": props | {"include_details": {"type": "boolean"}}})
            else:
                self.assertEqual(full[name], spec)
        self.assertEqual({name for name in full if group_for(name) == "paint"}, set(paint))
        self.assertEqual(mcp_tools(extensions=["pixel", "recording"]), full)
        self.assertEqual(mcp_tools(extensions=["pixel"])["krita_doc_create"], full["krita_doc_create"])
        self.assertEqual(mcp_tools(extensions=["recording"])["krita_launch"], full["krita_launch"])
        for name in ("krita_doc_create", "krita_doc_open"):
            fields = paint[name].schema["properties"]
            self.assertEqual(fields["mode"]["enum"], ["paint"])
            self.assertNotIn("pixel_scale", fields)
            self.assertIn("true_pixel", full[name].schema["properties"]["mode"]["enum"])
        self.assertNotIn("record_dir", paint["krita_launch"].schema["properties"])
        self.assertIn("record_dir", CLI_TOOLS["krita_launch"].schema["properties"])
        with self.assertRaises(ValueError):
            mcp_tools("unknown")
        with self.assertRaises(ValueError):
            mcp_tools(extensions=["unknown"])

    def test_stdio_rejects_unlisted_names_even_if_the_caller_knows_them(self):
        calls = [("krita_pixel_fill", {"gx": 1, "gy": 1}), ("krita_record_status", {})]
        catalog, replies = discover(calls=calls)
        for index, (name, _) in enumerate(calls, 3):
            self.assertNotIn(name, catalog)
            self.assertEqual(replies[index]["error"]["code"], -32602)
            self.assertIn("--with-" + group_for(name), replies[index]["error"]["message"])

    def test_disabled_tools_and_arguments_rejected_before_dispatch(self):
        server = Server(Config.load("test"))
        self.addCleanup(server.tools.close)
        server.initialized = True
        calls = [(name, {}) for group in ("pixel", "recording") for name in GROUPS[group]]
        calls.extend([
            ("krita_launch", {"record_dir": "capture"}),
            ("krita_launch", {"record_substrokes": True}),
            ("krita_doc_create", {"width": 8, "height": 8, "mode": "true_pixel"}),
            ("krita_doc_create", {"grid_width": 3, "grid_height": 4, "pixel_scale": 2}),
            ("krita_doc_open", {"path": "image.png", "pixel_scale": 2}),
            ("krita_doc_open", {"path": "image.png", "mode": "true_pixel"}),
            ("krita_set_color", {"palette_index": 0}),
            ("krita_sample_color", {"gx": 1, "gy": 1}),
            ("krita_observe_canvas", {"crop_grid_rect": None}),
        ])
        with patch.object(server.tools, "call", return_value={"ok": True}) as dispatch:
            for name, args in calls:
                with self.subTest(name=name, args=args):
                    response = server.handle(self.request(name, args))
                    self.assertEqual(response["error"]["code"], -32602)
            dispatch.assert_not_called()
            for name, args in (
                ("krita_doc_open", {"path": "original.kra"}),
                ("krita_doc_open", {"path": "art.artlab", "history_step": 0}),
                ("krita_doc_create", {"width": 8, "height": 8, "mode": "paint"}),
                ("krita_sample_color", {"x": 3, "y": 4}),
            ):
                response = server.handle(self.request(name, args))
                self.assertFalse(response["result"]["isError"])
                dispatch.assert_called_with(name, args)

    def test_extensions_only_allow_their_own_operations(self):
        for group, calls in (
            ("recording", [("krita_launch", {"record_dir": "capture"}), ("krita_record_status", {})]),
            ("pixel", [("krita_doc_create", {"mode": "true_pixel", "grid_width": 4, "grid_height": 4}),
                       ("krita_pixel_fill", {"gx": 1, "gy": 1})]),
        ):
            selected = Server(Config.load("test"), extensions=[group])
            other = Server(Config.load("test"), extensions=["pixel" if group == "recording" else "recording"])
            self.addCleanup(selected.tools.close)
            self.addCleanup(other.tools.close)
            selected.initialized = other.initialized = True
            with patch.object(selected.tools, "call", return_value={"ok": True}) as dispatch:
                for name, args in calls:
                    request = self.request(name, args)
                    self.assertFalse(selected.handle(request)["result"]["isError"])
                    dispatch.assert_called_with(name, args)
                    self.assertEqual(other.handle(request)["error"]["code"], -32602)

    @staticmethod
    def request(name, args):
        return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": args}}
