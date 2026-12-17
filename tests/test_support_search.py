"""
Tests for src/optimizer/support_search.py (best supports for the main skill).

Runs without PoB: a fake client keeps one socket group, applies
set_group_supports in place, and computes outputs from a toy multiplier table.
Support records are built in memory with SupportRuleData.from_records.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from src.optimizer import support_search as ss
from src.optimizer.gear_upgrade import GearSearchError

# name -> (DPS multiplier, EHP multiplier, extra Int requirement)
EFFECTS = {
    "Big Damage": (1.50, 1.0, 0),
    "More Damage": (1.30, 1.0, 0),
    "More Damage II": (1.35, 1.0, 0),  # same family as More Damage
    "Some Damage": (1.10, 1.0, 0),
    "Glass": (2.00, 0.5, 0),  # breaks the EHP rule
    "Brainy": (1.80, 1.0, 500),  # breaks the attribute rule
    "Melee Only": (3.00, 1.0, 0),  # does not fit a spell
    "Doedre": (1.00, 1.0, 0),  # grants the skill: locked
}

SUPPORT_RECORDS = {
    "SupportBig": {"gem_name": "Big Damage", "max_level": 3},
    "SupportMore": {"gem_name": "More Damage", "max_level": 2, "gem_family": ["MoreFam"]},
    "SupportMore2": {"gem_name": "More Damage II", "max_level": 2, "gem_family": ["MoreFam"]},
    "SupportSome": {"gem_name": "Some Damage", "max_level": 1},
    "SupportGlass": {"gem_name": "Glass", "max_level": 1},
    "SupportBrainy": {"gem_name": "Brainy", "max_level": 1},
    "SupportMelee": {"gem_name": "Melee Only", "max_level": 1, "require_skill_types": ["Melee"]},
    "SupportDoedre": {"gem_name": "Doedre", "max_level": 1, "grants_skills": ["Curse"]},
}
SKILLS = [{"name": "Frostbolt", "granted_effect": {"effect_id": "FB", "skill_types": ["Spell"]}}]


def rules() -> Any:
    return ss.SupportRuleData.from_records(SUPPORT_RECORDS, SKILLS)


class FakeClient:
    """One main group (index 2) holding Frostbolt + supports; outputs from EFFECTS."""

    def __init__(self, supports: List[str], fail_after: Optional[int] = None):
        self.supports = list(supports)
        self.name = "Open build"
        self.loads = 0
        self.fail_after = fail_after
        self.calls = 0

    def _xml(self) -> str:
        return "<PathOfBuilding><Skills>" + "|".join(self.supports) + "</Skills></PathOfBuilding>"

    def ping(self) -> Dict[str, Any]:
        return {"build_name": self.name}

    def get_build(self, format: str = "xml") -> Dict[str, Any]:
        return {"xml": self._xml()}

    def load_build(self, xml: Optional[str] = None, code: Optional[str] = None, name: str = ""):
        inner = xml.split("<Skills>")[1].split("</Skills>")[0]
        self.supports = [s for s in inner.split("|") if s]
        self.name = name
        self.loads += 1
        return {"success": True}

    def get_main_skill(self) -> Dict[str, Any]:
        return {"skill_name": "Frostbolt", "main_socket_group": 2}

    def get_skills(self) -> Dict[str, Any]:
        gems = [{"name": "Frostbolt", "enabled": True}]
        gems += [{"name": s, "enabled": True} for s in self.supports]
        return {"skillGroups": [{"index": 1, "gems": []}, {"index": 2, "gems": gems}]}

    def get_skill_parts(self, group_index: Optional[int] = None) -> Dict[str, Any]:
        return {"skills": [{"name": "Frostbolt"}]} if group_index == 2 else {"skills": []}

    def set_displayed_skill(self, group_index: int, skill_index=None, part=None):
        return {"success": True}

    def set_group_supports(self, index: int, supports: list) -> Dict[str, Any]:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise ConnectionError("bridge gone")
        self.supports = [g["name"] for g in supports]
        gems = [{"name": g["name"], "valid": g["name"] in EFFECTS} for g in supports]
        return {"success": True, "gems": gems}

    def get_output(self, keys: Optional[list] = None) -> Dict[str, Any]:
        dps, ehp, req_int = 1000.0, 5000.0, 50
        for s in self.supports:
            d, e, i = EFFECTS.get(s, (1.0, 1.0, 0))
            dps, ehp, req_int = dps * d, ehp * e, req_int + i
        return {"CombinedDPS": dps, "TotalEHP": ehp, "Int": 100, "ReqInt": req_int}


def run(client: FakeClient, **kw) -> Dict[str, Any]:
    return ss.find_best_supports(client, rules=rules(), **kw)


def test_pool_drops_unfit_and_granting_supports():
    pool, known = ss.support_pool(rules(), "Frostbolt")
    names = {s.name for s in pool}
    assert known
    assert "Melee Only" not in names and "Doedre" not in names
    assert {"Big Damage", "Glass", "Brainy"} <= names


def test_unknown_skill_types_keep_every_plain_support():
    pool, known = ss.support_pool(rules(), "Mystery Skill")
    assert not known
    assert "Melee Only" in {s.name for s in pool}


def test_finds_best_valid_set_and_respects_rules_and_families():
    report = run(FakeClient(["Some Damage"]), max_supports=3)
    best = [s["name"] for s in report["best"]["supports"]]
    assert set(best) == {"Big Damage", "More Damage II", "Some Damage"}
    assert "Glass" not in best and "Brainy" not in best
    assert report["improved"] and report["verify"]["ok"]
    assert report["best"]["dps"] == round(1000 * 1.5 * 1.35 * 1.1)
    assert report["restored"] is True


def test_locked_granting_support_stays_and_uses_a_slot():
    client = FakeClient(["Doedre", "Some Damage"])
    report = run(client, max_supports=3)
    assert report["locked"] == ["Doedre"]
    assert report["slots"] == 2
    assert len(report["best"]["supports"]) == 2


def test_no_improvement_when_current_is_best():
    report = run(FakeClient(["Big Damage", "More Damage II"]), max_supports=2)
    assert not report["improved"]
    assert report["verify"] == {}
    text = ss.format_support_report(report)
    assert "No valid support set beats the current one" in text


def test_original_build_restored_after_search():
    client = FakeClient(["Some Damage"])
    run(client, max_supports=2)
    assert client.supports == ["Some Damage"]


def test_repeated_bridge_errors_stop_the_search():
    with pytest.raises(ss.MeasureFailure):
        run(FakeClient(["Some Damage"], fail_after=1), max_supports=2, restore=False)


def test_no_build_open_raises():
    class Empty(FakeClient):
        def get_build(self, format: str = "xml") -> Dict[str, Any]:
            return {"xml": None}

    with pytest.raises(GearSearchError):
        run(Empty([]))


def test_report_formats_improvement():
    text = ss.format_support_report(run(FakeClient(["Some Damage"]), max_supports=3))
    assert "Best supports:" in text and "Reload check:" in text and "passes the rules" in text


@pytest.mark.asyncio
async def test_handler_reports_unreachable(monkeypatch):
    from src import mcp_server

    server = mcp_server.PoE2BuildOptimizerMCP.__new__(mcp_server.PoE2BuildOptimizerMCP)

    class Dead:
        host, port = "127.0.0.1", 49299

        def is_connected(self):
            return False

    server.pob_client = None
    monkeypatch.setattr(server, "_get_pob_client", lambda port=49085: Dead(), raising=False)
    out = await server._handle_pob_find_best_supports({})
    assert "not reachable" in out[0].text


@pytest.mark.asyncio
async def test_handler_formats_report(monkeypatch):
    from src import mcp_server

    server = mcp_server.PoE2BuildOptimizerMCP.__new__(mcp_server.PoE2BuildOptimizerMCP)
    fake = FakeClient(["Some Damage"])

    class Live:
        host, port = "127.0.0.1", 49299

        def is_connected(self):
            return True

    server.pob_client = None
    monkeypatch.setattr(server, "_get_pob_client", lambda port=49085: Live(), raising=False)
    monkeypatch.setattr("src.pob.client.PoBClient", lambda **kw: fake)
    real = ss.find_best_supports
    monkeypatch.setattr(ss, "find_best_supports", lambda c, **kw: real(c, rules=rules(), **kw))
    out = await server._handle_pob_find_best_supports({"max_supports": 3})
    assert "# Support search: Frostbolt" in out[0].text and "Best supports:" in out[0].text
