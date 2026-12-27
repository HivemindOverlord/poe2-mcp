"""
Every tool tells the client whether it only reads or can change something.

Until 2026-12-27 no tool did, so by the MCP spec a client had to treat looking
up a gem like deleting data. The read-only label is checked here by recording
what the tools really do.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import mcp.types as types
import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.tool_labels import CHANGING, ONLINE, READ_ONLY_TITLES

ROOT = Path(__file__).resolve().parents[1]
# The server's own housekeeping, and files Python writes when it loads a module
OWN_FILES = ("cache", "logs", "__pycache__")

CALLS = {
    "analyze_character": {"account": "a-1", "character": "b"},
    "analyze_passive_tree": {"node_ids": [56349]},
    "calculate_character_dps": {"spell_name": "Fireball"},
    "explain_mechanic": {"mechanic_name": "ignite"},
    "export_pob": {"character_data": {"class": "Witch", "level": 90}},
    "find_best_supports": {"skill_name": "Fireball"},
    "find_stat_sources": {"query": "spirit"},
    "get_available_mods": {"generation_type": "PREFIX", "item_class": "ring"},
    "get_formula": {"formula_type": "ehp"},
    "get_game_config": {},
    "get_live_game_state": {},
    "get_mod_tiers": {"mod_base": "Strength"},
    "get_pob_code": {"account": "a-1", "character": "b"},
    "import_pob": {"pob_xml": "<PathOfBuilding2><Build level='1'/></PathOfBuilding2>"},
    "import_poe_ninja_url": {"url": "https://poe.ninja/poe2/profile/a-1/character/b"},
    "inspect_base_item": {"item_name": "Heavy Belt"},
    "inspect_keystone": {"keystone_name": "Chaos Inoculation"},
    "inspect_mod": {"mod_id": "Strength1"},
    "inspect_passive_node": {"node_name": "Chaos Inoculation"},
    "inspect_spell_gem": {"spell_name": "Fireball"},
    "inspect_support_gem": {"support_name": "Heft"},
    "inspect_unique": {"unique_name": "Headhunter"},
    "list_all_base_items": {},
    "list_all_keystones": {},
    "list_all_mods": {},
    "list_all_notables": {},
    "list_all_spells": {},
    "list_all_supports": {},
    "list_all_uniques": {},
    "reconcile_defensive_stats": {},
    "search_items": {"query": "Headhunter"},
    "search_mods_by_stat": {"stat_keyword": "life"},
    "validate_build_constraints": {"character_data": {"level": 90}},
    "validate_item_mods": {"mod_ids": ["Strength1"]},
    "validate_support_combination": {"support_gems": ["Heft"]},
}
# Read-only, but they need the internet or Path of Building, or take ~20 s
NOT_RECORDED = {
    "check_tree_freshness",
    "compare_to_top_players",
    "health_check",
    "pob_get_build",
    "pob_get_calcs",
    "pob_get_passive_tree",
    "pob_status",
    "rank_damage_builds",
    "search_trade_items",
}

_recorded: list = []
_recording = False
_CHANGES = {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "shutil.rmtree", "shutil.copyfile"}
_OUTSIDE = {"socket.connect", "subprocess.Popen"}


def _record(event: str, args: tuple) -> None:
    """Audit hook: it cannot be removed, so it only listens while asked to."""
    if not _recording:
        return
    if event == "open":
        path, mode, flags = args
        writes = any(c in mode for c in "wax+") if isinstance(mode, str) else False
        writes = writes or bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        # A number is a file that is already open: its opening was seen before
        if writes and not isinstance(path, int):
            _recorded.append((event, str(path)))
    elif event in _CHANGES or event in _OUTSIDE:
        _recorded.append((event, str(args[0] if event in _CHANGES else args)))


def _is_own_file(path: str) -> bool:
    if path == os.devnull:
        return True
    parts = Path(path).parts
    if "__pycache__" in parts:
        return True
    try:
        return Path(path).resolve().relative_to(ROOT).parts[0] in OWN_FILES
    except ValueError:
        return False


async def _tools(server) -> list:
    handler = server.server.request_handlers[types.ListToolsRequest]
    return (await handler(types.ListToolsRequest(method="tools/list"))).root.tools


@pytest.mark.asyncio
async def test_every_tool_is_labelled():
    for tool in await _tools(PoE2BuildOptimizerMCP()):
        label = tool.annotations
        assert label is not None, f"add {tool.name} to src/tool_labels.py"
        assert label.title and label.readOnlyHint is not None
        assert label.openWorldHint is (tool.name in ONLINE)
        if not label.readOnlyHint:
            assert label.destructiveHint is not None


def test_no_tool_has_two_labels():
    assert not set(READ_ONLY_TITLES) & set(CHANGING)
    assert ONLINE <= set(READ_ONLY_TITLES) | set(CHANGING)
    titles = [*READ_ONLY_TITLES.values(), *(label.title for label in CHANGING.values())]
    assert len(titles) == len(set(titles))


def test_desktop_extension_lists_every_tool():
    """Claude Desktop shows this list; it once named 16 of 53 tools."""
    manifest = json.loads((ROOT / "mcpb_bundle" / "manifest.json").read_text(encoding="utf-8"))
    titles = {**READ_ONLY_TITLES, **{name: label.title for name, label in CHANGING.items()}}
    assert {tool["name"]: tool["description"] for tool in manifest["tools"]} == titles


@pytest.mark.parametrize(
    "tool", ["check_for_updates", "clear_cache", "pob_load_build", "setup_trade_auth"]
)
def test_tools_that_replace_something_say_so(tool):
    assert CHANGING[tool].destructiveHint is True


@pytest.mark.asyncio
async def test_read_only_tools_change_nothing():
    """Run them all; none may write a file, connect or start a program."""
    global _recording
    assert set(CALLS) | NOT_RECORDED == set(READ_ONLY_TITLES)
    sys.addaudithook(_record)
    server = PoE2BuildOptimizerMCP()
    await server.initialize()
    found = {}
    try:
        for tool, arguments in CALLS.items():
            _recorded.clear()
            _recording = True
            try:
                await server.handle_call_tool(tool, arguments)
            finally:
                _recording = False
            seen = [(e, what) for e, what in _recorded if e in _OUTSIDE or not _is_own_file(what)]
            if seen:
                found[tool] = seen
    finally:
        await server.cleanup()
    assert not found


def test_the_recorder_sees_a_change(tmp_path):
    """Without this, a broken recorder would pass every tool."""
    global _recording
    sys.addaudithook(_record)
    _recorded.clear()
    _recording = True
    try:
        (tmp_path / "x.txt").write_text("x", encoding="utf-8")
        (tmp_path / "x.txt").unlink()
    finally:
        _recording = False
    assert {event for event, _ in _recorded} >= {"open", "os.remove"}
    assert not _is_own_file(str(tmp_path / "x.txt"))
