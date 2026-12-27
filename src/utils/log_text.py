"""What a tool call leaves in the server log. Claude Desktop keeps that log on disk for good."""

from __future__ import annotations

import logging
from typing import Any, Dict

MAX_VALUE_CHARS = 200


def log_level(name: Any) -> int:
    """LOG_LEVEL as a number; INFO for a name that logging does not know."""
    level = logging.getLevelName(str(name).strip().upper())
    return level if isinstance(level, int) else logging.INFO


def short_arguments(arguments: Dict[str, Any]) -> str:
    """The arguments on one line; a build code or a whole build is cut to its start."""
    parts = []
    for key, value in arguments.items():
        text = repr(value)
        if len(text) > MAX_VALUE_CHARS:
            text = f"{text[:MAX_VALUE_CHARS]}... ({len(text)} characters)"
        parts.append(f"{key!r}: {text}")
    return "{" + ", ".join(parts) + "}"
