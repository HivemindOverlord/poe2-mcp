"""Names typed without apostrophes, accents or hyphens, or with a typo."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.name_matching import NameIndex, NameMatcher, name_key

GAME = Path(__file__).parent.parent / "data" / "game"
needs_data = pytest.mark.skipif(
    not (GAME / "skill_gems" / "skill_gems.json").exists(), reason="needs the game data"
)


@pytest.fixture(scope="module")
def server():
    from src.parsers.passive_tree_resolver import PassiveTreeResolver

    made = PoE2BuildOptimizerMCP()
    made.passive_tree_resolver = PassiveTreeResolver()
    return made


async def _ask(server, tool, **arguments) -> str:
    return (await server.handle_call_tool(tool, arguments))[0].text


def test_name_key_ignores_punctuation_and_accents():
    assert name_key("  Uul-Netol\u2019s   Kiss ") == name_key("uul netols kiss")
    assert name_key("Mj\u00f6lner") == "mjolner"


def test_two_names_with_the_same_letters_are_not_guessed():
    index = NameIndex(["Time-Lost", "Time Lost"])
    assert index.correct("time_lost") == "time_lost"
    assert index.correct("Time-Lost") == "Time-Lost"


def test_a_typo_is_suggested_and_never_replaced():
    index = NameIndex(["Fireball", "Firebolt"])
    assert index.correct("Firebal") == "Firebal"
    assert index.suggest("Firebal")[0] == "Fireball"
    assert index.suggest("zzzz") == []


def test_names_that_load_later_are_picked_up():
    names = []
    matcher = NameMatcher({"node": lambda: names})
    asked = {"keystone_name": "Giants Blood"}
    assert matcher.correct("inspect_keystone", asked) == asked
    names.append("Giant's Blood")
    assert matcher.correct("inspect_keystone", asked) == {"keystone_name": "Giant's Blood"}


def test_an_unreadable_name_list_does_not_break_the_tool():
    def broken():
        raise OSError("gone")

    asked = {"unique_name": "Atziris Rule"}
    matcher = NameMatcher({"unique": broken})
    assert matcher.correct("inspect_unique", asked) == asked


@needs_data
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool, argument, typed, title",
    [
        ("inspect_support_gem", "support_name", "Uhtred\u2019s Augury", "Uhtred's Augury"),
        ("inspect_support_gem", "support_name", "Uhtreds  Augury", "Uhtred's Augury"),
        ("inspect_spell_gem", "spell_name", "Chayulas Grasp", "Chayula's Grasp"),
        ("inspect_spell_gem", "spell_name", "ice tipped arrows", "Ice-Tipped Arrows"),
        ("inspect_unique", "unique_name", "Mjolner", "Mj\u00f6lner"),
        ("inspect_keystone", "keystone_name", "Giants Blood", "Giant's Blood"),
        ("inspect_passive_node", "node_name", "Anvil\u2019s Weight", "Anvil's Weight"),
        ("inspect_passive_node", "node_name", "Battle hardened", "Battle-hardened"),
        ("inspect_base_item", "item_name", "Cursespeakers Robe", "Cursespeaker's Robe"),
        ("calculate_character_dps", "spell_name", "Chayula\u2019s Grasp", "Chayula's Grasp"),
    ],
)
async def test_the_item_is_found_without_its_punctuation(server, tool, argument, typed, title):
    text = await _ask(server, tool, **{argument: typed})
    assert text.lower().startswith(f"# {title}".lower())
    assert "Near match" not in text


@needs_data
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool, arguments, meant",
    [
        ("inspect_spell_gem", {"spell_name": "Firebal lightnin"}, "Ball Lightning"),
        ("inspect_spell_gem", {"spell_name": "Abyssal Aparition"}, "Abyssal Apparition"),
        ("inspect_passive_node", {"node_name": "Anvils Wieght"}, "Anvil's Weight"),
        ("inspect_base_item", {"item_name": "Vile Rboe"}, "Vile Robe"),
        ("search_items", {"query": "Headhuntr"}, "Headhunter"),
        ("find_best_supports", {"skill_name": "Firebal"}, "Fireball"),
        ("rank_damage_builds", {"skills": ["Firebal"], "top_n": 1}, "Fireball"),
        ("get_mod_tiers", {"mod_base": "maximum life", "item_type": "Vile Rboe"}, "Vile Robe"),
        ("explain_mechanic", {"mechanic_name": "ignte"}, "Ignite"),
    ],
)
async def test_a_typo_gets_a_suggestion(server, tool, arguments, meant):
    text = await _ask(server, tool, **arguments)
    if text.startswith("{"):
        assert meant in json.loads(text)["did_you_mean"]["Firebal"]
    else:
        assert meant in text.split("Did you mean", 1)[1]


@needs_data
@pytest.mark.asyncio
async def test_an_unknown_gem_is_not_called_an_invalid_combination(server):
    text = await _ask(
        server, "validate_support_combination", support_gems=["Magnifed Area I", "Chain I"]
    )
    assert text.startswith("Not checked")
    assert "Magnified Area I" in text.split("Did you mean", 1)[1]


@needs_data
@pytest.mark.asyncio
async def test_dps_says_when_it_used_another_spell(server):
    text = await _ask(server, "calculate_character_dps", spell_name="Flame")
    assert "Near match" in text.split("Total DPS")[0]
    assert "Near match" not in await _ask(server, "calculate_character_dps", spell_name="fireball")


@needs_data
@pytest.mark.asyncio
async def test_notables_leave_out_developer_placeholders(server):
    text = await _ask(server, "list_all_notables", limit=2000)
    assert "UNUSED" not in text
    assert "Manaforged Invocation" in text
