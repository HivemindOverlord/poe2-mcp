"""
Bounds for the numeric arguments the tools share, applied in one place.

Data flow: list_tools passes its tool definitions through add_minimums, and the
MCP SDK then rejects a value below the minimum with a clear message. Values
that are only too large are lowered by normalize_arguments before the handler
runs, so a client asking for "everything" gets a first page, not an error.
"""

from __future__ import annotations

from typing import Any, Dict, List

import mcp.types as types

# A negative limit used to drop the last rows, and a negative offset returned
# nothing, both without a word.
MINIMUMS = {
    "limit": 1,
    "offset": 0,
    "event_limit": 1,
    "top_n": 1,
    "gem_level": 1,
    "item_level": 1,
    "max_level": 0,
}

# list_all_mods with no cap returned 1.2 million characters in one answer.
MAX_LIMIT = 500

# About 20,000 tokens. Clients cut off or drop larger replies (Claude Code's
# default is 25,000 tokens), so the player would see less than from a short page.
MAX_REPLY_CHARS = 60_000

# Tools whose reply grows with ``limit``, and the limit they use without one.
PAGED_TOOLS = {
    "find_stat_sources": 15,
    "get_available_mods": 100,
    "list_all_base_items": 100,
    "list_all_keystones": 20,
    "list_all_mods": 20,
    "list_all_notables": 100,
    "list_all_spells": 20,
    "list_all_supports": 20,
    "list_all_uniques": 100,
    "search_mods_by_stat": 50,
}


def add_minimums(tools: List[types.Tool]) -> List[types.Tool]:
    """Declare MINIMUMS on every tool that takes one of those arguments."""
    for tool in tools:
        properties = tool.inputSchema.get("properties", {})
        for name, minimum in MINIMUMS.items():
            if properties.get(name, {}).get("type") == "integer":
                properties[name].setdefault("minimum", minimum)
    return tools


def normalize_arguments(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy with ``limit`` capped and whitespace-only strings emptied.

    A filter of "   " is an unset filter, not a search for spaces.
    """
    cleaned = {k: "" if isinstance(v, str) and not v.strip() else v for k, v in arguments.items()}
    limit = cleaned.get("limit")
    if isinstance(limit, (int, float)) and limit > MAX_LIMIT:
        cleaned["limit"] = MAX_LIMIT
    return cleaned
