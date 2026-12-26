"""Uniques in PoB 0.26+ format, the Spirit rule and the "PoB stopped" check of the gear search."""

import pytest

from src.optimizer import gear_upgrade as gu
from src.optimizer.unique_variants import variant_choices

GROUPED = """
Test Egg
{version:1}Old Amulet
{version:2}Gold Amulet
Version: Pre 1.0.0
Version: Current
Selected Variant Group: 1=2
Variant: Incubating
Variant: Fire
Variant: Cold
League: Somewhere
Implicits: 3
{version:1}10% increased Rarity of Items found
{version:2}{tags:drop}(12-20)% increased Rarity of Items found
Grants Skill: Level (1-20) Shred
{version:2}{variant:2}{group:1}{tags:fire}+(1-2) to Level of all Fire Spell Skills
{version:2}{variant:3}{group:1}+(1-2) to Level of all Cold Spell Skills
{version:2}{variant:1}{group:1}Incubating a new Modifier on drop
{version:1}+5 to all Attributes
+(10-20) to all Attributes
"""


def parse(*blocks):
    return gu.parse_uniques("".join(f"[[{block}]]," for block in blocks))


def lines_of(text):
    return {label: lines for label, lines in variant_choices(text.strip().splitlines())}


def test_each_variant_is_its_own_candidate_with_only_its_bonus():
    uniques = parse(GROUPED)
    assert [u["variant"] for u in uniques] == ["Fire", "Incubating", "Cold"]
    fire = uniques[0]
    assert fire["name"] == "Test Egg"
    assert fire["base"] == "Gold Amulet"
    assert fire["explicits"] == [
        "{tags:fire}+(1-2) to Level of all Fire Spell Skills",
        "+(10-20) to all Attributes",
    ]


def test_no_selection_tag_or_header_reaches_pob():
    for unique in parse(GROUPED):
        text = gu.unique_item_text(unique)
        for part in ("{version:", "{variant:", "{group:", "Version:", "Variant", "{implicit}"):
            assert part not in text


def test_granted_skill_is_an_implicit_after_the_count():
    lines = gu.unique_item_text(parse(GROUPED)[0]).splitlines()
    count = lines.index("Implicits: 2")
    assert [line.split("}")[-1] for line in lines[count + 1 : count + 3]] == [
        gu.ranged("(12-20)% increased Rarity of Items found").split("}")[-1],
        gu.ranged("Grants Skill: Level (1-20) Shred").split("}")[-1],
    ]


def test_patch_history_is_not_a_choice():
    text = "Ring\nGold Ring\nVariant: Pre 0.2.0\nVariant: Current\n{variant:1}old\n{variant:2}now"
    assert lines_of(text) == {"": ["Ring", "Gold Ring", "now"]}
    text = (
        "Crown\nCap\nVariant: Pre 0.4.0\nVariant: Gear\nVariant: Gems\n{variant:2}a\n{variant:3}b"
    )
    assert lines_of(text) == {"Gear": ["Crown", "Cap", "a"], "Gems": ["Crown", "Cap", "b"]}


def test_several_variants_at_once_keep_pobs_default_mix():
    text = (
        "Belt\nSash\nVariant: A\nVariant: B\nVariant: C\nHas Alt Variant: true\n"
        "Selected Variant: 1\nSelected Alt Variant: 3\n{variant:1}a\n{variant:2}b\n{variant:3}c"
    )
    assert lines_of(text) == {"": ["Belt", "Sash", "a", "c"]}


def test_two_groups_change_one_at_a_time_and_never_repeat_a_variant():
    text = (
        "Staff\nPole\nVariant: A\nVariant: B\nVariant: C\n"
        "{variant:1}{group:1,2}a\n{variant:2}{group:1,2}b\n{variant:3}{group:2}c"
    )
    assert lines_of(text) == {
        "A + B": ["Staff", "Pole", "a", "b"],
        "A + C": ["Staff", "Pole", "a", "c"],
    }


# ---------------------------------------------------------------------------
# Spirit
# ---------------------------------------------------------------------------

FREE_QUEST = "questAct 1FreythornKing In The Mists"


def outputs(spirit, **more):
    return {"CombinedDPS": 100.0, "TotalEHP": 1000.0, "SpiritUnreserved": spirit, **more}


@pytest.mark.parametrize(
    "before, after, quest, fits",
    [
        (10, 0, 0, True),
        (10, -20, 0, False),  # the new item cost the Spirit a buff needs
        (-40, -40, 0, True),  # already over in PoB: not this item's fault
        (-40, -60, 0, False),
        (-80, -95, 100, True),  # covered by quest Spirit PoB left out
        (-80, -110, 100, False),
    ],
)
def test_item_must_leave_enough_spirit(before, after, quest, fits):
    base = outputs(before, QuestSpirit=quest)
    assert (gu.reject_reason(outputs(after), base) == "") is fits
    assert (gu.violation(outputs(after), base) == 0) is fits


def test_quest_spirit_counts_only_unticked_quests_of_the_active_config():
    def config(value):
        return (
            '<PathOfBuilding><Config activeConfigSet="1"><ConfigSet id="1">'
            f'<Input name="{FREE_QUEST}" boolean="{value}"/></ConfigSet></Config></PathOfBuilding>'
        )

    assert gu.quest_spirit(config("false")) == 30
    assert gu.quest_spirit(config("true")) == 0
    assert gu.quest_spirit("<PathOfBuilding/>") == 0
    assert gu.quest_spirit("not xml") == 0


# ---------------------------------------------------------------------------
# PoB stops calculating
# ---------------------------------------------------------------------------

BUILD = (
    '<PathOfBuilding><Items activeItemSet="1"><Item id="1">Rarity: RARE\nOld\nGold Ring\n</Item>'
    '<ItemSet id="1"><Slot name="Ring 1" itemId="1"/></ItemSet></Items></PathOfBuilding>'
)


class Measurer:
    """Answers 0 for every build once it has been given the item called ``breaker``."""

    def __init__(self, breaker):
        self.breaker = breaker
        self.broken = False

    def measure(self, xml):
        self.broken = self.broken or self.breaker in xml
        return {"CombinedDPS": 0 if self.broken or "No Damage" in xml else 100}


def item(name):
    return f"Rarity: UNIQUE\n{name}\nGold Ring\nImplicits: 0\n"


def test_search_stops_when_an_item_broke_pob():
    run = gu._Runner(Measurer("Bad Egg"), BUILD, "Ring 1")
    for name in ("Fine Loop", "Bad Egg", "Never Read"):
        run.item(item(name))
    with pytest.raises(gu.GearSearchError, match="Bad Egg, Gold Ring"):
        run.check_alive(BUILD)


def test_item_that_only_removes_the_damage_is_not_an_error():
    run = gu._Runner(Measurer("nothing"), BUILD, "Ring 1")
    run.item(item("No Damage"))
    run.check_alive(BUILD)


def test_variants_with_the_same_result_share_a_row():
    def row(name, dps):
        return {"name": name, "dps": dps, "ehp": 5, "reject": ""}

    rows = gu._merge_equal([row("Robe (A)", 9), row("Robe (B)", 9), row("Robe (C)", 7)])
    assert [r["name"] for r in rows] == ["Robe (A) [same result: 1 more]", "Robe (C)"]
