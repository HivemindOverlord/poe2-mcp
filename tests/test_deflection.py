"""
Deflection (PoE2 1.0) in the defense and EHP calculators.

Game text (keywordpopups.datc64 "Deflect"): Deflection Rating gives a chance
to Deflect hits, preventing 40% of their damage; the chance depends on the
attacker's Accuracy. 40% matches gameconstants.datc64 BasePercentDamageDeflected.
Chance formula and 95% cap are per PoB (CalcDefence.lua calcs.deflectChance,
commit 76a451c47):
    not_deflect = acc / (acc + deflection * 0.12) * 150 - 50
    chance = clamp(100 - not_deflect, 0, 95)

Hand-checked values (accuracy 1200):
    deflection 5000  -> 1200 / 1800 * 150 - 50 = 50  -> 50% deflect
    deflection 10000 -> 1200 / 2400 * 150 - 50 = 25  -> 75% deflect
    50% deflect x 40% prevented -> hits deal 0.8x on average -> EHP x 1.25
"""

import pytest

from src.calculator.defense_calculator import (
    DefenseCalculator,
    DefenseConstants,
    deflect_chance,
)
from src.calculator.ehp_calculator import (
    DamageType,
    DefensiveStats,
    EHPCalculator,
    ThreatProfile,
)

ACC = 1200.0


@pytest.fixture
def calc() -> DefenseCalculator:
    return DefenseCalculator()


@pytest.fixture
def ehp() -> EHPCalculator:
    return EHPCalculator()


class TestDeflectChance:
    def test_constants(self):
        assert DefenseConstants.DEFLECT_BASE_DAMAGE_PREVENTED == 40.0
        assert DefenseConstants.DEFLECT_MAX_CHANCE == 95.0

    @pytest.mark.parametrize(
        "rating,expected",
        [(5000, 50.0), (10000, 75.0), (0, 0.0), (0.5, 0.0)],
    )
    def test_hand_checked(self, calc, rating, expected):
        result = calc.calculate_deflect_chance(rating, ACC)
        assert result.deflect_chance_percent == pytest.approx(expected)
        assert result.is_capped is False

    def test_small_rating(self, calc):
        # 1200 / 1212 * 150 - 50 = 98.5149 -> 1.4851%
        assert calc.calculate_deflect_chance(100, ACC).deflect_chance_percent == pytest.approx(
            1.4851, abs=1e-4
        )

    def test_cap_95(self, calc):
        result = calc.calculate_deflect_chance(1e9, ACC)
        assert result.deflect_chance_percent == 95.0
        assert result.is_capped is True

    def test_zero_accuracy_caps(self, calc):
        assert calc.calculate_deflect_chance(1000, 0).deflect_chance_percent == 95.0

    def test_lucky(self, calc):
        # 1 - 0.5^2 = 75%
        assert calc.calculate_deflect_chance(
            5000, ACC, is_lucky=True
        ).deflect_chance_percent == pytest.approx(75.0)
        # cap before luck, per PoB: 1 - 0.05^2 = 99.75%
        assert calc.calculate_deflect_chance(
            1e9, ACC, is_lucky=True
        ).deflect_chance_percent == pytest.approx(99.75)

    def test_expected_multiplier(self, calc):
        result = calc.calculate_deflect_chance(5000, ACC)
        assert result.damage_prevented_percent == 40.0
        assert result.expected_damage_multiplier == pytest.approx(0.8)
        tailwind = calc.calculate_deflect_chance(5000, ACC, damage_prevented_percent=50)
        assert tailwind.expected_damage_multiplier == pytest.approx(0.75)

    def test_negative_inputs_clamped(self, calc):
        assert calc.calculate_deflect_chance(-10, ACC).deflect_chance_percent == 0.0

    def test_convenience(self):
        assert deflect_chance(10000, ACC) == pytest.approx(75.0)


class TestDefenseCalculatorFolding:
    def test_effective_hp(self, calc):
        result = calc.calculate_effective_hp(life=1000, deflect_chance_percent=50)
        assert result["deflect_multiplier"] == pytest.approx(1.25)
        assert result["effective_hp"] == pytest.approx(1250)

    def test_effective_hp_default_unchanged(self, calc):
        result = calc.calculate_effective_hp(life=1000)
        assert result["deflect_multiplier"] == 1.0
        assert result["effective_hp"] == pytest.approx(1000)

    def test_damage_taken(self, calc):
        result = calc.calculate_damage_taken(
            raw_damage=1000, damage_type="fire", deflect_chance_percent=50
        )
        assert result["expected_damage"] == pytest.approx(800)
        assert result["deflect_chance_percent"] == 50


class TestEHPDeflection:
    threat = ThreatProfile(expected_hit_size=1000.0, attacker_accuracy=ACC)

    def test_fire_ehp(self, ehp):
        stats = DefensiveStats(life=1000, deflection_rating=5000)
        result = ehp.calculate_ehp(stats, DamageType.FIRE, self.threat)
        assert result.deflect_mitigation == pytest.approx(0.2)
        assert result.effective_hp == pytest.approx(1250)
        layer = result.layers_breakdown["deflection"]
        assert layer["chance_percent"] == pytest.approx(50)
        assert layer["mitigation_percent"] == pytest.approx(20)

    def test_applies_to_physical(self, ehp):
        stats = DefensiveStats(life=1000, deflection_rating=5000)
        result = ehp.calculate_ehp(stats, DamageType.PHYSICAL, self.threat)
        assert result.effective_hp == pytest.approx(1250)

    def test_stacks_with_block(self, ehp):
        # 1000 / (0.5 * 0.8) = 2500
        stats = DefensiveStats(life=1000, block_chance=50, deflection_rating=5000)
        result = ehp.calculate_ehp(stats, DamageType.COLD, self.threat)
        assert result.effective_hp == pytest.approx(2500)

    def test_lucky_and_extra_prevention(self, ehp):
        lucky = DefensiveStats(life=1000, deflection_rating=5000, deflect_is_lucky=True)
        # 75% x 40% = 0.3 -> 1000 / 0.7
        assert ehp.calculate_ehp(lucky, DamageType.FIRE, self.threat).effective_hp == pytest.approx(
            1428.5714, abs=1e-3
        )
        tailwind = DefensiveStats(life=1000, deflection_rating=5000, deflect_damage_prevented=50)
        # 50% x 50% = 0.25 -> 1000 / 0.75
        assert ehp.calculate_ehp(
            tailwind, DamageType.FIRE, self.threat
        ).effective_hp == pytest.approx(1333.3333, abs=1e-3)

    def test_no_deflection_unchanged(self, ehp):
        result = ehp.calculate_ehp(DefensiveStats(life=1000), DamageType.FIRE, self.threat)
        assert result.deflect_mitigation == 0.0
        assert result.effective_hp == pytest.approx(1000)

    def test_negative_rating_rejected(self):
        with pytest.raises(ValueError):
            DefensiveStats(life=1000, deflection_rating=-1)

    def test_defense_value_keeps_other_fields(self, ehp):
        stats = DefensiveStats(life=1000, runic_ward=500, deflection_rating=5000)
        value = ehp.calculate_defense_value(
            stats, "deflection_rating", 5000, self.threat, DamageType.FIRE
        )
        # before: 1500 / 0.8 = 1875; after 75% deflect: 1500 / 0.7 = 2142.857
        assert value["ehp_gain"] == pytest.approx(2142.857 - 1875, abs=1e-2)

    def test_deflection_counts_as_layer(self, ehp):
        bare = DefensiveStats(life=6000, fire_res=75, cold_res=75, lightning_res=75)
        gaps = {g.gap_type for g in ehp.identify_defense_gaps(bare, self.threat)}
        assert "no_layered_defenses" in gaps
        deflecting = DefensiveStats(
            life=6000, fire_res=75, cold_res=75, lightning_res=75, deflection_rating=5000
        )
        gaps = {g.gap_type for g in ehp.identify_defense_gaps(deflecting, self.threat)}
        assert "no_layered_defenses" not in gaps
