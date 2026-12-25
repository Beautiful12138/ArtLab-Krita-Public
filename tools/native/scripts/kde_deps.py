"""Resolve the Windows Qt6 package closure, lock and verify downloads, then deploy."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from graphlib import TopologicalSorter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / "build/T001"
DEPS = ROOT / "build/deps"
CACHE = DEPS / "kde-qt6"
LOCK = CACHE / "manifest.json"
BRANCH = "transition.now/qt6"
REVISION = "bc636dd4d907786cb1a09dcfa22df1599e08df0c"
SPEC = f"https://invent.kde.org/packaging/krita-deps-management/-/raw/{REVISION}/latest/krita-deps.yml"
API = "https://invent.kde.org/api/v4/projects/16406/packages"
WORKERS = 8


def fetch(url, file=None):
    command = ["curl.exe", "-q", "-fLsS", "--retry", "4", "--retry-all-errors",
               "--connect-timeout", "20", "--speed-limit", "1024", "--speed-time", "120", "--compressed"]
    if file is not None:
        command.extend(["--output", file])
    return subprocess.run([*command, url], capture_output=True, check=True,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


def pages(endpoint):
    page = 1
    while True:
        rows = json.loads(fetch(f"{endpoint}?per_page=100&page={page}"))
        yield from rows
        if len(rows) < 100:
            break
        page += 1


def sha256(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_file(file, info):
    def matches(path):
        return path.is_file() and path.stat().st_size == info["bytes"] and sha256(path) == info["sha256"]
    if matches(file):
        return file
    file.parent.mkdir(exist_ok=True, parents=True)
    temporary = file.with_suffix(file.suffix + ".part")
    fetch(info["url"], temporary)
    if not matches(temporary):
        raise ValueError(f"Registry hash or byte count mismatch: {temporary}")
    temporary.replace(file)
    return file


def official_roots():
    destination = CACHE / "krita-deps.yml"
    destination.write_bytes(fetch(SPEC))
    roots = set()
    for group in yaml.safe_load(destination.read_bytes()):
        if {"Windows", "@all"}.intersection(group["on"]):
            roots.update("ext_" + name.split("/")[-1] for name in group["require"])
    return sorted(roots)


def registry_versions():
    latest = {}
    for row in pages(API):
        match = re.fullmatch(r"transition\.now-qt6-(\d+)", row["version"])
        if not match or row["package_type"] != "generic" or row["status"] != "default":
            continue
        stamp = int(match[1])
        if row["name"] not in latest or stamp > latest[row["name"]][0]:
            latest[row["name"]] = (stamp, row)
    return {name: row for name, (_, row) in latest.items()}


def resolve_package(row):
    name, version = row["name"], row["version"]
    if not re.fullmatch(r"ext_[a-zA-Z0-9_.-]+", name):
        raise ValueError(name)
    endpoint = f"{API}/{row['id']}/package_files"
    files = {}
    for item in pages(endpoint):
        filename = item["file_name"]
        if filename not in ("archive.tar", "metadata.json"):
            continue
        if filename in files or not re.fullmatch(r"[0-9a-f]{64}", item["file_sha256"]):
            raise ValueError(f"Invalid registry files for {name} {version}")
        files[filename] = {"bytes": item["size"], "sha256": item["file_sha256"], "id": item["id"],
                           "url": f"{API}/generic/{name}/{version}/{filename}"}
    if set(files) != {"archive.tar", "metadata.json"}:
        raise ValueError(f"Incomplete package: {name}")
    location = CACHE / name / version
    metadata = json.loads(checked_file(location / "metadata.json", files["metadata.json"]).read_bytes())
    if (metadata["identifier"], metadata["branch"], metadata["version"]) != (name, BRANCH, version):
        raise ValueError(f"Unexpected package identity: {name}")
    return {"name": name, "version": version, "id": row["id"], "git_revision": metadata["gitRevision"],
            "files_api": endpoint, "dependencies": sorted(metadata["dependencies"]), "files": files}


def resolve(pool):
    roots = official_roots()
    latest = registry_versions()
    packages = {}
    pending = roots
    while pending:
        for package in pool.map(resolve_package, [latest[name] for name in pending]):
            packages[package["name"]] = package
        needed = {dep for item in packages.values() for dep in item["dependencies"]}
        pending = sorted(needed - packages.keys())
    graph = {name: packages[name]["dependencies"] for name in sorted(packages)}
    order = list(TopologicalSorter(graph).static_order())
    if len(order) != 84:
        raise ValueError(f"Expected 84 packages for this baseline, resolved {len(order)}")
    return {"registry": API, "branch": BRANCH, "spec_url": SPEC, "spec_sha256": sha256(CACHE / "krita-deps.yml"),
            "roots": roots, "package_count": len(order), "archive_bytes": sum(p["files"]["archive.tar"]["bytes"] for p in packages.values()),
            "metadata_bytes": sum(p["files"]["metadata.json"]["bytes"] for p in packages.values()),
            "packages": [packages[name] for name in order]}


def download(package):
    folder = CACHE / package["name"] / package["version"]
    for name, info in package["files"].items():
        checked_file(folder / name, info)
    print(f"Verified {package['name']} {package['version']}", flush=True)


def extract(manifest):
    sys.path.insert(0, str(DEPS / "ci-utilities"))
    from components.MergeFolders import merge_folders

    prefix = BUILD / "qt6/prefix"
    marker = ".t001-dependencies.sha256"
    digest = sha256(LOCK)
    if (prefix / marker).is_file() and (prefix / marker).read_text().strip() == digest:
        print(f"Installed dependency set matches {LOCK}", flush=True)
        return
    if prefix.exists():
        raise FileExistsError(f"Existing prefix has a different or missing manifest: {prefix}")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=prefix.parent, prefix="deps-") as stage:
        target = Path(stage) / "prefix"
        for package in manifest["packages"]:
            name = package["name"]
            source = CACHE / name / package["version"] / "archive.tar"
            print(f"Extracting {name}", flush=True)
            with tempfile.TemporaryDirectory(dir=stage) as work, tarfile.open(source, "r:") as archive:
                archive.extractall(work, filter="data")
                merge_folders(work, str(target), move_files=True)
        (target / marker).write_text(digest + "\n")
        target.rename(prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        manifest = json.loads(LOCK.read_bytes()) if LOCK.is_file() else resolve(pool)
        if sha256(CACHE / "krita-deps.yml") != manifest["spec_sha256"]:
            raise ValueError("Dependency specification differs from the lock")
        list(pool.map(download, manifest["packages"]))
    if not LOCK.exists():
        temporary = LOCK.with_suffix(".json.part")
        temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
        temporary.replace(LOCK)
    print(f"Verified {manifest['package_count']} archives: {manifest['archive_bytes']} bytes", flush=True)
    if not args.download_only:
        extract(manifest)


if __name__ == "__main__":
    main()
