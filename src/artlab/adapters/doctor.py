"""Read-only diagnostics. Local catalogs alone cannot attest a running binary."""

from .. import __version__
from ..protocol.catalog import CLI_TOOLS, GROUPS, mcp_tools
from ..protocol.messages import ProtocolError, RpcError, diagnostic
from ..protocol.transport import JsonRpcClient
from ..session.config import find_executable
from ..session.foreground import execute
from .cli import FILE_COMMANDS


def _identity(info):
    return {key: info.get(key) for key in (
        "pid", "run_id", "protocol_version", "artlab_capabilities",
    )}


def doctor(config, *, session_id=None, exe=None):
    result = {
        "version": __version__,
        "cli_commands": len(CLI_TOOLS) + len(FILE_COMMANDS),
        "cli_only": list(FILE_COMMANDS),
        "mcp_catalog": {"default": len(mcp_tools()), "full": len(mcp_tools("full")),
                        "groups": {key: len(value) for key, value in GROUPS.items()}},
        "issues": [],
    }
    try:
        program = find_executable(exe).resolve()
        result["executable"] = str(program)
        revision = program.parent.parent / "share/artlab/revision.txt"
        result["source_commit"] = revision.read_text(encoding="ascii").strip() if revision.is_file() else None
        skill = program.parent.parent / "skills/artlab-paint/SKILL.md"
        result["bundled_skill"] = str(skill) if skill.is_file() else None
    except (OSError, ValueError, KeyError) as error:
        result["issues"].append({"component": "executable", "error": diagnostic(error)})
    try:
        listing = execute("foreground.control", {"action": "list"}, config.timeout)
        result["foreground"] = [_identity(item) | {"state": item["state"]} for item in listing["instances"]]
    except (OSError, ValueError, ProtocolError, RpcError) as error:
        result["issues"].append({"component": "foreground", "error": diagnostic(error)})
    if session_id is not None:
        try:
            client = JsonRpcClient(config.for_session(session_id))
            ping = client.call("agent.ping", {"observer": True})
            result["session"] = _identity(ping) | {"session_id": session_id, "mode": ping.get("active_mode")}
        except (OSError, ValueError, ProtocolError, RpcError) as error:
            result["issues"].append({"component": "session", "error": diagnostic(error)})
    result["ok"] = not result["issues"]
    return result
