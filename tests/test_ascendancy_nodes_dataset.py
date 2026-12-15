"""
Tests for the ascendancy node dataset (campaign C5, closes #137 row 1b).

Since the 1.0 refresh data/game/ascendancies/nodes.json is canonical game
data: node membership from passiveskills.datc64's Ascendancy key (@102),
text rendered from the game's .csd stat descriptions
(scripts/extract_passive_tree_v2.py). 0.5 used the PoB tree under the
psg+pob precedent; that exception is no longer needed for ascendancies.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.ascendancy_resolver import AscendancyResolver


@pytest.fixture(scope="module")
def resolver():
    return AscendancyResolver()


def test_dataset_ships_with_provenance():
    data = json.loads(
        (PROJECT_ROOT / "data" / "game" / "ascendancies" / "nodes.json").read_text(encoding="utf-8")
    )
    meta = data["metadata"]
    assert "passiveskills.datc64" in meta["source"]
    assert "PathOfBuilding" not in meta["source"]
    assert meta["patch_version"] == "1.0"
    assert meta["ascendancy_count"] >= 27
    assert meta["node_count"] >= 500


@pytest.mark.parametrize(
    "name,base_class",
    [
        ("Master at Arms", "Duelist"),
        ("Knight", "Duelist"),
        ("Assassin", "Shadow"),
        ("Infiltrator", "Shadow"),
    ],
)
def test_new_10_ascendancies_have_nodes(resolver, name, base_class):
    """1.0 brought back Duelist and Shadow with two ascendancies each."""
    info = resolver.get_ascendancy_info(name)
    assert info, f"{name} not resolvable"
    assert info["base_class"] == base_class
    nodes = info.get("notable_nodes") or {}
    assert len(nodes) >= 15, f"{name} has only {len(nodes)} nodes"
    assert any(v.get("kind") == "start" for v in nodes.values())
    assert any(v.get("kind") == "notable" for v in nodes.values())


def test_new_05_ascendancies_have_nodes(resolver):
    """The #135-class gap: Martial Artist and Spirit Walker were
    class-mapped but had zero node data before this dataset."""
    for name, min_nodes in (("Martial Artist", 10), ("Spirit Walker", 10)):
        info = resolver.get_ascendancy_info(name)
        assert info, f"{name} not resolvable"
        nodes = info.get("notable_nodes") or {}
        assert len(nodes) >= min_nodes, f"{name} has only {len(nodes)} nodes"
        assert any(v.get("kind") == "notable" for v in nodes.values())


def test_eternal_life_text_anchor(resolver):
    """Exact game text for the commander's Lich pivot keystone — locks
    the dataset's stat fidelity."""
    lich = resolver.get_ascendancy_info("Lich")
    nodes = lich.get("notable_nodes") or {}
    eternal = [v for v in nodes.values() if v.get("name") == "Eternal Life"]
    assert eternal, "Eternal Life missing from Lich"
    assert eternal[0]["stats"] == ["Your Life cannot change while you have Energy Shield"]


def test_existing_ascendancies_enriched_not_broken(resolver):
    info = resolver.get_ascendancy_info("Infernalist")
    assert info["base_class"] == "Witch"
    nodes = info.get("notable_nodes") or {}
    names = {v.get("name") for v in nodes.values()}
    assert "Loyal Hellhound" in names
    assert info.get("node_source") == "datc64_1_0"


def test_node_kinds_classified(resolver):
    info = resolver.get_ascendancy_info("Lich")
    kinds = {v.get("kind") for v in (info.get("notable_nodes") or {}).values()}
    assert "notable" in kinds
    assert "small" in kinds
