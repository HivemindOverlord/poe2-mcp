"""1.0 gaps: poe.ninja class normalisation and retired-league defaults."""

import pathlib

from src.api.poe_ninja_api import ASCENDANCY_TO_BASE_CLASS, BASE_CLASSES


def test_new_1_0_ascendancies_map_to_base_class():
    assert ASCENDANCY_TO_BASE_CLASS["Knight"] == "Duelist"
    assert ASCENDANCY_TO_BASE_CLASS["Master at Arms"] == "Duelist"
    assert ASCENDANCY_TO_BASE_CLASS["Master-at-Arms"] == "Duelist"
    assert ASCENDANCY_TO_BASE_CLASS["Assassin"] == "Shadow"
    assert ASCENDANCY_TO_BASE_CLASS["Infiltrator"] == "Shadow"
    assert ASCENDANCY_TO_BASE_CLASS["Spirit Walker"] == "Huntress"
    assert ASCENDANCY_TO_BASE_CLASS["Martial Artist"] == "Monk"
    assert {"Duelist", "Shadow"} <= BASE_CLASSES


def test_no_handler_defaults_to_retired_abyss_league():
    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "mcp_server.py"
    text = src.read_text(encoding="utf-8")
    assert 'args.get("league", "Abyss")' not in text
    assert '"default": "Abyss"' not in text
    assert 'league="Abyss"' not in text
