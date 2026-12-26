"""Game data vs the installed game and PoB's tree (all 80 test builds, 1.0.1).

poe.ninja's tree tag stayed "PassiveTree-1.0" over the 1.0.1 patch, so the
freshness check said "Current" while 19 passives were missing.
"""

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

from src.data import installed_game
from src.data.installed_game import installed_build, note_if_game_is_newer
from src.parsers.passive_tree_resolver import PassiveTreeResolver

ROOT = Path(__file__).resolve().parent.parent
GAME = ROOT / "data" / "game"
DATA = {"steam_build_id": 100, "extracted_at": "2026-12-12T17:00:00Z"}


def _library(root: Path, build: int, updated: int = 1798242934) -> Path:
    (root / "steamapps").mkdir(parents=True)
    (root / "steamapps" / "appmanifest_2694490.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"2694490"\n\t"LastUpdated"\t\t"{updated}"\n'
        f'\t"buildid"\t\t"{build}"\n\t"LastOwner"\t\t"76561190000000000"\n}}\n',
        encoding="utf-8",
    )
    return root


def test_reads_the_newest_steam_build_and_nothing_personal(tmp_path):
    libraries = [_library(tmp_path / "a", 90), _library(tmp_path / "b", 120), tmp_path / "none"]
    assert installed_build(libraries) == {"build_id": 120, "updated": "2026-12-25"}
    assert installed_build([tmp_path / "none"]) is None


def test_note_only_when_the_game_is_newer():
    note = note_if_game_is_newer(DATA, {"build_id": 120, "updated": "2026-12-25"})
    assert "updated on 2026-12-25" in note and "build 100, 2026-12-12" in note
    assert note_if_game_is_newer(DATA, {"build_id": 100, "updated": None}) is None
    assert note_if_game_is_newer(DATA, {"build_id": 90, "updated": None}) is None
    assert note_if_game_is_newer({"patch_version": "1.0"}, {"build_id": 120}) is None


def test_no_steam_game_means_no_note(monkeypatch):
    monkeypatch.setattr(installed_game, "_steam_libraries", lambda: [])
    assert note_if_game_is_newer(DATA) is None


@pytest.fixture
def newer_game(monkeypatch):
    monkeypatch.setattr(
        installed_game,
        "installed_build",
        lambda libraries=None: {"build_id": 10**9, "updated": "2027-01-05"},
    )


def test_tools_say_the_game_is_newer(newer_game, monkeypatch):
    from src.api.poe_ninja_ladder import LadderClient
    from src.mcp_server import PoE2BuildOptimizerMCP

    async def same_tag(self):
        return {"tag": "PassiveTree-1.0", "league": "X", "slug": "x"}

    monkeypatch.setattr(LadderClient, "get_passive_tree_tag", same_tag)
    server = PoE2BuildOptimizerMCP()

    async def run():
        fresh = await server._handle_check_tree_freshness({})
        health = await server._handle_health_check({})
        return fresh[0].text, health[0].text

    fresh, health = asyncio.run(run())
    assert "Behind your game" in fresh and "**Current.**" not in fresh
    assert "Your game was updated on 2027-01-05" in health


def test_unknown_passives_are_named(newer_game):
    resolver = PassiveTreeResolver()
    note = resolver.analyze_build([50459, 1]).connectivity_note
    assert "not in this server's tree data (ids 1)" in note
    assert "Your game was updated" in note


# --- the refreshed tree ----------------------------------------------------- #


def test_1_0_1_clusters_are_linked():
    nodes = json.loads((ROOT / "data" / "psg_passive_nodes.json").read_text(encoding="utf-8"))
    names = {16395: "Harmony of Elements", 64037: "Infinite Incantation", 9609: "Prospero's Pact"}
    for node_id, name in names.items():
        assert nodes[str(node_id)]["name"] == name
        linked = nodes[str(node_id)]["connections"] or [
            n for n, v in nodes.items() if node_id in v["connections"]
        ]
        assert linked
    # Shaper of Winter's extra copy and the Greatsword shortcut are gone.
    assert "18849" not in nodes
    assert 58815 not in nodes["37084"]["connections"]
    assert 37084 not in nodes["58815"]["connections"]


def test_choice_options_that_are_tree_nodes_stay_options():
    tree = json.loads((GAME / "passive_tree" / "tree.json").read_text(encoding="utf-8"))
    nodes = {n["node_id"]: n for n in tree["nodes"].values()}
    seeker = nodes[16433]
    assert seeker["stats_source"] == "choice_options"
    assert {o["node_id"] for o in seeker["options"]} == {57253, 12795}
    assert nodes[57253]["choice_of"] == nodes[12795]["choice_of"] == 16433


def test_uniques_roll_one_variant_from_each_group():
    spec = importlib.util.spec_from_file_location(
        "extract_uniques_data", ROOT / "scripts" / "extract_uniques_data.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    block = (
        "Test Shield\nTest Base\nVersion: Pre 1.0.0\nVersion: Current\n"
        "Variant: Fire\nVariant: Cold\nVariant: Level: A\nVariant: Level: B\n"
        "{version:1}OldMod1\n{variant:1}{group:1}FireMod1\n{variant:2}{group:1}ColdMod1\n"
        "{variant:3}{group:2}LevelMod1\n{variant:4}{group:2}LevelMod2\n"
    )
    export = module.parse_export_block(block, "shield")
    assert "OldMod1" not in export["explicit_ids"]
    groups = module._variant_groups({lab: ["x"] for lab in export["variants"]}, export)
    assert [g["group"] for g in groups] == ["Group 1", "Group 1", "Level", "Level"]
    assert module._variant_rule(groups, export) == (
        "rolls one variant from each group: Group 1, Level"
    )
