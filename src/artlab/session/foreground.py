"""Resolve ordinary ArtLab windows. Only an explicit start may launch the GUI."""

import os
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

from .config import Config, PipeEndpoint, DEFAULT_STARTUP_TIMEOUT, default_profile, find_executable
from .launcher import router_lock
from ..protocol.messages import ProtocolError, RpcError
from ..protocol.transport import EndpointUnavailable, JsonRpcClient
from ..protocol.validation import validate_params


_PREFIX = "artlab-foreground-"


def _client(run_id, timeout):
    return JsonRpcClient(Config(run_id, PipeEndpoint(_PREFIX + run_id), timeout, explicit_endpoint=True))


def _discover(selected, timeout):
    if selected:
        runs = [selected]
    else:
        runs = sorted(name[len(_PREFIX):] for name in os.listdir(r"\\.\pipe")
                      if re.fullmatch(_PREFIX + "[a-f0-9]{32}", name))
    instances = []
    for run in runs:
        try:
            info = _client(run, timeout).call("foreground.control", {"action": "list", "run_id": run})
        except (EndpointUnavailable, PermissionError):
            if selected:
                raise
            continue
        if info.get("run_id") != run or info.get("protocol_version") != "3.2":
            raise ProtocolError("Incompatible ArtLab foreground instance")
        instances.append(info)
    return instances


def _owner(instance):
    # One installation/profile, across CLI calls and MCP restarts. Never persist a
    # canvas binding or expose this internal identifier in the public tool schema.
    path = default_profile(instance) / "foreground-owner"
    with router_lock(instance, time.monotonic() + 2):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="ascii") as stream:
                stream.write(uuid4().hex)
        owner = path.read_text(encoding="ascii")
    if not re.fullmatch("[a-f0-9]{32}", owner):
        raise ProtocolError("Invalid foreground controller profile")
    return owner


def _start(timeout):
    existing = _discover(None, timeout)
    if existing:
        return {"launched": False, "instances": existing}
    exe = find_executable()
    proc = subprocess.Popen([exe, "--nosplash"], cwd=exe.parent, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + DEFAULT_STARTUP_TIMEOUT
    while time.monotonic() < deadline and proc.poll() is None:
        for info in _discover(None, timeout):
            if info.get("pid") == proc.pid and info["windows"]:
                return {"launched": True, "instances": [info]}
        time.sleep(.2)
    raise RpcError(-32003, "Could not confirm the new ArtLab window. List windows before continuing")


def execute(method, arguments, timeout, instance="default"):
    if method == "foreground.control" and arguments.get("action") == "start":
        if set(arguments) != {"action"}:
            raise ValueError("Foreground start accepts no other fields")
        return _start(timeout)
    args = validate_params(method, arguments)
    if "binding" in args:
        run = args["binding"].split(".", 1)[0]
        if method in ("document.save", "document.export"):
            args["path"] = str(Path(args["path"]).absolute())
        return _client(run, timeout).call(method, args)

    instances = _discover(args.get("run_id"), timeout)
    if args["action"] == "list":
        return {"instances": instances}

    action = args["action"]
    if action == "open":
        args["path"] = str(Path(args["path"]).absolute())
        if "continue_history" in args:
            args["continue_history"] = str(Path(args["continue_history"]).absolute())
    targets = []
    opened = []
    for info in instances:
        for window in info["windows"]:
            if args.get("window_id", window["window_id"]) != window["window_id"]:
                continue
            target = dict(run_id=info["run_id"], window_id=window["window_id"])
            if action in ("attach", "reconnect", "resume"):
                views = [v for v in window["views"] if
                         (v["view_id"] == args["view_id"] if "view_id" in args else v["active"])]
                if not views:
                    continue
                if len(views) != 1:
                    raise RpcError(-32004, "Choose one foreground view_id")
                target["view_id"] = views[0]["view_id"]
            if action == "open" and any(v.get("path") and Path(v["path"]) == Path(args["path"])
                                        for v in window["views"]):
                opened.append(target)
            targets.append(target)
    targets = opened or targets
    if not targets:
        raise RpcError(-32003, "No matching ArtLab window or canvas. Open a canvas or use foreground new")
    if len(targets) != 1:
        raise RpcError(-32004, "Multiple ArtLab windows. Use foreground list and specify window_id or view_id")
    target = targets[0]
    info = next(i for i in instances if i["run_id"] == target["run_id"])
    capabilities = info.get("artlab_capabilities", {})
    if "continue_history" in args and not capabilities.get("history_continuation"):
        raise RpcError(-32003, "This ArtLab window does not support v7 history continuation")
    if action == "open" and not capabilities.get("foreground_projects"):
        raise RpcError(-32003, "This ArtLab window does not support foreground projects. Check the running build")
    if capabilities.get("foreground_recovery"):
        args["owner_id"] = _owner(instance)
    elif action in ("reconnect", "resume"):
        raise RpcError(-32003, "This ArtLab window does not support foreground recovery. Check the running build")
    result = _client(target["run_id"], timeout).call(method, args | target)
    if any(result.get(k) != v for k, v in target.items()) or not result.get("binding", "").startswith(target["run_id"] + "."):
        raise ProtocolError("ArtLab did not bind the selected foreground target")
    return result
