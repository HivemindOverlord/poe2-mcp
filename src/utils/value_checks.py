"""Check option values that the tool definitions describe in words only.

The MCP library does not check those: tags, and the values inside object options
such as ``dot`` or ``spell_stats``. ``option_names`` names their unknown keys.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, Iterable

from .list_filters import plain_tag

DAMAGE_TYPES = ("fire", "cold", "lightning", "chaos", "physical")


def not_a_number(option: str, values: Any, skip: Collection[str] = ()) -> str:
    """What is wrong with ``values`` as {key: number}, or ""."""
    if not isinstance(values, dict):
        return f"{option} must be an object with a number for each key, not {values!r}."
    for key, value in values.items():
        if key not in skip and not isinstance(value, (int, float)):
            return (
                f"{option}.{key} must be one number, not {value!r}. "
                "For a damage range, give its average."
            )
    return ""


def _unknown_type(option: str, name: Any) -> str:
    if str(name).strip().lower() in DAMAGE_TYPES:
        return ""
    return f"{option} has no damage type {name!r}. Use: {', '.join(DAMAGE_TYPES)}."


def _wrong_dot(dot: Any) -> str:
    if not isinstance(dot, dict):
        return f"dot must be an object, not {dot!r}."
    problem = not_a_number("dot.hit_damage_by_type", dot.get("hit_damage_by_type") or {})
    ailments = dot.get("ailments") or []
    if not isinstance(ailments, list) or not all(isinstance(a, dict) for a in ailments):
        return "dot.ailments must be a list such as [{'type': 'ignite', 'chance': 50}]."
    for ailment in ailments:
        problem = problem or not_a_number(
            "dot.ailments", ailment, skip=("type", "more_multipliers")
        )
    skill_dot = dot.get("skill_dot") or {}
    problem = problem or not_a_number(
        "dot.skill_dot", skill_dot, skip=("damage_type", "more_multipliers")
    )
    if problem:
        return problem
    if not 0 <= skill_dot.get("uptime", 1) <= 1:
        return "dot.skill_dot.uptime is a share from 0 to 1: write 50% as 0.5."
    return _unknown_type("dot.skill_dot.damage_type", skill_dot.get("damage_type", "chaos"))


def wrong_dps_value(args: Dict[str, Any]) -> str:
    """The first wrong value in the object options of calculate_character_dps, or ""."""
    stats = args.get("spell_stats") or {}
    problem = not_a_number("spell_stats", stats, skip=("name", "damage_types"))
    if problem:
        return problem
    types = stats.get("damage_types") or []
    if not isinstance(types, list):
        return "spell_stats.damage_types must be a list such as ['fire']."
    checks = [_unknown_type("spell_stats.damage_types", name) for name in types]
    checks += [not_a_number(name, args.get(name) or {}) for name in ("added_damage", "enemy")]
    checks.append(_wrong_dot(args.get("dot") or {}))
    return next(filter(None, checks), "")


def unknown_tags_note(wanted: Iterable[str], known: Iterable[str]) -> str:
    """Names the wanted tags that nothing has, with the tags there are; "" when all exist."""
    names = {plain_tag(tag): tag for tag in known}
    unknown = [tag for tag in wanted if plain_tag(tag) not in names]
    if not unknown:
        return ""
    listed = ", ".join(sorted(names.values(), key=str.lower))
    return f"> No gem has the tag {', '.join(f'`{t}`' for t in unknown)}. Tags: {listed}\n\n"


def wrong_tolerance(tolerances: Any) -> str:
    """What is wrong with reconcile_defensive_stats' ``tolerance_pct``, or ""."""
    problem = not_a_number("tolerance_pct", tolerances or {})
    if not problem and any(value < 0 for value in (tolerances or {}).values()):
        return "tolerance_pct must not be below 0."
    return problem
