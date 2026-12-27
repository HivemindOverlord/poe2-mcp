"""Swaps that remove the only thing that creates a state PoB keeps counting."""

import re
from typing import Any, Dict, List

import pytest

from src.optimizer import gear_upgrade, support_search
from src.pob import lost_sources

SCEPTRE = "Rarity: RARE\nOld Sceptre\nOmen Sceptre\nImplicits: 1\nGrants Skill: Level 18 Malice"
PLAIN = "Rarity: UNIQUE\nNew Sceptre\nShrine Sceptre\n+30 to Spirit"


def build(gems: List[str] = (), item: str = "", nodes: str = "", **settings: Any) -> str:
    inputs = "".join(
        (
            f'<Input name="{name}" boolean="true"/>'
            if value is True
            else f'<Input name="{name}" number="{value}"/>'
        )
        for name, value in settings.items()
    )
    skill = "".join(f'<Gem nameSpec="{gem}" enabled="true"/>' for gem in gems)
    return (
        f'<PathOfBuilding2><Build level="90"/><Skills><SkillSet><Skill enabled="true">{skill}'
        f'</Skill></SkillSet></Skills><Items><Item id="1">{item}</Item><ItemSet>'
        f'<Slot name="Weapon 2" itemId="{1 if item else 0}"/></ItemSet></Items>'
        f'<Tree activeSpec="1"><Spec nodes="{nodes}"/></Tree>'
        f"<Config>{inputs}</Config></PathOfBuilding2>"
    )


@pytest.mark.parametrize(
    "line, state",
    [
        ("Gain 1 Rage on Melee Hit", "Rage"),
        ("Grants up to your maximum Rage on use", "Rage"),
        ("Grants a Frenzy Charge on use", "Frenzy Charges"),
        ("Gain an Endurance Charge when you Heavy Stun a Rare Enemy", "Endurance Charges"),
        ("Gain Arcane Surge when you use a Mana Flask", "Arcane Surge"),
        ("Supported Skills inflict Exposure for 8 seconds on Shocking a target", "Exposure"),
        ("Enemies in your Presence have Exposure", "Exposure"),
        ("Minions have 10% chance to inflict Withered on Hit", "Withered"),
        ("Parrying applies 10 Stacks of Critical Weakness", "Critical Weakness"),
    ],
)
def test_game_text_that_creates_a_state(line, state):
    assert lost_sources._created_by_text(line) == {state}


@pytest.mark.parametrize(
    "line",
    [
        "+4 to Maximum Rage",
        "Every 5 Rage also grants 2% increased Physical Damage",
        "Supported Skills spend 10 Rage if possible to deal 35% more Damage",
        "50% chance when you gain a Power Charge to gain an additional Power Charge",
        "Supported Skills cannot generate Frenzy Charges",
        "22% increased Withered Magnitude",
        "Withered you inflict has infinite Duration",
        "30% increased chance to inflict Ailments against Enemies with Exposure",
        "20% increased Spell Damage while you have Arcane Surge",
    ],
)
def test_game_text_that_only_uses_a_state(line):
    assert lost_sources._created_by_text(line) == set()


def test_a_support_is_the_source_only_while_nothing_else_is():
    ticked = {"multiplierWitheredStackCount": 10}
    before = build(["Dark Consequences", "Withering Touch"], **ticked)
    after = build(["Dark Consequences"], **ticked)
    assert lost_sources.lost(before, after) == {"Withered": ["Withering Touch"]}
    both = ["Dark Consequences", "Withering Presence"]
    assert (
        lost_sources.lost(build(both + ["Withering Touch"], **ticked), build(both, **ticked)) == {}
    )
    # PoB does not count it: nothing to correct.
    assert lost_sources.lost(build(["Withering Touch"]), build()) == {}


def test_a_skill_granted_by_the_item_goes_with_the_item():
    ticked = {"conditionEnemyCriticalWeakness": True, "enemyCriticalWeaknessStacks": 10}
    before, after = build(item=SCEPTRE, **ticked), build(item=PLAIN, **ticked)
    assert lost_sources.lost(before, after) == {"Critical Weakness": ["Old Sceptre"]}
    assert "CriticalWeakness" not in lost_sources.without(after, ["Critical Weakness"])


def test_wither_away_keeps_one_stack_of_ten():
    node = next(
        node_id for node_id, (name, _) in lost_sources._by_node().items() if name == "Wither Away"
    )
    after = build(nodes=node, multiplierWitheredStackCount=10)
    before = build(["Withering Touch"], nodes=node, multiplierWitheredStackCount=10)
    assert lost_sources.lost(before, after) == {"Withered": ["Withering Touch"]}
    assert re.search(r'StackCount" number="1"', lost_sources.without(after, ["Withered"]))


class FakePoB:
    """Counts Withered stacks whenever the setting is there, like PoB does."""

    GAIN = {"Withering Touch": 1.0, "Strong": 1.5, "Good": 1.4}

    def __init__(self):
        self.gems, self.stacks, self.name = ["Withering Touch"], 10, "x"

    def ping(self) -> Dict:
        return {"build_name": self.name}

    def get_build(self, fmt="xml") -> Dict:
        ticked = {"multiplierWitheredStackCount": self.stacks} if self.stacks else {}
        return {"xml": build(["Frostbolt", *self.gems], **ticked)}

    def load_build(self, xml=None, code=None, name=""):
        self.name = name
        self.gems = re.findall(r'nameSpec="([^"]+)"', xml)[1:]
        self.stacks = 10 if "multiplierWithered" in xml else 0
        return {"success": True}

    def get_main_skill(self) -> Dict:
        return {"skill_name": "Frostbolt", "main_socket_group": 1}

    def get_skills(self) -> Dict:
        names = ["Frostbolt", *self.gems]
        return {"skillGroups": [{"index": 1, "gems": [{"name": n} for n in names]}]}

    def get_skill_parts(self, group=None) -> Dict:
        return {"skills": [{"name": "Frostbolt"}]}

    def set_displayed_skill(self, *_a, **_k) -> Dict:
        return {"success": True}

    def set_group_supports(self, index, supports) -> Dict:
        self.gems = [s["name"] for s in supports]
        return {"success": True, "gems": [{"name": n, "valid": True} for n in self.gems]}

    def get_output(self, keys=None) -> Dict:
        dps = 1000.0 * (1 + 0.07 * self.stacks)
        for gem in self.gems:
            dps *= self.GAIN[gem]
        return {"CombinedDPS": dps, "TotalEHP": 5000.0}


def search(slots: int) -> Dict:
    records = {
        f"Support{n}": {"gem_name": n, "max_level": 1, "gem_family": [n]} for n in FakePoB.GAIN
    }
    rules = support_search.SupportRuleData.from_records(records, [])
    return support_search.find_best_supports(FakePoB(), rules=rules, max_supports=slots)


def test_the_support_search_keeps_the_source_when_that_is_really_better():
    report = search(2)
    names = [s["name"] for s in report["best"]["supports"]]
    assert sorted(names) == ["Strong", "Withering Touch"]  # 2,550; PoB claims 3,570 without it
    assert report["source"]["real_dps"] == 2100
    text = support_search.format_support_report(report)
    assert "**Kept: Withering Touch (Withered).**" in text
    assert "3,570 DPS, but only 2,100 DPS" in text


def test_the_support_search_gives_the_honest_number_when_dropping_is_better():
    FakePoB.GAIN["Strong"] = 4.0
    try:
        text = support_search.format_support_report(search(1))
    finally:
        FakePoB.GAIN["Strong"] = 1.5
    assert "This set removes Withering Touch (Withered)" in text
    assert "Without that state the set has 4,000 DPS (+135.3%)" in text


def gear_report(dps: int, real: int) -> str:
    row = {"name": "New Sceptre", "base": "", "dps": dps, "dps_change_pct": 0.0, "ehp": 1}
    row.update(valid=True, reject="", text=PLAIN)
    return gear_upgrade.format_gear_report(
        {
            "slot": "Weapon 2",
            "mode": "unique",
            "base": {"dps": 1000, "ehp": 1},
            "candidates": [row],
            "lost_sources": {
                "New Sceptre": {"lost": {"Critical Weakness": ["Old Sceptre"]}, "dps": real}
            },
        }
    )


def test_the_gear_search_says_when_the_winner_is_no_upgrade():
    text = gear_report(1177, 995)
    assert "replaces Old Sceptre (Critical Weakness): +17.7% becomes -0.5% (995 DPS)" in text
    assert "New Sceptre only looks better" in text
    assert "only looks better" not in gear_report(1177, 1100)
    assert "Lost sources" not in gear_report(1177, 1175)  # makes no difference
