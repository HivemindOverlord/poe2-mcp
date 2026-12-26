"""
import_pob keeps PoB's own results; export_pob round-trips import_pob output;
validate_build_constraints and reconcile_defensive_stats read those results.

Evidence (2026-12-15 sweep of live 1.0 builds): import_pob discarded every
<PlayerStat>, the main skill and jewel placement; export_pob crashed on
import_pob output ("cannot serialize None") and, once patched, lost every tree
node and item; the validator flagged Spirit CRITICAL when only quest Spirit was
unconfigured; reconcile compared physical EHP to PoB's composite TotalEHP and
folded evasion/block into max hit.

Fixture: tests/fixtures/pob/synthetic_1_0_build.xml — hand-written, no real
character. Node ids are real 1.0 ids (50986 Duelist start, 45918 Mind Over
Matter, 11184 jewel socket, 62386/37/635 Master at Arms).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.calculator.reconcile_poe_ninja import (  # noqa: E402
    defence_modifiers,
    hit_pool,
    max_hit_taken,
    reconcile_pob_stats,
)
from src.pob.importer import POB_STATS_SOURCE, PoBImporter  # noqa: E402
from src.pob.xml_generator import PoBXMLGenerator  # noqa: E402

FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "pob" / "synthetic_1_0_build.xml"


@pytest.fixture(scope="module")
def build():
    return PoBImporter().import_xml_sync(FIXTURE.read_text(encoding="utf-8"))


def _item(build, item_id):
    return next(i for i in build["items"] if i["id"] == item_id)


# ---------------------------------------------------------------------------
# import_pob: PoB stats, main skill, placement, keystones, quest warning
# ---------------------------------------------------------------------------


def test_player_stats_kept_with_source_label(build):
    stats = build["stats"]
    assert stats["source"] == POB_STATS_SOURCE
    player = stats["player"]
    assert player["CombinedDPS"] == 123456.5
    assert player["TotalEHP"] == 25000.25
    assert player["Life"] == 3000
    # Non-finite values stay strings so the output is valid JSON
    assert player["ChaosMaximumHitTaken"] == "inf"
    assert stats["minion"]["CombinedDPS"] == 1500


def test_stats_note_when_file_has_none():
    xml = '<PathOfBuilding2><Build className="Duelist" level="1"/></PathOfBuilding2>'
    data = PoBImporter().import_xml_sync(xml)
    assert data["stats"]["player"] == {}
    assert data["stats"]["source"] is None
    assert any("No PoB-calculated stats" in w for w in data["warnings"])


def test_main_socket_group_and_main_skill(build):
    assert build["main_socket_group"] == 2
    groups = build["skills"]
    assert [g["is_main"] for g in groups] == [False, True]
    assert groups[1]["main_active_skill"] == 1
    assert groups[0]["main_active_skill"] is None  # PoB's "nil"
    assert build["main_skill"] == {
        "socket_group": 2,
        "active_skill": "Guillotine",
        "supports": ["Deep Cuts II"],  # Heft is disabled
        "slot": None,
        "source": None,
    }
    assert groups[1]["gems"][1]["is_support"] is True
    assert groups[1]["gems"][1]["gem_id"] == "Metadata/Items/Gems/SupportGemDeepCutsTwo"


def test_item_slots_swap_weapons_and_jewel_sockets(build):
    assert _item(build, "2")["slot"] == "Weapon 1"
    assert _item(build, "2")["weapon_set"] == 1
    assert _item(build, "3")["slot"] == "Weapon 1 Swap"
    assert _item(build, "3")["weapon_set"] == 2
    jewel = _item(build, "1")
    assert jewel["slot"] == "Jewel 11184"
    assert jewel["socket_node_id"] == 11184
    assert jewel["equipped"] is True
    assert _item(build, "5")["slot_active"] is True
    spare = _item(build, "6")
    assert spare["slot"] is None and spare["equipped"] is False
    assert build["active_weapon_set"] == 1


def test_weapon_set_three_slot():
    assert PoBImporter._weapon_set_for_slot("Weapon 2 Set 3") == 3
    assert PoBImporter._weapon_set_for_slot("Weapon 2 Swap") == 2
    assert PoBImporter._weapon_set_for_slot("Helmet") is None


def test_keystones_from_tree_and_items(build):
    keystones = build["keystones"]
    assert keystones["from_tree"] == ["Mind Over Matter"]
    assert keystones["from_items"] == [
        {
            "keystone": "Resolute Technique",
            "item_id": "1",
            "item_name": "Test Keystone Jewel",
            "slot": "Jewel 11184",
        }
    ]
    assert keystones["all"] == ["Mind Over Matter", "Resolute Technique"]


def test_tree_keeps_weapon_sets_and_overrides(build):
    tree = build["tree"]
    assert tree["ascendancy_nodes"] == [62386, 37, 635]
    assert tree["weapon_set_nodes"] == {"1": [3251], "2": [3041]}
    assert tree["jewel_sockets"] == {"11184": 1}
    assert tree["attribute_overrides"] == {"str": [3251, 3041], "dex": [4140]}
    assert tree["variant_overrides"] == [{"node_id": 635, "effect_id": 49529}]


def test_quest_rewards_off_warns(build):
    quests = build["quest_rewards"]
    assert len(quests["off"]) == 9
    assert quests["missing_bonus"]["spirit"] == 100
    assert quests["missing_bonus"]["fire_res"] == 10
    assert quests["missing_bonus"]["life"] == 20
    assert any("quest reward" in w for w in build["warnings"])


def test_quest_rewards_default_on_no_warning():
    """An absent quest input is PoB's default (on): no warning."""
    xml = (
        '<PathOfBuilding2><Build className="Duelist" level="1">'
        '<PlayerStat stat="Life" value="100"/></Build>'
        '<Config><Input name="questAct 1ClearfellBeira" boolean="true"/></Config>'
        "</PathOfBuilding2>"
    )
    data = PoBImporter().import_xml_sync(xml)
    assert data["quest_rewards"]["off"] == []
    assert not any("quest" in w for w in data["warnings"])


# ---------------------------------------------------------------------------
# export_pob round trip
# ---------------------------------------------------------------------------


def _roundtrip(build):
    code = PoBXMLGenerator().generate_pob_code(build)
    return PoBImporter().import_build_sync(code)


def test_export_roundtrip_tree_and_identity(build):
    again = _roundtrip(build)
    assert again["class"] == "Duelist"
    assert again["ascendancy"] == "Master at Arms"
    assert again["level"] == 90
    for key in (
        "allocated_nodes",
        "ascendancy_nodes",
        "weapon_set_nodes",
        "jewel_sockets",
        "attribute_overrides",
        "variant_overrides",
    ):
        assert again["tree"][key] == build["tree"][key], key


def test_export_roundtrip_items_and_slots(build):
    again = _roundtrip(build)

    def shape(data):
        return [
            (i["id"], i["slot"], i["name"], i["mods"], i.get("mod_ranges"), i.get("slot_active"))
            for i in data["items"]
        ]

    assert shape(again) == shape(build)
    assert _item(again, "2")["pob_attributes"] == {"variant": "2"}
    assert again["active_weapon_set"] == 1


def test_export_roundtrip_skills_config_main(build):
    again = _roundtrip(build)
    assert again["main_socket_group"] == 2
    assert again["main_skill"] == build["main_skill"]

    def gems(data):
        return [
            (g["slot"], g["source"], g["main_active_skill"], g["include_in_full_dps"], g["gems"])
            for g in data["skills"]
        ]

    assert gems(again) == gems(build)
    # PoB's own boss setting survives; no Pinnacle default is injected
    assert again["config"] == build["config"]
    assert again["quest_rewards"] == build["quest_rewards"]
    assert again["notes"] == "synthetic notes"


def test_export_keeps_empty_pob_notes(build):
    """A PoB build without notes must not gain generated notes on export."""
    blank = {**build, "notes": "\n\t\t\n\t"}
    again = _roundtrip(blank)
    assert again["notes"].strip() == ""


def test_export_writes_typed_config_inputs(build):
    xml = PoBXMLGenerator().generate(build)
    assert '<Input name="multiplierRage" number="30"' in xml
    assert '<Input name="conditionEnemyBleeding" boolean="true"' in xml
    assert '<Input name="enemyIsBoss" string="Boss"' in xml


@pytest.mark.asyncio
async def test_export_pob_handler_accepts_import_output(build):
    from src.pob.exporter import PoBExporter

    code = await PoBExporter().export_build(build)
    assert PoBImporter().import_build_sync(code)["tree"]["allocated_nodes"]


# ---------------------------------------------------------------------------
# validate_build_constraints on import_pob output
# ---------------------------------------------------------------------------


async def _validate(build, **extra):
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP.__new__(PoE2BuildOptimizerMCP)
    result = await server._handle_validate_build_constraints({"character_data": build, **extra})
    return result[0].text


@pytest.mark.asyncio
async def test_validator_reads_pob_stats_and_warns_on_quest_spirit(build):
    text = await _validate(build)
    assert "Path of Building's own stats" in text
    assert "Spirit overflow of 40 in PoB (100 reserved > 60)" in text
    assert "X CRITICAL" not in text  # 100 quest Spirit covers it
    # Fire 70% + the 10% quest reward the config leaves out would cap it
    assert "Fire Res is 70% in PoB" in text
    assert "Skipped" not in text
    assert "Chaos 'inf'" not in text


@pytest.mark.asyncio
async def test_validator_quests_completed_true_applies_bonus(build):
    text = await _validate(build, quests_completed=True)
    assert "All 5 checks that ran passed" in text
    assert "Assumptions applied" in text


@pytest.mark.asyncio
async def test_validator_quests_completed_false_uses_pobs_numbers(build):
    text = await _validate(build, quests_completed=False)
    # Not CRITICAL: real characters keep more buffs socketed than they switch on
    assert "X CRITICAL" not in text
    assert "Spirit overflow in PoB: 100 reserved > 60 available" in text
    assert "Fire Res is below cap (75%): 70%" in text


@pytest.mark.asyncio
async def test_validator_nothing_validated():
    text = await _validate({"level": 50})
    assert "Nothing validated" in text
    assert "satisfied" not in text
    assert "passed" not in text


# ---------------------------------------------------------------------------
# reconcile_defensive_stats: max hit like PoB (no avoidance), MoM
# ---------------------------------------------------------------------------


def test_max_hit_elemental_and_chaos_pools():
    assert max_hit_taken(4000, 75) == 16000
    assert hit_pool(3000, 1000) == 4000
    assert hit_pool(3000, 1000, chaos=True) == 3500  # chaos removes ES at 2x


def test_max_hit_physical_armour_quadratic():
    # RAW * 10*RAW/(A + 10*RAW) = pool  ->  RAW = 7422 for pool 6700, armour 8000
    assert max_hit_taken(6700, 0, 8000) == 7422
    # Huge armour is clamped at the 90% physical reduction cap
    assert max_hit_taken(1000, 0, 10_000_000) == 10000


def test_mind_over_matter_pool():
    assert hit_pool(3000, 0, mana=1000, mom_percent=100) == 4000
    # 40%: mana 1000 protects 1500 life -> 1500 + 1500/0.6
    assert hit_pool(3000, 0, mana=1000, mom_percent=40) == pytest.approx(4000)


def test_reconcile_pob_stats_like_for_like(build):
    # The fixture's max hits were written for an enemy without penetration
    report = reconcile_pob_stats(
        build["stats"]["player"],
        mom_percent=100,
        modifiers=defence_modifiers([], {"enemyIsBoss": "None"}),
    )
    by_stat = {d.stat: d for d in report.deltas}
    assert by_stat["fire_max_hit"].our_value == 16666
    assert by_stat["cold_max_hit"].our_value == 20000
    assert by_stat["physical_max_hit"].within_tolerance
    assert "chaos_max_hit" in report.skipped  # PoB reports "inf"
    assert "effective_hp" not in by_stat
    assert any("TotalEHP" in n for n in report.notes)
    assert report.all_within_tolerance


@pytest.mark.asyncio
async def test_reconcile_handler_reads_import_output(build):
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP.__new__(PoE2BuildOptimizerMCP)
    server.passive_tree_resolver = None
    build = {**build, "config": {**build["config"], "enemyIsBoss": "None"}}
    text = (await server._handle_reconcile_defensive_stats({"pob_build": build}))[0].text
    assert "100% of damage taken from Mana before Life" in text  # taken from the tree keystone
    assert "All compared max hits within tolerance" in text
    # Without MoM the pool drops by the 1000 mana and fire misses tolerance
    text = (
        await server._handle_reconcile_defensive_stats(
            {"pob_build": build, "mind_over_matter_percent": 0}
        )
    )[0].text
    assert "OUTSIDE tolerance" in text


def test_reconcile_uses_es_recovery_cap():
    """PoB adds EnergyShieldRecoveryCap (not EnergyShield) to the hit pool."""
    player = {
        "LifeRecoverable": 1000,
        "EnergyShield": 3000,
        "EnergyShieldRecoveryCap": 2000,
        "FireResist": 75,
        "FireMaximumHitTaken": 12000,
    }
    report = reconcile_pob_stats(player, modifiers=defence_modifiers([], {"enemyIsBoss": "None"}))
    fire = next(d for d in report.deltas if d.stat == "fire_max_hit")
    assert fire.our_value == 12000
