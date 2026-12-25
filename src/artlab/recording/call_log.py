"""Optional per-canvas MCP index. Preserve visual evidence separately when requested."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import Lock
import sqlite3
import time

from ..protocol.messages import RpcError, frame, loads
from ..protocol.models import RPC_BY_TOOL
from ..painting.sequence import edit_methods
from .tile_history import read_history
from .observations import Observations


_FORMAT = "artlab.calls/1"
_END = {"krita_doc_close", "krita_doc_open", "krita_doc_create", "krita_shutdown"}
_SKIP = {"krita_ping", "krita_doc_info", "krita_selection_info", "krita_list_presets"}
# Only validated numerical, boolean and enum fields. Never serialize arbitrary
# text, a result object, diagnostics, reference IDs or the original arguments.
_FIELDS = ("x", "y", "width", "height", "max_side", "view_scale", "padding", "columns",
           "summary_only", "visible", "opacity", "size", "pressure_size", "auto_review",
           "remember", "copy_only", "steps", "feather", "show_grid", "show_rulers", "grid_step_px")


def _view(args):
    values = {k: args[k] for k in _FIELDS if type(args.get(k)) in (int, float, bool)}
    if args.get("crop_rect") is not None:
        values["crop_rect"] = {k: args["crop_rect"][k] for k in ("x", "y", "width", "height")}
    for k in ("foreground", "background", "color", "placement", "layer_type", "response_mode"):
        if k in args:
            values[k] = args[k]
    for field in ("views", "layer_views"):
        if field in args:
            values[field] = [_view(v) | {k: v[k] for k in ("mirror", "mode", "source", "focus_changes") if k in v}
                             for v in args[field]]
    if "overrides" in args:
        # Keep the basic JSONL row bounded. Full observations have the per-layer properties.
        values["override_count"] = len(args["overrides"])
    if "compare_to" in args:
        values["compared"] = True
    if "study" in args:
        values["study"] = _view(args["study"])
    if "panels" in args:
        values["panels"] = args["panels"]
    return values


def _path(path):
    file = Path(path).absolute()
    if not file.name.endswith(".calls.jsonl") or file.is_symlink():
        raise ValueError("Expected a .calls.jsonl file")
    return file


def _matches(row, tool, step):
    if tool and row["tool"] != tool:
        return False
    if step is None or row.get("at_step") == step:
        return True
    return "first_step" in row and row["first_step"] <= step <= row["last_step"]


def read_log(path, *, from_call=0, limit=20, filter_tool=None, history_step=None, include_header=False):
    rows = []
    with _path(path).open("rb") as stream:
        header = loads(stream.readline(4096))
        if not isinstance(header, dict) or header.get("format") != _FORMAT:
            raise ValueError("Not an ArtLab call log")
        # A power loss can leave the final line incomplete. Never return a
        # partial record, or silently treat a malformed complete line as EOF.
        result = dict(format=_FORMAT, calls=rows, next_call=None, incomplete_tail=False)
        if include_header:
            result["header"] = header
        number = 0
        while line := stream.readline(16385):
            if len(line) > 16384:
                raise ValueError("Oversized ArtLab call log row")
            if not line.endswith(b"\n"):
                result["incomplete_tail"] = True
                break
            number += 1
            if number < from_call:
                continue
            row = loads(line)
            if not isinstance(row, dict) or row.get("call") != number or not isinstance(row.get("tool"), str):
                raise ValueError(f"Invalid ArtLab call row {number}")
            if _matches(row, filter_tool, history_step):
                if limit is not None and len(rows) == limit:
                    result["next_call"] = number
                    break
                rows.append(row)
        return result


def _snapshot(archive, after=None):
    # Release the WAL read transaction before painting or waiting for a commit.
    with read_history(archive, allow_incomplete=True) as (db, _, complete):
        latest, = db.execute("SELECT max(seq) FROM event").fetchone()
        methods = [] if after is None else [r[0] for r in db.execute(
            "SELECT method FROM event WHERE seq>? ORDER BY seq LIMIT 129", (after,))]
        return latest, methods, complete


def _edit(name, args):
    if name == "krita_layer_mask" and args.get("action") == "observe":
        return None
    if name == "krita_paint_sequence":
        return "sequence"
    if name == "krita_stroke_batch":
        return "input.stroke"
    method = RPC_BY_TOOL.get(name, "")
    if method == "input.stroke" or method.startswith("history."):
        return method
    if method.startswith(("layer.", "selection.")) and method not in (
            "layer.list", "layer.blend_modes", "layer.filter_preview", "selection.info", "selection.preview"):
        return method
    return None


class _Log:
    def __init__(self, archive, path, mode, first_step=0):
        self.archive = archive
        self.path = _path(path or archive.with_suffix(".calls.jsonl"))
        self.lock = Lock()
        self.active = True
        self.inflight = self.count = 0
        self.error = None
        self.last = None
        # While session.begin commits asynchronously a reader can still see
        # the previous session's sealed head. Never link calls to that step.
        deadline = time.monotonic() + 5
        while True:
            self.last, _, complete = _snapshot(archive)
            if (self.last is not None and self.last >= first_step) or time.monotonic() >= deadline:
                break
            time.sleep(.02)
        if complete or self.last is None or self.last < first_step:
            raise ValueError("An active history with a committed initial step is required")
        if not path and self.path.exists():
            self.path = archive.with_suffix(datetime.now(timezone.utc).strftime(".%Y%m%d-%H%M%S-%f.calls.jsonl"))
        self.observations = None
        self.stream = self.path.open("xb", buffering=0)
        self.origin = time.monotonic()
        try:
            header = dict(format=_FORMAT, started=datetime.now(timezone.utc).isoformat(), start_step=self.last)
            if mode == "full":
                self.observations = Observations(self.path, self.archive)
                header.update(observation_id=self.observations.token, initial=self.observations.archive_key)
            self._append(header)
        except Exception:
            self.stream.close()
            self.path.unlink(missing_ok=True)
            raise

    def _append(self, record):
        data = frame(record)
        if self.stream.write(data) != len(data):
            raise OSError("Short call log write")

    def status(self):
        with self.lock:
            extra = {"mode": "full", "observations": self.observations.status()} if self.observations else {}
            return dict(enabled=self.active and self.error is None, path=str(self.path), history_path=str(self.archive),
                        calls=self.count, pending=self.inflight, error=self.error, linked=self.last is not None, **extra)

    def note(self, *, text=None, kind="decision", call=None, history_step=None):
        with self.lock:
            if not self.observations or not self.active or self.error or self.inflight:
                raise ValueError("Notes require a healthy, idle full recording")
            latest, _, complete = _snapshot(self.archive)
            if complete:
                raise ValueError("History is already sealed")
            if call is not None:
                if call > self.count:
                    raise ValueError("Unknown call")
                row, = read_log(self.path, from_call=call, limit=1)["calls"]
                first = row.get("at_step", row.get("first_step"))
                last = row.get("at_step", row.get("last_step"))
                if history_step is not None and (first is None or not first <= history_step <= last):
                    raise ValueError("Step does not belong to the requested call")
                if history_step is None:
                    history_step = last
            elif history_step is None:
                if latest is None or latest != self.last:
                    raise ValueError("Unconfirmed step. Specify a recorded call or a committed history_step")
                history_step = latest
            if history_step is not None and (latest is None or history_step > latest):
                raise ValueError("Unknown history step")
            return self.observations.annotate(kind, text, call, history_step)

    def close(self):
        with self.lock:
            self.active = False
            if not self.inflight:
                self.stream.close()

    def _link(self, row, start, args):
        method = _edit(row["tool"], args)
        expected = row.get("completed", 1) if method else 0
        # Never use frame_revision, requested count, or a guessed timer offset.
        # A step range requires both boundaries and the actual committed methods.
        deadline = time.monotonic() + .08
        while True:
            end, methods, complete = _snapshot(self.archive, start)
            if complete or end is None:
                return None
            if end >= start + expected or time.monotonic() >= deadline:
                break
            time.sleep(.002)
        planned = (list(edit_methods(args["operations"]))[:expected] if method == "sequence"
                   else [method] * expected)
        if end != start + expected or methods != planned:
            return None
        if expected:
            row.update(first_step=start+1, last_step=end)
        else:
            row["at_step"] = start
        return end

    @contextmanager
    def capture(self, name, args):
        with self.lock:
            record = self.active and not self.error
            if record:
                self.inflight += 1
                if self.inflight > 1:
                    self.last = None
                start = self.last
        result = {}
        if not record:
            yield result
            return
        row = dict(tool=name, ok=False)
        try:
            step, _, complete = _snapshot(self.archive)
            if complete or step != start:
                start = None
        except (OSError, ValueError):
            step = start = None
        t = time.monotonic()
        # Keep gaps between calls available to editors. These timestamps
        # describe client dispatch, never the timing of individual dabs.
        row["offset_ms"] = round((t-self.origin)*1000, 2)
        try:
            yield result
            row["ok"] = True
        except RpcError as exc:
            row["error_code"] = exc.code
            if isinstance(exc.data, dict) and type(exc.data.get("completed")) is int:
                row["completed"] = exc.data["completed"]
            raise
        finally:
            row["ms"] = round((time.monotonic()-t)*1000, 2)
            try:
                visual = result.pop("_visual", None)
                row.update(_view(args))
                if name == "krita_layer_mask" and args.get("action") == "observe":
                    row["mask_observation"] = True
                target = result.get("created_uuid") or args.get("target_uuid") or args.get("target_layer") or args.get("layer_name")
                if (name.startswith("krita_layer_") or name == "krita_selection_store") and not target:
                    target = args.get("name")
                if target:
                    row["layer_key"] = sha256(target.encode()).hexdigest()[:12]
                if "strokes" in args:
                    row["requested"] = len(args["strokes"])
                    if "completed" in result:
                        row["completed"] = result["completed"]
                if name == "krita_paint_sequence":
                    row.update(result)
                    if row.get("reviewed"):
                        review = next(op for op in args["operations"] if op["op"] == "review")
                        row["study"] = _view(review.get("study", {}))
                end = None
                if start is not None and (row["ok"] or "completed" in row):
                    end = self._link(row, start, args)
                # One stable, read-only observation can establish a new baseline
                # after a gap. Never backfill a step for the gap itself.
                baseline = None
                if end is None and row["ok"] and not _edit(name, args) and step is not None:
                    latest, _, finished = _snapshot(self.archive)
                    if not finished and latest == step:
                        baseline = latest
                with self.lock:
                    if self.last != start or end is None:
                        self.last = baseline if self.inflight == 1 else None
                        for k in ("at_step", "first_step", "last_step"):
                            row.pop(k, None)
                        row["unlinked"] = True
                    else:
                        self.last = end
                    if not self.error:
                        if self.observations and visual is not None:
                            try:
                                kind = self.observations.capture(self.count+1, name, args, visual)
                                if kind:
                                    row["attachment"] = kind
                            except Exception as exc:
                                self.observations.failures += 1
                                self.observations.last_error = type(exc).__name__
                                row["attachment"] = "missing"
                        self._append(dict(call=self.count+1, **row))
                        self.count += 1
            except Exception as exc:
                # A failed index must never turn a successful stroke into a retry.
                with self.lock:
                    self.error = type(exc).__name__
            finally:
                with self.lock:
                    self.inflight -= 1
                    if not self.inflight and not self.active:
                        self.stream.close()


class CallLogs:
    """Lifetime is one MCP server. Routing keys live only in memory."""
    def __init__(self):
        self._logs = {}
        self._lock = Lock()

    def close(self):
        with self._lock:
            for log in self._logs.values():
                log.close()
            self._logs.clear()

    def control(self, sessions, action, *, path=None, binding=None, session_id=None, mode=None, **query):
        if mode is not None and action != "start":
            raise ValueError("Only start accepts mode")
        if action != "note" and {"text", "kind", "call"}.intersection(query):
            raise ValueError("Only note accepts text, kind or call")
        if action == "read":
            if binding or session_id or not path:
                raise ValueError("Read requires only a path and optional filters")
            return read_log(path, **query)
        if (query and action != "note") or (path and action != "start") or bool(binding) == bool(session_id):
            raise ValueError("Use exactly one binding or session_id. Only start accepts an output path")
        key = (binding, session_id)
        if action == "start":
            route = {"binding": binding} if binding else {"session_id": session_id}
            info = sessions.execute("document.info", route)
            history = info.get("history", {})
            if not history.get("enabled") or not history.get("path"):
                raise ValueError("Open a document with native .artlab history first")
            with self._lock:
                if key in self._logs:
                    raise ValueError("Call log already started for this canvas")
                try:
                    log = _Log(Path(history["path"]), path, mode, history.get("first_step", 0))
                except sqlite3.Error as exc:
                    raise ValueError("Unable to start observation index") from exc
                self._logs[key] = log
        else:
            with self._lock:
                log = self._logs.get(key)
                if action == "stop" and log:
                    self._logs.pop(key).close()
        if action == "note":
            if not log or set(query) - {"text", "kind", "call", "history_step"}:
                raise ValueError("Choose one active full recording and a note")
            try:
                return log.note(**query)
            except sqlite3.Error as exc:
                raise ValueError("Could not save observation note") from exc
        return log.status() if log else {"enabled": False}

    def invoke(self, sessions, dispatch, name, args):
        if not self._logs or name in _SKIP or "current_path" in args:
            return dispatch(name, args)
        if name == "krita_foreground" and args.get("action") != "detach":
            result = dispatch(name, args)
            # A handback rotates the binding but keeps the same native archive.
            # Only migrate a log already opted into on this MCP connection.
            if args.get("action") in ("resume", "reconnect") and result.get("history", {}).get("path"):
                archive = Path(result["history"]["path"])
                with self._lock:
                    for key, log in self._logs.items():
                        if key[0] and log.archive == archive:
                            self._logs[result["binding"], None] = self._logs.pop(key)
                            break
            return result
        if name not in RPC_BY_TOOL and name not in ("krita_stroke_batch", "krita_paint_sequence", "krita_review_canvas"):
            return dispatch(name, args)
        key = (args["binding"], None) if "binding" in args else (None, args.get("session_id") or sessions.implicit_session())
        with self._lock:
            log = self._logs.get(key)
        if not log:
            return dispatch(name, args)
        if name in _END or name == "krita_foreground":
            result = dispatch(name, args)
            with self._lock:
                if self._logs.get(key) is log:
                    self._logs.pop(key).close()
            return result
        with log.capture(name, args) as feedback:
            result = dispatch(name, args)
            if log.observations:
                feedback["_visual"] = result
            if name == "krita_stroke_batch":
                feedback["completed"] = result["completed"]
            elif name == "krita_paint_sequence":
                for key in ("requested", "completed", "strokes_completed", "reviewed", "remaining"):
                    feedback[key] = result[key]
            elif name == "krita_layer_create" and "binding" in args:
                # Subsequent foreground strokes address the returned UUID.
                # Offscreen strokes use the layer name instead.
                layer = result.get("layer")
                if isinstance(layer, dict):
                    feedback["created_uuid"] = layer.get("uuid")
            return result
