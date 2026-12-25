"""Start a narrow, populated welcome list in an isolated Windows profile."""
import argparse
from pathlib import Path
from uuid import uuid4

from tests.foreground import ROOT, window
from artlab.session.config import project_executable
from artlab.session.foreground import _client


def check(exe):
    output = ROOT / "build/tests" / ("welcome-" + uuid4().hex[:10])
    config = output / "home/AppData/Local"
    config.mkdir(parents=True)
    recent = ROOT / "src/krita/libs/ui/tests/data/load_test.kra"
    assert recent.is_file()
    (config / "kritarc").write_text(
        f"[RecentFiles]\nFile1[$e]={recent.as_posix()}\nName1={recent.name}\n", encoding="utf-8"
    )
    # Force the resize event below a single icon width, independently of monitor size.
    style = output / "narrow.qss"
    style.write_text("QListView#recentDocumentsListView { min-width: 120px; max-width: 120px; }")
    print("Testing", exe, output, flush=True)
    with window(exe, output, qt_args=("-stylesheet", str(style))) as (run, process):
        state = _client(run, 10).call("foreground.control", {"action": "list", "run_id": run})
        assert state["pid"] == process.pid and not state["windows"][0]["views"]
        print("Welcome page is responsive with a narrow recent documents list.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    options = parser.parse_args()
    check(options.exe.resolve() if options.exe else project_executable(ROOT))
