"""Isolated process fixtures for CLI, MCP and mock service tests."""

import contextlib
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import TestCase

from artlab.session.config import Config
from artlab.protocol.transport import JsonRpcClient

TESTS = Path(__file__).resolve().parent
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tempdir():
    return tempfile.TemporaryDirectory(dir=TESTS)


def environment(endpoint=None):
    env = os.environ.copy()
    for key in ("KRITA_AGENT_EXE", "KRITA_AGENT_INSTANCE_ID", "KRITA_AGENT_ENDPOINT", "PYTHONPATH"):
        env.pop(key, None)
    if endpoint:
        env["KRITA_AGENT_ENDPOINT"] = endpoint
    env["KRITA_AGENT_EXE"] = str(TESTS / "unavailable-krita.exe")
    env.update(QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return env


class LineProcess:
    def __init__(self, argv, env):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=env, creationflags=HIDDEN)
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def line(self):
        data = self.lines.get(timeout=10)
        if data is None:
            raise AssertionError(f"Unexpected child EOF: {self.proc.stderr.read().decode('utf-8', 'replace')}")
        return data

    def send(self, data):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
            raise
        finally:
            self.reader.join(2)
            self.proc.stdout.close()
            error = self.proc.stderr.read()
            self.proc.stderr.close()
        TestCase().assertEqual((self.proc.returncode, error), (0, b""))


@contextlib.contextmanager
def service():
    child = LineProcess([sys.executable, "-B", str(TESTS / "mock_krita.py"), "--announce"], environment())
    endpoint = child.line().decode("ascii").strip()
    try:
        yield endpoint
    finally:
        if child.proc.poll() is None:
            with contextlib.suppress(OSError):
                JsonRpcClient(Config.load(endpoint=endpoint)).call("agent.shutdown", {}, timeout=0.5)
        child.close()
