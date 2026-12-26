"""import_pob -> export_pob must keep every setting PoB calculates with.

A round trip of 80 real builds changed the numbers of 60: the exported tree was
replaced by a bare copy of itself, and weapon-set flags, gem variants, minion
choices and socketed runes were dropped. All names and ids below are invented
or generic; the real builds are only used by the local test at the end.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from src.pob.importer import PoBImporter
from src.pob.xml_generator import PoBXMLGenerator

# Private builds, never committed; the test below is skipped without the file
CODES_FILE = (
    Path(__file__).parents[1]
    / "docs"
    / "PoE2LaunchConquerorsOfWraeclastListOfImportCodesForPoB.txt"
)

BUILD = """<PathOfBuilding2>
<Build level="90" className="Witch" ascendClassName="Infernalist" mainSocketGroup="2" targetVersion="0_1">
  <BeastCompanion id="Metadata/Monsters/Test/Beast"/><Spectre id="Metadata/Monsters/Test/Spectre"/>
</Build>
<Config activeConfigSet="2">
  <ConfigSet id="1"><CustomModifierBlock title="Unused" enabled="true">1% increased Damage</CustomModifierBlock></ConfigSet>
  <ConfigSet id="2"><Input name="conditionStationary" boolean="true"/>
    <CustomModifierBlock title="Shrine" enabled="true">50% more Damage
+10 to Strength</CustomModifierBlock>
    <CustomModifierBlock title="Off" enabled="false">+1 to Spirit</CustomModifierBlock>
    <CustomModifierBlock title="Empty" enabled="true"/></ConfigSet>
</Config>
<Items activeItemSet="1"><Item id="1">Rarity: NORMAL
Rusted Greathelm</Item>
  <ItemSet id="1"><Slot name="Helmet" itemId="1"/>
    <RuneSlot slotName="Helmet Rune #1" runeName="Greater Storm Rune"/>
    <RuneSlot slotName="Boots Rune #1" runeName="None"/></ItemSet></Items>
<Skills activeSkillSet="1"><SkillSet id="1">
  <Skill enabled="true" set1="true" set2="true" set3="true" mainActiveSkill="1" mainActiveSkillCalcs="1" includeInFullDPS="nil">
    <Gem nameSpec="Fireball" gemId="Metadata/Items/Gem/SkillGemFireball" variantId="Fireball" skillId="FireballPlayer"
      level="19" quality="20" enabled="true" enableGlobal1="true" enableGlobal2="true" count="1"
      corrupted="nil" corruptLevel="nil"/></Skill>
  <Skill enabled="true" set1="false" set2="true" set3="false" mainActiveSkill="1" mainActiveSkillCalcs="2">
    <Gem nameSpec="Companion" gemId="Metadata/Items/Gem/SkillGemCompanion" variantId="CompanionTwo" skillId="CompanionPlayer"
      level="20" quality="0" enabled="true" enableGlobal1="nil" enableGlobal2="nil" count="3" skillPart="2"
      skillStageCount="5" skillMinion="WolfMinion" skillMinionSkill="4" corrupted="true" corruptLevel="1">
      <StatSetIndex grantedEffect="CompanionPlayer" index="2"/>
      <MinionSkillIndexLookup grantedEffect="CompanionPlayer"><MinionSkillIndexMap skillIndex="4" statSetIndex="2"/></MinionSkillIndexLookup>
    </Gem></Skill>
  <Skill enabled="true" set1="true" set2="false" mainActiveSkill="nil"/>
</SkillSet></Skills>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="1" ascendClassId="1" nodes="100,200,300">
  <Sockets><Socket nodeId="300" itemId="1"/></Sockets>
  <Overrides><AttributeOverride strNodes="100" dexNodes="200" intNodes=""/></Overrides></Spec></Tree>
</PathOfBuilding2>"""


@pytest.fixture(scope="module")
def build():
    return PoBImporter().import_xml_sync(BUILD)


@pytest.fixture(scope="module")
def exported(build):
    return ET.fromstring(PoBXMLGenerator().generate(build))


def test_tree_is_written_once(exported):
    """PoB's old-file loader replaces the whole tree with a top-level <Spec>."""
    assert exported.find("Spec") is None
    assert len(exported.findall("Tree/Spec")) == 1
    assert exported.find("Tree/Spec/Overrides/AttributeOverride").get("strNodes") == "100"


def test_jewels_of_ladder_characters_reach_the_loaded_tree():
    root = ET.fromstring(
        PoBXMLGenerator().generate(
            {"class": "Witch", "passives": {"hashes": [7], "jewel_data": {"7": {"itemId": 4}}}}
        )
    )
    assert root.find("Spec") is None
    assert root.find("Tree/Spec/Sockets/Socket").attrib == {"nodeId": "7", "itemId": "4"}


def test_weapon_sets_of_a_group(exported):
    groups = exported.findall("Skills/SkillSet/Skill")
    flags = [tuple(g.get(f"set{n}") for n in (1, 2, 3)) for g in groups]
    # The third group has no set3: PoB then switches it off with set 2
    assert flags == [
        ("true", "true", "true"),
        ("false", "true", "false"),
        ("true", "false", "false"),
    ]
    assert groups[1].get("mainActiveSkillCalcs") == "2"


def test_gem_settings(exported):
    gem = exported.findall("Skills/SkillSet/Skill")[1].find("Gem")
    wanted = {
        "variantId": "CompanionTwo",
        "count": "3",
        "skillPart": "2",
        "skillStageCount": "5",
        "skillMinion": "WolfMinion",
        "skillMinionSkill": "4",
        "corrupted": "true",
        "corruptLevel": "1",
        "enableGlobal1": "false",
        "enableGlobal2": "false",
    }
    assert {key: gem.get(key) for key in wanted} == wanted
    assert gem.find("StatSetIndex").attrib == {"grantedEffect": "CompanionPlayer", "index": "2"}
    assert gem.find("MinionSkillIndexLookup/MinionSkillIndexMap").get("statSetIndex") == "2"


def test_default_settings_do_not_bloat_the_import(build):
    group = build["skills"][0]
    assert "pob_attributes" not in group
    assert group["gems"][0]["pob_attributes"] == {"variantId": "Fireball"}
    assert "pob_elements" not in group["gems"][0]


def test_new_gems_get_pobs_defaults():
    root = ET.fromstring(
        PoBXMLGenerator().generate({"class": "Witch", "skills": [{"gems": [{"name": "Fireball"}]}]})
    )
    gem = root.find("Skills/SkillSet/Skill/Gem")
    # PoB reads a missing enableGlobal2 as "off"
    assert (gem.get("enableGlobal1"), gem.get("enableGlobal2")) == ("true", "true")


def test_socketed_runes(build, exported):
    assert build["rune_slots"] == {"Helmet Rune #1": "Greater Storm Rune"}
    runes = exported.findall("Items/ItemSet/RuneSlot")
    assert [r.attrib for r in runes] == [
        {"slotName": "Helmet Rune #1", "runeName": "Greater Storm Rune"}
    ]


def test_custom_modifiers_of_the_active_config(build, exported):
    assert [b["title"] for b in build["custom_modifiers"]] == ["Shrine", "Off"]
    blocks = exported.findall("Config/CustomModifierBlock")
    assert [(b.get("title"), b.get("enabled")) for b in blocks] == [
        ("Shrine", "true"),
        ("Off", "false"),
    ]
    assert blocks[0].text == "50% more Damage\n+10 to Strength"


def test_companion_beasts_and_spectres(exported):
    assert exported.find("Build/BeastCompanion").get("id") == "Metadata/Monsters/Test/Beast"
    assert exported.find("Build/Spectre").get("id") == "Metadata/Monsters/Test/Spectre"


def test_unknown_settings_are_not_written():
    gem = {
        "name": "Fireball",
        "pob_attributes": {"bad name<": "1", "skillPart": 2, "note": None},
        "pob_elements": [{"tag": "bad tag<", "attributes": {}}, "text"],
    }
    root = ET.fromstring(
        PoBXMLGenerator().generate({"class": "Witch", "skills": [{"gems": [gem]}]})
    )
    written = root.find("Skills/SkillSet/Skill/Gem")
    assert written.get("skillPart") == "2"
    assert written.get("note") is None and len(written) == 0


def test_second_round_trip_changes_nothing(exported):
    text = ET.tostring(exported, encoding="unicode")
    again = PoBXMLGenerator().generate(PoBImporter().import_xml_sync(text))
    assert ET.canonicalize(again) == ET.canonicalize(text)


@pytest.mark.skipif(not CODES_FILE.exists(), reason="private build list not on this machine")
def test_real_builds_survive_the_round_trip():
    """Importing the export gives the same build as importing the original."""
    parts = (
        "level class ascendancy items rune_slots active_weapon_set skills main_socket_group "
        "tree config config_types custom_modifiers minion_library notes"
    ).split()
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    importer, generator = PoBImporter(), PoBXMLGenerator()
    changed = set()
    for position, code in enumerate(codes, 1):
        first = importer.import_build_sync(code)
        second = importer.import_xml_sync(generator.generate(first))
        for item in first["items"] + second["items"]:  # PoB indents item text
            item["raw_text"] = [
                line.strip() for line in item["raw_text"].split("\n") if line.strip()
            ]
        changed |= {(position, part) for part in parts if first[part] != second[part]}
    # Positions and part names only: a failure must not print a private build
    assert not changed, f"{len(changed)} parts changed: {sorted(changed)[:10]}"
