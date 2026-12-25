"""Select and reserve independent Krita processes for one client."""

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import threading
import time

from .config import DEFAULT_STARTUP_TIMEOUT
from . import foreground
from .launcher import Launcher, router_lock
from .project import UNASSIGNED, infer_project_from_path, normalize_project
from ..protocol.messages import RpcError
from ..protocol.transport import JsonRpcClient, remaining
from ..protocol.validation import validate_params


_PROJECT_PATHS = {
    "launch": ("record_dir", "profile"),
    "document.open": ("path",), "document.save": ("path",), "document.export": ("path",),
    "layer.import_image": ("path",), "recording.start": ("output_dir",),
    "brush.preview": ("output_path",), "recording.inspect": ("output_path",),
}


class SessionManager:
    def __init__(self, config, caller_cwd=None):
        self.config = config
        self.caller_cwd = Path(caller_cwd).resolve() if caller_cwd is not None else None
        self._cwd_project = infer_project_from_path(self.caller_cwd, source="cwd")
        self._projects = {}
        self._pending_projects = {}
        self._lock = threading.Lock()
        self._launchers: dict[object, Launcher] = {}
        self._active_sessions: set[str] = set()
        self._claims = {}
        self._process_lifecycle = threading.Lock() if config.explicit_endpoint else nullcontext()

    def _launcher(self, sid):
        target = self.config.for_session(sid)
        with self._lock:
            if sid not in self._launchers:
                self._launchers[sid] = Launcher(JsonRpcClient(target))
            return self._launchers[sid]

    def _project_for(self, method, args, key):
        if method in ("launch", "window.set_preview_visible") and (
                "project_root" in args or "project_name" in args):
            project = normalize_project(args.get("project_root"), args.get("project_name"),
                                        args.get("project_source", "explicit"))
        else:
            project = normalize_project(os.getenv("KRITA_AGENT_PROJECT_ROOT"), os.getenv("KRITA_AGENT_PROJECT_NAME"))
        if not project.priority:
            for field in _PROJECT_PATHS.get(method, ()):
                if isinstance(args.get(field), str) and args[field]:
                    path = Path(args[field])
                    if not path.is_absolute():
                        if self.caller_cwd is None:
                            continue
                        path = self.caller_cwd / path
                    project = infer_project_from_path(path)
                    if project.priority:
                        break
        if not project.priority:
            project = self._cwd_project
        with self._lock:
            pending = self._pending_projects.get(key, UNASSIGNED)
            cached = self._projects.get(key, UNASSIGNED)
        if pending.priority > project.priority:
            project = pending
        return project if project.priority >= cached.priority else UNASSIGNED

    def _remember_project(self, key, project):
        if project.priority:
            with self._lock:
                if project.priority >= self._projects.get(key, UNASSIGNED).priority:
                    self._projects[key] = project
                if project.priority >= self._pending_projects.get(key, UNASSIGNED).priority:
                    self._pending_projects.pop(key, None)

    def _attributed_params(self, method, params, key, client):
        if params.get("observer") or method == "document.close":
            return params, UNASSIGNED
        if method == "agent.set_project":
            validate_params(method, params)
            project = normalize_project(params.get("project_root"), params.get("project_name"),
                                        params.get("project_source", "explicit"))
            return params | project.fields(), project
        bundled = method == "window.set_preview_visible"
        if bundled:
            validate_params(method, params)
        project = self._project_for(method, params, key)
        if not project.priority:
            return params, UNASSIGNED
        with self._lock:
            cached = self._projects.get(key, UNASSIGNED)
        same_project = (project.project_id, project.project_name) == (cached.project_id, cached.project_name)
        if bundled:
            if (same_project and project.source == cached.source
                    and "project_root" not in params and "project_name" not in params):
                return params, UNASSIGNED
            return (params | project.fields() if project.source == "explicit" else params), project
        if not same_project:
            validate_params(method, params)
            self._assign(client, params.get("session_id", "default"), project)
        self._remember_project(key, project)
        return params, UNASSIGNED

    def implicit_session(self):
        with self._lock:
            if len(self._active_sessions) > 1:
                sessions = ", ".join(sorted(self._active_sessions))
                raise RpcError(-32602, f"Multiple sessions are active on this server ({sessions}); pass session_id explicitly")
            return next(iter(self._active_sessions), "default")

    def _allocate(self, deadline):
        with router_lock(self.config.instance_id, deadline):
            with self._lock:
                active = self._active_sessions.copy()
            candidates = [] if active else ["default"]
            candidates.extend(f"s{i}" for i in range(1, 65))
            for sid in candidates:
                if sid in active:
                    continue
                remaining(deadline)
                launcher = self._launcher(sid)
                claim = launcher.claim_if_available(sid, deadline)
                if claim is not None:
                    return sid, launcher, claim
        raise RpcError(-32004, "All automatic drawing sessions are occupied")

    def launch(self, arguments):
        options = arguments.copy()
        deadline = time.monotonic() + options.pop("startup_timeout", DEFAULT_STARTUP_TIMEOUT)
        should_create = options.pop("allow_create", True)
        explicit = "session_id" in options
        claim = None
        if explicit or self.config.explicit_endpoint or not should_create:
            sid = options.pop("session_id", "default")
            launcher = self._launcher(sid)
        else:
            sid, launcher, claim = self._allocate(deadline)

        try:
            with launcher.operation_lock, self._process_lifecycle:
                target = launcher.client.config
                key = (str(target.endpoint), sid)
                project = self._project_for("launch", arguments, key)
                fields = project.fields()
                if should_create:
                    if explicit and not self.config.explicit_endpoint:
                        claim = launcher.claim()
                    if target != self.config and "profile" in options:
                        options["profile"] = Path(options["profile"]) / target.instance_id
                    options.update(fields)
                    result = launcher.launch(session_id=sid, startup_timeout=remaining(deadline),
                                             project_source=project.source, **options)
                else:
                    result = launcher.attach(session_id=sid, startup_timeout=remaining(deadline),
                                             show_preview=options.get("show_preview", False),
                                             preview_mode=options.get("preview_mode", "normal"),
                                             **(fields if project.source == "explicit" else {}))
                    if fields and project.source != "explicit":
                        result["project"] = self._assign(launcher.client, sid, project, deadline)
                if project.priority:
                    reported = result.get("project") or {}
                    if result.get("launched") or (
                            (reported.get("project_id") or "").casefold() == project.project_id
                            and reported.get("project_name") == project.project_name):
                        self._remember_project(key, project)
                    else:
                        # Reusing a running process can complete after only a ping.
                        with self._lock:
                            self._pending_projects[key] = project
                with self._lock:
                    self._active_sessions.add(sid)
                    if claim is not None:
                        self._claims[sid] = claim
                        claim = None
                return result | {"client_id": self.config.instance_id, "instance_id": target.instance_id,
                                 "session_id": sid, "auto_assigned_session": not explicit and sid != "default"}
        finally:
            if claim is not None:
                claim.close()

    @staticmethod
    def _assign(client, sid, project, deadline=None):
        params = project.fields() | {"project_source": project.source}
        if sid != "default":
            params["session_id"] = sid
        timeout = remaining(deadline) if deadline is not None else None
        return client.call("agent.set_project", params, timeout=timeout)["project"]

    @contextmanager
    def stroke_sequence(self, first):
        if "binding" in first:
            # Do not lock the foreground or prevent another request from pausing it.
            yield self.execute
            return
        sid = first.get("session_id") or self.implicit_session()
        launcher = self._launcher(sid)
        key = (str(launcher.client.config.endpoint), sid)
        with launcher.operation_lock:
            # Hold the same session across strokes and feedback. In particular,
            # another worker cannot switch documents on this launcher in between.
            def call(method, params):
                if sid != "default":
                    params = params | {"session_id": sid}
                params, project = self._attributed_params(method, params, key, launcher.client)
                result = launcher.client.call(method, params)
                self._remember_project(key, project)
                return result

            yield call

    def execute(self, method, arguments):
        if method == "foreground.control" or "binding" in arguments:
            return foreground.execute(method, arguments, self.config.timeout, self.config.instance_id)
        sid = arguments.get("session_id") or self.implicit_session()
        launcher = self._launcher(sid)
        key = (str(launcher.client.config.endpoint), sid)
        params = arguments if sid == "default" else arguments | {"session_id": sid}
        with launcher.operation_lock:
            if method == "agent.shutdown":
                return self._shutdown(launcher, key, sid, params)
            params, project = self._attributed_params(method, params, key, launcher.client)
            result = launcher.client.call(method, params)
            if method == "window.set_preview_visible" and project.source in ("cwd", "path_inferred"):
                result["project"] = self._assign(launcher.client, sid, project)
            self._remember_project(key, project)
            if method == "document.close":
                with self._lock:
                    self._projects.pop(key, None)
                    self._pending_projects.pop(key, None)
            return result

    def _shutdown(self, launcher, key, sid, params):
        with self._process_lifecycle:
            result = launcher.shutdown(**validate_params("agent.shutdown", params))
            with self._lock:
                if self.config.explicit_endpoint:
                    self._active_sessions.clear()
                else:
                    self._active_sessions.discard(sid)
                for cache in (self._projects, self._pending_projects):
                    for entry in list(cache):
                        if entry[0] == key[0]:
                            del cache[entry]
                claim = self._claims.pop(sid, None)
        if claim is not None:
            claim.close()
        return result

    def close(self):
        with self._lock:
            for claim in self._claims.values():
                claim.close()
            self._claims.clear()
            self._active_sessions.clear()
            self._projects.clear()
            self._pending_projects.clear()
