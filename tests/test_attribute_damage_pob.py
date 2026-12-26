"""
pob_attribute_damage must compare the same skill, per second, and cover the whole build.

Found by running it on real 1.0 builds in headless PoB: rows were measured on another skill
after a removal shifted PoB's skill groups, supports of skills PoB shows per hit got the
wrong value or even the wrong sign, and auras and curses were never measured.
Runs without PoB (toy build and fake client).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any, Dict, List

import pytest

from src.pob import attribution as at

XML = """<PathOfBuilding2>
<Build level="90" className="Witch" ascendClassName="" mainSocketGroup="1"/>
<Skills activeSkillSet="1"><SkillSet id="1">
<Skill enabled="true"><Gem nameSpec="Curse"/><Gem nameSpec="Maker"/><Gem nameSpec="Speed"/></Skill>
<Skill enabled="true"><Gem nameSpec="Aura"/><Gem nameSpec="Aura Support"/></Skill>
<Skill enabled="true"><Gem nameSpec="Dash"/></Skill>
<Skill enabled="false"><Gem nameSpec="Off Skill"/></Skill>
<Skill enabled="true" source="Item:1:Staff"><Gem nameSpec="Sigil"/></Skill>
</SkillSet></Skills>
<Items activeItemSet="1">
<Item id="1">Rarity: RARE
Old Staff
Staff
</Item>
<Item id="2">Rarity: RARE
Old Wand
Wand
</Item>
<ItemSet id="1"><Slot name="Weapon 1" itemId="2"/><Slot name="Weapon 1 Swap" itemId="1"/></ItemSet>
</Items>
<Tree activeSpec="1"><Spec nodes="1"><Sockets/></Spec></Tree>
<Config activeConfigSet="1"><ConfigSet id="1"/></Config>
</PathOfBuilding2>"""


class FakePoB:
    """Main skill "Nova" exists while Maker is on; PoB shows "Bystander" when it is not
    looking at Nova: always without Maker, and also after the staff's group is gone."""

    def __init__(self, per_hit: bool = False):
        self.per_hit = per_hit
        self.xml, self.name = XML, "Mine"
        self.shown = None

    def ping(self) -> Dict[str, Any]:
        return {"build_name": self.name}

    def get_build(self, fmt: str = "xml") -> Dict[str, Any]:
        return {"xml": self.xml, "name": self.name}

    def load_build(self, xml=None, code=None, name="x") -> Dict[str, Any]:
        self.xml, self.name, self.shown = xml, name, None
        return {"success": True}

    def _parts(self):
        root = ET.fromstring(self.xml)
        gems = {
            g.get("nameSpec")
            for grp in root.iter("Skill")
            if grp.get("enabled") != "false"
            for g in grp.findall("Gem")
            if g.get("enabled") != "false"
        }
        slots = {s.get("name") for s in root.iter("Slot") if s.get("itemId") != "0"}
        return gems, slots

    def _skill(self) -> str:
        gems, slots = self._parts()
        if self.shown:
            return self.shown
        return "Nova" if "Maker" in gems and "Weapon 1 Swap" in slots else "Bystander"

    def get_main_skill(self) -> Dict[str, Any]:
        return {
            "skill_name": self._skill(),
            "main_socket_group": 1,
            "show_average": self.per_hit,
        }

    def get_skill_parts(self, group_index=None) -> Dict[str, Any]:
        gems, slots = self._parts()
        if group_index == 1:
            return {"skills": [{"name": "Bystander"}]}
        if group_index == 2 and "Maker" in gems:
            return {"skills": [{"name": "Other"}, {"name": "Nova"}]}
        raise RuntimeError("no such group")

    def set_displayed_skill(self, group, skill=None) -> None:
        assert (group, skill) == (2, 2)
        self.shown = "Nova"

    def get_passive_tree(self) -> Dict[str, Any]:
        return {"nodes": []}

    def get_output(self, keys=None) -> Dict[str, Any]:
        gems, slots = self._parts()
        if self._skill() == "Bystander":
            hit, speed = 7.0, 1.0
        else:
            hit = 100.0 * (2 if "Aura" in gems else 1) * (1.25 if "Weapon 1 Swap" in slots else 1)
            # "Speed" hits 10% softer but twice as often
            hit, speed = (hit * 0.9, 2.0) if "Speed" in gems else (hit, 1.0)
        return {
            "CombinedDPS": hit if self.per_hit else hit * speed,
            "TotalDPS": hit * speed,
            "AverageHit": hit,
            "AverageDamage": hit,
            "Speed": speed,
            "TotalEHP": 1000.0,
        }


def _run(per_hit: bool = False) -> Dict[str, Any]:
    return at.run_attribution(FakePoB(per_hit), measurer=None)


def _row(report: Dict[str, Any], label: str) -> Dict[str, Any]:
    rows: List[Dict] = [r for r in report["variants"] if label in r["label"]]
    assert len(rows) == 1, f"{label}: {[r['label'] for r in report['variants']]}"
    return rows[0]


def test_main_skill_is_found_again_after_groups_shift():
    """Without the swap staff PoB shows Bystander (7 DPS); Nova only lost the staff's 20%."""
    row = _row(_run(), "Old Staff")
    assert row["loss_pct"]["CombinedDPS"] == pytest.approx(20.0)
    assert not any("no longer has the main skill" in n for n in row["notes"])


def test_lost_main_skill_counts_as_no_damage():
    row = _row(_run(), "Maker")
    assert row["loss_pct"]["CombinedDPS"] == 100.0
    assert row["loss_pct"]["TotalEHP"] == 0.0  # EHP is still measured
    assert any("no longer has the main skill" in n for n in row["notes"])


def test_auras_and_curses_are_measured_as_groups():
    report = _run()
    row = _row(report, "Aura")
    assert row["kind"] == "skill" and row["loss_pct"]["CombinedDPS"] == 50.0
    assert "Aura Support" in row["notes"][0]
    labels = [r["label"] for r in report["variants"] if r["kind"] == "skill"]
    assert labels == ["Aura", "Dash"]  # not the disabled, granted or main group


def test_skills_without_effect_are_listed_on_one_line():
    text = at.format_report(_run())
    assert "| skill | Aura |" in text and "| skill | Dash |" not in text
    assert "no measurable effect" in text and "Dash." in text


def test_per_hit_skill_is_ranked_per_second():
    """Speed lowers the hit by 10% and doubles the rate: worth 44%, not "costs you DPS"."""
    report = _run(per_hit=True)
    row = _row(report, "Speed")
    assert row["loss_pct"]["CombinedDPS"] == pytest.approx(44.44)
    assert not any("costs you DPS" in n for n in row["notes"])
    assert report["baseline"]["CombinedDPS"] == pytest.approx(450.0)
    assert report["dps_meaning"]["kind"] == "dps"
    assert "turned into damage per second" in at.format_report(report)


def test_other_weapon_set_note_matches_the_number():
    row = _row(_run(), "Old Staff")
    assert "0 DPS is expected" not in row["notes"][0]
    assert "still affects the main skill (see the skill it grants)" in row["notes"][0]


def test_no_damage_skill_says_what_to_do():
    assert "Select a damage skill" in at.describe_dps({"CombinedDPS": 0})["meaning"]
