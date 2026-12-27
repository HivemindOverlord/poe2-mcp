#!/usr/bin/env python3
"""Smoke-test the installed pip package over MCP stdio.

The repo checkout has data files the package does not ship, so a tool can work
in every test and still be broken for pip users (#270, #275). This starts the
installed `poe2-mcp` command with data downloads off, calls the data tools and
looks for a known answer in each. Exits non-zero if any tool fails.

Run it with the Python the package is installed in:
    python -m build
    python -m venv /tmp/venv && /tmp/venv/bin/pip install dist/*.whl
    /tmp/venv/bin/python scripts/package_smoke_test.py
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TIMEOUT_SECONDS = 120
REPO_ROOT = Path(__file__).resolve().parent.parent
# The part of PoB's Launch.lua that pob_install_addon looks for
LAUNCH_LUA = "\tif errMsg then\n\t\tself:ShowErrMsg(\"In 'Init': %s\", errMsg)\n\tend\n"

# (tool, arguments, text the answer must contain). The text is data only a
# loaded dataset can supply, so an empty result fails as well as an error.
CHECKS: List[Tuple[str, Dict[str, Any], str]] = [
    ("inspect_support_gem", {"support_name": "Heft"}, "30% more Maximum Physical Hit Damage"),
    ("list_all_supports", {"limit": 5}, "Effects:"),
    ("inspect_spell_gem", {"spell_name": "Fireball"}, "SkillGemFireball"),
    ("list_all_spells", {"filter_element": "fire", "limit": 50}, "**Fireball**"),
    ("validate_support_combination", {"support_gems": ["Brutality I", "Brutality II"]}, "conflict"),
    ("find_best_supports", {"skill_name": "Fireball"}, '"supports"'),
    ("calculate_character_dps", {"spell_name": "Fireball", "gem_level": 20}, "Total DPS"),
    ("inspect_keystone", {"keystone_name": "Chaos Inoculation"}, "Maximum Life is 1"),
    ("list_all_keystones", {}, "Avatar of Fire"),
    ("list_all_notables", {"filter_stat": "spell", "limit": 5}, "Spell"),
    ("inspect_passive_node", {"node_id": 56349}, "Chaos Inoculation"),
    ("analyze_passive_tree", {"node_ids": [56349]}, "Chaos Inoculation"),
    ("list_all_base_items", {"filter_type": "Wand"}, "Bone Wand"),
    ("inspect_base_item", {"item_name": "Dull Hatchet"}, "One Hand Axe"),
    ("list_all_uniques", {"slot": "Helmet"}, "Alpha's Howl"),
    ("inspect_unique", {"unique_name": "Headhunter"}, "Heavy Belt"),
    ("search_items", {"query": "Headhunter"}, "Heavy Belt"),
    ("inspect_mod", {"mod_id": "IncreasedLife5"}, "base_maximum_life"),
    ("list_all_mods", {"generation_type": "PREFIX", "limit": 5}, "Type: PREFIX"),
    ("search_mods_by_stat", {"stat_keyword": "fire resistance"}, "fire_damage_resistance"),
    ("get_mod_tiers", {"mod_base": "IncreasedLife"}, "IncreasedLife5"),
    ("get_available_mods", {"generation_type": "PREFIX", "item_class": "Wand"}, "SpellDamage"),
    ("validate_item_mods", {"mod_ids": ["IncreasedLife5", "Strength1"]}, "**Valid:** YES"),
    ("find_stat_sources", {"query": "maximum life"}, "Passive tree nodes"),
    ("explain_mechanic", {"mechanic_name": "ignite"}, "In-game definition"),
    ("get_formula", {"formula_type": "ehp"}, "Effective Hit Pool"),
]


def check_not_repo_checkout() -> None:
    """Refuse to pass by testing the checkout instead of the package."""
    spec = importlib.util.find_spec("src")
    if spec is None or not spec.origin:
        raise SystemExit(f"FAIL: poe2-mcp is not installed in {sys.executable}")
    if REPO_ROOT / "src" in Path(spec.origin).resolve().parents:
        raise SystemExit("FAIL: 'src' resolves to the repo checkout, not the installed package")


async def check_pob_addon(session: ClientSession, workdir: str) -> List[str]:
    """Install the Path of Building add-on into a stand-in PoB folder."""
    pob = Path(workdir) / "pob"
    pob.mkdir()
    (pob / "Launch.lua").write_text(LAUNCH_LUA, encoding="utf-8")
    result = await session.call_tool("pob_install_addon", {"pob_path": str(pob)})
    text = "\n".join(getattr(part, "text", "") for part in result.content)
    wanted = ("init.lua", "MCPBridge/bridge.lua", "MCPBridge/commands.lua", "MCPBridge/config.lua")
    missing = [name for name in wanted if not (pob / "Addons" / name).is_file()]
    if "Addons/init.lua" not in (pob / "Launch.lua").read_text(encoding="utf-8"):
        missing.append("loader line in Launch.lua")
    return [f"pob_install_addon: missing {missing}, got {text[:200]!r}"] if missing else []


async def run_checks(workdir: str) -> List[str]:
    """Call every tool in CHECKS; return one line per failure."""
    command = Path(sys.executable).parent / ("poe2-mcp.exe" if os.name == "nt" else "poe2-mcp")
    env = {
        **os.environ,
        "POE2_MCP_NO_DATA_FETCH": "1",
        "POE2_MCP_NO_CODE_CHECK": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    env.pop("PYTHONPATH", None)
    server = StdioServerParameters(command=str(command), args=[], env=env, cwd=workdir)
    failures: List[str] = []
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for tool, arguments, expected in CHECKS:
                result = await session.call_tool(tool, arguments)
                text = "\n".join(getattr(part, "text", "") for part in result.content)
                if not result.isError and expected in text:
                    continue
                failures.append(f"{tool} {arguments}: expected {expected!r}, got {text[:200]!r}")
            failures += await check_pob_addon(session, workdir)
    return failures


def main() -> int:
    check_not_repo_checkout()
    with tempfile.TemporaryDirectory() as workdir:
        failures = asyncio.run(asyncio.wait_for(run_checks(workdir), TIMEOUT_SECONDS))
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    total = len(CHECKS) + 1  # and pob_install_addon
    print(f"{total - len(failures)}/{total} tools OK", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
