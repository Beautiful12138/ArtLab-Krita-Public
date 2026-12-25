import base64
import concurrent.futures
import json
import os
import socket
import time
import unittest
from unittest.mock import Mock, patch

from artlab.session.config import Config
from artlab.protocol.messages import ProtocolError, RpcError
from artlab.protocol.transport import JsonRpcClient

from tests.unit.mock_krita import TcpMock, png
from tests.unit.mock_pipe import PipeMock


class TransportTests(unittest.TestCase):
    def check_frames(self, peer):
        client = JsonRpcClient(Config.load(f"test-{os.getpid()}", peer.endpoint))
        text = "界\n" * 52_000
        self.assertEqual(client.call("brush.echo", {"text": text}), {"text": text})
        client.call("document.create", {"width": 192, "height": 136, "name": "画布"})
        shot = client.call("canvas.observe")
        self.assertGreater(len(shot["base64"]), 65_536)
        self.assertEqual(base64.b64decode(shot["base64"], validate=True), png(192, 136))
        self.assertEqual(client.call("document.info")["name"], "画布")

    def test_tcp_long_frames(self):
        with TcpMock() as server:
            self.check_frames(server)

    def test_session_contexts_are_dynamic_and_sorted_on_one_endpoint(self):
        with TcpMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            for sid in ("s2", "2A", "test-_3"):
                client.call("agent.ping", {"session_id": sid})
            self.assertEqual(client.call("agent.ping")["active_sessions"], ["2A", "default", "s2", "test-_3"])
            with self.assertRaises(ValueError):
                client.call("agent.ping", {"session_id": "x" * 33})

    @unittest.skipUnless(os.name == "nt", "Win32 named pipes")
    def test_windows_pipe_long_frames(self):
        with PipeMock() as server, patch.dict(os.environ):
            os.environ.pop("KRITA_AGENT_ENDPOINT", None)
            config = Config.load(f"test-{os.getpid()}")
            self.assertEqual(str(config.endpoint), server.endpoint)
            self.assertEqual(config.endpoint.path, server.path)
            self.check_frames(server)

    @unittest.skipUnless(os.name == "nt", "Win32 named pipes")
    def test_windows_pending_read_cancels_and_next_client_connects(self):
        with PipeMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                client.call("debug.delay", {"seconds": 0.35}, timeout=0.06)
            self.assertLess(time.monotonic() - start, 0.32)
            self.assertEqual(client.call("agent.ping")["status"], "ok")

    @unittest.skipUnless(os.name == "nt", "Win32 named pipes")
    def test_windows_pending_write_cancels(self):
        with PipeMock(read_delay=0.4) as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            with self.assertRaises(TimeoutError):
                client.call("brush.echo", {"text": "x" * 400_000}, timeout=0.08)

    @unittest.skipUnless(os.name == "nt", "Win32 named pipes")
    def test_windows_busy_pipe_honors_connect_deadline(self):
        from artlab.protocol import _win32 as win

        with PipeMock() as server:
            occupied = win.CreateFile(server.path, 0xC0000000, 0, None, 3, 0, None)
            self.assertNotEqual(occupied, win.INVALID_HANDLE)
            try:
                client = JsonRpcClient(Config.load(endpoint=server.endpoint))
                with self.assertRaises(TimeoutError):
                    client.call("agent.ping", timeout=0.07)
            finally:
                win.CloseHandle(occupied)

    def test_tcp_read_deadline(self):
        with TcpMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            with self.assertRaises(TimeoutError):
                client.call("debug.delay", {"seconds": 0.25}, timeout=0.04)

    def test_concurrent_calls_match_each_request(self):
        with TcpMock() as server, concurrent.futures.ThreadPoolExecutor(4) as workers:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            futures = [workers.submit(client.call, "brush.echo", {"index": i}) for i in range(24)]
            self.assertEqual([f.result()["index"] for f in futures], list(range(24)))

    def test_multiple_frames_string_ids_and_parse_errors(self):
        with TcpMock() as server, socket.create_connection(server.server_address, timeout=2) as sock:
            requests = [b"broken\n", b'{"jsonrpc":"2.0"}\n',
                        b'{"jsonrpc":"2.0","id":"4","method":"agent.ping","params":{}}\n']
            sock.sendall(b"".join(requests))
            with sock.makefile("rb") as reader:
                responses = [json.loads(reader.readline()) for _ in requests]
            self.assertEqual([r["id"] for r in responses], [None, None, "4"])
            self.assertEqual([r["error"]["code"] for r in responses[:2]], [-32700, -32600])
            self.assertEqual(responses[2]["result"]["status"], "ok")

    def test_invalid_response_envelopes_are_diagnostic(self):
        for reply in [
            b"\xff", b"[]", b'{"jsonrpc":"2.0","id":true,"result":{}}',
            b'{"jsonrpc":"2.0","id":"1","result":{}}', b'{"jsonrpc":"2.0","id":1}',
            b'{"jsonrpc":"2.0","id":1,"error":{},"result":{}}', b'{"jsonrpc":"2.0","id":1,"result":[]}',
            b'{"jsonrpc":"2.0","id":1,"error":{"code":true,"message":"bad"}}',
            b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"bad","data":[]}}',
        ]:
            with self.subTest(reply=reply):
                client = JsonRpcClient()
                client.transport = Mock(exchange=Mock(return_value=reply))
                with self.assertRaises(ProtocolError):
                    client.call("agent.ping")

    def test_rpc_errors_retain_code_message_and_data(self):
        with TcpMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            for code in (-32602, -32001, -32002, -32003, -32004):
                with self.subTest(code=code), self.assertRaises(RpcError) as error:
                    client.call("debug.fail", {"code": code, "session_id": "ink"})
                self.assertEqual(error.exception.as_dict(), {"code": code, "message": "Service refused operation",
                                                           "data": {"session_id": "ink"}})

    def test_retired_methods_reach_server_only_via_library(self):
        with TcpMock() as server:
            client = JsonRpcClient(Config.load(endpoint=server.endpoint))
            for method in ("window.list", "window.get", "window.activate", "window.get_state", "input.click",
                           "input.drag", "input.scroll", "input.press_key", "input.type_text", "input.set_value",
                           "input.perform_secondary_action"):
                with self.subTest(method=method), self.assertRaises(RpcError) as exc:
                    client.call(method)
                self.assertEqual(exc.exception.code, -32601)
