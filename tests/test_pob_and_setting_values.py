"""The "neutral config" number and what each PoB setting is worth."""

import xml.etree.ElementTree as ET

import pytest

from src.pob import attribution
from src.pob.attribution import FAVOURABLE_CONFIG


def config(*ticked: str, **numbers: int) -> str:
    inputs = "".join(f'<Input name="{name}" boolean="true"/>' for name in ticked)
    inputs += "".join(f'<Input name="{name}" number="{n}"/>' for name, n in numbers.items())
    return f"<PathOfBuilding2><Config>{inputs}</Config></PathOfBuilding2>"


@pytest.mark.parametrize(
    "name",
    [
        "conditionEnemyChilled",
        "multiplierRage",
        "buffArcaneSurge",
        "useFrenzyCharges",
        "overridePowerCharges",
        "minionsUsePowerCharges",
        "bannerPlanted",
        "bannerValour",
        "windDancerStacks",
        "enemyCriticalWeaknessStacks",
    ],
)
def test_neutral_config_leaves_out_everything_a_player_has_to_keep_up(name):
    assert FAVOURABLE_CONFIG.match(name)


@pytest.mark.parametrize("name", ["enemyIsBoss", "DisableEHPGainOnBlock", "questAct 1Beira"])
def test_neutral_config_keeps_the_rest(name):
    assert not FAVOURABLE_CONFIG.match(name)


def test_a_setting_goes_together_with_the_one_it_needs():
    found = attribution._setting_variants(
        ["bannerPlanted", "bannerValour", "conditionMoving"], {"bannerPlanted": "Is Banner Planted"}
    )
    assert [v.label for v in found] == ["Is Banner Planted", "condition Moving"]
    root = ET.fromstring(config("bannerPlanted", "conditionMoving", bannerValour=50))
    found[0].edit(root)
    assert [i.get("name") for i in root.iter("Input")] == ["conditionMoving"]


def test_labels_are_pobs_own_without_colours():
    class PoB:
        def list_config_options(self, limit):
            return {"options": [{"var": "a", "label": "Is the enemy ^x3F6DB3Chilled^7?"}]}

    assert attribution.setting_labels(PoB()) == {"a": "Is the enemy Chilled"}
    assert attribution.setting_labels(object()) == {}


def test_how_likely_a_recent_crit_is():
    note = attribution.crit_recently_note
    assert "about 38% of the time" in note({"CritChance": 7.0, "Speed": 1.62})  # a real Firestorm
    assert "about 100%" in note({"CritChance": 100, "Speed": 2})
    assert "0% critical hit chance" in note({"CritChance": 0, "Speed": 2})
    assert note({"CritChance": 5, "Speed": 0}) == ""


def test_the_report_lists_settings_apart_from_the_parts():
    def row(kind, label, dps, **more):
        return {
            "kind": kind,
            "label": label,
            "values": {},
            "loss_pct": {"CombinedDPS": dps},
            **more,
        }

    text = attribution.format_report(
        {
            "baseline": {"CombinedDPS": 100},
            "variants": [
                row("setting", "Is Banner Planted", 30.0, notes=["Needs Glory."]),
                row("setting", "Is the enemy Bleeding", 0.0),
                row("gem", "Some Support", 10.0),
            ],
        }
    )
    settings, parts = text.split("## Each part")
    assert "| Is Banner Planted | -30.0% | n/a | Needs Glory. |" in settings
    assert "No measurable effect: Is the enemy Bleeding." in settings
    assert "Some Support" in parts and "Banner" not in parts


def test_the_short_note_names_what_has_to_be_kept_up():
    text = attribution.upkeep_note(config("useFrenzyCharges", "bannerPlanted", multiplierRage=30))
    assert "Frenzy Charges, a planted banner, Rage" in text
    assert attribution.upkeep_note(config("conditionCritRecently", multiplierRage=0)) == ""
    assert attribution.upkeep_note("not xml") == ""
