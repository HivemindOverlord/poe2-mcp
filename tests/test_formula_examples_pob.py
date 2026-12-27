"""
get_formula: Claude does its maths with these entries, so every worked example
has to add up, the constants have to be the game's, and the rules have to give
what Path of Building gives.

The PoB numbers were measured in headless PoB (commit 76a451c47) with one plain
attack against a level 80 monster, changing one modifier at a time.
"""

import asyncio
import json
import math
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULA_ALIASES, FORMULAS, get_formula
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

GAME = PROJECT_ROOT / "data" / "game"
FUNCTIONS = {"floor": math.floor, "sqrt": math.sqrt, "min": min, "max": max, "round": round}
ARITHMETIC = re.compile(rf"(?:[\d.,\s+*/()-]|\b(?:{'|'.join(FUNCTIONS)})\()+")

# defaultmonsterstats.datc64 (1.0): level -> Ailment Threshold, Poise Threshold, Leech Resistance %
MONSTER_STATS = {
    50: (3426, 4387, 60.38),
    65: (9649, 26703, 78.84),
    70: (18272, 53405, 84.32),
    75: (34602, 106973, 88.67),
    80: (65527, 213635, 92.04),
    85: (79967, 271810, 94.60),
}


def _value(text):
    """The number an arithmetic snippet such as '100 × (1 - 0.50)' stands for, else None."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text).strip()
    text = re.sub(
        r"(?<=[\d.%])\s+(\([\d.]+%\)|[A-Za-z(][A-Za-z ,()]*)$", "", text
    )  # unit or comment
    text = re.sub(r"([\d.]+)%", r"(\1/100)", text).replace("×", "*").replace(" x ", " * ")
    if not re.search(r"\d", text) or not ARITHMETIC.fullmatch(text):
        return None
    try:
        return float(eval(text, {"__builtins__": {}, **FUNCTIONS}))  # arithmetic only
    except (SyntaxError, TypeError):
        return None


def _served(key, result, **values):
    """Work out one line of the formula text the tool serves, with these inputs."""
    entry = FORMULAS[key]
    lines = (entry["formula"] + "\n" + entry.get("expanded", "")).splitlines()
    formula = next(l.split("=", 1)[1] for l in lines if l.split("=")[0].strip() == result)
    formula = re.sub(r"\s{2,}\(.*$|, recovered.*$", "", formula).replace("×", "*")
    for name in sorted(values, key=len, reverse=True):
        formula = re.sub(rf"\b{re.escape(name)}(\[\w\]|\b)%?", f"({values[name]})", formula)
    return eval(formula, {"__builtins__": {}, **FUNCTIONS})


def _constants():
    data = json.loads((GAME / "gameconstants" / "gameconstants.json").read_text(encoding="utf-8"))
    return data.get("constants") or data


def _keyword(kid):
    data = json.loads((GAME / "keywords" / "keywords.json").read_text(encoding="utf-8"))
    items = data.get("keywords") or data
    entries = items.values() if isinstance(items, dict) else items
    return next(e["definition"] for e in entries if isinstance(e, dict) and e.get("id") == kid)


def _rows(key):
    for line in FORMULAS[key]["reference_table"].splitlines():
        cells = [c.strip().rstrip("%").replace(",", "") for c in line.split("|")]
        if cells[0].isdigit():
            yield [float(c) for c in cells]


def _equalities(text):
    """Every 'a = b' in a worked example where both sides are plain numbers or arithmetic."""
    text = re.sub(r"\n\s*=", " =", text)  # '= 0.50' on its own line continues the line above
    for part in re.split(r"\n|->|;|:(?=\s)", text):
        values = [_value(side) for side in part.split("=")]
        for left, right in zip(values, values[1:]):
            if left is not None and right is not None:
                yield part.strip(), left, right


@pytest.mark.parametrize("key", sorted(FORMULAS))
def test_worked_example_adds_up(key):
    found = list(_equalities(FORMULAS[key]["example"]["calculation"]))
    assert found, "no calculation could be read from this example"
    for part, left, right in found:
        assert right == pytest.approx(left, rel=0.02), part


def test_the_arithmetic_check_reads_the_examples():
    assert _value("100 × (1 - 0.50)") == 50
    assert _value("1,000 × 25%") == 250
    assert _value("44% per hit") == pytest.approx(0.44)
    assert _value("100% default + 50%") is None
    assert _value("Total Block") is None


def test_monster_tables_are_the_games():
    for level, resistance, leech in _rows("leech"):
        if level in MONSTER_STATS:
            assert resistance == MONSTER_STATS[level][2]
        assert leech == pytest.approx(40000 * 0.10 * (1 - resistance / 100), abs=1)
    for level, poise in _rows("stun"):
        assert poise == MONSTER_STATS[level][1]
    for level, threshold, ignite, shock in _rows("ailment"):
        assert threshold == MONSTER_STATS[level][0]
        assert (ignite, shock) == (threshold * 5, threshold * 4)


def test_constants_are_the_games():
    constants = _constants()
    scaled = lambda name: constants[name]["scaled"]
    assert scaled("EffectiveMaxDamageForLeech") == 40000 and "40000" in FORMULAS["leech"]["formula"]
    assert scaled("LightStunMinimumChance") == 15 and "15%" in FORMULAS["stun"]["formula"]
    assert scaled("HeavyStunDamageScale") == 0.58 and "0.58" in FORMULAS["stun"]["expanded"]
    table = FORMULAS["ailment"]["expanded"]
    for ailment, base, seconds in (
        ("Ignite", "IgniteHitDamagePercentPerMinute", "BaseIgniteDuration"),
        ("Bleeding", "BleedingHitDamagePercentPerMinute", "BaseBleedingDuration"),
        ("Poison", "PoisonHitDamagePercentPerMinute", "BasePoisonDuration"),
    ):
        row = next(l for l in table.splitlines() if l.startswith(ailment) and "|" in l)
        assert f"{scaled(base) / 60:.0f}%" in row and f"{scaled(seconds):.0f} s" in row


def test_conversion_uses_only_the_new_type():
    assert "no longer scale with modifiers to the old damage type" in _keyword("Conversion")
    entry = FORMULAS["conversion"]
    assert "175 total" in entry["example"]["result"]
    assert "Cannot convert backwards" not in json.dumps(entry)
    assert "Final[B] = (Base[B]" in entry["formula"] and "Increased[A]" not in entry["formula"]
    notes = PoE2MechanicsKnowledgeBase().get_mechanic("damage_conversion")
    text = " ".join([notes.detailed_explanation, *notes.common_questions.values()])
    assert "one-way" not in text.lower() and "BOTH" not in text


def test_leech_matches_pob():
    text = _keyword("LifeLeech")
    assert "single instance" in text and "one second" in text
    entry = FORMULAS["leech"]
    assert "ONE instance" in entry["expanded"]
    common = dict(Type_Share=1, Leech=0.10, Increased_Leech_Amount=0)
    common["Monster_Leech_Resistance"] = MONSTER_STATS[80][2] / 100
    # 91,982 damage hit, 10% leech: only 40,000 counts
    assert _served("leech", "Leech", Hit=91982, **common) == pytest.approx(318.4, abs=0.1)
    leech = _served("leech", "Leech", Hit=225.03, **common)
    assert leech == pytest.approx(1.795, rel=0.01)
    # 100% faster: half the duration, twice the rate, and 4.6 hits per second do not stack
    rate = _served("leech", "Leech/sec", Leech=leech, Duration=0.5, Hits_Per_Second=4.6)
    assert rate == pytest.approx(3.629, rel=0.02)


def test_stun_matches_pob():
    base = dict(Poise_Threshold=MONSTER_STATS[80][1], Increased_Stun_Buildup=0, More_Stun_Buildup=1)
    physical = 100 * _served(
        "stun", "Buildup", Damage_Dealt=225.0346, Stun_Bonuses=1.5 * 1.5, **base
    )
    assert physical == pytest.approx(0.13746, rel=0.001)
    fire = 100 * _served("stun", "Buildup", Damage_Dealt=460, Stun_Bonuses=1.5, **base)
    assert fire == pytest.approx(0.18733, rel=0.001)


def test_ailments_match_pob():
    hit = dict(
        Hit_Damage=1000, Base=0.20, Increased_Magnitude=0, More_Magnitude=1, Faster=1, Active=1
    )
    # PoB gives 120 Ignite DPS against 40% resistance, with and without 100% penetration
    assert _served("ailment", "Ailment_DPS", Enemy_Taken=0.60, **hit) == pytest.approx(120)
    hit.update(Hit_Damage=2000, Increased_Magnitude=0.50)
    assert _served("ailment", "Ailment_DPS", Enemy_Taken=1, **hit) == pytest.approx(600)
    # Shock: PoB 0.38152% for 1,000 lightning; the entry says 1% per 4% of the threshold
    assert "1% per 4% of the target's Ailment Threshold" in FORMULAS["ailment"]["expanded"]
    assert 100 * 1000 / MONSTER_STATS[80][0] / 4 == pytest.approx(0.38152, rel=0.001)


def test_spirit_example_follows_its_formula():
    base = dict(
        Support_Multiplier=1,
        Increased_Reservation=0,
        Reservation_Efficiency=0.25,
        More_Reservation=1,
        More_Efficiency=1,
    )
    assert _served("spirit", "Reserved_Spirit", Skill_Spirit=30, **base) == 24
    assert _served("spirit", "Reserved_Spirit", Skill_Spirit=60, **base) == 48


@pytest.mark.parametrize(
    "asked, key",
    [
        ("armour", "armor"),
        ("Life Leech", "leech"),
        ("heavy_stun", "stun"),
        ("ignite", "ailment"),
        ("evasion", "accuracy"),
        ("damage over time", "dot"),
        ("damage conversion", "conversion"),
        ("max hit", "ehp"),
        ("AoE", "area"),
        ("chaos resistance", "resistance"),
    ],
)
def test_everyday_names_find_the_formula(asked, key):
    assert get_formula(asked) is FORMULAS[key]


@pytest.mark.parametrize("asked", ["a", "e", "warcry", "movement speed"])
def test_unrelated_words_do_not_match(asked):
    assert "error" in get_formula(asked)


def test_aliases_point_to_real_entries():
    assert set(FORMULA_ALIASES.values()) <= set(FORMULAS)


def test_tool_lists_and_serves_every_formula():
    from src.mcp_server import PoE2BuildOptimizerMCP

    async def ask():
        server = PoE2BuildOptimizerMCP()
        try:
            listing = (await server._handle_get_formula({"formula_type": None}))[0].text
            pages = {
                k: (await server._handle_get_formula({"formula_type": k}))[0].text for k in FORMULAS
            }
        finally:
            await server.cleanup()
        return listing, pages

    listing, pages = asyncio.run(ask())
    source = (PROJECT_ROOT / "src" / "mcp_server.py").read_text(encoding="utf-8")
    offered = re.search(r'"Formula type: ([^"]*)"', source).group(1)
    for key, page in pages.items():
        assert f"## {key}\n" in listing
        assert FORMULAS[key]["name"] in page and "## Example" in page
        assert re.search(rf"\b{key}\b", offered), f"{key} is missing from the tool description"
