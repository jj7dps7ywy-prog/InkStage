#!/usr/bin/env python3
"""Zero-install launcher for running Inkstage directly from a git checkout."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from inkstage.cli import main

if __name__ == "__main__":
    main()
