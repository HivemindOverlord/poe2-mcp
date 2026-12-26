"""validate_build_constraints must not call characters the game allows illegal.

Among 80 real 1.0 characters it reported 19 as CRITICAL "Spirit overflow" (they
have more buffs socketed than switched on, and PoB counts them all) and one as
below the resistance cap while at its own lowered maximum. All builds here are
invented; the private real ones are only read by the local test at the end.
"""

import re
from pathlib import Path

import pytest

from src.calculator.v2_spell_db import _load_v2_skills
from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob.importer import PoBImporter
from src.pob.spirit_usage import PAID_WITH_LIFE, _constants, spirit_skills

CODES_FILE = (
    Path(__file__).parents[1]
    / "docs"
    / "PoE2LaunchConquerorsOfWraeclastListOfImportCodesForPoB.txt"
)


def gem(name, skill_id, level=20, **extra):
    return {"name": name, "skill_id": skill_id, "level": level, "enabled": True, **extra}


def group(*gems, **extra):
    return {"enabled": True, "in_active_skill_set": True, "gems": list(gems), **extra}


ARCHMAGE = gem("Archmage", "ArchmagePlayer")
HERALD = gem("Herald of Ash", "HeraldOfAshPlayer")
BLASPHEMY = gem("Blasphemy", "BlasphemyPlayer")


def build(reserved=130, spirit=65, skills=(), missing_spirit=0, **player):
    stats = {"Spirit": spirit, "SpiritUnreserved": spirit - reserved, **player}
    return {
        "level": 90,
        "stats": {"player": stats},
        "skills": list(skills),
        "quest_rewards": {"missing_bonus": {"spirit": missing_spirit} if missing_spirit else {}},
    }


async def validate(data, **extra):
    server = PoE2BuildOptimizerMCP.__new__(PoE2BuildOptimizerMCP)
    reply = await server._handle_validate_build_constraints({"character_data": data, **extra})
    return reply[0].text


@pytest.mark.asyncio
async def test_too_many_socketed_buffs_are_not_an_illegal_build():
    text = await validate(build(skills=[group(ARCHMAGE), group(HERALD)]))
    assert "CRITICAL" not in text
    assert "130 reserved > 65 available" in text
    assert "Archmage 100, Herald of Ash 30." in text


@pytest.mark.asyncio
async def test_quest_spirit_is_named_when_it_is_not_enough():
    text = await validate(build(reserved=200, missing_spirit=100))
    assert "+100 quest Spirit PoB left out" in text and "CRITICAL" not in text
    text = await validate(build(reserved=200, missing_spirit=100), quests_completed=True)
    assert "200 reserved > 165 available. " in text


@pytest.mark.asyncio
async def test_planned_stats_without_pob_stay_critical():
    text = await validate({"spirit": 100, "spirit_reserved": 130})
    assert "CRITICAL" in text and "130 reserved > 100 available" in text


@pytest.mark.asyncio
async def test_resistance_at_a_lowered_maximum_is_capped():
    text = await validate(build(0, 65, ColdResist=65, ColdResistOverCap=10, FireResist=42))
    assert "Cold Res is below cap" not in text
    assert "65% is this build's own maximum" in text
    assert "Fire Res is below cap (75%): 42%" in text


def test_only_active_enabled_skills_count():
    uses = spirit_skills(
        build(
            skills=[
                group(ARCHMAGE, enabled=False),
                group(ARCHMAGE, in_active_skill_set=False),
                group({**ARCHMAGE, "enabled": False}),
                group(gem("Fireball", "FireballPlayer")),
                group(gem("Unknown thing", None)),
                group(HERALD),
            ]
        )
    )
    assert [str(use) for use in uses] == ["Herald of Ash 30"]


def names(*groups):
    return [str(use) for use in spirit_skills(build(skills=groups))]


def test_granted_and_repeated_skills_are_told_apart():
    granted = group(HERALD, source="Item:17:Some Armour", slot="Body Armour")
    assert names(group(HERALD), group(HERALD), granted) == [
        "Herald of Ash x2 30 each",
        "Herald of Ash 30 (granted by Body Armour)",
    ]


def test_supports_and_curses_add_their_cost():
    precision = gem("Precision I", "SupportPrecisionPlayer", 1, is_support=True)
    curses = [gem("Despair", "DespairPlayer"), gem("Enfeeble", "EnfeeblePlayer")]
    assert names(group(ARCHMAGE, precision), group(BLASPHEMY, *curses)) == [
        "Blasphemy 120",
        "Archmage 110",
    ]


def test_free_and_life_paid_skills_are_left_out():
    free = gem("Purity of Fire", "PurityOfFirePlayer")
    paid = next(
        key for key, record in _load_v2_skills().items() if PAID_WITH_LIFE in _constants(record)
    )
    assert names(group(free, source="Item:3:Some Belt", slot="Belt")) == []
    assert names(group(ARCHMAGE, gem("Life for Spirit", paid, 1, is_support=True))) == []


def test_companions_cost_a_share():
    companion = gem("Companion: Some Beast", "SummonBeastPlayer")
    assert names(group(companion)) == ["Companion: Some Beast (a share of maximum Spirit)"]


@pytest.mark.asyncio
@pytest.mark.skipif(not CODES_FILE.exists(), reason="private build list not on this machine")
async def test_no_real_character_is_called_illegal():
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    wrong = []
    for position, code in enumerate(codes, 1):
        data = PoBImporter().import_build_sync(code)
        text = await validate(data)
        if "CRITICAL" in text or (
            "Spirit overflow in PoB" in text and "Skills reserving Spirit" not in text
        ):
            wrong.append(position)
        player = data["stats"]["player"]
        for element in ("Fire", "Cold", "Lightning"):
            capped = (player.get(f"{element}ResistOverCap") or 0) > 0
            if capped and re.search(rf"{element} Res is below cap", text):
                wrong.append((position, element))
    assert not wrong, wrong  # positions only, never names
