"""Build script for EasyEDA Pro extension package (.eext)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

EEXT_DIR = Path(__file__).resolve().parent
SRC_JS = EEXT_DIR / "src" / "index.js"
DIST_DIR = EEXT_DIR / "dist"
DIST_JS = DIST_DIR / "index.js"
MANIFEST = EEXT_DIR / "extension.json"
README = EEXT_DIR / "README.md"
LICENSE = EEXT_DIR / "LICENSE"
OUT_EEXT = EEXT_DIR / "lceda-ai-bridge.eext"


def build() -> Path:
    if not SRC_JS.exists():
        raise FileNotFoundError(f"Missing extension source: {SRC_JS}")
    if not MANIFEST.exists():
        raise FileNotFoundError(f"Missing extension manifest: {MANIFEST}")

    # Validate manifest JSON
    manifest_data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not manifest_data.get("name") or not manifest_data.get("uuid"):
        raise ValueError("extension.json must define name and uuid")

    # Syntax-check JS with Node.js
    check = subprocess.run(
        ["node", "--check", str(SRC_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode != 0:
        raise RuntimeError(f"Node syntax check failed:\n{check.stderr or check.stdout}")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SRC_JS, DIST_JS)

    with zipfile.ZipFile(OUT_EEXT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(MANIFEST, arcname="extension.json")
        zf.write(DIST_JS, arcname="dist/index.js")
        if README.exists():
            zf.write(README, arcname="README.md")
        if LICENSE.exists():
            zf.write(LICENSE, arcname="LICENSE")

    print(f"Built {OUT_EEXT} ({OUT_EEXT.stat().st_size} bytes)")
    return OUT_EEXT


if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        sys.exit(1)
