"""Optional local evidence for one MCP connection. No raw request or response dumps."""

import base64
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from ..protocol.models import DEEP_BRUSH, FILTER_FIELDS, PAINT_BRUSH, PATH_FIELDS
from .tile_history import read_history

_PROOF = {*DEEP_BRUSH, *PAINT_BRUSH, *PATH_FIELDS, "bezier", "variants", "dynamics", "eraser",
          "crop_rect", "width", "height", "color"}
EXPERIMENTS = {"krita_brush_preview", "krita_layer_filter_preview"}
VISUAL = EXPERIMENTS | {"krita_study_canvas", "krita_observe_canvas", "krita_review_canvas", "krita_selection_preview",
                        "krita_focus_canvas", "krita_layer_contribution"}
_NUMBERS = {"x", "y", "width", "height", "canvas_width", "canvas_height", "document_generation",
            "frame_revision", "scale_x", "scale_y", "mirror", "variant", "padding", "view_scale",
            "columns", "show_grid", "show_rulers", "grid_step_px", "max_side", "focus_changes",
            "duration_ms", "changed_pixels", "candidate", "antialias", "feather", "snap_radius",
            "region", "reference_revision", "raw_pixels", "projected_pixels", "raw_unchanged_pixels"}
_LAYOUT = {"area", "crop_rect", "rect", "bounds", "panels", "views", "layer_views", "overrides",
           "study", "changed_bounds", "regions"}
_ENUM = {"source", "mode", "kind", "role", "response_mode", "curve", "view"}
_PNG = b"\x89PNG\r\n\x1a\n"
_LIMIT = 96 * 1024 * 1024


def identity(archive):
    """Stable through moves and subsequent commits. Also check the session ID on read."""
    with read_history(archive, allow_incomplete=True) as (db, _, _):
        row = db.execute("SELECT detail FROM event WHERE seq=0").fetchone()
        if not row:
            raise ValueError("Missing initial history event")
        return sha256(row[0]).hexdigest()


def _directory(log, token):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("Invalid observation directory ID")
    root = log.parent / "observations"
    directory = root / token
    for p in (root, directory, directory / "images", directory / "index.sqlite"):
        if p.is_symlink() or p.is_junction():
            raise ValueError("Observation paths must be local to the recording")
    return directory


def _geometry(data, *, override=False):
    """Keep panel geometry, modes and one-way layer keys, never paths or handles."""
    out = {}
    for key, value in data.items():
        if key in _NUMBERS and type(value) in (int, float, bool):
            out[key] = value
        elif key in _ENUM and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
            out[key] = value
        elif key == "source_sha256" and isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
            out[key] = value
        elif key == "layer_name" and isinstance(value, str):
            out["layer_key"] = sha256(value.encode()).hexdigest()[:12]
        elif override and key in ("visible", "opacity") and type(value) in (int, float, bool):
            out[key] = value
        elif (override and key == "blend_mode" and isinstance(value, str)
              and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_ .-]{0,47}", value)):
            out[key] = value
        elif key == "layers" and isinstance(value, list):
            out["layer_keys"] = [sha256(v.encode()).hexdigest()[:12] for v in value if isinstance(v, str)]
        elif key == "panels" and isinstance(value, list) and all(isinstance(v, str) for v in value):
            out[key] = [v for v in value if re.fullmatch(r"[a-z_]{1,48}", v)]
        elif key in _LAYOUT and isinstance(value, dict):
            out[key] = _geometry(value)
        elif key in _LAYOUT and isinstance(value, list):
            out[key] = [_geometry(v, override=key == "overrides") for v in value if isinstance(v, dict)]
    return out


def _png(canvas, args):
    encoded = canvas.get("base64")
    if isinstance(encoded, str) and canvas.get("mimeType") == "image/png":
        if len(encoded) > _LIMIT * 4 // 3:
            raise ValueError("Oversized observation")
        return base64.b64decode(encoded, validate=True)
    # Only the explicitly requested new client preview, never an arbitrary returned path.
    if args.get("out_image") and canvas.get("path") == str(Path(args["out_image"]).absolute()):
        path = Path(canvas["path"])
        if path.suffix.lower() == ".png" and not path.is_symlink() and path.stat().st_size <= _LIMIT:
            return path.read_bytes()
    raise ValueError("No returned observation")


def _verify_png(data):
    from PIL import Image
    if not data.startswith(_PNG) or len(data) > _LIMIT:
        raise ValueError("Invalid observation")
    try:
        with Image.open(BytesIO(data), formats=("PNG",)) as image:
            image.verify()
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Invalid observation image") from exc


def image_file(directory, digest):
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid image digest")
    path = directory / "images" / (digest + ".png")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
        raise ValueError("Missing or invalid image")
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Image hash mismatch")
    _verify_png(data)
    return data


class Observations:
    def __init__(self, log, archive):
        self.token = uuid4().hex
        self.archive_key = identity(archive)
        self.directory = _directory(log, self.token)
        self.directory.parent.mkdir(exist_ok=True)
        self.directory.mkdir()
        (self.directory / "images").mkdir()
        self.index = self.directory / "index.sqlite"
        self.images = self.notes = self.failures = 0
        self.last_error = None
        with closing(sqlite3.connect(self.index)) as db, db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE source (id TEXT PRIMARY KEY, initial TEXT NOT NULL);
                CREATE TABLE observation (call INTEGER PRIMARY KEY, kind TEXT NOT NULL,
                     digest TEXT NOT NULL, details TEXT NOT NULL);
                CREATE TABLE note (id INTEGER PRIMARY KEY, created TEXT, kind TEXT NOT NULL,
                     text TEXT NOT NULL, call INTEGER, step INTEGER);
                CREATE INDEX by_step ON note(step);
                CREATE INDEX by_call ON note(call);
            """)
            db.execute("INSERT INTO source VALUES (?, ?)", (self.token, self.archive_key))

    def status(self):
        return dict(directory=str(self.directory), images=self.images, notes=self.notes,
                    failures=self.failures, last_error=self.last_error)

    def capture(self, call, tool, args, result):
        if tool == "krita_focus_canvas" and args.get("action") == "clear":
            return None
        canvas = result.get("canvas") or result.get("preview") or result
        if (not isinstance(canvas, dict) or canvas.get("summary_only") or args.get("summary_only")
                or args.get("response_mode") == "summary"):
            return None
        if not ("base64" in canvas or tool in VISUAL or args.get("out_image")):
            return None
        raw = _png(canvas, args)
        _verify_png(raw)
        digest = sha256(raw).hexdigest()
        path = self.directory / "images" / (digest + ".png")
        kind = "observation"
        details = dict(request=_geometry(args), image=_geometry(canvas))
        if tool in EXPERIMENTS:
            kind = "experiment"
            fields = _PROOF if tool == "krita_brush_preview" else FILTER_FIELDS
            details["proof"] = {k: v for k, v in args.items() if k in fields}
        created = False
        try:
            if path.exists():
                image_file(self.directory, digest)
            else:
                with path.open("xb") as out:
                    created = True
                    if out.write(raw) != len(raw):
                        raise OSError("Short observation write")
            with closing(sqlite3.connect(self.index, timeout=.25)) as db, db:
                db.execute("INSERT INTO observation VALUES (?,?,?,?)",
                           (call, kind, digest, json.dumps(details, ensure_ascii=False, allow_nan=False)))
        except Exception:
            if created:
                path.unlink(missing_ok=True)
            raise
        self.images += 1
        return kind

    def annotate(self, kind, text, call, step):
        if not text or not text.strip() or "\x00" in text:
            raise ValueError("Supply a short, explicit painting note")
        with closing(sqlite3.connect(self.index, timeout=.25)) as db, db:
            cursor = db.execute("INSERT INTO note(created,kind,text,call,step) VALUES (?,?,?,?,?)",
                                (datetime.now(timezone.utc).isoformat(), kind, text.strip(), call, step))
        self.notes += 1
        return dict(note=cursor.lastrowid, kind=kind, call=call, step=step)


def read_index(log, token, initial):
    directory = _directory(log, token)
    index = directory / "index.sqlite"
    if not index.is_file():
        raise ValueError("Missing observation index")
    try:
        with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            if (db.execute("PRAGMA user_version").fetchone() != (1,) or
                    db.execute("SELECT id,initial FROM source LIMIT 2").fetchall() != [(token, initial)]):
                raise ValueError("Observations do not belong to this recording")
            db.row_factory = sqlite3.Row
            images = {r["call"]: dict(r) for r in db.execute("SELECT call,kind,digest,details FROM observation")}
            notes = [dict(r) for r in db.execute("SELECT id,created,kind,text,call,step FROM note ORDER BY id")]
            for note in notes:
                if (any(note[k] is not None and type(note[k]) is not int for k in ("step", "call"))
                        or any(not isinstance(note[k], str) for k in ("text", "kind", "created"))):
                    raise ValueError("Invalid observation note")
            return directory, images, notes
    except sqlite3.Error as exc:
        raise ValueError("Cannot read observation index") from exc
