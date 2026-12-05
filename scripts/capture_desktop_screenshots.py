#!/usr/bin/env python3
"""Capture the nine actual PySide6 workspace views without touching user data."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autocut.desktop import capture_screenshots
from autocut.service import AutoCutService


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("docs/screenshots"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="autocut-ui-capture-") as temporary:
        service = AutoCutService(home=Path(temporary) / "state")
        captures = capture_screenshots(args.output, service=service)
    for capture in captures:
        print(capture)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
