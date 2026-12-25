"""Bootstrap the two relocatable console entry points beside Krita."""

import os
from pathlib import Path
import sys

modules = Path(__file__).resolve().parent
bin_dir = modules.parents[1] / "bin"
sys.path.insert(0, str(modules))
os.environ["KRITA_AGENT_EXE"] = str(bin_dir / "krita.exe")
os.environ["ARTLAB_FFMPEG"] = str(modules / "video/ffmpeg.exe")
os.environ["ARTLAB_FFPROBE"] = str(bin_dir / "ffprobe.exe")
os.environ.setdefault("KRITA_AGENT_INSTANCE_ID", "artlab_native")
os.environ["PATH"] = os.pathsep.join((str(bin_dir), os.environ.get("PATH", "")))

from artlab.adapters.cli import main

raise SystemExit(main())
