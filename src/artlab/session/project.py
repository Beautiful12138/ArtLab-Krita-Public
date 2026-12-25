"""Identify the project associated with a drawing session."""

import os
from dataclasses import dataclass
from pathlib import Path


PRIORITY = {"unassigned": 0, "cwd": 1, "path_inferred": 2, "explicit": 3}
MARKERS = ("AGENTS.md", ".link", ".git", "pyproject.toml", "package.json", "Cargo.toml", "CMakeLists.txt", "go.mod")


@dataclass(frozen=True)
class ProjectInfo:
    project_id: str
    project_name: str
    project_root: str | None
    source: str
    priority: int

    def fields(self):
        fields = {}
        if self.project_root:
            fields["project_root"] = self.project_root
        if self.priority and (len(self.project_name) <= 64 or not self.project_root):
            fields["project_name"] = self.project_name
        return fields


UNASSIGNED = ProjectInfo("unassigned", "Unassigned", None, "unassigned", 0)


def normalize_project(project_root=None, project_name=None, source="explicit"):
    name = (project_name or "").strip()
    if project_root and os.fspath(project_root).strip():
        path = Path(project_root).expanduser().resolve()
        root = path.as_posix()
        if root != "/" and not (len(root) == 3 and root[1:] == ":/"):
            root = root.rstrip("/")
        return ProjectInfo(root.casefold(), name or path.name or root, root, source, PRIORITY[source])
    if name:
        return ProjectInfo("name:" + name.casefold(), name, None, source, PRIORITY[source])
    return UNASSIGNED


def _excluded(path, home, blocked):
    parts = tuple(part.casefold() for part in path.parts)
    if path == path.parent or "appdata" in parts or "agent-profiles" in parts:
        return True
    return path == home or any(path.is_relative_to(root) for root in blocked)


def infer_project_from_path(raw_path, *, source="path_inferred"):
    if not raw_path:
        return UNASSIGNED
    try:
        given = Path(raw_path).expanduser().absolute()
        path = given.resolve()
        home = Path(os.environ["USERPROFILE"]).resolve() if os.environ.get("USERPROFILE") else None
        blocked = [Path(value).resolve() for key in ("TEMP", "TMP", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)")
                   if (value := os.environ.get(key))]
        if _excluded(given, home, blocked) or _excluded(path, home, blocked):
            return UNASSIGNED
        directory = path.parent if path.is_file() else path
        nearest = outer = None
        for candidate in (directory, *directory.parents):
            if _excluded(candidate, home, blocked):
                break
            if (candidate / "AGENTS.md").is_file() and (candidate / ".link").exists():
                outer = candidate
            if nearest is None and (any((candidate / name).exists() for name in MARKERS)
                                    or any(p.is_file() for p in candidate.glob("*.sln"))):
                nearest = candidate
        root = outer or nearest or (directory if source == "cwd" and directory.is_dir() else None)
        return normalize_project(root, source=source)
    except (OSError, RuntimeError, ValueError):
        return UNASSIGNED
