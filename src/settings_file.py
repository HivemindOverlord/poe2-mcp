"""
How the .env file is encoded. Notepad and PowerShell can save it as UTF-16, as UTF-8 with
a byte order mark or in the old Windows code page; read as plain UTF-8, the first stops the
server and the second loses the first setting.

Standard library only: launch.py uses this before the dependencies are checked.
"""

from __future__ import annotations

from pathlib import Path


def env_encoding(path: Path) -> str:
    """The encoding to read ``path`` with; also an answer when the file is not there."""
    try:
        content = path.read_bytes()
    except OSError:
        return "utf-8-sig"
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        content.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "latin-1"  # reads any byte; the settings themselves are plain ASCII
