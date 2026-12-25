"""Start a hidden Krita process, check its identity and wait for shutdown."""

import ctypes
import errno
import os
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .config import DEFAULT_STARTUP_TIMEOUT, PROJECT_ROOT, default_profile, find_executable, seconds
from ..protocol.messages import ProtocolError, RpcError
from ..protocol.transport import EndpointUnavailable, JsonRpcClient, milliseconds, remaining


def _try_file_lock(path, *, offset=0):
    """Return an open lock handle. Closing it or exiting the process releases ownership."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(offset)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        stream.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return stream


@contextmanager
def _file_lock(path, deadline, *, offset=0):
    while (stream := _try_file_lock(path, offset=offset)) is None:
        time.sleep(min(0.05, remaining(deadline)))
    with stream:
        yield


def router_lock(instance_id, deadline):
    profile = default_profile(instance_id)
    return _file_lock(profile.with_name(instance_id + "-router.lock"), deadline)


def _reap_failed_start(process):
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def _process_waiter(pid, owned):
    if owned is not None and owned.pid == pid and owned.poll() is None:
        def wait_child(deadline):
            try:
                owned.wait(timeout=remaining(deadline))
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError(f"Krita process {pid} did not exit before the deadline") from exc
        yield wait_child
    elif os.name == "nt":
        from ..protocol import _win32 as win

        handle = win.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            def wait_handle(deadline):
                if not win.signaled(handle, milliseconds(deadline)):
                    raise TimeoutError(f"Krita process {pid} did not exit before the deadline")
            yield wait_handle
        finally:
            win.CloseHandle(handle)
    elif hasattr(os, "pidfd_open"):
        import select

        fd = os.pidfd_open(pid)
        try:
            def wait_fd(deadline):
                if not select.select([fd], [], [], remaining(deadline))[0]:
                    raise TimeoutError(f"Krita process {pid} did not exit before the deadline")
            yield wait_fd
        finally:
            os.close(fd)
    else:
        def wait_pid(deadline):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return
                time.sleep(min(0.05, remaining(deadline)))
        yield wait_pid


class Launcher:
    def __init__(self, client: JsonRpcClient):
        self.client = client
        self.process = None
        self.operation_lock = threading.Lock()

    def claim(self):
        return _try_file_lock(default_profile(self.client.config.instance_id).with_suffix(".session.lock"))

    def claim_if_available(self, sid, deadline):
        lease = self.claim()
        if lease is None:
            return None
        available = False
        try:
            ready = self._existing({}, deadline)
            available = ready is None or (sid == "default" and ready.get("active_mode") == "none")
            if available:
                return lease
        except (TimeoutError, ProtocolError):
            pass  # A reachable but unresponsive or unidentified endpoint is occupied.
        except RpcError as exc:
            if exc.code != -32004:
                raise
        finally:
            if not available:
                lease.close()
        return None

    def _ping(self, context, deadline, *, probe=False):
        timeout = min(self.client.config.timeout, remaining(deadline))
        if probe:
            timeout = min(0.5, timeout)
        result = self.client.call("agent.ping", context, timeout=timeout)
        if result.get("instance_id") != self.client.config.instance_id:
            raise ProtocolError(f"Endpoint reported a different instance: {result.get('instance_id')!r}")
        if result.get("status") != "ok" or type(result.get("pid")) is not int or result["pid"] <= 0:
            raise ProtocolError("Ping did not report a ready service with a valid PID")
        return result

    def _existing(self, context, deadline):
        try:
            return self._ping(context, deadline, probe=True)
        except EndpointUnavailable:
            return None

    @staticmethod
    def _preview_options(show_preview, preview_mode, project_root, project_name):
        if type(show_preview) is not bool:
            raise ValueError("show_preview must be a boolean")
        if preview_mode != "normal":
            raise ValueError("preview_mode must be normal")
        return {key: str(value) for key, value in (("project_root", project_root), ("project_name", project_name))
                if value is not None}

    def _reuse(self, running, context, deadline, show_preview, preview_mode, project):
        cur_enabled = bool(running.get("preview_enabled", running.get("preview_visible")))
        cur_mode = running.get("preview_mode", "normal")
        if show_preview and (not cur_enabled or cur_mode != preview_mode):
            preview = self.client.call("window.set_preview_visible",
                                       context | {"visible": True, "preview_mode": preview_mode} | project,
                                       timeout=remaining(deadline))
            running = running | preview
        return running | {"launched": False}

    def launch(self, *, session_id="default", exe=None, profile=None, show_preview=False, qpa_platform=None,
               startup_timeout=DEFAULT_STARTUP_TIMEOUT, record_dir=None, record_substrokes=True, replay_seed=None,
               preview_mode="normal", project_root=None, project_name=None,
               project_source="explicit", disable_history=False):
        project = self._preview_options(show_preview, preview_mode, project_root, project_name)
        explicit = project if project_source == "explicit" else {}
        result = self._launch(session_id=session_id, exe=exe, profile=profile, show_preview=show_preview,
                              qpa_platform=qpa_platform, startup_timeout=startup_timeout, replay_seed=replay_seed,
                              preview_mode=preview_mode, disable_history=disable_history, **explicit)
        try:
            if project and not explicit:
                attribution = {"session_id": session_id, "project_source": project_source, **project}
                try:
                    result["project"] = self.client.call("agent.set_project", attribution)["project"]
                except RpcError as exc:
                    if exc.code != -32601:
                        raise
            if record_dir is not None:
                result["recording"] = self.client.call("recording.start", {
                    "session_id": session_id, "output_dir": str(Path(record_dir).resolve()), "substrokes": record_substrokes})
        except BaseException:
            if result["launched"] and self.process is not None:
                try:
                    self.shutdown(force=True, session_id=session_id)
                finally:
                    if self.process is not None:
                        _reap_failed_start(self.process)
            raise
        return result

    def _launch(self, *, session_id, exe, profile, show_preview, qpa_platform, startup_timeout, replay_seed,
                preview_mode="normal", project_root=None, project_name=None, disable_history=False):
        project = self._preview_options(show_preview, preview_mode, project_root, project_name)
        deadline = time.monotonic() + seconds(startup_timeout)
        config = self.client.config
        context = {"session_id": session_id}

        def reuse():
            running = self._existing(context, deadline)
            if running is not None:
                return self._reuse(running, context, deadline, show_preview, preview_mode, project)

        running = reuse()
        if running is not None:
            return running

        program = find_executable(exe)
        directory = Path(profile).absolute() if profile is not None else default_profile(config.instance_id)
        with _file_lock(directory / "agent-launch.lock", deadline):
            running = reuse()
            if running is not None:
                return running
            command = [str(program), "--nosplash", "--agent", "--agent-instance", config.instance_id,
                       "--agent-profile", str(directory)]
            if show_preview:
                command.append("--agent-show-preview")
            for key, value in project.items():
                command.extend(["--agent-" + key.replace("_", "-"), value])
            env = os.environ.copy()
            # The unbundled developer install uses the build toolchain's DLLs.
            # Keep those paths out of packaged builds and the caller's environment.
            build = PROJECT_ROOT / "build/T001"
            prefix = build / "qt6/prefix"
            if program.resolve() == prefix / "bin/krita.exe":
                runtime = build / "toolchain/llvm-mingw/x86_64-w64-mingw32/bin"
                env["QT_PLUGIN_PATH"] = str(prefix / "plugins")
                env["PATH"] = os.pathsep.join((str(program.parent), str(runtime), env.get("PATH", "")))
            if disable_history:
                env["ARTLAB_TILE_HISTORY_DIR"] = "off"
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            if qpa_platform is not None:
                env["QT_QPA_PLATFORM"] = qpa_platform
            env["KRITA_AGENT_ENDPOINT"] = str(config.endpoint)
            if replay_seed is not None:
                env["KRITA_AGENT_REPLAY_SEED"] = str(replay_seed)
            remaining(deadline)
            process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                while True:
                    exit_code = process.poll()
                    if exit_code is not None:
                        raise OSError(f"Krita exited with code {exit_code} before its RPC service became ready")
                    try:
                        result = self._ping(context, deadline, probe=True)
                    except (EndpointUnavailable, TimeoutError):
                        time.sleep(min(0.05, remaining(deadline)))
                        continue
                    if result["pid"] != process.pid:
                        raise ProtocolError(f"Expected launched PID {process.pid}, received PID {result['pid']}")
                    self.process = process
                    return result | {"launched": True}
            except BaseException:
                _reap_failed_start(process)
                raise

    def attach(self, *, session_id="default", show_preview=False,
               startup_timeout=15.0, preview_mode="normal", project_root=None, project_name=None):
        project = self._preview_options(show_preview, preview_mode, project_root, project_name)
        deadline = time.monotonic() + min(seconds(startup_timeout), 15.0)
        context = {"session_id": session_id}
        while True:
            try:
                running = self._existing(context, deadline)
            except TimeoutError:
                running = None
            if running is not None:
                return self._reuse(running, context, deadline, show_preview, preview_mode, project)
            left = deadline - time.monotonic()
            if left <= 0:
                raise RpcError(
                    -32004,
                    f"Krita session '{self.client.config.instance_id}' is not running. "
                    "Start it first or pass allow_create=true",
                )
            time.sleep(min(0.1, left))

    def shutdown(self, *, force=False, session_id="default"):
        deadline = time.monotonic() + self.client.config.timeout
        context = {"session_id": session_id}
        pid = self._ping(context, deadline)["pid"]
        with _process_waiter(pid, self.process) as wait:
            result = self.client.call("agent.shutdown", context | {"force": force}, timeout=remaining(deadline))
            if result.get("ok") is not True:
                raise ProtocolError("Krita did not acknowledge shutdown")
            wait(deadline)
        self.process = None
        return result
