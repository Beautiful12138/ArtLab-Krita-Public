"""Check the copyable skill away from project documents and executable paths."""

import json
from pathlib import Path
import re
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from artlab.adapters.cli import run
from artlab.painting.paint_file import _load
from artlab.painting.sequence import prepare_sequence
from artlab.protocol.catalog import CLI_TOOLS, MCP_TOOLS, mcp_tools
from artlab.protocol.validation import check
from tools.skill_index import SKILL, render


class PortableSkill(unittest.TestCase):
    def test_reference_workflow_is_accessible_from_the_portable_entry(self):
        with TemporaryDirectory() as folder:
            root = copytree(SKILL, Path(folder) / "artlab-paint")
            entry = (root / "SKILL.md").read_text(encoding="utf-8")
            links = set(re.findall(r"\]\(([^)#]+)", entry))
            for name in ("session", "editing", "review", "history", "batch"):
                self.assertIn(f"references/{name}.md", links)
            review = (root / "references/review.md").read_text(encoding="utf-8")
            examples = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", review, re.S)]
            catalog = mcp_tools()
            crops = [e for e in examples if "reference_path" in e and "crop_rect" in e]
            self.assertTrue(crops)
            for example in crops:
                check(catalog["krita_review_canvas"].schema, example)
            for example in examples:
                if "views" in example:
                    check(catalog["krita_study_canvas"].schema, example)
                if "layer_views" in example:
                    check(catalog["krita_review_canvas"].schema, crops[0] | {"panels": ["current", "reference"]} | example)

    def test_selection_and_paint_example_reaches_review_on_both_routes(self):
        with TemporaryDirectory() as folder:
            root = copytree(SKILL, Path(folder) / "artlab-paint")
            batch = (root / "references/batch.md").read_text(encoding="utf-8")
            sequences = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", batch, re.S)]
            example = next(ops for ops in sequences if any(op["op"] == "polygon" for op in ops))
            schema = mcp_tools()["krita_paint_sequence"].schema
            for route in ({"session_id": "example"}, {"binding": "0"*32 + "." + "1"*32}):
                with self.subTest(route=route):
                    check(schema, route | {"operations": example})
                    commands = prepare_sequence(example, route)
                    self.assertEqual([cmd.method for cmd in commands], [
                        "layer.create", "selection.polygon", "input.stroke", "selection.clear", "canvas.study"])
                    self.assertEqual(commands[2].created, commands[0].params["name"])
                    self.assertEqual(len(commands[-1].params["views"]), 2)

    def test_copy_is_self_contained(self):
        with TemporaryDirectory() as folder:
            root = copytree(SKILL, Path(folder) / "artlab-paint")
            self.assertEqual((root / "tools/index.md").read_text(encoding="utf-8"), render())
            for file in root.rglob("*.md"):
                content = file.read_text(encoding="utf-8")
                for link in re.findall(r"\]\(([^)]+)\)", content):
                    target = (file.parent / link.split("#", 1)[0]).resolve(strict=True)
                    self.assertTrue(target.is_relative_to(root.resolve()), (file, link))
                for name in re.findall(r"\b(krita_[a-z_]+)\b", content):
                    self.assertIn(name, MCP_TOOLS)
                self.assertNotRegex(content, r"(?i)krita\.ps1|build/T001|\.venv|runtime/active")
            state = {}
            _load(root / "examples/ink.json", {"session_id": "example"}, "target_layer", state)
            self.assertEqual(state["requested"], 2)

    def test_diagnostics_never_launch(self):
        with patch("artlab.adapters.doctor.execute", return_value={"instances": []}), \
             patch("artlab.session.launcher.Launcher.launch", side_effect=AssertionError("unexpected launch")):
            result = run(["doctor", "--exe", str(SKILL / "absent.exe")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["issues"][0]["component"], "executable")
        self.assertIn("archive", result["cli_only"])
        self.assertEqual(result["cli_commands"], len(CLI_TOOLS) + 6)
        self.assertEqual(result["mcp_catalog"]["default"], 61)
        json.dumps(result)

    def test_file_commands_require_unambiguous_target(self):
        for cmd in ("paint", "export-batch"):
            for args in ([], ["--session-id", "a", "--binding", "b"]):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    run([cmd, "unused", *args])
