"""Unique membership from the game's own Unique* mod rows (game_unique_mod_rows).

Uniques that PoB Export has no mod-id list for get the rows the game data pins on
them: the ONLY row explaining a live tooltip line, or a row id that spells the
unique's name. Synthetic renderer fixtures keep these hermetic; one test pins the
committed canonical JSON.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from extract_uniques_data import (  # noqa: E402
    GAME_ROWS_SOURCE,
    GameRowMatcher,
    _name_words,
    name_anchored,
)

UNIQUES_JSON = PROJECT_ROOT / "data" / "game" / "uniques" / "uniques.json"


class FakeRenderer:
    """The slice of ModRenderer GameRowMatcher uses: mods, granted, render, issues."""

    def __init__(self, lines: dict, skills: dict | None = None) -> None:
        self._lines = lines
        self.mods = {mid: {"row_index": i} for i, mid in enumerate(lines)}
        self.granted = {self.mods[mid]["row_index"]: s for mid, s in (skills or {}).items()}
        self.issues: Counter = Counter()

    def render(self, mod_id: str) -> list:
        return list(self._lines[mod_id])


LINES = {
    "UniqueMountainsWake1": ["Gain 1 Crushing Pressure every (0.2-0.3) seconds while stationary"],
    "UniqueIncreasedLife1": ["+(10-20) to maximum Life"],
    "UniqueIncreasedLife2": ["+(15-30) to maximum Life"],
    "UniqueDomhanOnly1": ["(10-20)% increased Pin Buildup"],
    "UniqueWintersBiteFreezeDuration1": ["(40-50)% less Freeze Duration on Enemies"],
    "UniqueGrantsRequiemSkill": [],
    "UniqueGainLeviathanPlates1": ["Gain 1 Leviathan Scale every 4 seconds"],
    "UniqueJewelSpecificSkillLevelBonus1": ["+(1-3) to Level of all 0 Skills"],
    "UniqueJewelSpecificSkillLevelBonus2": ["+(1-2) to Level of all 0 Skills"],
    "UniqueRandomRoll1": ["(5-10)% increased Intelligence"],
}
SKILLS = {"UniqueGrantsRequiemSkill": "Compose Requiem"}
NAMES = ["Kaom's Roots", "Winter's Bite", "Requiem", "The Leviathan", "Prism of Belief"]


def _obs(lines, copies=1, corrupted=0, implicit=()):
    return {
        "observations": copies,
        "corrupted_observations": corrupted,
        "implicit_lines": [{"text": t, "seen": n} for t, n in implicit],
        "explicit_lines": [{"text": t, "seen": n} for t, n in lines],
    }


@pytest.fixture
def matcher():
    return GameRowMatcher(FakeRenderer(LINES, SKILLS), claimed={})


def test_name_words_and_anchor_boundaries():
    assert _name_words("Winter's Bite") == ["winters", "bite"]
    assert _name_words("The Leviathan") == ["leviathan"]
    assert name_anchored("UniqueWintersBiteFreezeDuration1", "Winter's Bite")
    assert name_anchored("UniqueSandsOfTimeCastSpeed1", "The Sands of Time")
    # a name hidden inside another word, or a short name, never anchors
    assert not name_anchored("UniqueMakoAnswer1", "Ako's Answer")
    assert not name_anchored("UniqueAgnarSkill", "Agnar")  # under 6 letters


def test_sole_candidate_line_is_assigned(matcher):
    obs = _obs([("Gain 1 Crushing Pressure every 0.25 seconds while stationary", 1)])
    found, unresolved, _ = matcher.match("Kaom's Roots", obs, NAMES, set())
    assert found == {"UniqueMountainsWake1": ["live_text"]}
    assert unresolved == []


def test_two_candidate_rows_stay_unresolved(matcher):
    # 17 fits both Life rows: never guess between them
    found, unresolved, _ = matcher.match(
        "Kaom's Roots", _obs([("+17 to maximum Life", 1)]), [], set()
    )
    assert found == {}
    assert unresolved[0]["candidates"] == ["UniqueIncreasedLife1", "UniqueIncreasedLife2"]
    # 25 only fits the second row's range
    found, _, _ = matcher.match("Kaom's Roots", _obs([("+25 to maximum Life", 1)]), [], set())
    assert list(found) == ["UniqueIncreasedLife2"]


def test_pool_family_row_is_never_assigned():
    lines = dict(LINES, UniqueDomhanOnly1=["(10-20)% increased Pin Buildup"])
    m = GameRowMatcher(FakeRenderer(lines), claimed={})
    found, unresolved, _ = m.match("X", _obs([("15% increased Pin Buildup", 1)]), [], set())
    assert found == {} and unresolved[0]["candidates"] == ["UniqueDomhanOnly1"]


def test_row_missing_from_some_copies_is_a_random_roll(matcher):
    obs = _obs([("7% increased Intelligence", 1)], copies=2)
    found, unresolved, held = matcher.match("Grip", obs, [], set())
    assert found == {} and held == ["UniqueRandomRoll1"]
    assert [p["text"] for p in unresolved] == ["7% increased Intelligence"]


def test_placeholder_row_explains_every_copy(matcher):
    # one row, many skill names: Prism of Belief's +3 rolls only fit Bonus1, and
    # the +2 rolls (Bonus1 or Bonus2) are then explained by it
    obs = _obs(
        [("+3 to Level of all Arc Skills", 2), ("+2 to Level of all Comet Skills", 1)],
        copies=3,
        corrupted=3,
    )
    found, unresolved, _ = matcher.match("Prism of Belief", obs, NAMES, set())
    assert list(found) == ["UniqueJewelSpecificSkillLevelBonus1"]
    assert unresolved == []


def test_name_anchored_rows(matcher):
    found, _, held = matcher.match("Winter's Bite", {}, NAMES, set())
    assert found == {"UniqueWintersBiteFreezeDuration1": ["name_anchored"]}
    # the row text names a mechanic ("Leviathan Scale"): needs live text
    found, _, held = matcher.match("The Leviathan", {}, NAMES, set())
    assert found == {} and held == ["UniqueGainLeviathanPlates1"]


def test_anchor_on_skill_or_claimed_row_is_rejected():
    # UniqueGrantsRequiemSkill grants Compose Requiem and is The Last Lament's
    m = GameRowMatcher(FakeRenderer(LINES, SKILLS), claimed={})
    assert m.match("Requiem", {}, NAMES, set())[0] == {}
    m = GameRowMatcher(
        FakeRenderer(LINES, SKILLS), claimed={"UniqueWintersBiteFreezeDuration1": ["Other"]}
    )
    assert m.match("Winter's Bite", {}, NAMES, set())[0] == {}


def test_base_implicit_lines_are_skipped(matcher):
    from extract_uniques_data import line_key

    text = "Gain 1 Crushing Pressure every 0.25 seconds while stationary"
    found, unresolved, _ = matcher.match("Kaom's Roots", _obs([(text, 1)]), [], {line_key(text)})
    assert found == {} and unresolved == []


def test_canonical_uniques_have_game_row_membership():
    if not UNIQUES_JSON.exists():
        pytest.skip("uniques.json missing")
    data = json.loads(UNIQUES_JSON.read_text("utf-8"))
    uniques = {u["name"]: u for u in data["uniques"]}
    for name, mod_id in (
        ("Winter's Bite", "UniqueWintersBiteFreezeDuration1"),
        ("Kaom's Roots", "UniqueMountainsWake1"),
        ("Prism of Belief", "UniqueJewelSpecificSkillLevelBonus1"),
        ("The Sands of Time", "UniqueSandsOfTimeSpellDamagePerUnreservedSpirit1"),
    ):
        u = uniques[name]
        assert u["mod_membership_source"] == GAME_ROWS_SOURCE
        assert u["mod_membership_complete"] is False
        assert mod_id in u["mod_ids"] and u["mods"]
        assert not any(" 0 " in m for m in u["mods"])  # placeholder shown as <name>
    # held back / random-roll uniques stay empty
    for name in ("The Leviathan", "Grip of Kulemak", "Heart of the Well", "Viper's Pledge"):
        assert uniques[name]["mods"] == [], name
    meta = data["_meta"]
    assert meta["membership_sources"][GAME_ROWS_SOURCE] == len(
        meta["game_unique_mod_rows"]["filled"]
    )
    # PoB-export records are untouched by this layer
    assert all(
        "mod_membership_complete" not in u
        for u in uniques.values()
        if u["mod_membership_source"] == "pob2_export_mod_ids"
    )
