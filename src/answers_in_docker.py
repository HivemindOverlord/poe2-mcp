"""
Extra advice in replies when the server runs in a container (Docker, Podman).

A container has its own files, its own 127.0.0.1 and no browser, so the usual advice
("restart PoB", "install Playwright", "file not found") can't help there.

    tool reply --> add_note() --> the same reply plus what to do in a container
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from .writable_paths import BASE_DIR, can_write
except ImportError:  # direct execution
    from src.writable_paths import BASE_DIR, can_write  # type: ignore

DOCS = "See the Docker section of README.md."
_FAILED = re.compile(r"not found|does not answer|not reachable|PoB installed: False", re.I)

_POB = (
    "Path of Building runs outside the container and can't be reached from here. Save the "
    "build in Path of Building, mount its Builds folder and read it with import_pob."
)
_FILE = (
    "The container only sees folders that were mounted when it was started. Add "
    '`--mount "type=bind,src=<folder on your computer>,dst=/files,readonly"` to the '
    "`docker run` command and pass the path inside the container, such as `/files/{name}`."
)
_LOGIN = (
    "There is no browser in the container, so this tool can't log in, and installing "
    "Playwright doesn't help. Copy the POESESSID cookie from your browser and pass it with "
    "`-e POESESSID`."
)
_REPORT = (
    "That file is inside the container and is gone when the container stops. Use one of the "
    "other ways, or mount a folder at `/app/logs`."
)
_DATA = (
    "The folder mounted at `/app/data` has no game data, and the server (user id {user}) can't "
    "write to it to download any. Use a named volume (`-v poe2-mcp-data:/app/data`), or let "
    "that user write to the folder, then restart."
)


def in_container() -> bool:
    """The Dockerfile sets the variable; the files are from Docker and Podman."""
    return os.environ.get("POE2_MCP_CONTAINER") == "1" or any(
        Path(marker).exists() for marker in ("/.dockerenv", "/run/.containerenv")
    )


def data_note() -> Optional[str]:
    """What is wrong with a folder mounted as the data folder, or None."""
    data = BASE_DIR / "data"
    if (data / "game").is_dir() or can_write(data):
        return None
    return _DATA.format(user=os.getuid() if hasattr(os, "getuid") else "unknown")


def _note(tool: str, arguments: Dict[str, Any], text: str) -> Optional[str]:
    if tool == "health_check":
        return data_note()
    if tool == "report_error":
        return _REPORT if "Saved locally" in text else None
    if not _FAILED.search(text):
        return None
    if tool in ("get_live_game_state", "get_game_config"):
        name = "Client.txt" if tool == "get_live_game_state" else "poe2_production_Config.ini"
        return _FILE.format(name=name)
    if arguments.get("pob_file_path") and "file not found" in text.lower():
        name = re.split(r"[\\/]", str(arguments["pob_file_path"]).strip())[-1]
        return _FILE.format(name=name[:80] or "My Build.xml")
    return _POB if tool.startswith("pob_") else None


def add_note(tool: str, arguments: Dict[str, Any], text: str) -> str:
    """The reply, with advice for containers where the usual advice is wrong."""
    if not in_container():
        return text
    if tool == "setup_trade_auth":  # its own reply is only about installing a browser
        return f"{_LOGIN} {DOCS}"
    note = _note(tool, arguments, text)
    return f"{text.rstrip()}\n\n**Running in a container:** {note} {DOCS}" if note else text
