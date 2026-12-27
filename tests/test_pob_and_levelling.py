"""A character that is still levelling is only told to use what its level allows.

Found by lowering the level of real builds: a level 40 character was offered affixes and uniques
it cannot wear yet, and a rune that needs level 50.
"""

import json

import pytest

from src.calculator.level_limits import GEM_LEVEL_NEEDS, affix_level_cap, gem_level_for
from src.calculator.v2_skill_db import find_skill, list_player_hit_skills, resolve_skill
from src.calculator.weapon_crafter import _load, rollable_affixes, weapon_bases
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer import gear_upgrade as gu
from src.optimizer.build_ranker import assumptions, optimize_skill

BASES = """
itemBases["Low Helm"] = {
	name = "Low Helm",
	type = "Helmet",
	tags = { helmet = true, },
	req = { level = 26, str = 17, },
}
itemBases["High Helm"] = {
	name = "High Helm",
	type = "Helmet",
	tags = { helmet = true, },
	req = { str = 17, level = 58, },
}
itemBases["Free Helm"] = {
	name = "Free Helm",
	type = "Helmet",
	tags = { helmet = true, },
	req = { },
}
"""
UNIQUES = """
return {
[[
Early Crown
Low Helm
+10 to Strength
]],[[
Late Crown
Low Helm
Requires Level 65
+20 to Strength
]],[[
Heavy Crown
High Helm
LevelReq: 12
+30 to Strength
]],
}
"""
RUNES = """
	["Small Rune"] = {
		["helmet"] = {
				levelReq = 15,
		},
	},
	["Big Rune"] = {
		["helmet"] = {
				levelReq = 15,
		},
		["boots"] = {
				levelReq = 60,
		},
	},
"""


def mod(name, level):
    return (
        f'\t["{name}"] = {{ type = "Prefix", affix = "A", "+{level} to maximum Life", '
        f'statOrder = {{ 1 }}, level = {level}, group = "Life", '
        'weightKey = { "helmet" }, weightVal = { 1 }, },\n'
    )


@pytest.fixture
def data(tmp_path):
    (tmp_path / "Bases").mkdir()
    (tmp_path / "Bases" / "helmet.lua").write_text(BASES, encoding="utf-8")
    mods = mod("Life1", 10) + mod("Life2", 51) + mod("Life3", 52) + mod("Life4", 80)
    (tmp_path / "ModItem.lua").write_text(mods, encoding="utf-8")
    (tmp_path / "ModCorrupted.lua").write_text(
        mod("C", 80).replace('"Prefix"', '"Corrupted"'), encoding="utf-8"
    )
    return gu.PoBItemData(tmp_path)


def test_affix_cap_is_the_highest_wearable_level():
    for level in range(1, 101):
        cap = affix_level_cap(level, 86)
        assert cap * 8 // 10 <= level
        assert cap == 86 or (cap + 1) * 8 // 10 > level


def test_every_ranked_skill_shares_the_gem_level_table():
    for effect_id, meta in list_player_hit_skills():
        if (meta.get("tier") or 0) >= 1:
            levels = find_skill(effect_id)[1]["levels"][:20]
            assert tuple(x["levelRequirement"] for x in levels) == GEM_LEVEL_NEEDS, effect_id
    assert [gem_level_for(n) for n in (1, 40, 41, 80, 100)] == [1, 10, 11, 18, 20]


def test_uniques_need_the_higher_of_their_own_and_the_base_level(data):
    uniques = {u["name"]: u for u in gu.parse_uniques(UNIQUES)}
    data.character_level = 40
    assert {n: data.too_high(u) for n, u in uniques.items()} == {
        "Early Crown": "",
        "Late Crown": "needs level 65",
        "Heavy Crown": "needs level 58",
    }
    data.character_level = 65
    assert not any(data.too_high(u) for u in uniques.values())
    assert data.bases["Free Helm"]["level"] == 0


@pytest.mark.parametrize("level,best", [(5, None), (8, 10), (40, 51), (41, 52), (64, 80), (90, 80)])
def test_affix_pool_stops_at_the_character(data, level, best):
    data.character_level = level
    pool = data.affix_pool("Low Helm")
    assert (pool["Life"]["level"] if pool else None) == best


def test_corruption_is_not_limited_by_level(data):
    data.character_level = 10
    assert data.affix_pool("Low Helm", mod_file="ModCorrupted.lua", types=("Corrupted",))


def test_rune_needs_its_highest_level():
    runes = gu.parse_runes(RUNES)
    assert (runes["Small Rune"]["level"], runes["Big Rune"]["level"]) == (15, 60)


@pytest.mark.parametrize(
    "xml,level",
    [
        ('<PathOfBuilding2><Build level="40"/></PathOfBuilding2>', 40),
        ("<PathOfBuilding2><Build/></PathOfBuilding2>", 100),
        ('<PathOfBuilding2><Build level="x"/></PathOfBuilding2>', 100),
        ("<PathOfBuilding2/>", 100),
        ("not xml", 100),
    ],
)
def test_character_level_of_a_build(xml, level):
    assert gu.character_level(xml) == level


def test_report_names_the_level_only_while_it_matters():
    assert "level 40" in gu._format_level(40)[0] and "affix level 51" in gu._format_level(40)[0]
    assert gu._format_level(67) and not gu._format_level(68)
    row = {"name": "Early Crown", "valid": True, "level_known": False}
    assert (
        "Early Crown" in gu._format_unknown_levels({"character_level": 40, "candidates": [row]})[1]
    )
    assert not gu._format_unknown_levels({"character_level": 90, "candidates": [row]})


def test_offline_weapon_is_wearable():
    result = optimize_skill(resolve_skill("Boneshatter", 9), quick=True, character_level=33)
    base = next(b for b in _load()["bases"] if b["name"] == result.weapon.base_name)
    assert base["drop_level"] <= 33
    mods = _load()["mods"]
    for label in result.weapon.affixes:
        assert mods[label.split(" ")[0]]["level_requirement"] * 8 // 10 <= 33
    assert len(result.weapon.affixes) >= 4


def test_default_weapon_is_unchanged():
    assert weapon_bases("Two Hand Mace") == weapon_bases("Two Hand Mace", character_level=80)
    assert affix_level_cap(80, 82) == 82 and rollable_affixes("Two Hand Mace")


def test_assumptions_say_which_level_was_used():
    assert (
        "Character level 40" in assumptions(10, 40)[0]
        and "affix level 51" in assumptions(10, 40)[3]
    )
    assert "pass character_level" in assumptions(9)[0]
    assert "Character level 80" in assumptions(18)[0]


@pytest.mark.asyncio
async def test_tool_picks_the_gem_level_for_the_character():
    server = PoE2BuildOptimizerMCP()
    reply = await server.handle_call_tool(
        "find_best_supports", {"skill_name": "Boneshatter", "character_level": 40}
    )
    result = json.loads(reply[0].text)
    assert result["assumptions"][0].startswith("Character level 40: gem level 10 base")
    assert result["dps"] > 0
