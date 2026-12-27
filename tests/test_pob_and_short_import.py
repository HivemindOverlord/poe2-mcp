"""
import_pob shows a build in half the space, and other tools still get all of it.

Measured on 2026-12-27: 80 real builds took 33,000 to 55,000 characters each, the longest
reply of any tool with default options.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

import pytest

from src.pob.importer import PoBImporter, format_build_json
from src.pob.known_builds import KnownBuilds
from src.pob.reply_view import compact, complete

XML = """<PathOfBuilding2>
<Build level="90" className="Witch" ascendClassName="Lich" mainSocketGroup="1" targetVersion="0_1">
<PlayerStat stat="Life" value="2000"/></Build>
<Skills activeSkillSet="1"><SkillSet id="1">
<Skill enabled="true" slot="Helmet" mainActiveSkill="1">
<Gem nameSpec="Fireball" skillId="FireballPlayer" gemId="Metadata/Items/Gems/SkillGemFireball"
 variantId="Fireball" level="20" quality="20" enabled="true" corrupted="true"/>
<Gem nameSpec="Heavy Swing" skillId="SupportHeavySwingPlayer"
 gemId="Metadata/Items/Gem/SupportGemHeavySwing" variantId="HeavySwing" level="1" quality="0"
 enabled="false"/></Skill>
<Skill enabled="false" mainActiveSkill="nil"/></SkillSet></Skills>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="1" ascendClassId="1" nodes="4,11578"/></Tree>
<Items activeItemSet="1">
<Item id="1">
			Rarity: RARE
Test Loop
Ruby Ring
Unique ID: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
Item Level: 80
Implicits: 0
{range:0.5}+(40-50) to maximum Life
{range:0.8}+(10-20) to Strength
Corrupted
<ModRange id="1" range="0.5"/><ModRange id="2" range="0.8"/></Item>
<ItemSet id="1"><Slot name="Ring 1" itemId="1"/></ItemSet></Items>
<Config/></PathOfBuilding2>"""


@pytest.fixture
def build():
    return PoBImporter().import_xml_sync(XML)


def _shown(build):
    """What an AI gets, after the trip through JSON."""
    return json.loads(format_build_json(compact(build)))


def test_the_short_form_leaves_out_what_is_said_twice(build):
    shown = _shown(build)
    ring, group = shown["items"][0], shown["skills"][0]
    assert "mods" not in ring and "Unique ID" not in ring["raw_text"]
    assert "to maximum Life" in ring["raw_text"] and ring["corrupted"] is True
    assert ring["mod_ranges"] == [{"id": 2, "range": 0.8}]
    assert group["gems"][0]["name"] == "Fireball" and "gem_id" not in group["gems"][0]
    assert group["gems"][1]["enabled"] is False  # unusual values stay
    assert shown["skills"][1]["enabled"] is False


def test_everything_comes_back_with_the_stored_build(build):
    original = copy.deepcopy(build)
    assert complete(_shown(build), build) == original
    assert build == original


def test_the_tools_see_a_full_build_after_a_restart(build):
    """The id is unknown then, so only the reply itself is there."""
    whole = complete(_shown(build))
    ring, there = whole["items"][0], build["items"][0]
    assert {k: v for k, v in ring.items() if k not in ("raw_text", "mod_ranges")} == {
        k: v for k, v in there.items() if k not in ("raw_text", "mod_ranges")
    }
    for group, other in zip(whole["skills"], build["skills"]):
        assert {k: v for k, v in group.items() if k != "gems"} == {
            k: v for k, v in other.items() if k != "gems"
        }
        for gem, full in zip(group["gems"], other["gems"]):
            assert set(full) - set(gem) <= {"gem_id", "pob_attributes"}


def test_an_edited_item_is_read_from_its_new_text(build):
    shown = _shown(build)
    shown["items"][0]["raw_text"] = shown["items"][0]["raw_text"].replace("Strength", "Dexterity")
    ring = complete(shown, build)["items"][0]
    assert any("Dexterity" in mod for mod in ring["mods"])
    assert not any("Strength" in mod for mod in ring["mods"])


def test_a_renamed_gem_does_not_keep_the_old_id(build):
    shown = _shown(build)
    shown["skills"][0]["gems"][0]["name"] = "Ice Nova"
    first, second = complete(shown, build)["skills"][0]["gems"]
    assert first["name"] == "Ice Nova" and "skill_id" not in first and "gem_id" not in first
    assert second == build["skills"][0]["gems"][1]


def test_a_passed_part_or_a_pasted_build_is_completed():
    known = KnownBuilds(PoBImporter().import_xml_sync)
    build_id = known.remember(XML)
    full = known.parsed(build_id)
    shown = {"build_id": build_id, **_shown(full)}
    part = {"build_id": build_id, "character_data": {"items": shown["items"], "level": 95}}
    filled = known.fill("export_pob", part)["character_data"]
    assert filled["items"] == full["items"] and filled["level"] == 95
    pasted = known.fill("export_pob", {"character_data": shown})["character_data"]
    assert pasted == {"build_id": build_id, **full}


def test_other_character_data_is_left_alone():
    data = {"class": "Witch", "items": [{"name": "x"}], "skills": [{"gems": [{"name": "y"}]}]}
    arguments = {"character_data": data}
    assert KnownBuilds(lambda xml: {}).fill("export_pob", arguments) is arguments


@pytest.mark.skipif(not os.environ.get("POE2_MCP_BUILD_CODES"), reason="needs a file of builds")
def test_real_builds_come_back_whole_and_take_half_the_space():
    codes = Path(os.environ["POE2_MCP_BUILD_CODES"]).read_text(encoding="utf-8")
    before = after = 0
    for code in re.findall(r"[A-Za-z0-9_\-]{2000,}=*", codes):
        build = PoBImporter().import_xml_sync(PoBImporter()._decode_pob_code(code))
        shown = _shown(build)
        assert complete(shown, build) == build
        before += len(format_build_json(build))
        after += len(format_build_json(compact(build)))
    assert after < before * 0.6
