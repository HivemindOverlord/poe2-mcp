"""
What each tool may do, declared to the client (MCP tool annotations).

Clients use these to decide when to ask the player for permission and how to
group tools. Without them the MCP spec tells a client to assume that a tool may
destroy data, even for looking up a gem.

The labels were checked on 2026-12-27 by running the tools with every file
write, connection and started program recorded. The server's own cache and log
files don't count as changes. A tool that only changes something with a certain
option is labelled for that option.
"""

from __future__ import annotations

from typing import Dict, Iterable

import mcp.types as types

READ_ONLY_TITLES: Dict[str, str] = {
    "analyze_character": "Analyze character (no longer available)",
    "analyze_passive_tree": "Analyze passive tree",
    "calculate_character_dps": "Calculate spell DPS",
    "check_tree_freshness": "Check if the passive tree is current",
    "compare_to_top_players": "Compare to top players (class overview only)",
    "explain_mechanic": "Explain a game mechanic",
    "export_pob": "Create a Path of Building code",
    "find_best_supports": "Find best support gems",
    "find_stat_sources": "Find sources of a stat",
    "get_available_mods": "List mods an item can roll",
    "get_formula": "Show a formula",
    "get_game_config": "Read game settings",
    "get_live_game_state": "Read character state from the game log",
    "get_mod_tiers": "Show mod tiers",
    "get_pob_code": "Get Path of Building code (no longer available)",
    "health_check": "Check the server",
    "import_pob": "Read a Path of Building build",
    "import_poe_ninja_url": "Import poe.ninja link (no longer available)",
    "inspect_base_item": "Show a base item",
    "inspect_keystone": "Show a keystone",
    "inspect_mod": "Show a mod",
    "inspect_passive_node": "Show a passive",
    "inspect_spell_gem": "Show a skill gem",
    "inspect_support_gem": "Show a support gem",
    "inspect_unique": "Show a unique item",
    "list_all_base_items": "List base items",
    "list_all_keystones": "List keystones",
    "list_all_mods": "List mods",
    "list_all_notables": "List notables",
    "list_all_spells": "List skill gems",
    "list_all_supports": "List support gems",
    "list_all_uniques": "List unique items",
    "pob_get_build": "Get the build open in Path of Building",
    "pob_get_calcs": "Get Path of Building's numbers",
    "pob_get_passive_tree": "Get the tree open in Path of Building",
    "pob_status": "Check Path of Building",
    "rank_damage_builds": "Rank skills by damage",
    "reconcile_defensive_stats": "Compare defences with Path of Building",
    "search_items": "Search items",
    "search_mods_by_stat": "Search mods by stat",
    "search_trade_items": "Search the trade site",
    "validate_build_constraints": "Check a build for problems",
    "validate_item_mods": "Check if an item is possible",
    "validate_support_combination": "Check support gems together",
}

# Tools that use the internet. The rest work on local data or a local program.
ONLINE = {
    "check_for_updates",
    "check_tree_freshness",
    "compare_to_top_players",
    "search_trade_items",
    "setup_trade_auth",
}


def _changes(title: str, *, destructive: bool, repeatable: bool) -> types.ToolAnnotations:
    return types.ToolAnnotations(
        title=title,
        readOnlyHint=False,
        destructiveHint=destructive,
        idempotentHint=repeatable,
    )


# destructive: can replace or delete something the player has.
CHANGING: Dict[str, types.ToolAnnotations] = {
    # apply=true replaces game data or code
    "check_for_updates": _changes("Check for updates", destructive=True, repeatable=True),
    "clear_cache": _changes("Clear the cache", destructive=True, repeatable=True),
    # Replaces the open build (after saving a copy of it)
    "pob_load_build": _changes(
        "Open a build in Path of Building", destructive=True, repeatable=False
    ),
    # Replaces the saved trade login
    "setup_trade_auth": _changes("Log in to the trade site", destructive=True, repeatable=True),
    # Adds files and one line to Path of Building
    "pob_install_addon": _changes(
        "Install the Path of Building add-on", destructive=False, repeatable=True
    ),
    # Writes a report file; sends nothing
    "report_error": _changes("Write an error report", destructive=False, repeatable=False),
    # These try variants in the open Path of Building and put the build back
    "pob_attribute_damage": _changes(
        "Measure what each part of a build adds", destructive=False, repeatable=True
    ),
    "pob_find_best_supports": _changes(
        "Find best supports in Path of Building", destructive=False, repeatable=True
    ),
    "pob_find_gear_upgrade": _changes(
        "Find a gear upgrade in Path of Building", destructive=False, repeatable=True
    ),
}


def add_labels(tools: Iterable[types.Tool]) -> None:
    """Set the annotations of each tool. An unknown tool keeps the cautious default."""
    for tool in tools:
        if tool.name in READ_ONLY_TITLES:
            label = types.ToolAnnotations(title=READ_ONLY_TITLES[tool.name], readOnlyHint=True)
        elif tool.name in CHANGING:
            label = CHANGING[tool.name].model_copy()
        else:
            continue
        label.openWorldHint = tool.name in ONLINE
        tool.annotations = label
