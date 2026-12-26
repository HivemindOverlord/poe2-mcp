"""Every gem link in the local list of real builds must be accepted.

Local only, with the same private list as test_real_builds_local.py. Failures
name a build by its position, never by its code or items.
"""

import pytest
from test_real_builds_local import CODES_FILE, _active, _decode

from src.optimizer.support_validation import load_rule_data, validate_support_rules

pytestmark = pytest.mark.skipif(
    not CODES_FILE.is_file(), reason="no local list of real builds (see test_real_builds_local.py)"
)


def test_every_real_gem_link_is_valid():
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    rules = load_rule_data()
    checked, problems = 0, []
    for position, code in enumerate(codes, 1):
        skills = _decode(code).find("Skills")
        for group in _active(skills, "SkillSet", skills.get("activeSkillSet")).findall("Skill"):
            gems = [g for g in group.findall("Gem") if g.get("enabled") == "true"]
            names = [g.get("nameSpec") for g in gems if "Default" not in (g.get("gemId") or "")]
            supports = [name for name in names if rules.find_support(name)]
            actives = [name for name in names if name not in supports]
            if not supports or not actives:
                continue
            checked += 1
            result = validate_support_rules(supports, actives)
            if not result["valid"] or result["warnings"]:
                problems.append((position, result["errors"], len(result["warnings"])))
    assert checked
    assert not problems
