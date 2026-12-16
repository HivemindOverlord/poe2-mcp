"""
Calculators and the knowledge base read engine numbers from gameconstants.

Hermetic: reads only the git-tracked data/game/gameconstants/gameconstants.json
and temporary files. Covers the get_game_constant accessor (cache, missing Id,
missing file) and pins calculator / knowledge values to the dataset.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import src.data.game_constants as gc_module  # noqa: E402
from src.data.game_constants import GameConstants, get_game_constant  # noqa: E402

DATASET = GameConstants()


def _scaled(constant_id: str) -> float:
    value = DATASET.scaled(constant_id)
    assert value is not None, f"{constant_id} missing from tracked dataset"
    return float(value)


# --- accessor ------------------------------------------------------------------


@pytest.fixture
def isolated_constants(monkeypatch):
    """Point the module singleton at a fresh GameConstants for one test."""

    def _use(path: Path) -> GameConstants:
        instance = GameConstants(path)
        monkeypatch.setattr(gc_module, "_INSTANCE", instance)
        monkeypatch.setattr(gc_module, "_FALLBACK_WARNED", set())
        return instance

    return _use


def _write_dataset(path: Path, constants: dict) -> Path:
    path.write_text(json.dumps({"metadata": {}, "constants": constants}), encoding="utf-8")
    return path


def test_accessor_returns_scaled_float(isolated_constants, tmp_path):
    isolated_constants(
        _write_dataset(
            tmp_path / "gc.json",
            {"FreezeDuration": {"value": 4000, "divisor": 1000, "scaled": 4}},
        )
    )
    value = get_game_constant("FreezeDuration", 99)
    assert value == 4.0 and isinstance(value, float)


def test_accessor_caches_without_io_per_call(isolated_constants, tmp_path):
    path = _write_dataset(
        tmp_path / "gc.json",
        {"BasePoisonDuration": {"value": 4, "divisor": 1, "scaled": 4}},
    )
    isolated_constants(path)
    assert get_game_constant("BasePoisonDuration", 0) == 4.0
    path.unlink()  # a second read would now fail; the cache must answer
    assert get_game_constant("BasePoisonDuration", 0) == 4.0


def test_accessor_missing_id_uses_fallback_and_warns_once(isolated_constants, tmp_path, caplog):
    isolated_constants(_write_dataset(tmp_path / "gc.json", {}))
    with caplog.at_level(logging.WARNING, logger="src.data.game_constants"):
        assert get_game_constant("NoSuchConstant", 7) == 7.0
        assert get_game_constant("NoSuchConstant", 7) == 7.0
    warnings = [r for r in caplog.records if "NoSuchConstant" in r.getMessage()]
    assert len(warnings) == 1


def test_accessor_missing_file_uses_fallback(isolated_constants, tmp_path):
    isolated_constants(tmp_path / "does_not_exist.json")
    assert get_game_constant("BasePoisonDuration", 4) == 4.0


# --- calculators -----------------------------------------------------------------


def test_dot_ailment_rules_match_dataset():
    from src.calculator.dot_calculator import AILMENT_RULES

    per_second = {
        "ignite": "IgniteHitDamagePercentPerMinute",
        "poison": "PoisonHitDamagePercentPerMinute",
        "bleed": "BleedingHitDamagePercentPerMinute",
    }
    duration = {
        "ignite": "BaseIgniteDuration",
        "poison": "BasePoisonDuration",
        "bleed": "BaseBleedingDuration",
    }
    for name, rule in AILMENT_RULES.items():
        assert rule.hit_fraction == pytest.approx(_scaled(per_second[name]) / 6000)
        assert rule.base_duration == _scaled(duration[name])


def test_shock_multiplier_matches_dataset():
    from src.calculator import dot_calculator, spell_dps_calculator

    expected = 1 + _scaled("BaseShockMagnitude") / 100
    assert spell_dps_calculator.SHOCK_DAMAGE_TAKEN_MULT == pytest.approx(expected)
    assert dot_calculator.SHOCK_DAMAGE_TAKEN_MULT == pytest.approx(expected)


def test_defense_constants_match_dataset():
    from src.calculator.defense_calculator import DefenseConstants

    assert DefenseConstants.DEFLECT_BASE_DAMAGE_PREVENTED == _scaled("BasePercentDamageDeflected")
    assert DefenseConstants.ES_BASE_DELAY == _scaled("BaseShieldRegenCooldownTimeMs") / 1000
    assert DefenseConstants.EVASION_MIN_HIT_CHANCE == 100 - _scaled("DefaultMaxEvadeChancePercent")


def test_stun_minimum_chance_matches_dataset():
    from src.calculator.stun_calculator import StunCalculator

    assert StunCalculator.LIGHT_STUN_MINIMUM_THRESHOLD == _scaled("LightStunMinimumChance")


# --- knowledge base ----------------------------------------------------------------

MECHANICS_SOURCE = PROJECT_ROOT / "src" / "knowledge" / "poe2_mechanics.py"


def test_every_knowledge_token_has_a_dataset_row_and_fallback():
    from src.knowledge.poe2_mechanics import GAME_CONSTANT_FALLBACKS

    used = set(re.findall(r"\{gc\.([A-Za-z]+)", MECHANICS_SOURCE.read_text(encoding="utf-8")))
    assert used, "no gameconstants tokens found in the knowledge base"
    assert used <= set(GAME_CONSTANT_FALLBACKS)
    for constant_id, fallback in GAME_CONSTANT_FALLBACKS.items():
        # The fallback is the extracted value; keep them in step after a re-extraction
        assert _scaled(constant_id) == pytest.approx(fallback), constant_id


def test_knowledge_text_renders_dataset_values():
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

    mechanics = PoE2MechanicsKnowledgeBase().mechanics
    for name, mechanic in mechanics.items():
        blob = repr(vars(mechanic))
        assert "{gc." not in blob, f"unrendered token in {name}"

    poison = mechanics["poison"].how_it_works
    assert f"Base poison duration is {int(_scaled('BasePoisonDuration'))} seconds" in poison
    chill = " ".join(mechanics["chill"].important_notes)
    assert f"{int(_scaled('BaseChillDuration'))} second base duration on enemies" in chill
    es = mechanics["energy_shield"].how_it_works
    delay = int(_scaled("BaseShieldRegenCooldownTimeMs") / 1000)
    assert f"ES starts recharging {delay} seconds after last damage taken" in es


def test_render_rejects_unknown_token():
    from src.knowledge.poe2_mechanics import render_game_constants

    with pytest.raises(KeyError):
        render_game_constants("{gc.NotARealConstant}")
    assert render_game_constants("{gc.BaseRageLossPerMinute/60} per second") == (
        f"{int(_scaled('BaseRageLossPerMinute') / 60)} per second"
    )
