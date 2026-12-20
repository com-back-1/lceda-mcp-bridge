"""Browser launcher and EasyEDA Pro extension (.eext) setup helpers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EEXT_PATH = PROJECT_ROOT / "eext" / "lceda-ai-bridge.eext"
DEFAULT_EDITOR_URL = "https://pro.lceda.cn/editor"

_BROWSER_CANDIDATES: dict[str, list[str]] = {
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe"),
    ],
}


def get_eext_path() -> Path:
    """Return the path to the packaged .eext extension file."""
    return EEXT_PATH


def find_browsers() -> dict[str, str]:
    """Discover installed Chromium-based browsers on Windows."""
    found: dict[str, str] = {}
    for name, paths in _BROWSER_CANDIDATES.items():
        for p in paths:
            if p and Path(p).is_file():
                found[name] = p
                break
    return found


def open_lceda_in_browser(
    url: str = DEFAULT_EDITOR_URL,
    browser: str = "auto",
) -> dict[str, Any]:
    """Open EasyEDA Pro web editor in Edge, Chrome, or the system default browser."""
    target_url = (url or DEFAULT_EDITOR_URL).strip() or DEFAULT_EDITOR_URL
    choice = (browser or "auto").strip().lower()
    installed = find_browsers()

    exe_path: str | None = None
    launched_with = "default"
    if choice in ("edge", "chrome") and choice in installed:
        exe_path = installed[choice]
        launched_with = choice
    elif choice == "auto":
        for key in ("edge", "chrome"):
            if key in installed:
                exe_path = installed[key]
                launched_with = key
                break

    if exe_path:
        creationflags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            [exe_path, target_url],
            creationflags=creationflags,
            close_fds=True,
        )
    else:
        os.startfile(target_url)  # type: ignore[attr-defined]

    return {
        "launched": True,
        "url": target_url,
        "browser": launched_with,
        "executable": exe_path or "",
        "eext_path": str(EEXT_PATH),
        "eext_exists": EEXT_PATH.is_file(),
        "installed_browsers": list(installed.keys()),
    }
