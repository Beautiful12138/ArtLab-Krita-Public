"""Read a consistent snapshot of a native tile capture."""

from collections import OrderedDict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from struct import Struct
import zlib

from ..protocol.messages import loads

_MAP_ENTRY = Struct("<iiQ")
_MAX_ENTRY = 64 * 1024 * 1024


@dataclass(frozen=True)
class LayerFrame:
    seq: int
    metadata: dict
    capture_ns: int
    # Device-relative column and row. A missing tile uses the layer default.
    tiles: dict[str, dict[tuple[int, int], bytes]]
    alpha_tiles: dict[str, dict[tuple[int, int], bytes]] = field(default_factory=dict)

    @property
    def defaults(self) -> dict[str, bytes]:
        return {layer["uuid"]: bytes.fromhex(layer["default_pixel"])
                for layer in self.metadata["layers"] if "default_pixel" in layer}

    @property
    def alpha_defaults(self) -> dict[str, int]:
        return {layer["uuid"]: layer["alpha_default"]
                for layer in self.metadata["layers"] if "alpha_default" in layer}


def _unpack(data: bytes, limit: int) -> bytes:
    # qCompress prefixes the zlib stream with its uncompressed size.
    if not isinstance(data, bytes) or len(data) < 5 or not 0 < (size := int.from_bytes(data[:4], "big")) <= limit:
        raise ValueError("Invalid compressed history entry")
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(data[4:], size + 1)
    except zlib.error as error:
        raise ValueError("Invalid compressed history entry") from error
    if len(raw) != size or not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid history entry size")
    return raw


def packed_limit(size: int) -> int:
    """zlib compressBound plus the four-byte qCompress header."""
    return size + (size >> 12) + (size >> 14) + (size >> 25) + 17


@contextmanager
def read_history(path: Path, *, allow_incomplete: bool = False):
    """Pin one read transaction, even if a WAL writer commits during iteration."""
    try:
        path = path.resolve()
        uri = path.as_uri() + "?mode=ro"
        # A detached, sealed WAL database should be readable on a read-only drive
        # without recreating -shm/-wal beside the artwork. Never ignore live commits.
        if not allow_incomplete and not any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
            uri += "&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("BEGIN")
            version, = db.execute("PRAGMA user_version").fetchone()
            if version not in (4, 5, 6, 7):
                raise ValueError("Unsupported tile history version")
            status = db.execute("SELECT complete FROM status LIMIT 2").fetchall()
            if status != [(1,)] and not (version >= 6 and allow_incomplete and status == [(0,)]):
                raise ValueError("Incomplete tile history")
            yield db, version, bool(status[0][0])
    except sqlite3.Error as error:
        raise ValueError(f"Cannot read tile history: {error}") from error


def event_metadata(seq: int, method: str, detail: bytes) -> dict:
    meta = loads(_unpack(detail, _MAX_ENTRY))
    if (not isinstance(meta, dict) or not isinstance(method, str) or not method or meta.get("method") != method
            or (seq == 0) != (method == "document.create") or not isinstance(meta.get("layers"), list)
            or not all(isinstance(layer, dict) and isinstance(layer.get("uuid"), str) for layer in meta["layers"])):
        raise ValueError("Invalid history operation")
    if method == "session.begin" and (meta.get("full_snapshot") is not True
                                      or type(meta.get("parent_step")) is not int or meta["parent_step"] != seq - 1):
        raise ValueError("Invalid history session boundary")
    return meta


def session_info(meta):
    """Only surface archive identifiers, never the original request or KRA path."""
    if meta["method"] not in ("document.create", "session.begin"):
        return {}
    for key, length in (("session_id", 32), ("kra_sha256", 64)):
        if key in meta and (not isinstance(meta[key], str) or len(meta[key]) != length or
                            not re.fullmatch("[0-9a-f]+", meta[key])):
            raise ValueError("Invalid history session identifier")
    if "parent_step" in meta and type(meta["parent_step"]) is not int:
        raise ValueError("Invalid history session parent")
    return {k: meta[k] for k in ("session_id", "parent_step", "kra_sha256") if k in meta}


class _Blocks:
    """Resolve v7 references within one read transaction. Retain at most 16 MiB of pixels."""

    def __init__(self, db):
        self.db = db
        self.cache = OrderedDict()

    def get(self, key, size, expected_depth=None):
        if type(key) is not int or not 0 < key <= 2**63 - 1:
            raise ValueError("Invalid history block reference")
        if key in self.cache:
            pixels, depth = self.cache[key]
            if len(pixels) != size or expected_depth is not None and depth != expected_depth:
                raise ValueError("Wrong history block size or depth")
            self.cache.move_to_end(key)
            return pixels
        row = self.db.execute(
            "SELECT hash,payload,base,depth FROM block WHERE id=? AND typeof(hash)='blob' AND length(hash)=32 "
            "AND typeof(payload)='blob' AND length(payload)<=?", (key, packed_limit(size))
        ).fetchone()
        if not row:
            raise ValueError("Missing or invalid history block")
        digest, payload, base, depth = row
        if (type(depth) is not int or not 0 <= depth <= 4 or expected_depth is not None and depth != expected_depth
                or (base is None) != (depth == 0) or base is not None and (type(base) is not int or base >= key)):
            raise ValueError("Invalid history block chain")
        pixels = _unpack(payload, size)
        if len(pixels) != size:
            raise ValueError("Wrong history block size")
        if base is not None:
            # Require decreasing depth before descending, even for a malformed chain.
            prior = self.get(base, size, depth - 1)
            pixels = (int.from_bytes(pixels, "little") ^ int.from_bytes(prior, "little")).to_bytes(size, "little")
        if sha256(pixels).digest() != digest:
            raise ValueError("Damaged history block")
        self.cache[key] = pixels, depth
        if len(self.cache) > 1024:
            self.cache.popitem(last=False)
        return pixels


def _coordinate(x, y):
    if any(type(v) is not int or not -32767 < v < 32767 for v in (x, y)):
        raise ValueError("Invalid history tile coordinate")
    return x, y


def _checkpoint(db, seq, current, alpha, blocks):
    if db.execute("SELECT 1 FROM tile WHERE seq=? LIMIT 1", (seq,)).fetchone():
        raise ValueError("Unexpected tile delta at history checkpoint")
    missing = set(current)
    for uid, digest, payload in db.execute(
        "SELECT l.uuid,m.hash,m.payload FROM checkpoint c LEFT JOIN layer l ON c.layer=l.id AND l.id>0 "
        "LEFT JOIN map m ON c.map=m.id AND m.id>0 AND typeof(m.payload)='blob' AND length(m.payload)<=? "
        "AND typeof(m.hash)='blob' AND length(m.hash)=32 WHERE c.seq=?", (packed_limit(_MAX_ENTRY), seq)
    ):
        if uid not in missing or payload is None:
            raise ValueError("Missing or invalid history checkpoint map")
        missing.remove(uid)
        # Qt represents a compressed empty QByteArray with just the size prefix.
        raw = b"" if payload == bytes(4) else _unpack(payload, _MAX_ENTRY)
        if len(raw) % _MAP_ENTRY.size or sha256(raw).digest() != digest:
            raise ValueError("Damaged history checkpoint map")
        size = 4096 if uid in alpha else 16384
        last = None
        for x, y, key in _MAP_ENTRY.iter_unpack(raw):
            point = _coordinate(x, y)
            if last is not None and point <= last:
                raise ValueError("Unsorted or duplicate history map coordinate")
            current[uid][point] = blocks.get(key, size)
            last = point
    if missing:
        raise ValueError("Missing history checkpoint layer")


def _changes(db, seq, blocks, alpha):
    if blocks is not None:
        if db.execute("SELECT 1 FROM checkpoint WHERE seq=? LIMIT 1", (seq,)).fetchone():
            raise ValueError("Unexpected map outside history checkpoint")
        for layer, x, y, key in db.execute(
            "SELECT l.uuid,t.x,t.y,t.block FROM tile t LEFT JOIN layer l ON t.layer=l.id AND l.id>0 WHERE t.seq=?",
            (seq,)
        ):
            yield layer, _coordinate(x, y), None if key is None else blocks.get(key, 4096 if layer in alpha else 16384)
        return
    for layer, x, y, key, payload in db.execute(
        "SELECT t.layer,t.x,t.y,t.hash,b.payload FROM tile t LEFT JOIN block b ON b.hash=t.hash WHERE t.seq=?", (seq,)
    ):
        pixels = None
        if key is not None:
            size = 4096 if layer in alpha else 16384
            pixels = _unpack(payload, size)
            if len(pixels) != size or sha256(pixels).digest() != key:
                raise ValueError("Damaged history tile")
        yield layer, (x, y), pixels


def _snapshot_size(db, seq):
    row = db.execute("SELECT method,detail FROM event WHERE seq=? AND checkpoint=1", (seq,)).fetchone()
    if not row:
        raise ValueError("Missing history snapshot")
    meta = event_metadata(seq, *row)
    size = meta.get("width"), meta.get("height")
    if not seq:
        params = meta.get("params")
        if not isinstance(params, dict) or size != (params.get("width"), params.get("height")):
            raise ValueError("Invalid history creation dimensions")
    elif meta.get("full_snapshot") is not True or meta.get("snapshot_step") != seq:
        raise ValueError("Invalid history resize snapshot")
    return size


def frames(path: Path, *, start: int = 0, allow_incomplete: bool = False) -> Iterator[LayerFrame]:
    """Read from the nearest checkpoint. Earlier development captures start at zero."""
    if start < 0:
        raise IndexError(start)
    with read_history(path, allow_incomplete=allow_incomplete) as (db, version, _):
        if not db.execute("SELECT 1 FROM event WHERE seq=?", (start,)).fetchone():
            raise IndexError(start)
        first = 0
        if version >= 5:
            first, = db.execute("SELECT max(seq) FROM event WHERE checkpoint=1 AND seq<=?", (start,)).fetchone()
            if first is None:
                raise ValueError("Missing tile checkpoint")
        blocks = _Blocks(db) if version == 7 else None
        if version == 7:
            size = _snapshot_size(db, 0)
            last_checkpoint = first
        previous = {}
        marker = "checkpoint" if version >= 5 else "0"
        events = db.execute(f"SELECT seq,method,detail,capture_ns,{marker} FROM event WHERE seq>=? ORDER BY seq",
                            (first,))
        for expected, (seq, method, detail, capture_ns, checkpoint) in enumerate(events, first):
            if seq != expected:
                raise ValueError("Discontinuous tile history")
            metadata = event_metadata(seq, method, detail)
            if version == 7:
                if (type(checkpoint) is not int or checkpoint not in (0, 1) or not isinstance(metadata.get("params"), dict)
                        or type(capture_ns) is not int or capture_ns < 0
                        or metadata.get("full_snapshot") and (not checkpoint or metadata.get("snapshot_step") != seq)):
                    raise ValueError("Invalid history event or snapshot")
                if checkpoint:
                    last_checkpoint = seq
                elif seq - last_checkpoint >= 128:
                    raise ValueError("Missing periodic history checkpoint")
                current_size = metadata.get("width"), metadata.get("height")
                if current_size != size:
                    origin = metadata.get("snapshot_step")
                    if not checkpoint or type(origin) is not int or not 0 < origin <= seq:
                        raise ValueError("Missing history resize snapshot")
                    size = _snapshot_size(db, origin)
                if size != current_size or any(type(v) is not int or v < 1 for v in current_size):
                    raise ValueError("Inconsistent history dimensions")
            if checkpoint:
                previous = {}
            layers = metadata["layers"]
            paint = {layer["uuid"] for layer in layers if "default_pixel" in layer}
            alpha = {layer["uuid"] for layer in layers if "alpha_default" in layer}
            if (len({layer["uuid"] for layer in layers}) != len(layers) or paint & alpha or (alpha and version < 6)
                    or any(type(v) is not int or not 0 <= v <= 255
                           for v in (layer.get("alpha_default", 0) for layer in layers))):
                raise ValueError("Invalid history layer")
            current = {uid: previous.get(uid, {}) for uid in paint | alpha}
            if checkpoint and blocks is not None:
                _checkpoint(db, seq, current, alpha, blocks)
            else:
                touched = set()
                for layer, point, pixels in _changes(db, seq, blocks, alpha):
                    if layer not in current:
                        raise ValueError("Unknown history layer")
                    if layer not in touched:
                        current[layer] = current[layer].copy()
                        touched.add(layer)
                    if pixels is None:
                        if current[layer].pop(point, None) is None and version == 7:
                            raise ValueError("Missing deleted history tile")
                    else:
                        current[layer][point] = pixels
            previous = current
            if seq >= start:
                yield LayerFrame(seq, metadata, capture_ns, {uid: current[uid] for uid in paint},
                                 {uid: current[uid] for uid in alpha})


def frame_at(path: Path, seq: int, *, allow_incomplete: bool = False) -> LayerFrame:
    """Get a single layered state from a committed native capture."""
    with closing(frames(path, start=seq, allow_incomplete=allow_incomplete)) as stream:
        return next(stream)
