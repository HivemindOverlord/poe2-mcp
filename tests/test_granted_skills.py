"""
Gemless granted skills, granted_by links, attack multipliers and per-set DoT.

Covers the 2026-12-15 build-sweep gaps:
- support-granted skills (Dark Consequences, Doom Blast, Plague Burst) were
  not resolvable by inspect_spell_gem; Doom Blast / Plague Burst raised
  "Error: 0" (KeyError on dict-shaped levels);
- supports never named the skill they grant;
- attack gems showed no damage effectiveness / attack speed;
- DoT kept in a later stat set (Essence Drain) was hidden.

Layers:
- pure helpers on small synthetic inputs (always run);
- the shipped datasets (always run, data/game/ is git-tracked);
- MCP handlers (lazy fixture per docs/TESTING.md);
- raw .datc64 decode (skips without an extraction; set POE2_EXTRACTED_DIR to
  point at one outside this checkout).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.skill_damage import get_base_damage, level_key, load_granted_skills  # noqa: E402

SKILL_GEMS = PROJECT_ROOT / "data" / "game" / "skill_gems"
SUPPORT_GEMS = PROJECT_ROOT / "data" / "game" / "support_gems" / "support_gems.json"
EXTRACTED = Path(os.environ.get("POE2_EXTRACTED_DIR") or PROJECT_ROOT / "data" / "extracted")
HAVE_TABLES = any(
    (EXTRACTED / d / "balance" / "grantedeffects.datc64").exists() for d in ("Data", "data")
)
needs_tables = pytest.mark.skipif(not HAVE_TABLES, reason="raw .datc64 extraction not present")


def _load_v3():
    spec = importlib.util.spec_from_file_location(
        "extract_gems_datc64_v3", PROJECT_ROOT / "scripts" / "extract_gems_datc64_v3.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def v3():
    return _load_v3()


@pytest.fixture(scope="module")
def skill_gems():
    data = json.loads((SKILL_GEMS / "skill_gems.json").read_text(encoding="utf-8"))
    return {r["name"]: r for r in data["skill_gems"]}


@pytest.fixture(scope="module")
def granted():
    out = {}
    for r in load_granted_skills():
        out.setdefault(r["name"], []).append(r)
    return out


# --------------------------------------------------------------------------
# Pure helpers (synthetic inputs)
# --------------------------------------------------------------------------

SYNTH_EFFECT = {
    "levels": {
        1: {
            "cooldown": 0.5,
            "attack_speed_multiplier": -10,
            "sets": {
                1: {"base_multiplier": 0.95, "crit_chance": 7.0},
                2: {"base_damage": {"base_fire_damage_to_deal_per_minute": 600}},
                3: {"base_multiplier": 1.5},
            },
        }
    }
}


def test_level_entry_splits_primary_and_later_sets(v3):
    e = v3.level_entry(SYNTH_EFFECT, 1)
    assert e["base_multiplier"] == 0.95
    assert e["crit_chance"] == 7.0
    assert e["cooldown"] == 0.5
    assert e["attack_speed_multiplier"] == -10
    assert e["stat_set_damage"] == {"2": {"base_fire_damage_to_deal_per_minute": 600}}
    assert e["stat_set_base_multiplier"] == {"3": 1.5}
    assert "base_damage" not in e
    assert v3.level_entry(SYNTH_EFFECT, 7) == {}


def test_display_name_fills_runtime_placeholders(v3):
    assert v3.display_name("Living Bolt (<<support_context_spell>>)", []) == "Living Bolt (Spell)"
    assert (
        v3.display_name("Command: {0} ", [{"type": "gem", "name": "Skeletal Sniper"}])
        == "Command: Skeletal Sniper"
    )
    two = [{"type": "gem", "name": "A"}, {"type": "gem", "name": "B"}]
    assert v3.display_name("Command: {0}", two) == "Command: <minion>"


def test_granted_kind(v3):
    assert v3.granted_kind(["Triggered", "Spell", "Area"]) == "Spell"
    assert v3.granted_kind(["Attack", "Spell"]) == "Attack"
    assert v3.granted_kind(["Triggered", "Area"]) == "Skill"


def test_resolve_sources_names_uniques_and_labels_them(v3):
    srcs = [{"type": "item_mod", "mod_id": "SynthMod1"}, {"type": "support", "name": "X"}]
    out = v3.resolve_sources(srcs, {"SynthMod1": ["Synthetic Unique"]})
    assert out[0]["uniques"] == ["Synthetic Unique"]
    assert out[0]["uniques_source"] == "pob2_export_mod_ids"
    assert out[1] == {"type": "support", "name": "X"}
    assert "uniques" not in srcs[0], "input must not be mutated"


def test_align_later_sets_pairs_by_label_not_position(v3):
    """PoB drops the game's Hidden sets and can reorder the rest."""
    game = [
        {"index": 1, "label": "Strikes"},
        {"index": 2, "label": "Hidden"},
        {"index": 3, "label": "Final"},
        {"index": 4, "label": "Spirits"},
    ]
    pob = [{"label": "Strikes"}, {"label": "Spirits"}, {"label": "Final"}, {"label": "PoB-only"}]
    assert v3.align_later_sets(game, pob) == {2: 4, 3: 3}


def test_level_key_falls_back_to_highest_below():
    levels = {"1": {}, "2": {}, "5": {}}
    assert level_key(levels, 2) == "2"
    assert level_key(levels, 20) == "5"
    assert level_key({"3": {}}, 1) is None


# --------------------------------------------------------------------------
# Shipped datasets
# --------------------------------------------------------------------------


def test_dark_consequences_is_a_granted_skill(granted):
    recs = granted["Dark Consequences"]
    assert len(recs) == 1
    rec = recs[0]
    assert rec["gem_type"] == "Granted"
    assert rec["effect_id"] == "ChaosFrogExplosionPlayer"
    assert {"type": "support", "name": "Doedre's Undoing"} in rec["granted_by"]
    lv20 = rec["granted_effect"]["levels"]["20"]
    assert lv20["base_damage"] == {
        "spell_minimum_base_chaos_damage": 186,
        "spell_maximum_base_chaos_damage": 345,
    }
    assert lv20["crit_chance"] == 7.0


def test_doom_blast_and_plague_burst_present(granted):
    assert {r["effect_id"] for r in granted["Doom Blast"]} == {
        "DoomBlastPlayer",
        "DoomBlastPlayerTwo",
    }
    assert granted["Plague Burst"][0]["granted_by"][0]["name"] == "Bursting Plague"


def test_granted_records_are_clean():
    recs = load_granted_skills()
    assert len(recs) >= 200
    for r in recs:
        assert r["gem_type"] == "Granted"
        assert r["granted_by"], r["effect_id"]
        assert "{" not in r["name"] and "<<" not in r["name"], r["name"]
        assert not r["name"].startswith("["), r["name"]


def test_granted_skills_do_not_duplicate_gem_records():
    data = json.loads((SKILL_GEMS / "skill_gems.json").read_text(encoding="utf-8"))
    gem_effects = {(r.get("granted_effect") or {}).get("effect_id") for r in data["skill_gems"]}
    assert not gem_effects & {r["effect_id"] for r in load_granted_skills()}


def test_support_names_the_skill_it_grants():
    supports = json.loads(SUPPORT_GEMS.read_text(encoding="utf-8"))["support_gems"]
    doedre = supports["SupportDoedresUndoingPlayer"]
    assert {"effect_id": "ChaosFrogExplosionPlayer", "name": "Dark Consequences"} in doedre[
        "grants_skills"
    ]
    for sup in supports.values():
        assert isinstance(sup["grants_skills"], list)


def test_ice_shot_attack_multipliers(skill_gems):
    levels = skill_gems["Ice Shot"]["granted_effect"]["levels"]
    assert levels["1"]["base_multiplier"] == 0.95
    assert levels["1"]["attack_speed_multiplier"] == -10
    assert levels["20"]["base_multiplier"] == 3.44


def test_essence_drain_dot_set_and_labels(skill_gems):
    ge = skill_gems["Essence Drain"]["granted_effect"]
    assert [s["label"] for s in ge["stat_sets"]] == ["Projectile", "Damage over Time"]
    assert ge["levels"]["20"]["stat_set_damage"] == {
        "2": {"base_chaos_damage_to_deal_per_minute": 27288}
    }


def test_stat_sets_have_no_placeholders(skill_gems):
    """The PoB-Lua extractor left {index: N} placeholders; game-file stat sets
    always carry an id and consecutive indexes."""
    for rec in skill_gems.values():
        sets = (rec.get("granted_effect") or {}).get("stat_sets") or []
        assert [s["index"] for s in sets] == list(range(1, len(sets) + 1)), rec["name"]
        assert all(s.get("id") for s in sets), rec["name"]


def test_item_and_ascendancy_sources(skill_gems):
    calamity = skill_gems["His Scattering Calamity"]["granted_by"]
    assert any("The Unborn Lich" in (s.get("uniques") or []) for s in calamity)
    concoction = skill_gems["Explosive Concoction"]["granted_by"]
    assert concoction[0]["type"] == "passive"


def test_get_base_damage_counts_later_set_dot_and_granted_skills():
    ed = get_base_damage("EssenceDrainPlayer", 20)
    assert ed.hit == {"chaos": (138, 257)}
    assert ed.dot_per_second["chaos"] == pytest.approx(27288 / 60)
    dc = get_base_damage("ChaosFrogExplosionPlayer", 20)
    assert dc is not None and dc.hit == {"chaos": (186, 345)}


# --------------------------------------------------------------------------
# MCP handlers
# --------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module")
async def mcp():
    """Canonical lazy-import fixture per docs/TESTING.md."""
    from src.mcp_server import PoE2BuildOptimizerMCP

    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    return instance


async def _text(coro) -> str:
    return (await coro)[0].text


@pytest.mark.asyncio
async def test_inspect_dark_consequences(mcp):
    text = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Dark Consequences"}))
    assert not text.startswith("Error")
    assert "Doedre's Undoing (support gem)" in text
    assert "Chaos 186-345" in text
    assert "granted_skills.json" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Doom Blast", "Plague Burst"])
async def test_inspect_formerly_error_zero(mcp, name):
    text = await _text(mcp._handle_inspect_spell_gem({"spell_name": name}))
    assert not text.startswith("Error"), text[:200]
    assert f"# {name}" in text


@pytest.mark.asyncio
async def test_inspect_dict_shaped_v2_levels_no_keyerror(mcp, monkeypatch):
    """Regression for "Error: 0": a statSet whose levels is a dict with string
    keys (legacy shape) was indexed with ints."""
    import src.calculator.v2_spell_db as v2db

    synthetic = {
        "name": "Doom Blast",
        "statSets": [{"stats": ["synthetic_stat"], "levels": {"1": {"1": 5}, "20": {"1": 9}}}],
    }
    monkeypatch.setattr(v2db, "get_v2_skill_record", lambda _q: synthetic)
    text = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Doom Blast"}))
    assert not text.startswith("Error"), text[:200]
    assert "synthetic_stat: L1=5, L20=9" in text


@pytest.mark.asyncio
async def test_inspect_level_argument(mcp):
    text = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Essence Drain", "level": 5}))
    assert "Level 5:" in text and "Level 20:" not in text
    bad = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Arc", "level": 99}))
    assert bad.startswith("Error: level")


@pytest.mark.asyncio
async def test_inspect_shows_dot_set_and_attack_effectiveness(mcp):
    ed = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Essence Drain", "level": 20}))
    assert "Base Damage (Damage over Time): Chaos 454.8/s over time" in ed
    ice = await _text(mcp._handle_inspect_spell_gem({"spell_name": "Ice Shot", "level": 1}))
    assert "Attack Damage: 95% of base" in ice
    assert "Attack Speed: 10% less" in ice


@pytest.mark.asyncio
async def test_inspect_support_lists_granted_skill(mcp):
    text = await _text(mcp._handle_inspect_support_gem({"support_name": "Doedre's Undoing"}))
    assert "**Grants Skill**" in text and "Dark Consequences" in text


@pytest.mark.asyncio
async def test_list_all_spells_granted_option(mcp):
    default = await _text(mcp._handle_list_all_spells({"limit": 500, "detail": "summary"}))
    assert "Dark Consequences" not in default
    withg = await _text(
        mcp._handle_list_all_spells(
            {"include_granted": True, "filter_element": "chaos", "limit": 500}
        )
    )
    assert "Dark Consequences" in withg
    assert "Granted skill (no gem) - from: Doedre's Undoing (support gem)" in withg
    attacks = await _text(mcp._handle_list_all_spells({"gem_types": ["Attack"], "limit": 500}))
    assert "**Ice Shot**" in attacks


@pytest.mark.asyncio
async def test_list_all_spells_rejects_unknown_kind_and_never_falls_back(mcp):
    bad = await _text(mcp._handle_list_all_spells({"gem_types": ["NotAKind"]}))
    assert bad.startswith("Error: unknown gem_types") and "Attack" in bad
    # Filters that match nothing give an empty canonical list, not the legacy
    # file (which ignores gem_types / include_granted).
    none = await _text(
        mcp._handle_list_all_spells({"gem_types": ["Attack"], "min_damage": 10**9, "limit": 5})
    )
    assert "(0 of 0)" in none and not none.startswith("Error")


# --------------------------------------------------------------------------
# Raw table decode + oracle reconciliation
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tables():
    from src.parsers.specifications.skill_gems_spec import load_skill_gem_tables

    return load_skill_gem_tables(EXTRACTED)


@needs_tables
def test_decode_attack_and_granted_sources(tables):
    eff = tables.skill_effects()
    ice = eff["IceShotPlayer"]
    assert ice["name"] == "Ice Shot"
    assert ice["levels"][1]["attack_speed_multiplier"] == -10
    assert ice["levels"][1]["sets"][1]["base_multiplier"] == 0.95
    src = tables.granted_skill_sources()
    assert {"type": "support", "name": "Doedre's Undoing"} in src["ChaosFrogExplosionPlayer"]


@needs_tables
def test_details_reconcile_with_pob_oracle(tables, v3):
    v2 = json.loads((SKILL_GEMS / "skill_gems_v2.json").read_text(encoding="utf-8"))["skills"]
    rec = v3.reconcile_details(tables.skill_effects(), v2)
    summary = rec["summary"]
    for key in ("base_multiplier", "attack_speed", "cooldown", "set_base_multiplier"):
        assert summary[key].get("mismatch", 0) == 0, (key, rec["mismatches"][:5])
    # Known: one Djinn minion skill (FireRuneFireDjinn, 2 values) where PoB 1.0
    # stores 0 for a later-set damage value. No player skill differs.
    bad = {m[1] for m in rec["mismatches"] if m[0] == "set_damage"}
    assert bad <= {"FireRuneFireDjinn"}
    # Later sets are paired by label, so Hidden-set skills (Perforate) count.
    assert summary["set_base_multiplier"]["match"] > 6000
