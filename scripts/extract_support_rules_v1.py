#!/usr/bin/env python3
"""Extract what decides whether a support gem works with a skill, from GAME FILES.

Data flow:
    balance/gemeffects      GrantedEffect @16, AdditionalGrantedEffects @100
    balance/grantedeffects  IsSupport @8, SupportGemsOnly @66, CannotBeSupported @71,
                            ActiveSkill @80, IgnoreMinionTypes @96, AddMinionTypes @98
    balance/activeskills    DisplayName @8, SkillTypes @64, MinionSkillTypes @143
    balance/activeskilltype names of the types
    -> data/game/skill_gems/support_rules.json
    -> src/optimizer/support_validation.py

One gem can hold several skills (Wind Dancer and the burst it triggers), and a
support works when it fits any of them.

Run:  python scripts/extract_support_rules_v1.py [--extracted DIR]
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import extract_uniques_data as uniques  # noqa: E402

OUT_PATH = BASE_DIR / "data" / "game" / "skill_gems" / "support_rules.json"
PATCH_VERSION = "1.0"
ROW_SIZES = {"gemeffects": 146, "grantedeffects": 298, "activeskills": 348}


def key_list(table: "uniques.Dat", row: int, offset: int) -> List[int]:
    """Row indices held by a List<Key> column."""
    count, ptr = table.u64(row, offset), table.u64(row, offset + 8)
    if not 0 < count < 200:
        return []
    return [struct.unpack_from("<Q", table.data, table.var + ptr + 16 * i)[0] for i in range(count)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--extracted", type=Path, default=BASE_DIR / "data" / "extracted")
    args = parser.parse_args()
    uniques.GAME_BALANCE = args.extracted / "Data" / "balance"

    gems, effects, skills = (uniques.Dat(name) for name in ROW_SIZES)
    for name, table in zip(ROW_SIZES, (gems, effects, skills)):
        if table.width != ROW_SIZES[name]:
            print(f"ERROR: {name}.datc64 rows are {table.width} bytes, not {ROW_SIZES[name]}")
            return 2
    type_table = uniques.Dat("activeskilltype")
    type_names = [type_table.string(i, 0) for i in range(type_table.rows)]

    def types(table: "uniques.Dat", row: int, offset: int) -> List[str]:
        return [type_names[k] for k in key_list(table, row, offset)]

    additional: Dict[str, List[str]] = {}
    used = set()
    for row in range(gems.rows):
        main_effect = gems.key(row, 16)
        if main_effect is None:
            continue
        used.add(main_effect)
        extra = [k for k in key_list(gems, row, 100) if not effects.byte(k, 8)]
        used.update(extra)
        if extra:
            additional[effects.string(main_effect, 0)] = [effects.string(k, 0) for k in extra]

    skill_rules: Dict[str, Dict[str, Any]] = {}
    support_rules: Dict[str, Dict[str, Any]] = {}
    for row in sorted(used):
        effect_id = effects.string(row, 0)
        if effects.byte(row, 8):
            rule: Dict[str, Any] = {}
            if effects.byte(row, 66):
                rule["gems_only"] = True
            if effects.byte(row, 96):
                rule["ignore_minion_types"] = True
            if types(effects, row, 98):
                rule["add_minion_types"] = types(effects, row, 98)
            if rule:
                support_rules[effect_id] = rule
            continue
        skill = effects.key(row, 80)
        if skill is None:
            continue
        rule = {"name": skills.string(skill, 8) or "", "types": types(skills, skill, 64)}
        if types(skills, skill, 143):
            rule["minion_types"] = types(skills, skill, 143)
        if effects.byte(row, 71):
            rule["cannot_be_supported"] = True
        skill_rules[effect_id] = rule

    payload = {
        "metadata": {
            "source": "gemeffects, grantedeffects, activeskills (.datc64)",
            "patch_version": PATCH_VERSION,
            "skills": "types a support is checked against, per granted effect",
            "additional": "further skills the same gem grants; a support may fit any of them",
            "supports": "exceptions only; the type lists are in support_gems.json",
        },
        "skills": skill_rules,
        "additional": additional,
        "supports": support_rules,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"wrote {OUT_PATH.relative_to(BASE_DIR)}: {len(skill_rules)} skills, "
        f"{len(additional)} gems with more than one, {len(support_rules)} support exceptions"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
