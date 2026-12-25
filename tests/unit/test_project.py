"""Project attribution and priority rules across CLI and MCP sessions."""

import os
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from artlab.adapters import cli
from artlab.session.config import Config, default_profile
from artlab.painting.tools import PaintingTools
from artlab.adapters.mcp import Server
from artlab.session.project import MARKERS, UNASSIGNED, infer_project_from_path, normalize_project
from artlab.protocol.transport import JsonRpcClient
from tests.unit.mock_krita import TcpMock


ROOT = Path(__file__).resolve().parents[2]
VIRTUAL = Path(ROOT.anchor) / "krita-attribution-fixture"


def client(server):
    return JsonRpcClient(Config.load(server.world.instance, server.endpoint))


def calls(world, method):
    with world.lock:
        return [params for name, params in world.calls if name == method]


@contextmanager
def markers(files, directories=()):
    """Model independent projects outside the checkout without creating any directories there."""
    dirs = set(directories)
    for path in files:
        dirs.update(path.parents)
    with (patch.object(Path, "exists", lambda path: path in files or path in dirs),
          patch.object(Path, "is_file", lambda path: path in files),
          patch.object(Path, "is_dir", lambda path: path in dirs),
          patch.object(Path, "glob", lambda path, pattern: (p for p in files if p.parent == path and p.match(pattern)))):
        yield


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, KRITA_AGENT_PROJECT_ROOT="", KRITA_AGENT_PROJECT_NAME=""))

    def test_project_normalization_and_marker_search(self):
        info = normalize_project(ROOT / ".", " Draw ")
        self.assertEqual((info.project_id, info.project_root, info.project_name, info.priority),
                         (ROOT.as_posix().casefold(), ROOT.as_posix(), "Draw", 3))
        self.assertEqual(normalize_project(project_name=" Straße ").project_id, "name:strasse")
        self.assertEqual(normalize_project(ROOT.anchor).project_root, Path(ROOT.anchor).as_posix())
        self.assertEqual(normalize_project(), UNASSIGNED)
        self.assertEqual(infer_project_from_path(ROOT / "work/art.kra").project_id, info.project_id)
        for marker in (*MARKERS, "pictures.sln"):
            with self.subTest(marker=marker), markers({VIRTUAL / marker}):
                inferred = infer_project_from_path(VIRTUAL / "work" / "new.png")
                self.assertEqual((inferred.project_root, inferred.source, inferred.priority),
                                 (VIRTUAL.as_posix(), "path_inferred", 2))
        nested = VIRTUAL / "children/nested"
        with markers({VIRTUAL / "AGENTS.md", VIRTUAL / ".link", nested / "AGENTS.md", nested / ".link"}):
            self.assertEqual(infer_project_from_path(nested / "new.png").project_root, VIRTUAL.as_posix())

    def test_excluded_locations_and_home_boundary(self):
        home = VIRTUAL / "home"
        paths = {"TEMP": VIRTUAL / "temp", "TMP": VIRTUAL / "tmp", "SystemRoot": VIRTUAL / "system",
                 "ProgramFiles": VIRTUAL / "programs", "ProgramFiles(x86)": VIRTUAL / "programs86"}
        with (patch.dict(os.environ, {k: str(p) for k, p in paths.items()} | {"USERPROFILE": str(home)}),
              markers({VIRTUAL / "AGENTS.md", VIRTUAL / ".link", home / ".git", home / "work" / "go.mod"})):
            for path in [*(v / "work" for v in paths.values()), home, home / "AppData/Roaming/test",
                         Path(ROOT.anchor), ROOT / "build/agent-profiles/anything/data", default_profile("demo")]:
                self.assertEqual(infer_project_from_path(path), UNASSIGNED, path)
            self.assertEqual(infer_project_from_path(home / "work" / "x").project_root, (home / "work").as_posix())

    def test_mcp_environment_cli_cwd_and_path_priority(self):
        a, b = VIRTUAL / "A", VIRTUAL / "B"
        with TcpMock() as peer, markers({a / "go.mod", b / "package.json"}):
            global_tools = self.enterContext(closing(Server(client(peer).config).tools))
            global_tools.call("krita_doc_create", {"width": 8, "height": 5})
            global_tools.call("krita_doc_save", {"path": "relative.kra"})
            self.assertEqual(calls(peer.world, "agent.set_project"), [])
            with patch.dict(os.environ, KRITA_AGENT_PROJECT_NAME="From Environment"):
                global_tools.call("krita_ping", {"session_id": "mcp"})
            self.assertEqual(calls(peer.world, "agent.set_project")[-1]["project_source"], "explicit")
            global_tools.call("krita_doc_close", {})
            with patch.object(Path, "cwd", return_value=a):
                cli.run(["--endpoint", peer.endpoint, "doc-create", "--width", "8", "--height", "5"])
            self.assertEqual(calls(peer.world, "agent.set_project")[-1]["project_source"], "cwd")
            tools = self.enterContext(closing(PaintingTools(client(peer).config, caller_cwd=a)))
            tools.call("krita_ping", {})
            tools.call("krita_set_preview_visible", {"visible": False})
            self.assertEqual(calls(peer.world, "window.set_preview_visible")[-1], {"visible": False})
            self.assertEqual(peer.world.project["source"], "cwd")
            tools.call("krita_doc_save", {"path": str(b / "image.kra")})
            tools.call("krita_doc_save", {"path": str(b / "second.png")})
            tools.call("krita_ping", {})
            self.assertEqual(peer.world.project["project_name"], "B")
            self.assertEqual(sum(p["project_source"] == "path_inferred" for p in calls(peer.world, "agent.set_project")), 1)
            tools.call("krita_set_project", {"project_name": "Assigned"})
            number = len(calls(peer.world, "agent.set_project"))
            tools.call("krita_doc_save", {"path": str(b / "third.kra")})
            self.assertEqual(len(calls(peer.world, "agent.set_project")), number)
            self.assertEqual(peer.world.project["project_id"], "name:assigned")
            tools.call("krita_doc_close", {})
            tools.call("krita_doc_create", {"width": 4, "height": 4})
            self.assertEqual(peer.world.project["project_name"], "A")
            tools.call("krita_doc_save", {"path": str(b / "fourth.kra")})
            self.assertEqual(peer.world.project["project_name"], "B")

    def test_business_path_fields_and_bundled_attribution(self):
        root = VIRTUAL / "Ink"
        config = Config.load("test", "tcp://127.0.0.1:12345")
        with closing(PaintingTools(config)) as tools, markers({root / "go.mod"}):
            launcher = tools.sessions._launcher("default")
            with (patch.object(launcher, "launch", return_value={"launched": True}) as launch,
                  patch.object(JsonRpcClient, "call", return_value={"ok": True}) as rpc):
                for field in ("record_dir", "profile"):
                    tools.call("krita_launch", {field: str(root / "work")})
                    self.assertEqual(launch.call_args.kwargs["project_root"], root.as_posix())
                tools.call("krita_launch", {"profile": str(default_profile("test"))})
                self.assertNotIn("project_root", launch.call_args.kwargs)
                rpc.assert_not_called()
                tools.call("krita_set_preview_visible", {"visible": True, "project_name": "Preview"})
                self.assertEqual(rpc.call_args.args, ("window.set_preview_visible",
                                 {"visible": True, "project_name": "Preview"}))
        methods = (
            ("krita_doc_open", {"path": str(root / "x.kra")}), ("krita_doc_save", {"path": str(root / "x.kra")}),
            ("krita_export", {"path": str(root / "x.png")}), ("krita_layer_import_image", {"path": str(root / "x.png")}),
            ("krita_record_start", {"output_dir": str(root / "bundle")}),
            ("krita_brush_preview", {"output_path": str(root / "brush.png")}),
            ("krita_inspect_process", {"output_path": str(root / "op.png"), "at_op": 1}),
        )
        for tool, args in methods:
            with (self.subTest(tool=tool), closing(PaintingTools(config)) as tools, markers({root / "package.json"}),
                  patch.object(JsonRpcClient, "call", return_value={"project": {}}) as rpc):
                tools.call(tool, args)
                self.assertEqual(rpc.call_args_list[0].args, ("agent.set_project",
                                 {"project_root": root.as_posix(), "project_name": "Ink", "project_source": "path_inferred"}))
                tools.call(tool, args)
                self.assertEqual(sum(c.args[0] == "agent.set_project" for c in rpc.call_args_list), 1)

    def test_project_cache_per_session_and_same_id_priority_promotion(self):
        root = VIRTUAL / "Ink"
        with (TcpMock() as peer, markers({root / "Cargo.toml"}), closing(PaintingTools(client(peer).config, caller_cwd=root)) as tools):
            for sid in ("a", "b"):
                tools.call("krita_ping", {"session_id": sid})
            self.assertEqual([p["session_id"] for p in calls(peer.world, "agent.set_project")], ["a", "b"])
            with patch.dict(os.environ, KRITA_AGENT_PROJECT_ROOT=str(root)):
                tools.call("krita_ping", {"session_id": "a"})
            self.assertEqual(len(calls(peer.world, "agent.set_project")), 2)
            with markers({VIRTUAL / "Other" / ".git"}), patch.object(JsonRpcClient, "call", return_value={}) as rpc:
                tools.call("krita_export", {"session_id": "a", "path": str(VIRTUAL / "Other" / "one.png")})
                self.assertEqual([c.args[0] for c in rpc.call_args_list], ["document.export"])

    def test_reuse_defers_attribution_until_an_operation_can_carry_it(self):
        with TcpMock() as peer, closing(PaintingTools(client(peer).config)) as tools:
            tools.call("krita_launch", {"project_name": "Next"})
            self.assertEqual([name for name, _ in peer.world.calls], ["agent.ping"])
            tools.call("krita_ping", {"observer": True})
            self.assertEqual(calls(peer.world, "agent.set_project"), [])
            tools.call("krita_doc_create", {"width": 3, "height": 2})
            tools.call("krita_doc_info", {})
            self.assertEqual(calls(peer.world, "agent.set_project"), [{"project_name": "Next", "project_source": "explicit"}])
            tools.call("krita_launch", {"project_name": "Shown", "show_preview": True})
            tools.call("krita_doc_info", {})
            self.assertEqual(len(calls(peer.world, "agent.set_project")), 1)
            self.assertEqual(calls(peer.world, "window.set_preview_visible")[-1]["project_name"], "Shown")
