"""Entrypoint for lceda-mcp stdio server."""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from lceda_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
