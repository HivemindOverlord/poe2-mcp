"""
Build the data of the web Interaction Explorer: which support fits which skill.

  data/game/skill_gems/skill_gems.json, support_rules.json   skills and their types
  data/game/support_gems/support_gems.json                   supports, their rules and families
      -> web/static/data/skill_support_interactions.json

The rules are not evaluated here. ``web/src/lib/supportRules.js`` does that in the browser, the
same way as ``src/optimizer/support_validation.py`` (the MCP tool validate_support_combination);
tests/test_pob_and_interaction_page.py compares the two.

Run again after a new game data extraction:
    python scripts/build_web_skill_supports_v1.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.optimizer.support_validation import (  # noqa: E402
    ActiveSkillEffect,
    fold_name,
    load_rule_data,
)

GAME = ROOT / "data" / "game"
OUT = ROOT / "web" / "static" / "data" / "skill_support_interactions.json"


def effect_record(effect: ActiveSkillEffect) -> Dict[str, Any]:
    """One skill effect, without the parts that are empty."""
    if effect.minion_types_unknown:
        raise ValueError(f"{effect.effect_id}: minion types missing in support_rules.json")
    record: Dict[str, Any] = {"id": effect.effect_id, "types": effect.skill_types}
    if effect.minion_types:
        record["minion"] = effect.minion_types
    if effect.cannot_be_supported:
        record["unsupportable"] = True
    return record


def build() -> Dict[str, List[Dict[str, Any]]]:
    data = load_rule_data()
    gems = json.loads((GAME / "skill_gems/skill_gems.json").read_text(encoding="utf-8"))
    supports = json.loads((GAME / "support_gems/support_gems.json").read_text(encoding="utf-8"))

    skills: Dict[str, Dict[str, Any]] = {}
    for gem in gems["skill_gems"]:
        key = fold_name(gem["name"])
        if gem["gem_type"] == "Support" or key in skills:
            continue
        skills[key] = {
            "name": gem["name"].replace("{0}", "(any)"),
            "type": gem["gem_type"],
            # Tier 0: no gem to cut; the skill comes from an item or the passive tree.
            "granted": not gem["tier"],
            "effects": [effect_record(effect) for effect in data.find_gem_skills(gem["name"])],
        }

    listed = []
    for support_id in supports["support_gems"]:
        rule = data.find_support(support_id)
        if rule is None or data.has_no_gem(rule):
            continue
        record: Dict[str, Any] = {"id": rule["id"], "name": rule["gem_name"]}
        for key, value in (
            ("family", rule.get("gem_family")),
            ("require", rule.get("require_skill_types")),
            ("exclude", rule.get("exclude_skill_types")),
            ("add", rule.get("add_skill_types")),
            ("ignoreMinion", bool(rule.get("ignore_minion_types"))),
            ("effects", [effect_record(e) for e in data.granted_with(rule["id"], rule["name"])]),
        ):
            if value:
                record[key] = value
        listed.append(record)

    return {
        "skills": sorted(skills.values(), key=lambda skill: fold_name(skill["name"])),
        "supports": sorted(listed, key=lambda support: fold_name(support["name"])),
    }


def main() -> None:
    result = build()
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    OUT.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{len(result['skills'])} skills, {len(result['supports'])} supports -> {OUT}")


if __name__ == "__main__":
    main()
