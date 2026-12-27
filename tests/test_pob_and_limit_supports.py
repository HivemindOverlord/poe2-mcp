"""Supports whose value PoB's DPS leaves out: more totems at once, and conditional bonuses.

Found on real builds: the search told Dark Effigy players to swap Overabundance (a second
totem) for a few percent, and recommended Execute without naming its condition.
"""

from pathlib import Path

import pytest

from src.optimizer import support_search as ss
from src.optimizer.gear_upgrade import SkillMeasurer, minion_dps_note
from src.optimizer.support_validation import load_rule_data
from src.pob.attribution import TOTEM_NOTE, describe_dps

RECORDS = {
    "A": {"gem_name": "Plain", "tier": 1},
    "B": {"gem_name": "Second Totem", "tier": 1, "effects": {"base_limit_+": 1}},
    "C": {
        "gem_name": "Finisher",
        "tier": 1,
        "effects": {"support_executioner_damage_vs_enemies_on_low_life_+%_final": 40},
    },
    "D": {"gem_name": "Weak", "tier": 1},
}
SKILLS = [{"name": "Zap", "granted_effect": {"effect_id": "Z", "skill_types": ["Spell"]}}]


class FakePoB:
    """Zap in group 1; ``gain`` is each support's DPS factor in PoB."""

    def __init__(self, supports, gain, **info):
        self.supports, self.gain, self.name = list(supports), gain, "Open build"
        self.info = {"skill_name": "Zap", "main_socket_group": 1, **info}

    def ping(self):
        return {"build_name": self.name}

    def get_build(self, format="xml"):
        return {"xml": "|".join(["", *self.supports]) or "|"}

    def load_build(self, xml="", code=None, name=""):
        self.supports, self.name = [s for s in xml.split("|") if s], name
        return {"success": True}

    def get_main_skill(self):
        return self.info

    def get_skills(self):
        gems = [{"name": n, "enabled": True} for n in ["Zap", *self.supports]]
        return {"skillGroups": [{"index": 1, "enabled": True, "gems": gems}]}

    def get_skill_parts(self, group_index=None):
        return {"skills": [{"name": "Zap"}] if group_index == 1 else []}

    def set_displayed_skill(self, group, skill):
        return {"success": True}

    def set_group_supports(self, index, supports):
        self.supports = [s["name"] for s in supports]
        return {"gems": [{"name": s, "valid": True} for s in self.supports]}

    def get_output(self, keys=None):
        dps = 1000.0
        for name in self.supports:
            dps *= self.gain.get(name, 1.0)
        return {"CombinedDPS": dps, "TotalDPS": dps, "TotalEHP": 5000.0}


def search(supports, gain, slots=2, **info):
    client = FakePoB(supports, gain, **info)
    return ss.find_best_supports(
        client,
        rules=type(load_rule_data()).from_records(RECORDS, SKILLS),
        max_supports=slots,
        measurer=SkillMeasurer(client),
    )


def best(report):
    return {s["name"] for s in report["best"]["supports"]}


def test_a_limit_support_pob_does_not_count_is_kept_and_uses_its_slot():
    report = search(["Second Totem", "Weak"], {"Plain": 1.2, "Finisher": 1.1})
    assert report["kept_limit"] == {"Second Totem": ["+1 to the skill's Limit"]}
    assert best(report) == {"Plain"} and report["slots"] == 1
    assert "Second Totem" not in report["dropped"]
    text = ss.format_support_report(report)
    assert "Kept in place, because PoB's DPS leaves out" in text
    assert "Plain (level 1), Second Totem (kept)" in text


def test_a_limit_support_pob_counts_is_compared_like_any_other():
    report = search(["Second Totem", "Weak"], {"Plain": 1.2, "Finisher": 1.3, "Second Totem": 1.1})
    assert report["kept_limit"] == {}
    assert best(report) == {"Plain", "Finisher"} and "Second Totem" in report["dropped"]


def test_a_conditional_support_names_its_condition():
    text = ss.format_support_report(search(["Weak"], {"Finisher": 1.4}))
    assert "- Finisher: only against enemies on Low Life" in text


@pytest.mark.parametrize(
    "info, words",
    [({"used_by_totem": True}, "ONE totem"), ({"minion_name": "Test Wolf"}, "ONE minion")],
)
def test_the_support_report_says_whose_damage_it_is(info, words):
    assert words in ss.format_support_report(search(["Weak"], {"Plain": 1.2}, **info))
    assert words not in ss.format_support_report(search(["Weak"], {"Plain": 1.2}))


def test_totem_note_in_the_other_reports():
    assert minion_dps_note(FakePoB([], {}, used_by_totem=True)) == TOTEM_NOTE
    out = {"CombinedDPS": 5.0, "TotalDPS": 5.0}
    assert TOTEM_NOTE in describe_dps({**out, "UsedByTotem": True})["meaning"]
    assert TOTEM_NOTE not in describe_dps(out)["meaning"]


def test_every_listed_stat_is_in_the_game_data():
    rules = load_rule_data()
    stats = {k for r in rules._unique_supports() for k in (r.get("effects") or {})}
    if not stats:
        pytest.skip("game data not installed")
    assert not (set(ss.CONDITIONS) | set(ss.LIMIT_RAISES)) - stats
    known = ss.all_supports(rules)
    assert known["Overabundance II"].raises_limit == ("+1 to the skill's Limit",)
    assert known["Planned Fuse"].raises_limit == ()  # "base_grenade_limit" is a cap, not a bonus


def test_addon_marks_totem_skills():
    lupa = pytest.importorskip("lupa")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(
        """MCPConfig = { VERSION = "test" } function ConPrintf() end
        SkillType = { SummonsTotem = 25, UsedByTotem = 96 }
        build = { mainSocketGroup = 1, skillsTab = { socketGroupList = { { gemList = {} } } },
          calcsTab = { mainOutput = { CombinedDPS = 5 }, calcsOutput = {}, mainEnv = { player = {
            mainSkill = { skillData = {}, skillTypes = { [96] = true },
              activeEffect = { grantedEffect = { name = "Bolt", id = "Bolt" } } } } } } }"""
    )
    addon = Path(__file__).resolve().parent.parent / "pob_addon/src/Addons/MCPBridge/commands.lua"
    lua.execute(addon.read_text(encoding="utf-8"))
    assert lua.eval("MCPCommands.get_calcs({}).UsedByTotem") is True
    lua.execute("build.calcsTab.mainEnv.player.mainSkill.skillTypes = {}")
    assert lua.eval("MCPCommands.get_calcs({}).UsedByTotem") is None
