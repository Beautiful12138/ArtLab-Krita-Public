import json
import subprocess
import sys
import unittest
from pathlib import Path

from artlab.session.config import Config
from artlab.protocol.transport import JsonRpcClient

from tests.unit.mock_krita import TcpMock, png
from tests.unit.support import HIDDEN, environment, service, tempdir


class CliTests(unittest.TestCase):
    def cli(self, endpoint, *args, code=0, installed=False):
        command = [str(Path(sys.executable).with_name("artlab-krita" + (".exe" if sys.platform == "win32" else "")))]
        if not installed:
            command = [sys.executable, "-B", "-m", "artlab.adapters.cli"]
        proc = subprocess.run([*command, *args], capture_output=True, env=environment(endpoint),
                              timeout=10, creationflags=HIDDEN)
        self.assertEqual(proc.returncode, code, (args, proc.stderr[:500]))
        self.assertEqual(proc.stderr if code == 0 else proc.stdout, b"")
        return json.loads((proc.stdout if code == 0 else proc.stderr).decode("utf-8"))

    def test_canvas_export_and_unicode_document_path(self):
        with service() as address, tempdir() as directory:
            ready = self.cli(address, "launch")
            self.assertEqual([ready[k] for k in ("client_id", "instance_id", "session_id", "auto_assigned_session", "launched")],
                             ["default", "default", "default", False, False])
            result = self.cli(address, "doc-create", "--width", "64", "--height", "48", "--name", "墨")
            self.assertEqual(result["document"]["name"], "墨")
            self.cli(address, "doc-save", "保存.kra")
            self.cli(address, "doc-close")
            self.cli(address, "doc-open", "--path", "保存.kra")
            output = Path(directory, "观察.png")
            result = self.cli(address, "observe", "--out-image", str(output))
            self.assertEqual(result["path"], str(output))
            self.assertNotIn("base64", result)
            self.assertEqual(output.read_bytes(), png(64, 48))

    def test_doc_open_forwards_history_step_zero(self):
        with TcpMock() as server:
            path = "画稿.artlab"
            server.world.files[path] = {"width": 64, "height": 48}
            self.assertEqual(self.cli(server.endpoint, "doc-open", path, code=2)["error"]["code"], -32602)
            self.assertEqual(server.world.calls, [])
            self.cli(server.endpoint, "doc-open", path, "--history-step", "0")
            self.assertEqual(server.world.last, {"method": "document.open", "params": {"path": path, "history_step": 0}})

    def test_cli_preserves_pixel_parameters_and_boolean_fields(self):
        with service() as address:
            direct = JsonRpcClient(Config.load(endpoint=address))
            self.cli(address, "doc-create", "--mode", "true_pixel", "--grid-width", "8", "--grid-height", "7",
                     "--pixel-scale", "2", "--palette", '["#123456"]', "--max-colors", "null")
            self.assertEqual(self.cli(address, "doc-info")["width"], 16)
            self.cli(address, "layer-create", "--name", "Ink", "--no-visible")
            self.assertIs(direct.call("debug.last")["params"]["visible"], False)
            self.cli(address, "pixel-stroke", "--points", '[{"gx":1,"gy":2}]', "--pixel-perfect", "--palette-index", "0")
            args = direct.call("debug.last")["params"]
            self.assertEqual(args, {"points": [{"gx":1, "gy":2}], "pixel_perfect": True, "palette_index": 0})

    def test_points_file_and_service_errors(self):
        with service() as address, tempdir() as directory:
            source = Path(directory, "points.json")
            source.write_text('[{"x":0,"y":2,"pressure":0.2}]', encoding="utf-8-sig")
            self.cli(address, "stroke", "--points-file", str(source))
            for command in ("raw-call", "click", "drag", "press-key", "type-text", "state"):
                self.assertEqual(self.cli(address, command, code=2)["error"]["code"], -32602)
            self.assertEqual(self.cli(address, "doc-create", "--width", "1", code=2)["error"]["code"], -32602)
            self.assertEqual(self.cli(address, "doc-open", "missing.kra", code=1)["error"]["code"], -32003)

    def test_installed_script_and_global_options_after_command(self):
        with service() as address:
            launch = self.cli(None, "launch", "--endpoint", address, "--session-id", "2A", installed=True)
            self.assertEqual((launch["session_id"], launch["instance_id"], launch["auto_assigned_session"]),
                             ("2A", "default", False))
            self.assertEqual(self.cli(address, "ping", "--session-id", "bad id", code=2)["error"]["code"], -32602)
            result = self.cli(None, "ping", "--endpoint", address, "--session-id", "ink", installed=True)
            self.assertEqual(result["active_sessions"], ["2A", "default", "ink"])
            self.assertEqual(result["active_mode"], "none")
