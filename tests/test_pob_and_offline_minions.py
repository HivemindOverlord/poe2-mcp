"""Offline tools and summoner builds: they used to show 0 DPS or call real skills unknown."""

import asyncio

import pytest

from src.calculator.v2_skill_db import (
    _load_gem_meta,
    find_skill,
    resolve_skill,
    why_no_hit,
)
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.build_ranker import rank_builds
from src.pob.attribution import profile_build
from src.pob.importer import PoBImporter, minion_only_dps

needs_data = pytest.mark.skipif(not _load_gem_meta(), reason="game data not installed")

BUILD = """<PathOfBuilding2><Build level="90" className="Huntress" ascendClassName="None"
 mainSocketGroup="1"><PlayerStat stat="CombinedDPS" value="{player}"/>
<PlayerStat stat="Life" value="2000"/><MinionStat stat="CombinedDPS" value="5000"/>
<MinionStat stat="TotalDPS" value="4000"/><MinionStat stat="Life" value="9000"/></Build>
<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" mainActiveSkill="1">
<Gem nameSpec="Skeletal Sniper" level="20" quality="0" enabled="true"/></Skill></SkillSet></Skills>
<Tree activeSpec="1"><Spec nodes=""/></Tree><Items/></PathOfBuilding2>"""


def minion_warnings(player_dps):
    build = PoBImporter().import_xml_sync(BUILD.format(player=player_dps))
    return [w for w in build["warnings"] if "minion" in w]


def call(tool, **args):
    server = PoE2BuildOptimizerMCP()
    return asyncio.run(server.handle_call_tool(tool, args))[0].text


def test_import_says_up_front_that_the_damage_is_the_minions():
    (warning,) = minion_warnings(0)
    assert "Skeletal Sniper" in warning and "5,000 DPS for ONE minion" in warning


def test_import_of_a_build_with_its_own_damage_has_no_minion_warning():
    assert minion_warnings(300) == []
    assert minion_only_dps({"player": {}, "minion": {}}) == 0


def test_saved_dps_in_the_attribution_report_is_the_minions():
    saved = profile_build(BUILD.format(player=0)).export_stats
    assert (saved["CombinedDPS"], saved["TotalDPS"], saved["Life"]) == ("5000", "4000", "2000")
    own = profile_build(BUILD.format(player=300)).export_stats
    assert own["CombinedDPS"] == "300"


@needs_data
@pytest.mark.parametrize("name", ["Skeletal Sniper", "Companion: Some Beast", "Spectre: Some Foe"])
@pytest.mark.parametrize(
    "tool, key", [("find_best_supports", "skill_name"), ("calculate_character_dps", "spell_name")]
)
def test_damage_tools_say_a_minion_deals_the_damage(tool, key, name):
    text = call(tool, **{key: name})
    assert "summons a minion" in text and "pob_get_calcs" in text


@needs_data
def test_ranking_gives_the_same_reason():
    skipped = rank_builds(skills=["Skeletal Sniper"])["skipped"]
    assert "summons a minion" in skipped[0]["reason"]


@needs_data
def test_an_attack_is_not_called_unknown_by_the_spell_calculator():
    assert "is an attack" in call("calculate_character_dps", spell_name="Sunder")


@needs_data
def test_an_unknown_name_is_still_unknown():
    assert why_no_hit("Notaskill") == "" == why_no_hit("")
    assert "Could not resolve" in call("find_best_supports", skill_name="Notaskill")


@needs_data
def test_every_gem_without_a_hit_gets_a_reason():
    silent = [
        gem["name"]
        for effect, gem in _load_gem_meta().items()
        if find_skill(effect) and not resolve_skill(effect) and not why_no_hit(effect)
    ]
    assert silent == []
    assert "support gem" in why_no_hit("Feeding Frenzy II")
