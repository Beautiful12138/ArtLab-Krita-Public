"""In-memory Krita IPC peer. This fixture uses only the Python standard library."""

import argparse
import base64
import json
import os
import random
import re
import socketserver
import struct
import threading
import time
import uuid
import zlib
from functools import lru_cache

PROJECT_PRIORITIES = {"unassigned": 0, "cwd": 1, "path_inferred": 2, "explicit": 3}
PREVIEW_MODES = ("normal",)


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


@lru_cache(maxsize=12)
def png(width, height, revision=0, left=0, top=0):
    rows = []
    for y in range(top, top + height):
        row = random.Random(revision * 1000 + y).randbytes(192 * 3)
        rows.append(b"\0" + row[3 * left:3 * (left + width)])
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(b"".join(rows))) + _chunk(b"IEND", b"")


def normalize_project(project_root=None, project_name=None):
    if project_root is not None:
        norm = project_root.replace("\\", "/")
        while len(norm) > 1 and norm.endswith("/") and not (len(norm) == 3 and norm[1] == ":"):
            norm = norm[:-1]
        pid = norm.lower()
        if project_name is not None and project_name.strip():
            pname = project_name.strip()
        else:
            trimmed = norm.rstrip("/")
            pname = trimmed.rsplit("/", 1)[-1] if "/" in trimmed else (trimmed or norm)
        return pid, pname, norm
    if project_name is not None:
        pname = project_name.strip() or project_name
        return "name:" + pname.lower(), pname, None
    return "unassigned", "Unassigned", None


class Fault(Exception):
    def __init__(self, code, message, **data):
        self.detail = {"code": code, "message": message, "data": data}


class World:
    def __init__(
        self,
        instance="default",
        preview=False,
        preview_mode="normal",
        project_root=None,
        project_name=None,
        desktop_name=r"WinSta0\Default",
        interactive_desktop=None,
        run_id=None,
    ):
        if preview_mode not in PREVIEW_MODES:
            raise ValueError(f"Invalid preview_mode: {preview_mode}")
        self.instance = instance
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.preview_enabled = bool(preview)
        self.preview_mode = preview_mode
        self.preview_generation = 0
        self.document_generation = 0
        self.frame_revision = 0
        self.meta_revision = 0
        self.run_id = run_id or str(uuid.uuid4())
        self.desktop_name = desktop_name
        self.interactive_desktop = (
            desktop_name.casefold() == r"winsta0\default"
            if interactive_desktop is None
            else bool(interactive_desktop)
        )
        self.doc = None
        self.files = {}
        self.last = {}
        self.calls = []
        self.sessions = {"default"}
        self.project = {
            "project_id": "unassigned",
            "project_name": "Unassigned",
            "project_root": None,
            "source": "unassigned",
            "revision": 0,
        }
        self.project_priority = 0
        if project_root is not None or project_name is not None:
            pid, pname, proot = normalize_project(project_root, project_name)
            self.project = {
                "project_id": pid,
                "project_name": pname,
                "project_root": proot,
                "source": "explicit",
                "revision": 0,
            }
            self.project_priority = PROJECT_PRIORITIES["explicit"]

    @property
    def preview(self):
        return self.preview_enabled

    @preview.setter
    def preview(self, value):
        self.preview_enabled = bool(value)

    @property
    def native_preview_visible(self):
        return bool(self.preview_enabled and self.preview_mode == "normal")

    def _project_json(self):
        return dict(self.project)

    def _validate_project_fields(self, project_root, project_name):
        if project_root is not None and (not isinstance(project_root, str) or not (1 <= len(project_root) <= 512)):
            raise Fault(-32602, "Invalid project_root")
        if project_name is not None and (not isinstance(project_name, str) or not (1 <= len(project_name) <= 64)):
            raise Fault(-32602, "Invalid project_name")

    def _update_project(self, project_root=None, project_name=None, source="explicit"):
        if source not in ("explicit", "path_inferred", "cwd"):
            raise Fault(-32602, "Invalid project_source")
        self._validate_project_fields(project_root, project_name)
        if project_root is None and project_name is None:
            raise Fault(-32602, "Supply project_root or project_name")
        priority = PROJECT_PRIORITIES[source]
        pid, pname, proot = normalize_project(project_root, project_name)
        if priority >= self.project_priority:
            changed = (
                self.project["project_id"] != pid
                or self.project["project_name"] != pname
                or self.project["project_root"] != proot
                or self.project["source"] != source
            )
            if changed:
                self.project["project_id"] = pid
                self.project["project_name"] = pname
                self.project["project_root"] = proot
                self.project["source"] = source
                self.project["revision"] += 1
                self.meta_revision += 1
            self.project_priority = max(self.project_priority, priority)
        return self._project_json()

    def _apply_preview(self, visible, preview_mode=None, project_root=None, project_name=None):
        if not isinstance(visible, bool):
            raise Fault(-32602, "Invalid visible")
        if preview_mode is not None and preview_mode not in PREVIEW_MODES:
            raise Fault(-32602, "Invalid preview_mode")
        self._validate_project_fields(project_root, project_name)
        next_enabled = visible
        next_mode = self.preview_mode if preview_mode is None else preview_mode
        if (next_enabled, next_mode) != (self.preview_enabled, self.preview_mode):
            self.preview_enabled = next_enabled
            self.preview_mode = next_mode
            self.preview_generation += 1
            self.meta_revision += 1
        if project_root is not None or project_name is not None:
            self._update_project(project_root, project_name, source="explicit")
        return {
            "ok": True,
            "preview_enabled": self.preview_enabled,
            "preview_visible": self.preview_enabled,
            "preview_mode": self.preview_mode,
            "native_preview_visible": self.native_preview_visible,
            "preview_generation": self.preview_generation,
            "desktop_name": self.desktop_name,
            "interactive_desktop": self.interactive_desktop,
            "project": self._project_json(),
        }

    def _ping_payload(self, krita_version="mock"):
        return {
            "status": "ok",
            "protocol_version": "3.1",
            "run_id": self.run_id,
            "pid": os.getpid(),
            "instance_id": self.instance,
            "krita_version": krita_version,
            "qpa_platform": os.environ.get("QT_QPA_PLATFORM", "offscreen"),
            "preview_enabled": self.preview_enabled,
            "preview_visible": self.preview_enabled,
            "preview_mode": self.preview_mode,
            "native_preview_visible": self.native_preview_visible,
            "desktop_name": self.desktop_name,
            "interactive_desktop": self.interactive_desktop,
            "preview_generation": self.preview_generation,
            "document_generation": self.document_generation,
            "frame_revision": self.frame_revision,
            "meta_revision": self.meta_revision,
            "active_sessions": sorted(self.sessions),
            "active_mode": self.doc["mode"] if self.doc else "none",
            "canvas_width": self.doc["width"] if self.doc else None,
            "canvas_height": self.doc["height"] if self.doc else None,
            "document_name": self.doc["name"] if self.doc else None,
            "project": self._project_json(),
        }

    def reply(self, line):
        request_id = None
        shutdown = False
        try:
            try:
                req = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeError):
                raise Fault(-32700, "Invalid JSON") from None
            if (not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or type(req.get("id")) not in (int, str)
                    or not isinstance(req.get("method"), str) or not isinstance(req.get("params"), dict)):
                raise Fault(-32600, "Invalid request")
            request_id = req["id"]
            with self.lock:
                result = self.invoke(req["method"], req["params"])
                shutdown = req["method"] == "agent.shutdown" and result.get("ok") is True
            response = {"result": result}
        except Fault as exc:
            response = {"error": exc.detail}
        except (ValueError, TypeError, KeyError) as exc:
            response = {"error": {"code": -32602, "message": str(exc), "data": {}}}
        message = {"jsonrpc": "2.0", "id": request_id, **response}
        return (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"), shutdown

    def observe(self, params):
        if self.doc is None:
            raise Fault(-32003, "No active document")
        rect = params.get("crop_rect") or {"x": 0, "y": 0, **self.doc}
        x, y = max(0, rect["x"]), max(0, rect["y"])
        w = min(self.doc["width"], rect["x"] + rect["width"]) - x
        h = min(self.doc["height"], rect["y"] + rect["height"]) - y
        if min(w, h) <= 0:
            raise Fault(-32602, "Empty crop")
        data = base64.b64encode(png(w, h, 0, x, y)).decode()
        return {
            "origin_x": x,
            "origin_y": y,
            "width": w,
            "height": h,
            "frame_revision": self.frame_revision,
            "document_generation": self.document_generation,
            "mimeType": "image/png",
            "base64": data,
        }

    def invoke(self, method, p):
        session = p.get("session_id", "default")
        if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", session):
            raise Fault(-32602, "Invalid session_id")
        if method in ("agent.ping", "canvas.observe") and "observer" in p and not isinstance(p["observer"], bool):
            raise Fault(-32602, "Invalid observer")
        if method in ("agent.ping", "canvas.observe") and p.get("observer") is True:
            self.calls.append((method, dict(p)))
            if method == "agent.ping":
                return self._ping_payload()
            return self.observe(p)
        self.sessions.add(session)
        if method == "debug.last":
            return self.last
        if method in ("brush.echo", "session.echo"):
            return p
        if method == "debug.delay":
            time.sleep(p["seconds"])
            return {}
        if method == "debug.fail":
            raise Fault(p["code"], "Service refused operation", session_id=session)
        if method not in {"agent.ping", "agent.shutdown", "agent.set_project", "window.set_preview_visible",
                          "document.create", "document.open", "document.save", "document.close", "document.info",
                          "canvas.observe", "layer.create", "pixel.stroke", "input.stroke"}:
            raise Fault(-32601, "Unknown method", method=method)
        self.calls.append((method, dict(p)))
        self.last = {"method": method, "params": p}
        if method == "agent.ping":
            return self._ping_payload()
        result = {"ok": True}
        if method == "window.set_preview_visible":
            result = self._apply_preview(
                p["visible"],
                p.get("preview_mode"),
                p.get("project_root"),
                p.get("project_name"),
            )
        elif method == "agent.set_project":
            result = {
                "ok": True,
                "project": self._update_project(
                    p.get("project_root"),
                    p.get("project_name"),
                    source=p.get("project_source", "explicit"),
                ),
            }
        elif method == "document.create":
            scale = p.get("pixel_scale", 1)
            self.doc = {"width": p.get("width", p.get("grid_width", 0) * scale),
                        "height": p.get("height", p.get("grid_height", 0) * scale),
                        "name": p.get("name", "Untitled"), "mode": p.get("mode", "paint")}
            self.document_generation += 1
            self.frame_revision += 1
            self.meta_revision += 1
            result["document"] = self.doc.copy()
        elif method == "document.info":
            if self.doc is None:
                raise Fault(-32003, "No active document")
            result = self.doc.copy()
        elif method == "canvas.observe":
            return self.observe(p)
        elif method == "document.save":
            if self.doc is None:
                raise Fault(-32003, "No active document")
            self.files[p["path"]] = self.doc.copy()
        elif method == "document.open":
            if p["path"] not in self.files:
                raise Fault(-32003, "Document was not found", path=p["path"])
            self.doc = self.files[p["path"]].copy()
            self.document_generation += 1
            self.frame_revision += 1
            self.meta_revision += 1
            result["document"] = self.doc.copy()
        elif method == "document.close":
            if self.doc is not None:
                self.doc = None
                self.document_generation += 1
                self.frame_revision += 1
                self.meta_revision += 1
                self.project_priority = min(self.project_priority, 1)
        elif method in ("input.stroke", "pixel.stroke"):
            self.frame_revision += 1
        if p.get("return_canvas"):
            result["canvas"] = self.observe({}) if self.doc else None
        return result


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        world = self.server.world
        try:
            for line in self.rfile:
                data, shutdown = world.reply(line)
                for offset in range(0, len(data), 8191):
                    self.wfile.write(data[offset:offset + 8191])
                if shutdown:
                    world.stop.set()
                    return
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


class TcpMock(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, world=None, port=0):
        self.world = world or World()
        super().__init__(("127.0.0.1", port), Handler)
        self.endpoint = f"tcp://127.0.0.1:{self.server_address[1]}"

    def __enter__(self):
        self.thread = threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.shutdown()
        self.server_close()
        self.thread.join(3)


def build_arg_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent-instance", default="default")
    parser.add_argument("--agent-profile")
    parser.add_argument("--agent", action="store_true")
    parser.add_argument("--nosplash", action="store_true")
    parser.add_argument("--agent-show-preview", action="store_true")
    parser.add_argument("--agent-preview-mode", default="normal", choices=PREVIEW_MODES)
    parser.add_argument("--agent-project-root")
    parser.add_argument("--agent-project-name")
    parser.add_argument("--announce", action="store_true")
    return parser


def main():
    parser = build_arg_parser()
    args = parser.parse_args()
    if args.agent_project_root is not None and not (1 <= len(args.agent_project_root) <= 512):
        parser.error("Invalid --agent-project-root")
    if args.agent_project_name is not None and not (1 <= len(args.agent_project_name) <= 64):
        parser.error("Invalid --agent-project-name")
    port = int(os.environ.get("KRITA_AGENT_ENDPOINT", "tcp://127.0.0.1:0").rsplit(":", 1)[1])
    world = World(
        args.agent_instance,
        args.agent_show_preview,
        preview_mode=args.agent_preview_mode,
        project_root=args.agent_project_root,
        project_name=args.agent_project_name,
    )
    with TcpMock(world, port) as server:
        if args.announce:
            print(server.endpoint, flush=True)
        world.stop.wait(90)


if __name__ == "__main__":
    main()
