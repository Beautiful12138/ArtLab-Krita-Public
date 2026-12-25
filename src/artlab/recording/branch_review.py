"""Review a fork directory. Only register and select append to the decision log."""

from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from PIL import Image

from ..protocol.models import BRANCH_IDS
from .branch_compare import compare_images
from .branch_files import branch_lock, kra_info, local_path, snapshot_kra, write_new
from .replay import _instance
from .tile_history import event_metadata, frame_at, read_history, session_info


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _read(path):
    path = local_path(path)
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Invalid branch record size")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected a branch record")
    return value


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _manifest(root):
    data = _read(root / "branch.json")
    files = data.get("variants")
    if (data.get("version") not in (1, 2) or data.get("preview") != "start.png"
            or not isinstance(files, list) or not 1 <= len(files) <= len(BRANCH_IDS)
            or files != [f"{key}.kra" for key in BRANCH_IDS[:len(files)]]
            or not _digest(data.get("initial_sha256")) or not isinstance(data.get("parent"), str)
            or type(data.get("history_step")) is not int or data["history_step"] < 0):
        raise ValueError("Invalid branch manifest")
    if data["version"] == 2 and not _digest(data.get("preview_sha256")):
        raise ValueError("Missing branch preview digest")
    return data


def _relative(root, value):
    """Store paths relative to the fork so a whole directory can be moved."""
    if not isinstance(value, str) or not value:
        raise ValueError("Expected a KRA inside the branch directory")
    path = root / value
    if not path.is_relative_to(root) or ".." in path.parts or path.suffix.lower() != ".kra":
        raise ValueError("Candidate must be a KRA inside the branch directory")
    return path.relative_to(root).as_posix()


def _history(path, digest, saved_step=None):
    """A save receipt alone is not proof that this KRA is the sealed head."""
    path = local_path(Path(path))
    if not path.is_file() or path.suffix.lower() != ".artlab":
        raise ValueError("Expected a sealed .artlab history")
    with read_history(path) as (db, version, _):
        if version != 7:
            raise ValueError("Candidate history requires v7")
        latest, = db.execute("SELECT max(seq) FROM event").fetchone()
        step = latest if saved_step is None else saved_step
        row = db.execute("SELECT seq,method,detail FROM event JOIN kra_save USING(seq) "
                         "WHERE seq=? AND sha256=?", (step, digest)).fetchone()
        initial = db.execute("SELECT seq,method,detail FROM event WHERE seq=0").fetchone()
        if not row or not initial or not isinstance(initial[2], bytes):
            raise ValueError("Candidate KRA does not match the last saved history step")
        if not session_info(event_metadata(*initial)).get("session_id"):
            raise ValueError("Missing initial history session")
        event_metadata(*row)
        return dict(history=str(path), history_step=step, history_initial=sha256(initial[2]).hexdigest(),
                    history_status="matched" if latest == step else "advanced")


def _inspect(root, entry, size):
    row = entry | {"kra": str(root / entry["kra"])}
    try:
        info = kra_info(Path(row["kra"]))
        if entry.get("sha256", info["sha256"]) != info["sha256"]:
            return row | {"status": "changed", "disk_sha256": info["sha256"]}
        if (info["width"], info["height"]) != size:
            return row | {"status": "wrong_size"}
        row.update(info)
        if "history" in entry:
            master = entry.get("action") == "select"
            row["history"] = str(root / entry["history"])
            try:
                recorded = _history(row["history"], info["sha256"], entry.get("history_step") if master else None)
                if any(entry.get(k) != recorded[k] for k in ("history_step", "history_initial")):
                    raise ValueError("Candidate history changed since registration")
                row["history_status"] = recorded["history_status"]
            except (OSError, ValueError):
                if not master:
                    raise
                row["history_status"] = "unavailable"  # The master is independent of its source.
        return row | {"status": "ready"}
    except (OSError, ValueError) as exc:
        return row | {"status": "unavailable", "error": str(exc)}


class Board:
    """One manifest and a contiguous sequence of immutable decision records."""

    def __init__(self, root):
        self.root = root
        self.log = root / "decisions"
        self.manifest = meta = _manifest(root)
        self.revision = sha256(encode(meta)).hexdigest()
        self.preview = local_path(root / "start.png")
        if self.preview.stat().st_size > 136 * 1024**2:
            raise ValueError("Oversized start preview")
        with self.preview.open("rb") as stream:
            self.preview_sha = file_digest(stream, "sha256").hexdigest()
            if self.preview_sha != meta.get("preview_sha256", self.preview_sha):
                raise ValueError("The branch start preview changed")
            with Image.open(stream, formats=("PNG",)) as image:
                self.size = image.size
        if meta["version"] == 2 and self.size != (meta.get("width"), meta.get("height")):
            raise ValueError("Invalid branch preview size")
        self.entries = {name[0]: dict(candidate=name[0], kra=name) for name in meta["variants"]}
        self.records = []
        self.current = None
        if self.log.exists() or self.log.is_symlink():
            if not local_path(self.log).is_dir():
                raise ValueError("Expected a decisions directory")
            for index, file in enumerate(sorted(self.log.glob("*.json")), 1):
                record = _read(file)
                key = record.get("candidate")
                if (file.name != f"{index:08}.json" or record.get("previous") != self.revision
                        or not isinstance(key, str) or key not in self.entries
                        or not _digest(record.get("sha256")) or record.get("number") != index
                        or "history" in record and not isinstance(record["history"], str)):
                    raise ValueError("Inconsistent branch decision log")
                name = _relative(root, record.get("kra"))
                if name != record["kra"]:
                    raise ValueError("Invalid stored branch path")
                if record.get("action") == "register" and not name.lower().startswith("decisions/"):
                    self.entries[key] = record
                elif record.get("action") == "select" and re.fullmatch(
                        rf"decisions/master-{index:08}-{key}-[a-f0-9]{{12}}\.kra", name):
                    self.current = record
                else:
                    raise ValueError("Invalid branch decision")
                self.revision = sha256(encode(record)).hexdigest()
                self.records.append(record)

    def listing(self):
        rows = {k: _inspect(self.root, v, self.size) for k, v in self.entries.items()}
        for row in rows.values():
            if row["status"] == "ready":
                row["edited"] = row["sha256"] != self.manifest["initial_sha256"]
        current = _inspect(self.root, self.current, self.size) if self.current else None
        return dict(directory=str(self.root), manifest=self.manifest, revision=self.revision,
                    candidates=rows, current=current, decisions=self.records)

    def commit(self, action, key, name, digest, note, **details):
        number = len(self.records) + 1
        event = dict(number=number, previous=self.revision, action=action, candidate=key,
                     kra=name, sha256=digest, note=note, time=datetime.now(timezone.utc).isoformat(), **details)
        self.log.mkdir(exist_ok=True)
        # The JSON is the commit point. Uncommitted master copies are never
        # discovered as choices and an interrupted writer cannot block a retry.
        write_new(self.log / f"{number:08}.json", encode(event))
        return Board(self.root).listing()

    def register(self, key, kra, history=None, note=None):
        name = _relative(self.root, kra)
        path = self.root / name
        if name.lower().startswith("decisions/") or any(
                path in (self.root / item["kra"], self.root / f"{other}.kra")
                for other, item in self.entries.items() if key != other):
            raise ValueError("Choose a distinct working KRA for this candidate")
        info = kra_info(path)
        if (info["width"], info["height"]) != self.size:
            raise ValueError("Candidate dimensions do not match the branch")
        link = {}
        if history:
            link = _history(self.root / history, info["sha256"])
            archive = Path(link["history"])
            try:
                frame_at(archive, link["history_step"])
            except (IndexError, StopIteration) as exc:
                raise ValueError("Cannot restore the registered history step") from exc
            if archive.is_relative_to(self.root):
                link["history"] = archive.relative_to(self.root).as_posix()
        return self.commit("register", key, name, info["sha256"], note, **link)

    def review(self, labels):
        if not 2 <= len(labels) <= 7 or len(set(labels)) != len(labels):
            raise ValueError("Compare 2–7 distinct labels")
        rows = {}
        for key in labels:
            if key == "start":
                rows[key] = dict(sha256=self.preview_sha)
            elif key in self.entries:
                row = _inspect(self.root, self.entries[key], self.size)
                if row["status"] != "ready":
                    raise ValueError(f"Candidate {key} is {row['status']}. Check list and register the saved KRA")
                rows[key] = row
            else:
                raise ValueError("Unknown branch candidate")
        # Bind the compared files and their order to the catalog revision. This
        # is a stale-read guard, not a secret or an authorization mechanism.
        current = _inspect(self.root, self.current, self.size) if self.current else None
        master = current and [current["status"], current.get("disk_sha256", current["sha256"])]
        token = sha256(encode([str(self.root), self.revision, master, list(rows.items())])).hexdigest()
        return ",".join(labels) + "." + token, rows

    def compare(self, exe, candidates=None, **display):
        if self.size[0] * self.size[1] > 32 * 1024**2:
            raise ValueError("Branch comparison supports up to 32 Mi pixels")
        labels = ["start", *self.entries] if candidates is None else candidates
        token, rows = self.review(labels)
        images = {}
        with TemporaryDirectory(prefix="artlab-compare-") as tmp:
            work = Path(tmp)
            with _instance(work, exe) as (client, _):
                for key, row in rows.items():
                    if key == "start":
                        images[key] = self.preview.read_bytes()
                        if sha256(images[key]).hexdigest() != self.preview_sha:
                            raise ValueError("Start preview changed during comparison")
                        continue
                    # Open only an isolated copy. A stale mergedimage.png or
                    # an autosave beside a working KRA must not decide a review.
                    copy, png = work / f"{key}.kra", work / f"{key}.png"
                    snapshot_kra(Path(row["kra"]), copy, row["sha256"])
                    opened = client.call("document.open", {"path": str(copy)})["document"]
                    if (opened.get("load_warning") or opened.get("mode") != "paint" or not opened.get("layers")
                            or (opened["width"], opened["height"]) != self.size):
                        raise ValueError("Native document does not match the saved candidate")
                    client.call("document.export", {"path": str(png)})
                    client.call("document.close", {"force": True})
                    images[key] = png.read_bytes()
            sheet = compare_images(images, **display)
        if Board(self.root).review(labels)[0] != token:
            raise ValueError("Branch changed during comparison. Compare again")
        return sheet | dict(directory=str(self.root), review_id=token, baseline=labels[0],
                            candidates=rows, revision=self.revision)

    def select(self, key, review_id, note=None):
        labels = review_id.partition(".")[0].split(",")
        if key not in labels:
            raise ValueError("Choose a candidate included in the comparison")
        token, rows = self.review(labels)
        if token != review_id:
            raise ValueError("Stale comparison. Compare again before selecting")
        row = rows[key]
        self.log.mkdir(exist_ok=True)
        name = f"master-{len(self.records) + 1:08}-{key}-{uuid4().hex[:12]}.kra"
        output = self.log / name
        snapshot_kra(Path(row["kra"]), output, row["sha256"])
        if Board(self.root).review(labels)[0] != token:
            raise ValueError("Candidate changed during selection. Compare again")
        link = {k: self.entries[key][k] for k in ("history", "history_initial", "history_step") if k in row}
        return self.commit("select", key, output.relative_to(self.root).as_posix(), row["sha256"],
                           note, source=self.entries[key]["kra"], review_id=token, **link)


_OPTIONS = {"list": set(), "register": {"candidate", "kra", "note", "history"},
            "compare": {"candidates", "columns", "differences", "crop_rect", "max_side"},
            "select": {"candidate", "review_id", "note"}}


def manage(path, action, exe, options):
    if action not in _OPTIONS or set(options) - _OPTIONS[action] or exe is not None and action != "compare":
        raise ValueError("Unexpected branch action or options")
    root = local_path(Path(path))
    if action in ("compare", "list"):
        board = Board(root)
        return board.listing() if action == "list" else board.compare(exe, **options)
    key = options.pop("candidate", None)
    required = "kra" if action == "register" else "review_id"
    if not options.get(required) or not key:
        raise ValueError(f"{action} requires candidate and {required}")
    _manifest(root)  # Do not drop lock files into unrelated directories.
    with branch_lock(root):
        board = Board(root)
        if key not in board.entries:
            raise ValueError("Unknown branch candidate")
        if action == "register":
            return board.register(key, **options)
        return board.select(key, **options)
