"""Fork a committed native snapshot without opening or editing an artist's document."""

from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .branch_files import kra_info, local_path, snapshot_kra, write_new
from .branch_review import encode, manage
from .history_inspect import _directory
from .replay import _instance
from .tile_history import read_history


def _origin(path, step, allow):
    with read_history(path, allow_incomplete=allow) as (db, _, _):
        rows = db.execute("SELECT seq,detail FROM event WHERE seq IN (0,?)", (step,))
        anchors = {seq: sha256(detail).hexdigest() for seq, detail in rows}
    if 0 not in anchors or step not in anchors:
        raise ValueError("Missing history origin or fork step")
    return anchors[0], anchors[step]


def history_branch(path, history_step=None, directory=None, variants=None, *, action="create",
                   history_allow_incomplete=None, exe=None, **options):
    if action != "create":
        if any(x is not None for x in (history_step, directory, variants)) or history_allow_incomplete:
            raise ValueError("Only create takes a history step, directory, variant count or live archive")
        return manage(path, action, exe, options)
    if options or type(history_step) is not int or history_step < 0 or not directory:
        raise ValueError("Create requires path, history_step and directory, without review options")
    variants = 2 if variants is None else variants
    source = local_path(Path(path))
    target = Path(directory).absolute()
    if source.suffix.lower() != ".artlab" or type(variants) is not int or not 1 <= variants <= 6:
        raise ValueError("Choose a .artlab archive and 1 to 6 variants")
    if not target.parent.is_dir() or target.exists() or target.is_symlink():
        raise ValueError("Choose a new branch directory in an existing folder")
    local_path(target.parent)
    allow = bool(history_allow_incomplete)
    original = source.stat()
    info = _directory(source, allow, 0, 1, None, history_step, None)
    initial, anchor = _origin(source, history_step, allow)
    options = dict(path=str(source), history_step=history_step, history_allow_incomplete=allow)
    with TemporaryDirectory(prefix="artlab-fork-") as tmp:
        work = Path(tmp)
        kra, png = work / "base.kra", work / "start.png"
        with _instance(work, exe) as (client, _):
            client.call("document.open", options)
            for file in (kra, png):
                client.call("document.export", {"path": str(file)})
        if (not os.path.samestat(original, local_path(source).stat())
                or (initial, anchor) != _origin(source, history_step, allow)):
            raise ValueError("Parent history changed during export")
        base = kra_info(kra)
        preview = png.read_bytes()
        names = [f"{chr(65+i)}.kra" for i in range(variants)]
        manifest = dict(version=2, branch_id=uuid4().hex, parent=str(source), parent_initial=initial,
                        history_step=history_step, parent_step_sha256=anchor, method=info["events"][0]["method"],
                        initial_sha256=base["sha256"], preview=png.name, preview_sha256=sha256(preview).hexdigest(),
                        width=base["width"], height=base["height"], variants=names)
        # Atomically reserve a new directory. Publish the manifest last, never replace a user's files.
        target.mkdir()
        try:
            write_new(target / png.name, preview)
            for name in names:
                snapshot_kra(kra, target / name, base["sha256"])
            write_new(target / "branch.json", encode(manifest))
        except OSError as exc:
            raise OSError(f"Incomplete branch in {target}: {exc}") from exc
        return manifest | {"directory": str(target)}
