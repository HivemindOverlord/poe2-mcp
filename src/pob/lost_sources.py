"""
Swaps that remove what keeps a PoB setting true.

A build ticks "Do you use Frenzy Charges?", types in 30 Rage or 10 Withered stacks, and PoB
counts them from then on, also after a swap takes out the one item or support that made them.
Such a swap looks far better than it is.

    build XML --sources()--> state -> what in the build creates it
    before + after --lost()--> states that are still ticked but lost their last visible source
              --compare()--> the DPS of the changed build without those states
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from ..calculator.v2_spell_db import _load_v2_skills
    from ..data.game_data import load_passive_tree, load_support_gems
    from ..gem_wording import support_effect_lines
    from .attribution import _without_settings, config_of, profile_build, spec_of
except ImportError:  # direct execution
    from src.calculator.v2_spell_db import _load_v2_skills
    from src.data.game_data import load_passive_tree, load_support_gems
    from src.gem_wording import support_effect_lines
    from src.pob.attribution import _without_settings, config_of, profile_build, spec_of

_AMOUNT = r"(?:an?|\d+|\(\d+-\d+\)|up to your maximum)"


def _charge(kind: str) -> Tuple[str, str, str]:
    name = kind.lower()
    return (
        rf"(?:use|override){kind}Charges",
        rf"\b(?:gains?|grants?)(?: you)? {_AMOUNT} {name} charges?\b",
        rf"gain.*{name}_charge(?!s_during)",
    )


# state -> (its PoB settings, game text that creates it, skill stat ids that create it)
STATES = {
    "Rage": (
        r"multiplierRage",
        rf"\b(?:gains?|grants?)(?: you)? {_AMOUNT} rage\b|\bregenerates? .*\brage per second",
        r"^gain_x_rage|rage_regeneration|rage_gain_per",
    ),
    "Power Charges": _charge("Power"),
    "Frenzy Charges": _charge("Frenzy"),
    "Endurance Charges": _charge("Endurance"),
    "Arcane Surge": (
        r"buffArcaneSurge",
        r"\b(?:gains?|have|grants?) arcane surge\b",
        r"arcane_surge_on|gain_arcane_surge",
    ),
    "Exposure": (
        r"conditionEnemy(?:Fire|Cold|Lightning|Elemental)?Exposure",
        r"\b(?:inflicts?|apply|applies|have) (?:\d+% )?(?:\w+ )?exposure\b",
        r"exposure(?:_compounding)?_magnitude|oil_exposure|exposure_on_hit|applies_%_exposure",
    ),
    "Withered": (
        r"multiplierWitheredStackCount|conditionEnemyWithered",
        r"\binflicts? (?:\w+ )?withered\b|\bhave \d+ withered stacks",
        r"wither_on_hit|withered_on_hit|^withering_presence$|active_skill_withered",
    ),
    "Critical Weakness": (
        r"conditionEnemyCriticalWeakness|enemyCriticalWeaknessStacks",
        r"\b(?:inflicts?|apply|applies) (?:\S+ )?(?:stacks? of )?critical weakness",
        r"critical_weakness|apply_brittle",
    ),
}
# Lines that need the state already, forbid it, or pay more for it than they give.
_NOT_A_SOURCE = re.compile(
    r"cannot|when you gain|you(?:'ve| have) gained|would gain|while you have|^spending", re.I
)
# Wither Away: an enemy gets one stack and no more, while builds count ten.
_ONE_WITHERED = re.compile(r"^unwithered enemies are withered", re.I)
ONE_WITHERED = "one Withered stack"
_CHARGES = {name for name in STATES if name.endswith("Charges")}
_SKILL_LINE = re.compile(r"^Grants Skill: (?:Level \S+ )?(.+)$", re.I)


def _created_by_text(line: str) -> Set[str]:
    if _NOT_A_SOURCE.search(line):
        return set()
    if _ONE_WITHERED.search(line):
        return {ONE_WITHERED}
    return {state for state, (_, text, _) in STATES.items() if re.search(text, line, re.I)}


@lru_cache(maxsize=1)
def _by_support() -> Dict[str, frozenset]:
    found = (load_support_gems() or {}).get("support_gems") or {}
    records = found.values() if isinstance(found, dict) else found
    return {
        str(r.get("gem_name")): frozenset(
            state for line in support_effect_lines(r)[0] for state in _created_by_text(line)
        )
        for r in records
    }


def _stat_ids(skill: Dict[str, Any]) -> Set[str]:
    return set(re.findall(r"'([a-z][^' ]*)'", str(skill.get("statSets") or "")))


@lru_cache(maxsize=1)
def _by_skill() -> Dict[str, frozenset]:
    found: Dict[str, Set[str]] = {}
    for skill in _load_v2_skills().values():
        ids = _stat_ids(skill)
        states = {
            state
            for state, (_, _, stat) in STATES.items()
            if any(re.search(stat, i) and "cannot" not in i for i in ids)
        }
        # The game data marks these skills but not which charge they create.
        if "GeneratesCharges" in (skill.get("skillTypes") or []):
            states |= _CHARGES
        found.setdefault(str(skill.get("name")), set()).update(states)
    return {name: frozenset(states) for name, states in found.items()}


@lru_cache(maxsize=1)
def _by_node() -> Dict[str, Tuple[str, frozenset]]:
    nodes = (load_passive_tree() or {}).get("nodes") or {}
    out = {}
    for node in nodes.values():
        states = {s for line in node.get("stats") or [] for s in _created_by_text(str(line))}
        if states:
            out[str(node.get("node_id"))] = (str(node.get("name")), frozenset(states))
    return out


def _item_name(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[1] if len(lines) > 1 else "an item"


def sources(xml_text: str) -> Dict[str, List[str]]:
    """State -> names of the supports, skills, worn items and passives that create it."""
    found: Dict[str, List[str]] = {}

    def add(states: Iterable[str], name: str) -> None:
        for state in states:
            if name not in found.setdefault(state, []):
                found[state].append(name)

    profile = profile_build(xml_text)
    for group in profile.groups:
        if not group["enabled"]:
            continue
        # A skill from an item counts through the item: the group stays when the item goes.
        from_item = str(group["source"] or "").startswith("Item:")
        for gem, enabled in zip(group["gems"], group["gem_enabled"]):
            if enabled and gem in _by_support():
                add(_by_support()[gem], gem)
            elif enabled and not from_item:
                add(_by_skill().get(gem, ()), gem)
    for text in profile.item_texts:
        for line in text.splitlines():
            line = re.sub(r"^(\{[^}]*\})+", "", line.strip())
            add(_created_by_text(line), _item_name(text))
            granted = _SKILL_LINE.match(line)
            if granted:
                add(_by_skill().get(granted.group(1), ()), _item_name(text))
    spec = spec_of(ET.fromstring(xml_text))
    for node in (spec.get("nodes") or "").split(",") if spec is not None else ():
        name, states = _by_node().get(node.strip(), ("", frozenset()))
        add(states, name)
    return found


def _settings(xml_text: str, state: str) -> Set[str]:
    """PoB settings that are on for ``state`` in the build's active config."""
    config = config_of(ET.fromstring(xml_text))
    return {
        str(inp.get("name"))
        for inp in (config.iter("Input") if config is not None else ())
        if re.fullmatch(STATES[state][0], inp.get("name") or "")
        and inp.get("boolean") != "false"
        and inp.get("number") != "0"
    }


def lost(before: str, after: str) -> Dict[str, List[str]]:
    """States PoB still counts in ``after`` -> the sources in ``before`` that are all gone."""
    try:
        had, has = sources(before), sources(after)
        return {
            s: names
            for s, names in had.items()
            if s in STATES and s not in has and _settings(after, s)
        }
    except (ET.ParseError, ValueError):  # only PoB has to understand the build
        return {}


def without(xml_text: str, states: Iterable[str]) -> str:
    """The build with the PoB settings of ``states`` removed (Withered: down to what is left)."""
    root = ET.fromstring(xml_text)
    names = {name for s in states for name in _settings(xml_text, s)}
    config = config_of(root)
    if ONE_WITHERED in sources(xml_text) and config is not None:
        for inp in config.iter("Input"):
            if inp.get("name") == "multiplierWitheredStackCount" and inp.get("name") in names:
                inp.set("number", "1")
        names.discard("multiplierWitheredStackCount")
    _without_settings(names)(root)
    return ET.tostring(root, encoding="unicode")


def compare(measure: Any, before: str, edited: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """label -> {"lost", "dps"} for each edited build that lost a source; dps without it."""
    out = {}
    for label, after in edited.items():
        gone = lost(before, after)
        if gone:
            dps = measure(without(after, gone)).get("CombinedDPS") or 0
            out[label] = {"lost": gone, "dps": round(dps)}
    return out


def created_by_support(name: str) -> frozenset:
    """States that the support ``name`` creates."""
    return _by_support().get(name, frozenset())


def describe(gone: Dict[str, List[str]]) -> str:
    """Such as: Withering Touch (Withered)."""
    return "; ".join(f"{' and '.join(names)} ({state})" for state, names in gone.items())


def format_comparison(
    found: Dict[str, Dict[str, Any]], base_dps: float, shown_dps: Dict[str, Optional[float]]
) -> List[str]:
    """Report lines for the swaps whose DPS drops by 1% or more without the lost states."""
    lines = []
    for label, row in found.items():
        shown = shown_dps.get(label) or 0
        if not shown or not base_dps or row["dps"] > shown * 0.99:
            continue
        lines.append(
            f"- {label} replaces {describe(row['lost'])}: {(shown / base_dps - 1) * 100:+.1f}% "
            f"becomes {(row['dps'] / base_dps - 1) * 100:+.1f}% ({row['dps']:,} DPS)"
        )
    if not lines:
        return []
    return [
        "",
        "**Lost sources.** These swaps remove the only thing I found in the build that creates a "
        "state, but PoB's settings keep counting that state. Without it:",
        *lines,
        "The higher numbers only hold if something else keeps the state up, such as an ally.",
    ]
