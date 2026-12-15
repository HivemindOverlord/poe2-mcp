"""
Base skill damage sourced from game files (grantedeffectstatsetsperlevel.datc64).

Two groups:
- Table tests decode the raw 1.0 table and reconcile against the PoB oracle
  snapshot (skill_gems_v2.json). They skip when data/extracted/ is absent.
- Dataset tests read the shipped skill_gems.json overlay and the
  src/data/skill_damage.py accessor, so they run everywhere.
"""

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.skill_damage import get_base_damage, parse_base_damage

EXTRACTED = PROJECT_ROOT / "data" / "extracted"
TABLE = "grantedeffectstatsetsperlevel.datc64"
HAVE_TABLES = (EXTRACTED / "Data" / "balance" / TABLE).exists() or (
    EXTRACTED / "data" / "balance" / TABLE
).exists()
needs_tables = pytest.mark.skipif(
    not HAVE_TABLES, reason="raw .datc64 extraction not present (gitignored)"
)
SKILL_GEMS = PROJECT_ROOT / "data" / "game" / "skill_gems"


# --------------------------------------------------------------------------
# Raw table decode + reconciliation
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def damage():
    from src.parsers.specifications.skill_gems_spec import load_skill_gem_tables

    return load_skill_gem_tables(EXTRACTED).base_damage_by_effect_id()


@pytest.fixture(scope="module")
def v2_skills():
    return json.loads((SKILL_GEMS / "skill_gems_v2.json").read_text(encoding="utf-8"))["skills"]


@needs_tables
def test_arc_level_1_and_20(damage):
    arc = damage["ArcPlayer"]
    assert arc[1]["base_damage"] == {
        "spell_minimum_base_lightning_damage": 1,
        "spell_maximum_base_lightning_damage": 20,
    }
    assert arc[20]["base_damage"] == {
        "spell_minimum_base_lightning_damage": 31,
        "spell_maximum_base_lightning_damage": 585,
    }
    assert arc[20]["crit_chance"] == 9.0


@needs_tables
def test_reconciles_with_pob_oracle(damage, v2_skills):
    """Every integer base-damage value equals PoB's; PoB's float values are
    monster-level multipliers it resolves at runtime, not mismatches."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "extract_gems_datc64_v3", PROJECT_ROOT / "scripts" / "extract_gems_datc64_v3.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rec = mod.reconcile_damage(damage, v2_skills)
    dmg, crit = rec["summary"]["damage"], rec["summary"]["crit"]
    assert dmg["match"] > 9000
    # Known: one monster Fireball (MPSTwilightSorcerorFireball, 2 values) where
    # PoB 1.0 stores an integer-looking multiplier. No player skill differs.
    assert dmg.get("mismatch", 0) <= 2
    assert all(not eid.endswith("Player") for eid, *_ in rec["mismatches"])
    assert crit["match"] > 4000 and crit.get("mismatch", 0) == 0


# --------------------------------------------------------------------------
# Shipped dataset + accessor
# --------------------------------------------------------------------------


def test_overlay_metadata_lists_damage_fields():
    meta = json.loads((SKILL_GEMS / "metadata.json").read_text(encoding="utf-8"))
    overlay = meta["datc64_overlay"]
    assert any("base_damage" in f for f in overlay["fields"])
    assert overlay["damage_reconciliation"]["damage"]["match"] > 9000


def test_get_base_damage_arc():
    arc = get_base_damage("ArcPlayer", 20)
    assert arc is not None
    assert arc.hit == {"lightning": (31, 585)}
    assert arc.average_hit == 308.0
    assert arc.damage_types == ["lightning"]


def test_get_base_damage_snap_and_missing():
    # Snap's tags list three elements, but its primary stat set deals cold only.
    snap = get_base_damage("SnapPlayer", 20)
    assert snap is not None and snap.hit == {"cold": (473, 709)}
    assert get_base_damage("NoSuchEffect", 20) is None


def test_get_base_damage_clamps_to_max_level():
    assert get_base_damage("ArcPlayer", 99).level <= 40


def test_parse_dot_per_minute():
    parsed = parse_base_damage("X", 1, {"base_fire_damage_to_deal_per_minute": 6000})
    assert parsed.dot_per_second == {"fire": 100.0}
    assert parsed.hit == {}
