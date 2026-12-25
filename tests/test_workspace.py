"""Check the two public entry points without launching a painting process."""

import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from artlab.adapters.cli import make_parser
from artlab.protocol.catalog import CLI_TOOLS, MCP_TOOLS
from artlab.session.config import project_executable
from artlab.protocol.models import METHODS, RPC_BY_TOOL

ROOT = Path(__file__).resolve().parents[1]


def discover(*flags, calls=()):
    requests = [
        ("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "workspace-test", "version": "1"}}),
        ("notifications/initialized", {}),
        ("tools/list", {}),
        *(("tools/call", {"name": name, "arguments": args}) for name, args in calls),
    ]
    frames = []
    for index, (method, params) in enumerate(requests):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if method != "notifications/initialized":
            request["id"] = index
        frames.append(json.dumps(request) + "\n")
    process = subprocess.run(
        [sys.executable, "-B", ROOT / "tools/studio.py", "mcp", *flags], cwd=ROOT,
        env=dict(os.environ, ARTLAB_BASELINE="0" if flags else "1"),
        input="".join(frames), text=True, encoding="utf-8", capture_output=True,
        check=True, timeout=15,
    )
    replies = {message["id"]: message for message in map(json.loads, process.stdout.splitlines())}
    return {tool["name"]: tool["inputSchema"] for tool in replies[2]["result"]["tools"]}, replies


class WorkspaceTests(unittest.TestCase):
    def test_project_entrypoints_and_inventory_match(self):
        catalog, _ = discover("--profile", "full")
        self.assertEqual(catalog, {name: spec.schema for name, spec in MCP_TOOLS.items()})
        self.assertEqual((len(METHODS), len(RPC_BY_TOOL), len(catalog)), (62, 62, 72))
        self.assertTrue({"krita_stroke", "krita_selection_info", "krita_observe_canvas",
                         "krita_record_start", "krita_set_preview_visible"} <= catalog.keys())
        with (ROOT / "docs/index/MCP-tools.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))[1:]
        self.assertEqual([row[:5] for row in rows], [
            [name, spec.cli, RPC_BY_TOOL.get(name, "本地"), ", ".join(spec.schema["required"]),
             ", ".join(spec.schema["properties"])] for name, spec in MCP_TOOLS.items()
        ])
        parser = make_parser()
        for spec in CLI_TOOLS.values():
            self.assertIn(spec.cli, parser.format_help())

    def test_retired_entrypoints_and_parameters_are_rejected(self):
        with self.assertRaises(subprocess.CalledProcessError):
            discover("--baseline")
        calls = [
            ("krita_webui", {"action": "status"}),
            ("krita_collab_status", {}),
            ("krita_launch", {"role": "reviewer", "allow_create": False}),
            ("krita_set_preview_visible", {"visible": True, "preview_mode": "webui"}),
            ("krita_doc_info", {"canvas_id": "example"}),
        ]
        catalog, replies = discover(calls=calls)
        for name in ("krita_webui", "krita_collab_status", "krita_review_post", "krita_set_gate_mode"):
            self.assertNotIn(name, catalog)
        for i, (name, _) in enumerate(calls, 3):
            self.assertEqual(replies[i]["error"]["code"], -32602, name)
        for args in (["webui"], ["collab-status"], ["launch", "--role", "reviewer"],
                     ["preview", "show", "--preview-mode", "webui"]):
            with self.assertRaises(ValueError):
                make_parser().parse_args(args)

    def test_missing_active_build_does_not_select_upstream(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "tests/fixtures/reference/package.json"
            fixture.parent.mkdir(parents=True)
            fixture.write_text('{"name":"reference"}')
            with self.assertRaises(FileNotFoundError):
                project_executable(root)
            active = root / "runtime/active.json"
            active.parent.mkdir()
            active.write_text('{"name":"local"}')
            self.assertEqual(project_executable(root), root / "runtime/local/bin/krita.exe")
            active.write_text('{"name":"../another"}')
            with self.assertRaises(ValueError):
                project_executable(root)

    def test_project_documentation_links(self):
        for folder in (ROOT, ROOT / "docs", ROOT / "specs", ROOT / ".agents/skills"):
            for page in (folder.glob("*.md") if folder == ROOT else folder.rglob("*.md")):
                for target in re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8")):
                    if "://" not in target:
                        path = page.parent / target.split("#", 1)[0]
                        self.assertTrue(path.exists(), f"{page.name} -> {target}")
