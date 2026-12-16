"""
Elemental resistance penalty by area level (resistancepenaltyperarealevel.datc64
-> data/game/resistance_penalty/resistance_penalty.json).

The knowledge base used to say "-30% after Act 5"; the 1.0 table says the
penalty grows in -10% steps with area level and is -60% from area level 65
(maps). These tests read only the git-tracked JSON (plus synthetic data), never
data/extracted/, so they run on a clean checkout.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.resistance_penalty import (  # noqa: E402
    DEFAULT_PATH,
    describe_penalty_steps,
    endgame_area_level,
    get_resistance_penalty,
    penalty_steps,
)

# The 1.0 table, collapsed to the levels where the penalty changes.
EXPECTED_STEPS = [
    (1, 0),
    (16, -10),
    (33, -20),
    (45, -30),
    (54, -40),
    (60, -50),
    (65, -60),
]


# ---------------------------------------------------------------------------
# Tracked JSON
# ---------------------------------------------------------------------------


def test_tracked_json_matches_1_0_table():
    data = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    assert data["metadata"]["source"] == "resistancepenaltyperarealevel.datc64"
    assert data["metadata"]["row_count"] == 100
    assert sorted(int(k) for k in data["by_area_level"]) == list(range(1, 101))
    assert [(s["from_area_level"], s["penalty"]) for s in data["steps"]] == EXPECTED_STEPS


@pytest.mark.parametrize(
    "area_level,penalty",
    [
        (1, 0),
        (15, 0),
        (16, -10),
        (32, -10),
        (33, -20),
        (44, -20),
        (45, -30),
        (53, -30),
        (54, -40),
        (59, -40),
        (60, -50),
        (64, -50),
        (65, -60),
        (83, -60),
        (100, -60),
    ],
)
def test_penalty_by_area_level(area_level, penalty):
    assert get_resistance_penalty(area_level) == penalty


def test_default_is_endgame():
    assert get_resistance_penalty() == -60
    assert endgame_area_level() == 65


def test_out_of_range_levels_clamp():
    assert get_resistance_penalty(0) == 0
    assert get_resistance_penalty(250) == -60


def test_steps_and_description():
    assert [(s["from_area_level"], s["penalty"]) for s in penalty_steps()] == EXPECTED_STEPS
    text = describe_penalty_steps()
    assert text.startswith("0% at area level 1-15")
    assert text.endswith("-60% from area level 65")


# ---------------------------------------------------------------------------
# Loader contract and extractor (synthetic data)
# ---------------------------------------------------------------------------


def test_loader_fills_gaps_from_steps(tmp_path):
    path = tmp_path / "penalty.json"
    path.write_text(json.dumps({"by_area_level": {"1": 0, "10": -10, "20": -20}}), encoding="utf-8")
    assert get_resistance_penalty(5, path=path) == 0
    assert get_resistance_penalty(15, path=path) == -10
    assert get_resistance_penalty(path=path) == -20
    assert endgame_area_level(path=path) == 20


def _fake_table(rows):
    body = b"".join(struct.pack("<ii", level, penalty) for level, penalty in rows)
    return struct.pack("<I", len(rows)) + body + b"\xbb" * 8


def _extractor():
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    try:
        import extract_resistance_penalty_v1 as mod
    finally:
        sys.path.pop(0)
    return mod


def test_extractor_reads_layout(tmp_path):
    mod = _extractor()
    src = tmp_path / "resistancepenaltyperarealevel.datc64"
    src.write_bytes(_fake_table([(1, 0), (2, 0), (3, -10), (4, -60)]))
    result = mod.extract(src)
    assert result["by_area_level"] == {"1": 0, "2": 0, "3": -10, "4": -60}
    assert result["steps"] == [
        {"from_area_level": 1, "penalty": 0},
        {"from_area_level": 3, "penalty": -10},
        {"from_area_level": 4, "penalty": -60},
    ]


def test_extractor_rejects_changed_layout(tmp_path):
    mod = _extractor()
    src = tmp_path / "resistancepenaltyperarealevel.datc64"
    # A 12-byte row (a new column) must fail loudly, not misread.
    src.write_bytes(struct.pack("<I", 1) + struct.pack("<iii", 1, 0, 0) + b"\xbb" * 8)
    with pytest.raises(ValueError, match="layout changed"):
        mod.extract(src)


# ---------------------------------------------------------------------------
# Knowledge text no longer claims "-30% after Act 5"
# ---------------------------------------------------------------------------


def test_knowledge_text_quotes_table():
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

    res = PoE2MechanicsKnowledgeBase().mechanics["resistances"]
    blob = " ".join(
        [
            res.detailed_explanation,
            res.how_it_works,
            res.calculation_formula,
            res.changed_from_poe1 or "",
            " ".join(res.important_notes),
            " ".join(res.common_questions.values()),
        ]
    )
    assert "after Act 5" not in blob
    assert "-30% to elemental resistances" not in blob
    assert "-60% from area level 65" in blob
    # Every intermediate step in the text matches the tracked table.
    for level, penalty in EXPECTED_STEPS[1:-1]:
        assert f"{penalty}% at {level}" in blob


def test_formula_rule_quotes_table():
    from src.knowledge.formulas import FORMULAS

    rules = " ".join(FORMULAS["resistance"]["key_rules"])
    assert "-60% from 65 (maps)" in rules


# ---------------------------------------------------------------------------
# MCP wiring
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module")
async def mcp():
    from src.mcp_server import PoE2BuildOptimizerMCP

    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    return instance


@pytest.mark.asyncio
async def test_validator_states_penalty_assumption(mcp):
    r = await mcp._handle_validate_build_constraints(
        {"character_data": {"fire_res": 75, "cold_res": 75, "lightning_res": 75}}
    )
    text = r[0].text
    assert "-60% from area level 65" in text


@pytest.mark.asyncio
async def test_validator_no_penalty_note_without_elemental_res(mcp):
    r = await mcp._handle_validate_build_constraints({"character_data": {"chaos_res": 0}})
    assert "area-level penalty" not in r[0].text


@pytest.mark.asyncio
async def test_live_state_shows_area_penalty(mcp, tmp_path):
    log = tmp_path / "Client.txt"
    log.write_text(
        "2026/12/15 10:00:00 123 abc [INFO Client 1] "
        'Generating level 47 area "P2_1" with seed 12345\n',
        encoding="utf-8",
    )
    r = await mcp._handle_get_live_game_state({"log_path": str(log)})
    assert "Elemental resistance penalty at area level 47:** -30%" in r[0].text
