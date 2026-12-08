"""Startskript (für Windows/pythonw und als Einstiegspunkt für PyInstaller)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from authentik_tray.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
