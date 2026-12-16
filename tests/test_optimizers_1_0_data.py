"""The optimizers read the 1.0 data/game/ gem datasets, not 0.x leftovers.

Before this change GemSynergyCalculator and SkillOptimizer read
data/poe2_support_gems_database.json / data/poe2_spell_gems_database.json
(0.3-era, scraped) and the gitignored pre-1.0 data/pob_complete_skills.json,
and FreshDataProvider served active skills from the pre-1.0
complete_models/active_skills.json. Hermetic tests use small fixtures; the
last class checks the git-tracked 1.0 datasets themselves.
"""

import asyncio
import json
from pathlib import Path

import pytest

import src.optimizer.gem_synergy_calculator as gsc
import src.optimizer.skill_optimizer as so
from src.data.fresh_data_provider import ACTIVE_SKILLS_CANONICAL, load_canonical_active_skills

REPO = Path(__file__).resolve().parent.parent
OLD_NAMES = {
    "Concentrated Effect",
    "Increased Area of Effect",
    "Projectile Deceleration",
}


def _skill_gem(name, effect_id, gem_type, skill_types, levels=None, variant=None):
    return {
        "gem_id": f"Metadata/Items/Gems/SkillGem{variant or effect_id}",
        "variant_id": variant or effect_id.replace("Player", ""),
        "name": name,
        "gem_type": gem_type,
        "tier": 1,
        "tags": ["spell", "projectile"] if gem_type == "Spell" else ["support"],
        "granted_effect": {
            "effect_id": effect_id,
            "skill_types": skill_types,
            "cast_time": 1.2,
            "levels": levels or {"1": {}},
            "stat_sets": [],
        },
    }


FIREBALL_LEVELS = {
    "1": {"crit_chance": 7.0, "costs": {"Mana": 10}},
    "20": {
        "crit_chance": 7.0,
        "costs": {"Mana": 104},
        "base_damage": {
            "spell_minimum_base_fire_damage": 266,
            "spell_maximum_base_fire_damage": 399,
        },
    },
}

SKILL_GEMS = {
    "skill_gems": [
        _skill_gem("Fireball", "FireballPlayer", "Spell", ["Spell", "Projectile"], FIREBALL_LEVELS),
        _skill_gem(
            "Spark",
            "UniqueEarthboundTriggeredSparkPlayer",
            "Spell",
            ["Spell", "Projectile", "Triggered"],
            variant="UniqueEarthboundTriggeredSpark",
        ),
        _skill_gem("Spark", "SparkPlayer", "Spell", ["Spell", "Projectile"]),
        _skill_gem("Heavy Projectiles I", "SupportProjectileDecelerationPlayer", "Support", []),
    ]
}

SUPPORTS = {
    "SupportProjectileDecelerationPlayer": {
        "id": "SupportProjectileDecelerationPlayer",
        "name": "Heavy Projectiles I Support",
        "display_name": "Heavy Projectiles I Support",
        "gem_name": "Heavy Projectiles I",
        "tags": ["support", "projectile"],
        "gem_family": ["ProjectileSpeed"],
        "require_skill_types": ["Projectile", "ProjectileSpeed"],
        "exclude_skill_types": ["FixedSpeedProjectile"],
        "add_skill_types": [],
        "compatible_with": ["Projectile", "ProjectileSpeed"],
        "effects": {
            "support_slower_projectiles_projectile_speed_+%_final": -25,
            "support_deceleration_projectile_damage_+%_final": 10,
        },
    },
    "SupportConcentratedAreaPlayer": {
        "id": "SupportConcentratedAreaPlayer",
        "name": "Concentrated Area Support",
        "display_name": "Concentrated Area Support",
        "gem_name": "Concentrated Area",
        "tags": ["support", "area"],
        "require_skill_types": ["Area"],
        "exclude_skill_types": [],
        "add_skill_types": [],
        "compatible_with": ["Area"],
        "effects": {"support_concentrated_effect_skill_area_of_effect_+%_final": -30},
    },
}

SKILLS_V2 = {
    "skills": {
        "FireballPlayer": {
            "name": "Fireball",
            "castTime": 1.2,
            "skillTypes": ["Spell", "Projectile"],
            # 0-indexed list: levels[19] is gem level 20.
            "levels": [{"critChance": 7, "cost": {"Mana": 10}}] * 19
            + [{"critChance": 7, "cost": {"Mana": 104}}],
            "statSets": [
                {
                    "baseEffectiveness": 2.86,
                    "incrementalEffectiveness": 0.13,
                    "constantStats": [["projectile_maximum_range_override", 120]],
                }
            ],
        },
        "FireballMonster": {"name": "Fireball", "skillTypes": ["Spell"], "statSets": []},
    }
}


class _StubProvider:
    def __init__(self, active, supports):
        self._active = active
        self._supports = supports

    def get_all_active_skills(self):
        return dict(self._active)

    def get_active_skill(self, skill_id):
        return self._active.get(skill_id)

    def get_all_support_gems(self):
        return dict(self._supports)


@pytest.fixture
def game_files(tmp_path):
    skill_path = tmp_path / "skill_gems.json"
    skill_path.write_text(json.dumps(SKILL_GEMS), encoding="utf-8")
    v2_path = tmp_path / "skill_gems_v2.json"
    v2_path.write_text(json.dumps(SKILLS_V2), encoding="utf-8")
    return skill_path, v2_path


@pytest.fixture
def stub_provider(game_files, monkeypatch):
    skill_path, v2_path = game_files
    provider = _StubProvider(load_canonical_active_skills(skill_path), SUPPORTS)
    monkeypatch.setattr(gsc, "get_fresh_data_provider", lambda: provider)
    monkeypatch.setattr(gsc, "SKILL_GEMS_V2_PATH", v2_path)
    monkeypatch.setattr(so, "get_fresh_data_provider", lambda: provider)
    monkeypatch.setattr(so, "SKILL_GEMS_V2_PATH", v2_path)
    return provider


class TestCanonicalActiveSkills:
    def test_loader_keys_by_effect_and_skips_supports(self, game_files):
        skills = load_canonical_active_skills(game_files[0])
        assert set(skills) == {
            "FireballPlayer",
            "SparkPlayer",
            "UniqueEarthboundTriggeredSparkPlayer",
        }
        fireball = skills["FireballPlayer"]
        assert fireball["display_name"] == "Fireball"
        assert fireball["skill_types"] == ["Spell", "Projectile"]
        assert fireball["source"] == "data/game/skill_gems/skill_gems.json"

    def test_missing_file_returns_empty(self, tmp_path):
        assert load_canonical_active_skills(tmp_path / "absent.json") == {}


class TestGemSynergyCalculator:
    def test_spell_stats_come_from_1_0_levels(self, stub_provider):
        calc = gsc.GemSynergyCalculator()
        fireball = calc._get_spell("Fireball")
        assert fireball is not None
        assert (fireball.base_damage_min, fireball.base_damage_max) == (266.0, 399.0)
        assert fireball.mana_cost == 104.0
        assert fireball.cast_time == 1.2
        assert fireball.crit_chance == 7.0

    def test_base_gem_wins_alias_over_unique_copy(self, stub_provider):
        calc = gsc.GemSynergyCalculator()
        assert calc._spell_aliases["spark"] == "sparkplayer"

    def test_supports_use_1_0_names(self, stub_provider):
        calc = gsc.GemSynergyCalculator()
        assert calc._get_support("Heavy Projectiles I") is not None
        assert calc._get_support("Concentrated Area") is not None
        assert calc._get_support("Projectile Deceleration") is None
        assert calc._get_support("Concentrated Effect") is None

    def test_constant_stats_from_skill_gems_v2(self, stub_provider):
        calc = gsc.GemSynergyCalculator()
        assert calc.get_skill_constant_stats("Fireball") == [
            ["projectile_maximum_range_override", 120]
        ]
        assert calc.get_skill_damage_effectiveness("fireball") == {
            "base": 2.86,
            "incremental": 0.13,
        }

    def test_no_implicit_legacy_fallback(self, monkeypatch, tmp_path):
        """An empty provider must not pull in data/poe2_*_gems_database.json."""
        monkeypatch.setattr(gsc, "get_fresh_data_provider", lambda: _StubProvider({}, {}))
        monkeypatch.setattr(gsc, "SKILL_GEMS_V2_PATH", tmp_path / "absent.json")
        calc = gsc.GemSynergyCalculator()
        assert calc.spell_gems == {}
        assert calc.support_gems == {}


class TestSkillOptimizer:
    def test_recommends_1_0_supports(self, stub_provider):
        result = asyncio.run(so.SkillOptimizer(None).optimize({"main_skill": "Fireball"}, "dps"))
        supports = result["suggested_setups"][0]["supports"]
        assert "Heavy Projectiles I" in supports
        # Fireball's skill types (Spell, Projectile) carry no Area type here.
        assert "Concentrated Area" not in supports
        assert not OLD_NAMES & set(supports)
        assert result["skill_id"] == "FireballPlayer"
        assert "data/game/" in result["data_source"]

    def test_level_stats_use_zero_indexed_v2_levels(self, stub_provider):
        result = asyncio.run(
            so.SkillOptimizer(None).optimize({"main_skill": "Fireball", "gem_level": 20})
        )
        assert result["level_stats"]["mana_cost"] == 104
        assert result["damage_effectiveness"] == {"base": 2.86, "incremental": 0.13}

    def test_player_effect_wins_name_match(self, stub_provider):
        skill = so.SkillOptimizer(None)._get_skill_from_pob("Fireball")
        assert skill["id"] == "FireballPlayer"


@pytest.mark.skipif(not ACTIVE_SKILLS_CANONICAL.exists(), reason="data/game/ not present")
class TestTrackedGameData:
    """The git-tracked 1.0 datasets carry the 1.0 renames."""

    def test_active_skills_are_1_0(self):
        skills = load_canonical_active_skills()
        names = {rec["display_name"] for rec in skills.values()}
        assert "Fireball" in names
        assert skills["FireballPlayer"]["levels"]["20"]["base_damage"]

    def test_support_gems_are_1_0(self):
        path = REPO / "data" / "game" / "support_gems" / "support_gems.json"
        with open(path, "r", encoding="utf-8") as f:
            supports = json.load(f)["support_gems"]
        names = {rec.get("gem_name") for rec in supports.values()}
        assert {"Heavy Projectiles I", "Concentrated Area", "Magnified Area I"} <= names
        assert not OLD_NAMES & names
