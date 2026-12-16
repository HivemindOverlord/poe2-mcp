"""
Hermetic tests for passive-tree stat line shaping in src/parsers/csd_renderer.py.

GGG's .csd templates use \\n for two things: separate statements on one node
("Cannot use Charms\\n30% more Recovery from Flasks") and hard-wrapping ONE long
sentence ("... if you've\\nused a Mana Flask in the past 8 seconds"). The tree
extractor renders with join_wrapped=True so each stat line is one whole
statement. table_only variants ("More damage per leap@{0}%") are character-panel
phrasing and must not win over the tooltip variant.

All .csd inputs are synthetic (tmp_path); no game data needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.csd_renderer import CsdRenderer, split_description_lines  # noqa: E402

# Templates hold a literal backslash-n, exactly as the .csd files do.
NL = "\\n"


def _write_csd(directory: Path, name: str, body: str) -> None:
    (directory / f"{name}.csd").write_bytes(body.encode("utf-16"))


def _renderer(tmp_path: Path) -> CsdRenderer:
    body = (
        "description\n"
        "\t1 mana_cost_efficiency_if_flask\n"
        "\t1\n"
        f"\t\t# \"{{0}}% increased Mana Cost Efficiency of Attacks if you've{NL}"
        'used a Mana Flask in the past 8 seconds"\n'
        "description\n"
        "\t1 keystone_oasis\n"
        "\t1\n"
        f'\t\t# "Cannot use Charms{NL}30% more Recovery from Flasks"\n'
        "description\n"
        "\t1 vivid_stag_damage\n"
        "\t3\n"
        '\t\t1|# table_only "More damage per leap@{0}%"\n'
        '\t\t1|# "Stags deal {0}% more damage per leap"\n'
        '\t\t#|-1 "Stags deal {0}% less damage per leap" negate 1\n'
        "description\n"
        "\t1 panel_only_stat\n"
        "\t1\n"
        '\t\t# table_only "Panel only@{0}"\n'
    )
    _write_csd(tmp_path, "passive_skill_stat_descriptions", body)
    return CsdRenderer(tmp_path)


def test_split_keeps_separate_statements():
    text = f"Cannot use Charms{NL}30% more Recovery from Flasks"
    assert split_description_lines(text, join_wrapped=True) == [
        "Cannot use Charms",
        "30% more Recovery from Flasks",
    ]


def test_split_joins_lowercase_continuation():
    text = f"Ignites you inflict spread to other Enemies that{NL}stay within 1.5 metres"
    assert split_description_lines(text, join_wrapped=True) == [
        "Ignites you inflict spread to other Enemies that stay within 1.5 metres"
    ]


def test_split_joins_after_dangling_word():
    text = (
        f"Arrows gain Critical Damage Bonus as they travel farther, up to{NL}"
        "50% increased Critical Damage Bonus after 7 metres"
    )
    assert split_description_lines(text, join_wrapped=True) == [
        "Arrows gain Critical Damage Bonus as they travel farther, up to "
        "50% increased Critical Damage Bonus after 7 metres"
    ]
    text = f"granting Primal Bounty 100% more{NL}Empowerment effect per Feather"
    assert split_description_lines(text, join_wrapped=True) == [
        "granting Primal Bounty 100% more Empowerment effect per Feather"
    ]


def test_split_keeps_list_items_after_colon():
    text = (
        f"Can tattoo Runes onto your body, gaining{NL}additional Rune-only sockets:{NL}"
        f"1 Helmet socket{NL}2 Body Armour sockets"
    )
    assert split_description_lines(text, join_wrapped=True) == [
        "Can tattoo Runes onto your body, gaining additional Rune-only sockets:",
        "1 Helmet socket",
        "2 Body Armour sockets",
    ]
    # lowercase list items stay separate once a ":" header opened the list
    text = f"Storm and Plant Spells:{NL}deal 50% more damage{NL}cost 50% less"
    assert split_description_lines(text, join_wrapped=True) == [
        "Storm and Plant Spells:",
        "deal 50% more damage",
        "cost 50% less",
    ]


def test_split_default_is_raw_newline_split():
    text = f"30% chance to not{NL}expend Ammunition{NL}{NL}x"
    assert split_description_lines(text) == ["30% chance to not", "expend Ammunition", "x"]


def test_render_join_wrapped_gives_one_line_per_statement(tmp_path):
    renderer = _renderer(tmp_path)
    lines, undescribed = renderer.render(
        {"mana_cost_efficiency_if_flask": 25, "keystone_oasis": 1}, join_wrapped=True
    )
    assert undescribed == []
    assert lines == [
        "25% increased Mana Cost Efficiency of Attacks if you've used a Mana Flask "
        "in the past 8 seconds",
        "Cannot use Charms",
        "30% more Recovery from Flasks",
    ]


def test_render_default_keeps_raw_split(tmp_path):
    lines, _ = _renderer(tmp_path).render({"mana_cost_efficiency_if_flask": 25})
    assert lines == [
        "25% increased Mana Cost Efficiency of Attacks if you've",
        "used a Mana Flask in the past 8 seconds",
    ]


def test_render_prefers_tooltip_over_table_only(tmp_path):
    renderer = _renderer(tmp_path)
    assert renderer.render({"vivid_stag_damage": 20})[0] == ["Stags deal 20% more damage per leap"]
    assert renderer.render({"vivid_stag_damage": -20})[0] == ["Stags deal 20% less damage per leap"]


def test_render_table_only_still_used_when_nothing_else_matches(tmp_path):
    assert _renderer(tmp_path).render({"panel_only_stat": 3})[0] == ["Panel only@3"]


def _tree_stat_lists():
    import json

    tree_path = PROJECT_ROOT / "data" / "game" / "passive_tree" / "tree.json"
    if not tree_path.exists():
        import pytest

        pytest.skip("data/game/passive_tree/tree.json not present")
    nodes = json.loads(tree_path.read_text(encoding="utf-8"))["nodes"]
    for node in nodes.values():
        yield node, node["stats"]
        for option in node.get("options") or []:
            yield node, option["stats"]


def test_tree_dataset_has_no_mid_sentence_splits():
    """A lowercase-led stat line is only allowed as an item of a ':' list."""
    bad = []
    for node, stats in _tree_stat_lists():
        in_list = False
        for line in stats:
            if line[:1].islower() and not in_list:
                bad.append((node["node_id"], line))
            in_list = in_list or line.rstrip().endswith(":")
    assert bad == []


def test_tree_dataset_has_no_table_only_phrasing():
    bad = [
        (node["node_id"], line)
        for node, stats in _tree_stat_lists()
        for line in stats
        if "@" in line
    ]
    assert bad == []
