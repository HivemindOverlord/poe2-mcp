"""
Where the server may write its cache, reports and database.

Normally that is the install folder. A folder such as C:\\Program Files, an administrator's
pip install or a read-only container cannot be written to; each folder that is blocked then
moves to the user's own application folder, so the server still starts.

    writable_dir("cache") --> <install>/cache, else <user folder>/poe2-mcp/cache, else None

Standard library only: launch.py uses this before the dependencies are checked.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent


def can_write(folder: Path) -> bool:
    """Try it: os.access() ignores Windows permissions.

    Not with tempfile: in a write-protected Windows folder it retries for hours.
    """
    probe = folder / f".write-test-{os.getpid()}-{threading.get_ident()}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"x")
    except OSError:
        return False
    try:
        probe.unlink()
    except OSError:  # a virus scanner can briefly hold a new file; writing did work
        pass
    return True


def fallback_roots() -> List[Path]:
    """Folders of this user to try when the install folder is write-protected."""
    if os.name == "nt":
        own = os.environ.get("LOCALAPPDATA")
    elif sys.platform == "darwin":
        own = os.path.expanduser("~/Library/Application Support")
    else:
        own = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    roots = [Path(own) / "poe2-mcp"] if own and Path(own).is_absolute() else []
    try:
        roots.append(Path(tempfile.gettempdir()) / "poe2-mcp")
    except OSError:  # no usable temp folder either
        pass
    return roots


@lru_cache(maxsize=None)
def writable_dir(name: str) -> Optional[Path]:
    """The folder to use for ``name`` ("cache", "logs", "data"), or None if none can be written."""
    for root in (BASE_DIR, *fallback_roots()):
        if can_write(root / name):
            return root / name
    return None
