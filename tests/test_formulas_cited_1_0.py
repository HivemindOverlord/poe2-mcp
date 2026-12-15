"""
get_formula entries checked against 1.0 game data and the PoB code they cite.
"""

import json
import math
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULAS, get_formulas_by_category

KEYWORDS = PROJECT_ROOT / "data" / "game" / "keywords" / "keywords.json"


def _keyword(kid: str) -> str:
    data = json.loads(KEYWORDS.read_text(encoding="utf-8"))
    items = data.get("keywords") or data
    entries = items.values() if isinstance(items, dict) else items
    return next(e["definition"] for e in entries if isinstance(e, dict) and e.get("id") == kid)


def test_crit_default_bonus_matches_game():
    assert "+100%" in _keyword("CriticalDamageBonus")
    crit = FORMULAS["crit"]
    assert "+100%" in crit["formula"]
    text = json.dumps(crit)
    assert "default 150%" not in text and "Elemental Overload" not in text
    assert "1.5 = 150%" not in json.dumps(FORMULAS["dps"])


def test_penetration_rules_match_game():
    pen = _keyword("Penetration")
    assert "minimum of 0%" in pen and "does not affect damage with Ailments" in pen
    assert "negative" in _keyword("Exposure")
    rules = " ".join(FORMULAS["penetration"]["key_rules"])
    assert "only down to 0%" in rules and "only Hits" in rules


def _pob_radius(base: int, inc_area: float, more_area: float = 1.0) -> int:
    # Port of PoB calcAreaMod + calcRadius (CalcOffence.lua @ 76a451c47)
    area_pct = math.floor(round(100 + inc_area) * round(more_area * 100) / 100)
    area_mod = area_pct / 100
    return math.floor(base * math.floor(100 * math.sqrt(area_mod)) / 100)


def test_area_example_and_table_follow_pob_math():
    assert _pob_radius(24, 50) == 29
    assert "29-unit" in FORMULAS["area"]["example"]["result"]
    table = FORMULAS["area"]["reference_table"]
    for inc, mult in re.findall(r"\+(\d+)%\s*\|\s*([\d.]+)×", table):
        # PoB floors the radius percent: floor(100 * sqrt(area_mod)) / 100
        assert math.floor(100 * math.sqrt(1 + int(inc) / 100)) / 100 == float(mult)


def test_cited_entries_name_pob_commit_and_are_categorised():
    for key in ("crit", "penetration", "area"):
        sources = " ".join(FORMULAS[key]["sources"])
        assert "76a451c47" in sources and "CalcOffence.lua" in sources
    assert {"penetration", "area"} <= set(get_formulas_by_category("damage"))
