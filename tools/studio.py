"""Repository entry point shared by krita.ps1 and Codex."""
import os
from pathlib import Path
import sys


def configure():
    os.environ.update(KRITA_AGENT_INSTANCE_ID="artlab_native",
                      KRITA_AGENT_HOME=str(Path(__file__).resolve().parents[1]))
    os.environ.pop("KRITA_AGENT_EXE", None)


if __name__ == "__main__":
    configure()
    if sys.argv[1:2] == ["mcp"]:
        sys.argv.pop(1)
        from artlab.adapters.mcp import main
    else:
        from artlab.adapters.cli import main
    raise SystemExit(main())
