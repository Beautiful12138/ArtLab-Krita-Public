"""Local KRA inspection and append-only publication for branch directories."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
import zlib


def _absolute(path):
    path = Path(path)
    if ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise ValueError("Use a local path without parent traversal")
    path = path.absolute()
    if os.name == "nt":
        import ctypes
        if (len(path.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6)
                or any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:])
                or getattr(os.path, "isreserved", lambda p: p.is_reserved())(path)):
            raise ValueError("Use a local non-device path")
    return path


def local_path(path: Path) -> Path:
    """Require an existing, unaliased local directory or regular file."""
    path = _absolute(path)
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(info.st_mode) or
                        (part == path and stat.S_ISREG(info.st_mode) and info.st_nlink == 1))):
            raise ValueError("Linked or special branch paths are not supported")
    return path


def _check_file(path, original):
    current = local_path(path).stat()
    if not os.path.samestat(original, current) or (original.st_size, original.st_mtime_ns) != (
            current.st_size, current.st_mtime_ns):
        raise ValueError("Branch file changed while being read")


@contextmanager
def _source(path):
    path = local_path(path)
    info = path.stat()
    if path.suffix.lower() != ".kra" or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 8 * 1024**3:
        raise ValueError("Expected a local KRA file up to 8 GiB")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("KRA changed while opening")
        yield stream
        _check_file(path, info)


# Krita emits this external declaration. Strip it without loading the DTD.
_KRITA_DTD = re.compile(r"""<!DOCTYPE\s+DOC\s+PUBLIC\s+['"]-//KDE//DTD krita 2\.0//EN['"]\s+"""
                        r"""['"]http://www\.calligra\.org/DTD/krita-2\.0\.dtd['"]\s*>""")


def _inspect(stream, *, verify=False):
    try:
        with ZipFile(stream) as archive:
            names = archive.namelist()
            if (len(names) > 65536 or len(names) != len(set(names)) or archive.getinfo("mimetype").file_size > 64
                    or archive.read("mimetype") != b"application/x-krita"
                    or archive.getinfo("maindoc.xml").file_size > 8 * 1024**2):
                raise ValueError("Invalid KRA directory or metadata size")
            xml = _KRITA_DTD.sub("", archive.read("maindoc.xml").decode("utf-8-sig"), count=1)
            if "\0" in xml or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
                raise ValueError("Unsupported KRA document declaration")
            root = ElementTree.fromstring(xml)
            if root.tag.rsplit("}", 1)[-1] != "DOC":
                raise ValueError("Missing KRA document")
            image, = root.findall("{*}IMAGE")
            width, height = int(image.attrib["width"]), int(image.attrib["height"])
            # Linked layers can resolve differently when copied to a new directory.
            supported = {"paintlayer", "grouplayer", "filtermask", "selectionmask", "transparencymask"}
            if any(node.get("nodetype", "").lower() not in supported or node.get("keyframes")
                   for node in image.iter() if node.tag.rsplit("}", 1)[-1] in ("layer", "mask")):
                raise ValueError("Expected static, self-contained paint layers, groups and raster masks")
            layers = image.findall("{*}layers//{*}layer[@nodetype='paintlayer']")
            if not layers or not (0 < width <= 65536 and 0 < height <= 65536):
                raise ValueError("Invalid image dimensions or missing paint layer")
            for layer in layers:
                name = f"{image.attrib['name']}/layers/{layer.attrib['filename']}"
                if not archive.getinfo(name).file_size:
                    raise ValueError("Missing KRA layer data")
            if verify and (sum(item.file_size for item in archive.infolist()) > 8 * 1024**3 or archive.testzip()):
                raise ValueError("Corrupt or oversized KRA contents")
    except (KeyError, BadZipFile, ElementTree.ParseError, RuntimeError, zlib.error, EOFError) as exc:
        raise ValueError("Invalid layered KRA") from exc
    stream.seek(0)
    return dict(sha256=hashlib.file_digest(stream, "sha256").hexdigest(),
                width=width, height=height, bytes=os.fstat(stream.fileno()).st_size)


def kra_info(path: Path) -> dict:
    """Inspect structure and hash the archive without extracting layer pixels."""
    with _source(path) as stream:
        return _inspect(stream)


@contextmanager
def _stage(path):
    path = _absolute(path)
    parent = local_path(path.parent).stat()
    if os.path.lexists(path):
        raise FileExistsError(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".artlab-", suffix=".tmp")
    staged = Path(name)
    identity = os.fstat(fd)
    try:
        with os.fdopen(fd, "w+b") as stream:
            yield stream
            stream.flush()
            os.fsync(fd)
            written = os.fstat(fd)
        if not os.path.samestat(parent, local_path(path.parent).stat()):
            raise ValueError("Branch directory changed during publication")
        _check_file(staged, written)
        # Both primitives fail if another publisher won the destination.
        if os.name == "nt":
            os.rename(staged, path)
        else:
            os.link(staged, path, follow_symlinks=False)
    finally:
        try:
            if os.path.samestat(identity, staged.lstat()):
                staged.unlink()
        except FileNotFoundError:
            pass


def write_new(path: Path, data: bytes):
    with _stage(path) as stream:
        stream.write(data)


def snapshot_kra(source: Path, destination: Path, expected_sha256: str) -> dict:
    """Publish only the verified bytes, never a replacement of an existing file."""
    if Path(destination).suffix.lower() != ".kra":
        raise ValueError("Expected a new .kra file")
    with _stage(destination) as staged, _source(source) as stream:
        shutil.copyfileobj(stream, staged, 1024 * 1024)
        staged.flush()
        info = _inspect(staged, verify=True)
        if info["sha256"] != expected_sha256:
            raise ValueError("The selected KRA has changed")
    return info


@contextmanager
def branch_lock(directory: Path):
    """Keep a stable lock file. Its OS lock is released even on process exit."""
    path = local_path(directory) / ".branch.lock"
    if os.path.lexists(path):
        local_path(path)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        _check_file(path, os.fstat(fd))
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Branch directory is busy or locking is unavailable") from exc
        yield
    finally:
        os.close(fd)
