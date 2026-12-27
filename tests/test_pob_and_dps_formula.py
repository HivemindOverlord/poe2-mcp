"""
get_formula('dps') left out the attack skill's own damage %, the enemy's
resistance and the hit chance. Followed literally on 70 real 1.0 builds it gave
41% of Path of Building's DPS (median).

The rows are single hits measured in headless PoB 0.28.1 (commit 60e8e7c4b);
only the inputs of the formula are kept here.
"""

import asyncio
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULAS


def _follow_the_text(types, crit, bonus, hit, uses, hits_per_use=1, skill=1, lucky=False):
    """The steps of the 'dps' entry. types: (min, max, increased %, more, enemy taken)."""
    total = 0
    for low, high, increased, more, taken in types:
        roll = (low + 2 * high) / 3 if lucky else (low + high) / 2
        total += roll * skill * (1 + increased / 100) * more * taken
    return total * (1 + crit * bonus) * hit * uses * hits_per_use


@pytest.mark.parametrize(
    "inputs, pob",
    [
        # attack that hits 1.44 times per use
        (
            dict(
                types=[
                    (972.8, 2102.5, 856, 3.445, 0.999),
                    (40.2, 313.1, 856, 2.551, 0.5),
                    (37.2, 70.2, 856, 2.551, 0.5),
                    (750.8, 1391.2, 880, 2.551, 0.61),
                    (89.4, 168.4, 856, 2.551, 1),
                ],
                crit=0.1024,
                bonus=1.16,
                hit=0.98,
                uses=0.9883,
                hits_per_use=1.44,
                skill=12.77,
            ),
            1451602,
        ),
        # spell
        (
            dict(
                types=[(3814.4, 7083.4, 771, 3.328, 2.587)], crit=0.189, bonus=1.64, hit=1.0, uses=8
            ),
            4282435,
        ),
        # Lucky damage
        (
            dict(
                types=[
                    (514.0, 1289.6, 636, 4.739, 1),
                    (84.3, 316.1, 636, 4.739, 0.69),
                    (90.0, 182.9, 636, 4.739, 0.69),
                    (247.3, 535.6, 636, 4.739, 0.69),
                ],
                crit=0.05,
                bonus=1,
                hit=1.0,
                uses=14.649,
                skill=5.59,
                lucky=True,
            ),
            4810661,
        ),
    ],
)
def test_dps_matches_pob(inputs, pob):
    assert _follow_the_text(**inputs) == pytest.approx(pob, rel=0.02)


def test_the_entry_names_every_step():
    entry = FORMULAS["dps"]
    text = entry["formula"] + entry["expanded"]
    for step in ("Skill_Damage%", "Enemy_Taken", "Hit_Chance", "Hits_Per_Use", "Crit_Factor"):
        assert step in text, step
    assert "(Min + 2 × Max) / 3" in text
    assert "changes only Min or only Max" in text


def test_the_gem_tool_shows_the_skill_damage_the_entry_asks_for():
    from src.mcp_server import PoE2BuildOptimizerMCP

    quoted = re.search(r"'(Attack Damage: )\d+(% of base)'", str(FORMULAS["dps"]["variables"]))
    server = PoE2BuildOptimizerMCP()
    result = asyncio.run(server.handle_call_tool("inspect_spell_gem", {"spell_name": "Eviscerate"}))
    plain = result[0].text.replace("*", "")
    assert re.search(rf"{quoted[1]}\d+{re.escape(quoted[2])}", plain)
