"""Instance selection and local service addresses."""

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path



def _resolve_project_root(module_file: str | Path = __file__, environ=None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get("KRITA_AGENT_HOME")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    checkout = Path(module_file).resolve().parents[3]
    if (checkout / "pyproject.toml").is_file() and (checkout / "src" / "artlab").is_dir():
        return checkout
    appdata = env.get("LOCALAPPDATA")
    base = Path(appdata).expanduser().resolve() if appdata and appdata.strip() else (Path.home() / ".local" / "share")
    return base / "artlab-krita"


PROJECT_ROOT = _resolve_project_root()
INSTANCE_PATTERN = r"[A-Za-z0-9_-]{1,96}"
SESSION_PATTERN = r"[A-Za-z0-9_-]{1,32}"
DEFAULT_STARTUP_TIMEOUT = 90.0


def instance_name(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(INSTANCE_PATTERN, value):
        raise ValueError(f"instance_id must match {INSTANCE_PATTERN}")
    return value


def seconds(value: float) -> float:
    if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
        raise ValueError("timeout must be a positive finite number of seconds")
    return float(value)


@dataclass(frozen=True)
class PipeEndpoint:
    name: str

    def __post_init__(self):
        if not self.name or any(char in self.name for char in ("\0", "/", "\\")):
            raise ValueError("expected a nonempty local pipe name without path separators")
        if len(self.path.encode("utf-16-le")) > 2 * 256:
            raise ValueError("the Windows pipe path exceeds 256 UTF-16 code units")

    @property
    def path(self) -> str:
        return "\\\\.\\pipe\\" + self.name

    def __str__(self):
        return "pipe://" + self.name


@dataclass(frozen=True)
class TcpEndpoint:
    port: int

    def __post_init__(self):
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("TCP port must be between 1 and 65535")

    def __str__(self):
        return f"tcp://127.0.0.1:{self.port}"


def parse_endpoint(address: str) -> PipeEndpoint | TcpEndpoint:
    if address.startswith("pipe://"):
        return PipeEndpoint(address.removeprefix("pipe://"))
    match = re.fullmatch(r"tcp://127\.0\.0\.1:([0-9]{1,5})", address)
    if match:
        return TcpEndpoint(int(match[1]))
    raise ValueError("endpoint must be pipe://<name> or tcp://127.0.0.1:<port>")


@dataclass(frozen=True)
class Config:
    instance_id: str
    endpoint: PipeEndpoint | TcpEndpoint
    timeout: float
    explicit_endpoint: bool = False

    @classmethod
    def load(cls, instance_id=None, endpoint=None, timeout=10.0):
        if instance_id is None:
            instance_id = os.environ.get("KRITA_AGENT_INSTANCE_ID", "default")
        name = instance_name(instance_id)
        if endpoint is None:
            endpoint = os.environ.get("KRITA_AGENT_ENDPOINT")
        address = PipeEndpoint(f"krita-agent-{name}") if endpoint is None else parse_endpoint(endpoint)
        return cls(name, address, seconds(timeout), explicit_endpoint=endpoint is not None)

    def for_session(self, session_id: str) -> "Config":
        if not isinstance(session_id, str) or not re.fullmatch(SESSION_PATTERN, session_id):
            raise ValueError(f"session_id must match {SESSION_PATTERN}")
        if self.explicit_endpoint or session_id == "default":
            return self
        name = instance_name(f"{self.instance_id}-{session_id}")
        return Config(name, PipeEndpoint(f"krita-agent-{name}"), self.timeout)


def default_profile(instance_id: str, root: Path | None = None) -> Path:
    base = _resolve_project_root() if root is None else Path(root)
    return base / "build" / "agent-profiles" / instance_name(instance_id)


def project_executable(root: Path) -> Path:
    manifest = root / "runtime/active.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing {manifest}. Run ./build.ps1 first.")
    name = json.loads(manifest.read_bytes())["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", name):
        raise ValueError(f"Invalid package name in {manifest}")
    return root / "runtime" / name / "bin/krita.exe"


def find_executable(explicit: str | Path | None = None, root: Path | None = None) -> Path:
    selected = explicit if explicit is not None else os.environ.get("KRITA_AGENT_EXE")
    if selected is None:
        path = project_executable(_resolve_project_root() if root is None else Path(root))
    else:
        path = Path(selected).expanduser().absolute()
    if not path.is_file():
        raise FileNotFoundError(f"Krita executable was not found at {path}")
    return path


def add_connection_options(parser):
    from argparse import SUPPRESS

    parser.add_argument("--instance-id", default=SUPPRESS, help="Krita instance name")
    parser.add_argument("--endpoint", default=SUPPRESS, help="Local pipe or loopback TCP URL")
    parser.add_argument("--timeout", type=float, default=SUPPRESS, help="RPC timeout in seconds")
