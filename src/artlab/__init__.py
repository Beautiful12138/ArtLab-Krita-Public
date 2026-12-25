"""ArtLab controls for the project's native Krita engine."""

from importlib.metadata import version

from .session.config import Config
from .protocol.messages import ProtocolError, RpcError
from .protocol.transport import JsonRpcClient
from .protocol.validation import normalize_key, resample_polyline

__version__ = version("artlab-krita")
__all__ = ["Config", "JsonRpcClient", "ProtocolError", "RpcError", "normalize_key", "resample_polyline"]
