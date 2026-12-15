"""
find_stat_sources reads ascendancy nodes from the git-tracked 1.0 data
(data/game/ascendancies/nodes.json). It used to read only the pre-0.5,
untracked complete_models/all_ascendancies.json, so a normal checkout
reported "ascendancy node data not available" and could not answer
"which ascendancy grants Exsanguinate".
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.stat_source_index import StatSourceIndex  # noqa: E402

NODES = PROJECT_ROOT / "data" / "game" / "ascendancies" / "nodes.json"


@pytest.mark.skipif(not NODES.exists(), reason="canonical ascendancy nodes not present")
def test_exsanguinate_traces_to_blood_barbs():
    sources = StatSourceIndex().find_sources("Exsanguinate")
    assert sources["ascendancy_data_available"] is True
    hits = [(n["name"], n["ascendancy"], n["base_class"]) for n in sources["ascendancy_nodes"]]
    assert ("Blood Barbs", "Blood Mage", "Witch") in hits


def _write(tmp_path: Path, nodes: dict, ascendancies: list) -> Path:
    asc_dir = tmp_path / "game" / "ascendancies"
    asc_dir.mkdir(parents=True)
    (asc_dir / "nodes.json").write_text(json.dumps(nodes), encoding="utf-8")
    (asc_dir / "ascendancies.json").write_text(
        json.dumps({"ascendancies": ascendancies}), encoding="utf-8"
    )
    return tmp_path


def test_canonical_schema_filters_start_and_cut_content(tmp_path):
    data_dir = _write(
        tmp_path,
        {
            "ascendancy_nodes": {
                "Testmancer": {
                    "1": {"name": "Start", "kind": "start", "stats": ["Grants frost"]},
                    "2": {"name": "Frost Lord", "kind": "notable", "stats": ["Grants frost"]},
                    "3": {
                        "name": "DNT Frost",
                        "kind": "small",
                        "stats": ["Grants frost"],
                        "cut_content": True,
                    },
                }
            },
            "ascendancy_off_graph_nodes": {
                "Testmancer": {
                    "4": {"name": "Choice of Frost", "kind": "notable", "stats": ["Grants frost"]}
                }
            },
        },
        [{"display_name": "Testmancer", "base_class": "Witch"}],
    )
    nodes = StatSourceIndex(data_dir=data_dir).find_sources("frost")["ascendancy_nodes"]
    assert [(n["name"], n["kind"], n["base_class"]) for n in nodes] == [
        ("Frost Lord", "notable", "Witch"),
        ("Choice of Frost", "notable, choice option", "Witch"),
    ]


def test_legacy_file_still_used_without_canonical(tmp_path):
    legacy = tmp_path / "complete_models"
    legacy.mkdir()
    (legacy / "all_ascendancies.json").write_text(
        json.dumps(
            {
                "ascendancies": {
                    "Oldmancer": {
                        "base_class": "Witch",
                        "notable_nodes": [{"name": "Old Frost", "stats": ["Grants frost"]}],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    nodes = StatSourceIndex(data_dir=tmp_path).find_sources("frost")["ascendancy_nodes"]
    assert [n["name"] for n in nodes] == ["Old Frost"]
