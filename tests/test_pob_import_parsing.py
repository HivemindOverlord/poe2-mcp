"""
Regression tests for #230: import_pob dropped quest rewards, ascendancy
nodes and flat-damage / per-kill item mods.

Node ids are real PoE2 1.0 ids from the tracked canonical data
(data/game/passive_tree/tree.json, data/game/ascendancies/nodes.json):
  50986 Duelist class start, 3251/3041/4140 main-tree nodes,
  62386 Master at Arms ascendancy start, 37/635 Master at Arms nodes,
  179 Master at Arms off-graph choice option (Bleed Damage).
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pob.importer import PoBImporter

ITEM_TEXT = """
Rarity: RARE
Dread Grip
Riveted Mitts
Unique ID: abc123
Item Level: 80
Quality: 20
LevelReq: 65
Implicits: 1
{enchant}+10% to Fire Resistance
{range:0.5}Adds 6 to 13 Physical Damage to Attacks
Adds 1 to 42 Lightning damage to Attacks
{crafted}Gain 36 Life per enemy killed
+25 to maximum Life
12% increased Attack Speed
Corrupted
"""

BUILD_XML = f"""<PathOfBuilding2>
  <Build level="67" className="Duelist" ascendClassName="Master at Arms" name="Cyclone"/>
  <Skills>
    <SkillSet id="1">
      <Skill enabled="true" label="">
        <Gem nameSpec="Blood of the Arena" level="1" quality="0" enabled="true"/>
      </Skill>
      <Skill enabled="true" source="Tree:30726" label="">
        <Gem nameSpec="Blood of the Arena" level="1" quality="0" enabled="true"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Tree activeSpec="2">
    <Spec treeVersion="1_0" nodes="9999"/>
    <Spec treeVersion="1_0" ascendClassId="1" classId="3"
          nodes="50986,3251,3041,4140,62386,37,635,179"/>
  </Tree>
  <Items>
    <Item id="1">{ITEM_TEXT}</Item>
  </Items>
  <Config activeConfigSet="2">
    <ConfigSet id="1" title="Unused">
      <Input name="questAct 1ClearfellBeira" string="wrong set"/>
    </ConfigSet>
    <ConfigSet id="2" title="Default">
      <Input name="questAct 3Venom CryptsVenom Draught" string="25% increased Stun Threshold"/>
      <Input name="questAct 4Halls Of The DeadNgamahu&apos;s Test" string="+5% to Fire Resistance"/>
      <Input name="enemyIsBoss" boolean="true"/>
      <Placeholder name="enemySpeed" number="700"/>
    </ConfigSet>
  </Config>
</PathOfBuilding2>
"""


def _import(xml: str = BUILD_XML) -> dict:
    return PoBImporter().import_xml_sync(xml)


class TestConfigSets:
    def test_reads_inputs_from_active_config_set(self):
        config = _import()["config"]
        assert config["questAct 3Venom CryptsVenom Draught"] == "25% increased Stun Threshold"
        assert config["questAct 4Halls Of The DeadNgamahu's Test"] == "+5% to Fire Resistance"
        assert config["enemyIsBoss"] == "true"

    def test_ignores_inactive_sets_and_placeholders(self):
        config = _import()["config"]
        assert "questAct 1ClearfellBeira" not in config
        assert "enemySpeed" not in config

    def test_legacy_inputs_directly_under_config(self):
        xml = BUILD_XML.split("<Config")[0] + (
            '<Config><Input name="enemyIsBoss" boolean="true"/></Config></PathOfBuilding2>'
        )
        assert _import(xml)["config"] == {"enemyIsBoss": "true"}


class TestAscendancySplit:
    def test_uses_active_spec(self):
        tree = _import()["tree"]
        assert 9999 not in tree["allocated_nodes"]

    def test_ascendancy_nodes_split_from_main_tree(self):
        tree = _import()["tree"]
        assert tree["allocated_nodes"] == [50986, 3251, 3041, 4140]
        assert tree["ascendancy_nodes"] == [62386, 37, 635, 179]

    def test_point_counts_skip_start_nodes_and_choice_options(self):
        # Mirrors PoB PassiveSpec:CountAllocNodes: class/ascendancy starts
        # and off-graph choice options cost no points.
        tree = _import()["tree"]
        assert tree["total_points"] == 3
        assert tree["ascendancy_points"] == 2
        assert tree["tree_version"] == "1_0"


class TestItemMods:
    def _mods(self) -> list:
        return _import()["items"][0]["mods"]

    def test_keeps_flat_damage_and_per_kill_lines(self):
        mods = self._mods()
        assert "Adds 6 to 13 Physical Damage to Attacks" in mods
        assert "Adds 1 to 42 Lightning damage to Attacks" in mods
        assert "Gain 36 Life per enemy killed" in mods

    def test_mods_are_exactly_the_lines_after_implicits(self):
        assert self._mods() == [
            "+10% to Fire Resistance",
            "Adds 6 to 13 Physical Damage to Attacks",
            "Adds 1 to 42 Lightning damage to Attacks",
            "Gain 36 Life per enemy killed",
            "+25 to maximum Life",
            "12% increased Attack Speed",
        ]

    def test_fallback_without_implicits_line(self):
        importer = PoBImporter()
        text = "Rarity: Rare\nFoo\nBar Gloves\nItem Level: 80\nAdds 9 to 20 Physical Damage\nGain 35 Mana per enemy killed"
        assert importer._extract_mods(text) == [
            "Adds 9 to 20 Physical Damage",
            "Gain 35 Mana per enemy killed",
        ]


class TestSkillSource:
    def test_tree_granted_skill_keeps_source(self):
        skills = _import()["skills"]
        assert [s["source"] for s in skills] == [None, "Tree:30726"]
