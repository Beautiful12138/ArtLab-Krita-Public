import concurrent.futures
from contextlib import ExitStack, closing
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from artlab.session.config import Config
from artlab.painting.tools import PaintingTools
from artlab.session.launcher import Launcher
from artlab.protocol.messages import ProtocolError, RpcError
from artlab.protocol.transport import EndpointUnavailable, JsonRpcClient

from tests.unit.mock_krita import TcpMock, World
from tests.unit.support import HIDDEN, TESTS, environment, tempdir


def unused_endpoint():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"tcp://127.0.0.1:{sock.getsockname()[1]}"


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.popen = subprocess.Popen
        self.started = []
        self.commands = []
        self.addCleanup(self.reap)

    def reap(self):
        for child in self.started:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

    def substitute_program(self, script_args=None):
        # Substitute only the executable boundary. The fixture runs in a real OS process.
        # The base interpreter avoids the extra Windows venv redirector PID.
        python = getattr(sys, "_base_executable", sys.executable)

        def spawn(command, **kwargs):
            self.commands.append((command, kwargs))
            args = script_args if script_args is not None else [str(TESTS / "mock_krita.py"), *command[1:]]
            child = self.popen([python, "-I", "-B", *args], **kwargs)
            self.started.append(child)
            return child
        return patch("artlab.session.launcher.subprocess.Popen", side_effect=spawn)

    def test_launch_waits_for_identity_reuses_and_reaps(self):
        env = environment()
        del env["QT_QPA_PLATFORM"]
        config = Config.load("test_instance", unused_endpoint(), 4)
        launcher = Launcher(JsonRpcClient(config))
        with tempdir() as directory, patch.dict(os.environ, env, clear=True), self.substitute_program():
            profile = Path(directory, "instance profile")
            result = launcher.launch(exe=sys.executable, profile=profile, startup_timeout=8)
            self.assertEqual((result["launched"], result["instance_id"], result["pid"]),
                             (True, "test_instance", self.started[0].pid))
            self.assertEqual(result["qpa_platform"], "offscreen")
            self.assertFalse(result["preview_visible"])
            self.assertEqual(result["active_mode"], "none")
            self.assertFalse(launcher.launch()["launched"])
            self.assertEqual(len(self.commands), 1)
            args, options = self.commands[0]
            self.assertEqual(args[1:], ["--nosplash", "--agent", "--agent-instance", "test_instance",
                                        "--agent-profile", str(profile)])
            self.assertEqual(options["creationflags"], HIDDEN)
            self.assertEqual(options["env"]["KRITA_AGENT_ENDPOINT"], str(config.endpoint))
            for fd in ("stdin", "stdout", "stderr"):
                self.assertEqual(options[fd], subprocess.DEVNULL)
            self.assertTrue(launcher.shutdown()["ok"])
            self.assertEqual(self.started[0].returncode, 0)

    def test_shared_profile_concurrent_launch_creates_one_process(self):
        config = Config.load("test", unused_endpoint(), 5)
        launchers = [Launcher(JsonRpcClient(config)) for _ in range(2)]
        with tempdir() as profile, self.substitute_program(), concurrent.futures.ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(l.launch, profile=profile, exe=sys.executable, show_preview=True,
                                    qpa_platform="mock-platform", startup_timeout=10) for l in launchers]
            results = [f.result(timeout=12) for f in attempts]
            self.assertEqual(sorted(r["launched"] for r in results), [False, True])
            self.assertEqual({r["pid"] for r in results}, {self.started[0].pid})
            self.assertEqual(results[0]["qpa_platform"], "mock-platform")
            self.assertTrue(results[1]["preview_visible"])
            self.assertEqual(len(self.commands), 1)
            self.assertIn("--agent-show-preview", self.commands[0][0])
            self.assertTrue(launchers[0].shutdown(force=True)["ok"])

    def test_router_claims_idle_default_and_releases_after_failure_or_exit(self):
        with tempdir() as directory, ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {}, clear=True))
            stack.enter_context(patch("artlab.session.launcher.default_profile", side_effect=lambda name: Path(directory, name)))
            probe = stack.enter_context(patch.object(Launcher, "_existing", return_value=None))
            launch = stack.enter_context(patch.object(Launcher, "launch", return_value={"launched": True}))
            clients = [stack.enter_context(closing(PaintingTools(Config.load("router")))) for _ in range(3)]
            launch.side_effect = OSError("startup failed")
            with self.assertRaises(OSError):
                clients[0].call("krita_launch", {})
            launch.side_effect = None
            first = clients[0].call("krita_launch", {})
            self.assertEqual((first["session_id"], first["auto_assigned_session"]), ("default", False))
            second = clients[1].call("krita_launch", {})
            self.assertEqual((second["client_id"], second["instance_id"], second["session_id"],
                              second["auto_assigned_session"]), ("router", "router-s1", "s1", True))
            with patch.object(JsonRpcClient, "call", return_value={}) as rpc:
                clients[1].call("krita_ping", {})
                rpc.assert_called_once_with("agent.ping", {"session_id": "s1"})
            self.assertEqual(clients[0].call("krita_launch", {})["session_id"], "s2")
            with patch.object(Launcher, "shutdown", side_effect=RpcError(-32004, "Modified")):
                with self.assertRaises(RpcError):
                    clients[0].call("krita_shutdown", {"session_id": "default"})
                with self.assertRaisesRegex(RpcError, "default, s2"):
                    clients[0].call("krita_ping", {})
            with patch.object(Launcher, "shutdown", return_value={"ok": True}):
                clients[0].call("krita_shutdown", {"session_id": "default"})
            probe.return_value = {"active_mode": "none"}
            self.assertEqual(clients[2].call("krita_launch", {})["session_id"], "default")
            clients[2].close()
            probe.return_value = {"active_mode": "paint"}
            with self.assertRaisesRegex(RpcError, "occupied"):
                clients[2].call("krita_launch", {})
            self.assertTrue(Path(directory, "router-router.lock").is_file())

    def test_start_failure_and_timeout_reap_child(self):
        config = Config.load("test", unused_endpoint(), 2)
        for args, error in [(["-c", "raise SystemExit(17)"], OSError),
                            (["-c", "import time; time.sleep(30)"], TimeoutError)]:
            with self.subTest(args=args), tempdir() as profile, self.substitute_program(args):
                client = JsonRpcClient(config)
                with patch.object(client, "call", side_effect=EndpointUnavailable("No peer")):
                    with self.assertRaises(error):
                        Launcher(client).launch(profile=profile, exe=sys.executable, startup_timeout=0.3)
                self.assertIsNotNone(self.started[-1].returncode)

    def test_existing_instance_mismatch_prevents_spawn_and_shutdown(self):
        with TcpMock(World("other")) as server:
            launcher = Launcher(JsonRpcClient(Config.load("expected", server.endpoint)))
            with patch("artlab.session.launcher.find_executable", side_effect=AssertionError("Unexpected discovery")):
                with self.assertRaises(ProtocolError):
                    launcher.launch()
                with self.assertRaises(ProtocolError):
                    launcher.shutdown()
            self.assertEqual(server.world.last["method"], "agent.ping")

    def test_shutdown_honors_refusal_and_requires_actual_exit(self):
        with TcpMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint, timeout=0.15))
            launcher = Launcher(client)
            original = client.call

            def refuse(method, params, **options):
                if method == "agent.shutdown":
                    raise RpcError(-32004, "Document confirmation pending")
                return original(method, params, **options)

            with patch.object(client, "call", side_effect=refuse), self.assertRaises(RpcError) as refusal:
                launcher.shutdown()
            self.assertEqual(refusal.exception.code, -32004)
            with self.assertRaises(TimeoutError):
                launcher.shutdown()
            self.assertEqual(client.call("agent.ping")["pid"], os.getpid())
