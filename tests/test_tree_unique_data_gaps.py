"""Passive-tree choice nodes, swap-in ascendancy overrides and unique staleness (T4).

Covers the 2026-12-15 build-sweep findings:
  * ascendancy multiple-choice nodes (Implanted Gems, Brew Concoction ...) showed
    "No stats" because their options were never linked (VariantType @419),
  * Abyssal Lich graph nodes resolved with the Lich text (Rupture the Soul),
  * leading "• " bullets in stat lines,
  * unique variant labels leaking into mod text, zero-crossing ranges, stale
    PoB-export membership with no warning, mod-less uniques with no base.

Fixtures are small synthetic records; a few tests read the committed canonical
data to pin the regenerated output.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from src.parsers.ascendancy_resolver import AscendancyResolver  # noqa: E402
from src.parsers.passive_tree_resolver import PassiveTreeResolver, ResolvedNode  # noqa: E402

TREE_JSON = PROJECT_ROOT / "data" / "game" / "passive_tree" / "tree.json"
ASC_NODES_JSON = PROJECT_ROOT / "data" / "game" / "ascendancies" / "nodes.json"
UNIQUES_JSON = PROJECT_ROOT / "data" / "game" / "uniques" / "uniques.json"


# --------------------------------------------------------------------------- #
# Synthetic passive-tree fixture
# --------------------------------------------------------------------------- #
def _write_psg(tmp_path: Path) -> Path:
    nodes = {
        "100": {
            "psg_id": 100,
            "name": "Test Choice",
            "stats": [],
            "is_notable": True,
            "is_ascendancy": True,
            "ascendancy": "Test Ascendancy",
            "stats_source": "choice_options",
            "options": [
                {"node_id": 101, "name": "Option A", "stats": ["+2 to Alpha"]},
                {"node_id": 102, "name": "Option B", "stats": ["Grants Skill: Beta"]},
            ],
            "connections": [],
        },
        "200": {
            "psg_id": 200,
            "name": "Base Swap",
            "stats": ["Explodes for Chaos damage"],
            "is_notable": True,
            "is_ascendancy": True,
            "ascendancy": "Lich",
            "stats_source": "datc64+csd",
            "ascendancy_overrides": {
                "Abyssal Lich": {
                    "node_id": 201,
                    "name": "Swapped In",
                    "stats": ["Explodes for Physical damage"],
                }
            },
            "shared_with_ascendancies": ["Abyssal Lich"],
            "connections": [],
        },
        "300": {
            "psg_id": 300,
            "name": "Gap Node",
            "stats": [],
            "is_notable": True,
            "stats_source": "data_gap",
            "connections": [],
        },
    }
    (tmp_path / "psg_passive_nodes.json").write_text(json.dumps(nodes), encoding="utf-8")
    return tmp_path


def test_resolver_carries_choice_options(tmp_path):
    r = PassiveTreeResolver(data_dir=_write_psg(tmp_path))
    node = r.resolve(100)
    assert node.ascendancy == "Test Ascendancy"
    assert node.stats_source == "choice_options"
    assert [o["name"] for o in node.options] == ["Option A", "Option B"]
    # text filters see option stats (list_all_notables filter_stat)
    assert "+2 to Alpha" in node.search_stats


def test_resolver_applies_swap_in_ascendancy_override(tmp_path):
    r = PassiveTreeResolver(data_dir=_write_psg(tmp_path))
    base = r.resolve(200)
    assert base.name == "Base Swap" and base.ascendancy == "Lich"
    swapped = r.resolve(200, ascendancy="Abyssal Lich")
    assert swapped.name == "Swapped In"
    assert swapped.stats == ["Explodes for Physical damage"]
    assert swapped.ascendancy == "Abyssal Lich"
    assert swapped.overridden_from == "Base Swap"
    # an unrelated ascendancy keeps the base node
    assert r.resolve(200, ascendancy="Titan").name == "Base Swap"
    analysis = r.analyze_build([200], find_recommendations=False, ascendancy="Abyssal Lich")
    assert analysis.notables[0].name == "Swapped In"
    # character data spells the ascendancy in other cases
    assert r.resolve(200, ascendancy="abyssal  LICH").name == "Swapped In"


def _sections(node) -> str:
    from src.mcp_server import PoE2BuildOptimizerMCP

    return PoE2BuildOptimizerMCP._format_node_stat_sections(node)


def test_inspect_sections_list_options_and_overrides(tmp_path):
    r = PassiveTreeResolver(data_dir=_write_psg(tmp_path))
    text = _sections(r.resolve(100))
    assert "No stats*" not in text
    assert "Choose one (2 options)" in text
    assert "Option B (node 102)" in text and "Grants Skill: Beta" in text

    text = _sections(r.resolve(200))
    assert "As Abyssal Lich: Swapped In (node 201)" in text
    assert "Explodes for Physical damage" in text


def test_inspect_sections_say_data_gap_not_no_stats(tmp_path):
    r = PassiveTreeResolver(data_dir=_write_psg(tmp_path))
    text = _sections(r.resolve(300))
    assert "Stats not extracted (data gap)" in text
    assert "*No stats*" not in text
    plain = ResolvedNode(node_id=1, name="Empty", stats_source="none")
    assert "*No stats*" in _sections(plain)


@pytest.mark.asyncio
async def test_inspect_passive_node_names_the_ascendancy(tmp_path):
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP()
    server.passive_tree_resolver = PassiveTreeResolver(data_dir=_write_psg(tmp_path))
    text = (await server._handle_inspect_passive_node({"node_id": "100"}))[0].text
    assert "**Type:** Ascendancy notable (Test Ascendancy)" in text
    assert "Option A" in text
    text = (await server._handle_list_all_notables({"filter_stat": "alpha"}))[0].text
    assert "Test Choice (Test Ascendancy)" in text
    assert "Choose one: Option A, Option B" in text


# --------------------------------------------------------------------------- #
# Extractor helpers
# --------------------------------------------------------------------------- #
def test_extractor_strips_bullets_and_classifies_sources():
    from extract_passive_tree_v2 import stats_source_of, strip_bullet

    assert strip_bullet("• +1 to maximum Runic Ward") == "+1 to maximum Runic Ward"
    assert strip_bullet("•Grants Skill: Leylines") == "Grants Skill: Leylines"
    assert strip_bullet("- Escalating Threats") == "- Escalating Threats"  # not a bullet
    assert stats_source_of(["x"], [], []) == "datc64+csd"
    assert stats_source_of([], [{"name": "a"}], []) == "choice_options"
    assert stats_source_of([], [], ["some_stat"]) == "data_gap"
    assert stats_source_of([], [], []) == "none"


# --------------------------------------------------------------------------- #
# Committed canonical data (regenerated by the extractors)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def tree_nodes():
    if not TREE_JSON.exists():
        pytest.skip("tree.json missing")
    nodes = json.loads(TREE_JSON.read_text(encoding="utf-8"))["nodes"]
    return {v["node_id"]: v for v in nodes.values()}


@pytest.mark.parametrize(
    "node_id,option_count,expected",
    [
        (60287, 3, "+2 to Level of all Skills with an Intelligence requirement"),  # Implanted Gems
        (57141, 5, "Grants Skill: Explosive Concoction"),  # Brew Concoction
        (36189, 5, "Grants Skill: Ezomyte Standard"),  # Bannerlord
        (3781, 4, "Grants Unravelling"),  # Threads of Chaos
        (42151, 3, "Grants Skill: Cadigan's Masterwork"),  # The Grand Heist
        (42416, 2, None),  # Projectile Proximity Specialisation
        (16433, 2, "Grants 4 Passive Skill Points"),  # Path Seeker
        (57008, 3, None),  # Defensive Styles
        (52121, 2, "15% less Damage taken while Surrounded"),  # Lead the Crusade
        (30726, 3, "Grants Skill: Blades of the Blackguard"),  # Formative Years
        (11312, 2, "Deflect all Hits while in Stealth"),  # Into the Shadows
        (15622, 4, "Grants Skill: Leylines"),  # Target: Cadigan's Forge
    ],
)
def test_ascendancy_choice_nodes_have_options(tree_nodes, node_id, option_count, expected):
    node = tree_nodes[node_id]
    assert len(node["options"]) == option_count
    assert node["stats_source"] in ("datc64+csd", "choice_options")
    if expected:
        assert any(expected in s for o in node["options"] for s in o["stats"])


def test_no_allocatable_ascendancy_notable_is_empty(tree_nodes):
    empty = [
        n["name"]
        for n in tree_nodes.values()
        if n["ascendancy"]
        and n["in_tree_graph"]
        and n["is_notable"]
        and not n["stats"]
        and not n.get("options")
        and not n["name"].startswith("DNT")
    ]
    assert empty == []


def test_no_leading_bullets_in_tree_or_ascendancy_nodes(tree_nodes):
    assert not [s for n in tree_nodes.values() for s in n["stats"] if s.startswith("•")]
    asc = json.loads(ASC_NODES_JSON.read_text(encoding="utf-8"))
    for section in ("ascendancy_nodes", "ascendancy_off_graph_nodes"):
        for nodes in asc[section].values():
            for n in nodes.values():
                assert not [s for s in n["stats"] if s.startswith("•")], n["name"]


def test_abyssal_lich_override_on_rupture_the_soul(tree_nodes):
    node = tree_nodes[23352]
    assert "Chaos" in node["stats"][0]  # Lich keeps its own text
    ovr = node["ascendancy_overrides"]["Abyssal Lich"]
    assert ovr["node_id"] == 390 and "Physical" in ovr["stats"][0]
    for nid in (33570, 17788, 28431, 59):  # shared, not swapped
        assert "Abyssal Lich" in tree_nodes[nid]["shared_with_ascendancies"]
    asc = json.loads(ASC_NODES_JSON.read_text(encoding="utf-8"))
    assert asc["ascendancy_variants"]["Abyssal Lich"]["base_ascendancy"] == "Lich"


def test_ascendancy_resolver_exposes_choice_parent():
    res = AscendancyResolver()
    option = res.get_node("Neurological Implants", include_off_graph=True)
    assert option is not None and option.choice_of == "60287"
    parent = res.get_node("60287")
    assert parent is not None and len(parent.options) == 3


# --------------------------------------------------------------------------- #
# Uniques: rendering helpers
# --------------------------------------------------------------------------- #
def test_line_key_is_roll_and_wording_insensitive():
    from extract_uniques_data import line_key

    assert line_key("(15-25)% reduced Cast Speed") == line_key("18% increased Cast Speed")
    assert line_key("Grants Skill: Level 20 Radiance") == line_key("Grants Skill: Radiance")
    assert line_key("[Equipment] Equipment has no Attribute Requirements") == line_key(
        "Equipment has no Attribute Requirements"
    )
    assert line_key("+39% to Cold Resistance") != line_key("+39% to Lightning Resistance")


def test_merge_span_names_both_ends():
    from extract_uniques_data import _merge_span

    assert (
        _merge_span("20% reduced Charm Charges gained", "20% increased Charm Charges gained")
        == "20% reduced to 20% increased Charm Charges gained"
    )


def test_export_block_variants_and_alt_variant_picks():
    from extract_uniques_data import parse_export_block

    block = """
Test Shield
Test Buckler
Has Alt Variant: true
Variant: Res: A
Variant: Res: B
Variant: Level: A
UniqueBaseMod1
{variant:1}UniqueResA1
{variant:2}UniqueResB1
{variant:3}UniqueLevelA1
"""
    rec = parse_export_block(block, "shield")
    assert rec["variant_picks"] == 2
    assert rec["explicit_ids"] == ["UniqueBaseMod1", "UniqueResA1", "UniqueResB1", "UniqueLevelA1"]
    assert rec["alt_labels"]["UniqueResB1"] == "Res: B"


def test_variant_groups_keep_labels_out_of_mod_text():
    from extract_uniques_data import _variant_groups, _variant_rule

    export = {"variants": ["Res: A", "Level: A"], "variant_picks": 2}
    groups = _variant_groups({"Level: A": ["+1 to x"], "Res: A": ["+1% to y"]}, export)
    assert [g["label"] for g in groups] == ["Res: A", "Level: A"]
    assert all(not m.startswith("[") for g in groups for m in g["mods"])
    assert groups[0]["group"] == "Res"
    assert _variant_rule(groups, export) == "rolls one variant from each group: Level, Res"
    assert _variant_rule([{"label": "x", "mods": []}], {}) == "rolls one of these variants"


# --------------------------------------------------------------------------- #
# Uniques: live-item staleness check
# --------------------------------------------------------------------------- #
def _rec(mods, keysets, keys, base="Test Gloves"):
    return {
        "name": "Test Unique",
        "base": base,
        "mods": mods,
        "_match_keys": keys,
        "_explicit_keysets": keysets,
    }


def test_live_check_flags_conflicting_membership():
    from extract_uniques_data import apply_live_check, line_key

    k_spell = {line_key("100% increased Spell Damage")}
    k_cast = {line_key("15% reduced Cast Speed"), line_key("25% reduced Cast Speed")}
    rec = _rec(
        ["100% increased Spell Damage", "(15-25)% reduced Cast Speed"],
        [(["100% increased Spell Damage"], k_spell), (["(15-25)% reduced Cast Speed"], k_cast)],
        k_spell | k_cast,
    )
    obs = {
        "observations": 3,
        "base": "Test Gloves",
        "explicit_lines": [
            {"text": "100% increased Spell Damage", "seen": 3},
            {"text": "Spells have +0.1 seconds to Total Cast Time", "seen": 3},
        ],
    }
    apply_live_check(rec, obs)
    assert rec["possibly_stale"] is True
    lc = rec["live_check"]
    assert lc["status"] == "possibly_stale"
    assert [o["text"] for o in lc["live_only_lines"]] == [
        "Spells have +0.1 seconds to Total Cast Time"
    ]
    assert lc["not_seen_on_live_items"] == ["(15-25)% reduced Cast Speed"]
    assert "_match_keys" not in rec and "_explicit_keysets" not in rec


def test_live_check_consistent_and_base_mismatch():
    from extract_uniques_data import apply_live_check, line_key

    keys = {line_key("+20 to maximum Life")}
    rec = _rec(["+(10-20) to maximum Life"], [(["+(10-20) to maximum Life"], keys)], keys)
    obs = {
        "observations": 2,
        "base": "Test Gloves",
        "explicit_lines": [{"text": "+14 to maximum Life", "seen": 2}],
    }
    apply_live_check(rec, obs)
    assert rec["possibly_stale"] is False and rec["live_check"]["status"] == "consistent"

    rec = _rec(["+(10-20) to maximum Life"], [(["+(10-20) to maximum Life"], keys)], keys)
    apply_live_check(rec, dict(obs, base="Other Gloves"))
    assert rec["possibly_stale"] is True
    assert rec["live_check"]["observed_base"] == "Other Gloves"


def test_live_check_fills_base_for_modless_unique():
    from extract_uniques_data import apply_live_check

    rec = _rec([], [], set(), base=None)
    obs = {
        "observations": 4,
        "base": "Test Jewel",
        "base_prefixes": {"Runeforged": 1},
        "explicit_lines": [{"text": "+2 to Level of all Example Skills", "seen": 4}],
    }
    apply_live_check(rec, obs)
    assert rec["base"] == "Test Jewel"
    assert rec["base_source"] == "live_item_observation"
    assert rec["observed_base_prefixes"] == ["Runeforged"]
    assert rec["live_check"]["status"] == "no_membership"
    assert rec["possibly_stale"] is False


def test_collector_parses_unique_tooltip_without_ids():
    from collect_unique_live_text_v1 import parse_unique_item, strip_base_prefix

    text = """
Rarity: UNIQUE
Test Unique
Runemastered Test Gloves
Unique ID: 0123abcd
Item Level: 80
Implicits: 1
{enchant}{rune}+10% to all Elemental Resistances
+20 to maximum Energy Shield
Spells have +0.1 seconds to Total Cast Time
Twice Corrupted
"""
    item = parse_unique_item(text)
    assert item["name"] == "Test Unique"
    assert item["base"] == "Test Gloves" and item["base_prefix"] == "Runemastered"
    assert item["implicit"] == []  # the only implicit was a rune enchant
    assert item["explicit"] == [
        "+20 to maximum Energy Shield",
        "Spells have +0.1 seconds to Total Cast Time",
    ]
    assert item["corrupted"] is True
    assert "0123abcd" not in json.dumps(item)
    assert parse_unique_item("Rarity: RARE\nX\nY") is None
    assert strip_base_prefix("Runeforged Composite Bow") == ("Composite Bow", "Runeforged")


def test_canonical_uniques_regenerated():
    if not UNIQUES_JSON.exists():
        pytest.skip("uniques.json missing")
    uniques = {u["name"]: u for u in json.loads(UNIQUES_JSON.read_text("utf-8"))["uniques"]}
    # no variant label leaks into mod text
    assert not [(n, m) for n, u in uniques.items() for m in u["mods"] if m.startswith("[")]
    assert len(uniques["Sunsplinter"]["variant_mods"]) == 9  # 6 max-res + 3 level lines (1.0.1)
    assert not any(
        "reduced Charm Charges gained" in m and "(-" in m for m in uniques["Ingenuity"]["mods"]
    )
    # live spelling (words.datc64 Text2), with the stash spelling kept as an alias
    assert "Byrnabas" in uniques and uniques["Byrnabas"]["alternate_names"] == ["Brynabas"]
    assert uniques["Irongrasp"]["possibly_stale"] is True
    assert not uniques["Doedre's Tenure"].get("possibly_stale")  # corrected in 1.0.1
    for name, base in (("Prism of Belief", "Diamond"), ("Agnar", "Vampiric Longsword")):
        assert uniques[name]["base"] == base
    # every live roll fits one row, so it is now membership (game_unique_mod_rows)
    assert uniques["Prism of Belief"]["mod_ids"] == ["UniqueJewelSpecificSkillLevelBonus1"]


def test_mod_pool_prefers_candidates_whose_range_covers_the_roll():
    """Text matching ignores numbers, so unrelated Unique* mods match a live line.
    The pool must not show a range that excludes the observed roll (it showed
    '(30-40)% reduced Flask Effect Duration' for a '6% increased' line)."""
    import re

    from extract_uniques_data import describe_mod_pool

    class FakeIndex:
        entries = [
            ("UniqueBeltFlaskDuration1", "(30-40)% reduced Flask Effect Duration"),
            ("UniqueHeartSuffixFlaskDuration", "(4-8)% increased Flask Effect Duration"),
            ("UniqueOtherFlaskDuration", "(10-20)% increased Flask Effect Duration"),
            ("UniqueCullingStrikeThreshold1", "100% increased Culling Strike Threshold"),
            ("UniqueJewelSpecificSkillLevelBonus1", "+(1-3) to Level of all 0 Skills"),
        ]

        def match(self, text):
            def shape(s):
                s = re.sub(r"[+-]?\(?[\d.]+(?:-[\d.]+)?\)?", "#", s)
                s = re.sub(r"increased|reduced", "x", s)
                return re.sub(r"(?<=all )\S+(?= Skills)", "N", s)

            return [(m, ln) for m, ln in self.entries if shape(ln) == shape(text)]

    observed = [
        {"text": "6% increased Flask Effect Duration", "seen": 2},
        {"text": "17% increased Culling Strike Threshold", "seen": 1},
        {"text": "+2 to Level of all Arc Skills", "seen": 3},
    ]
    pool = {g["observed_examples"][0]: g for g in describe_mod_pool(observed, FakeIndex(), "")}
    flask = pool["6% increased Flask Effect Duration"]
    assert flask["text"] == "(4-8)% increased Flask Effect Duration"
    assert flask["mod_ids"][0] == "UniqueHeartSuffixFlaskDuration" and flask["range_matches"]
    cull = pool["17% increased Culling Strike Threshold"]
    # no candidate covers 17%: show the observed line, flag the id as closest only
    assert cull["text"] == "17% increased Culling Strike Threshold"
    assert cull["range_matches"] is False
    prism = pool["+2 to Level of all Arc Skills"]
    assert prism["text"] == "+(1-3) to Level of all <name> Skills"

    # a mod id naming the unique wins over generic ids
    heart = describe_mod_pool(
        [{"text": "15% increased Flask Effect Duration", "seen": 1}],
        FakeIndex(),
        "Heart of the Flask",
    )
    assert heart[0]["mod_ids"][0] == "UniqueHeartSuffixFlaskDuration"


def test_canonical_heart_pool_ranges_cover_observed_rolls():
    if not UNIQUES_JSON.exists():
        pytest.skip("uniques.json missing")
    from extract_uniques_data import _range_holds

    uniques = {u["name"]: u for u in json.loads(UNIQUES_JSON.read_text("utf-8"))["uniques"]}
    for g in uniques["Heart of the Well"]["observed_mod_pool"]:
        if g.get("range_matches"):
            assert all(_range_holds(g["text"], ex) for ex in g["observed_examples"]), g


def test_choice_option_without_stats_is_a_data_gap(tree_nodes):
    by_id = {n["node_id"]: n for n in tree_nodes.values()}
    maligaro = by_id[15108]  # The Grand Heist -> Maligaro's Perfection (grants an item)
    assert maligaro["choice_of"] == 42151
    assert maligaro["stats"] == [] and maligaro["stats_source"] == "data_gap"


def test_provider_finds_unique_by_alternate_name():
    from src.data.fresh_data_provider import get_fresh_data_provider

    provider = get_fresh_data_provider()
    found = provider.get_unique_by_name("Brynabas")
    assert found is not None and found["name"] == "Byrnabas"
