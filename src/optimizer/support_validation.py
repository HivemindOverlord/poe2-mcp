"""
Support gem validation from game data (PoE2 1.0).

Lives in its own light-weight module (no SQLAlchemy / no DatabaseManager
imports) so the rules can be unit-tested without paying the
gem_synergy_calculator module-load cost.

Every rule here is backed by a field in the canonical game data; nothing is
inferred from gem names:

* **Gem family** -- ``support_gems.json`` ``gem_family`` (from
  ``supportgemfamily`` in the game files). Two supports conflict only when
  they share a family (Magnified Area I + II share ``IncreasedAreaOfEffect``;
  Concentrated Area is ``ConcentratedEffect``, so it does NOT conflict with
  Magnified Area).
* **Skill types** -- with an active skill given, a support applies only when
  its ``exclude_skill_types`` expression does not match the skill and its
  ``require_skill_types`` expression does. The skill's types come from
  ``skill_gems.json`` ``granted_effect.skill_types`` and
  ``skill_gems_v2.json`` ``skillTypes``; supports that apply add their
  ``add_skill_types`` to the skill, which can unlock other supports.

Type expressions are reverse-Polish lists with ``AND`` / ``OR`` / ``NOT``
tokens, evaluated as in Path of Building:
per PoB ``src/Modules/CalcTools.lua`` ``calcLib.doesTypeExpressionMatch`` and
``calcLib.canGrantedEffectSupportActiveSkill``, and the add-types fixpoint in
``src/Modules/CalcActiveSkill.lua`` ``calcs.createActiveSkill`` (PoB-PoE2
commit 76a451c47, MIT).

* **Minion types and extra skills** -- ``support_rules.json`` (from
  ``activeskills`` and ``gemeffects``). A requirement can be met by the types
  of a skill's minions, unless the support ignores them. One gem can also
  grant several skills (Wind Dancer and the burst it triggers), and a support
  works when it fits any of them.

A minion skill missing from ``support_rules.json`` has unknown minion types. A
support that fails its own types is then reported as ``unverified`` (a
warning), not as invalid.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

GAME_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "game"

# Data fields cited in tool output so every verdict names its source.
FIELD_GEM_FAMILY = "support_gems.json gem_family"
FIELD_REQUIRE = "support_gems.json require_skill_types"
FIELD_EXCLUDE = "support_gems.json exclude_skill_types"
FIELD_ADD = "support_gems.json add_skill_types"
FIELD_SKILL_TYPES = "skill_gems.json granted_effect.skill_types / skill_gems_v2.json skillTypes"

FIELD_RULES = "support_rules.json minion_types / additional"

NO_GEM_NOTE = "players cannot get this support, the game files have its rules but no gem"

_OPERATORS = {"AND", "OR", "NOT"}
# Skill types that mark a skill as creating minions. Without a record in
# support_rules.json their minion types are unknown (see module docstring).
_MINION_MARKERS = {"CreatesMinion", "Minion"}


def fold_name(name: str) -> str:
    """Canonical form for gem-name comparison.

    Folds diacritics (Oisín -> oisin), lowercases, treats underscores as
    spaces, collapses whitespace and drops a trailing " support".
    """
    text = unicodedata.normalize("NFKD", str(name))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = " ".join(text.lower().replace("_", " ").split())
    if text.endswith(" support"):
        text = text[: -len(" support")].strip()
    return text


def eval_type_expression(
    expression: Sequence[str],
    skill_types: Set[str],
    minion_types_unknown: bool = False,
) -> Optional[bool]:
    """Evaluate a reverse-Polish skill-type expression.

    Per PoB ``calcLib.doesTypeExpressionMatch`` (CalcTools.lua, 76a451c47):
    type tokens push "skill has this type", ``AND``/``OR`` combine the top
    two values, ``NOT`` negates the top one, and the expression matches when
    ANY value left on the stack is true.

    With ``minion_types_unknown`` a type the skill lacks may still be one of
    its minions' types, so it evaluates to ``None`` (unknown) and the
    operators use three-valued (Kleene) logic. Returns True, False or None.
    """
    stack: List[Optional[bool]] = []
    for token in expression:
        if token in ("AND", "OR"):
            if len(stack) < 2:
                continue  # malformed expression: ignore the operator
            right = stack.pop()
            left = stack.pop()
            stack.append(_kleene_and(left, right) if token == "AND" else _kleene_or(left, right))
        elif token == "NOT":
            if stack:
                top = stack.pop()
                stack.append(None if top is None else not top)
        elif token in skill_types:
            stack.append(True)
        else:
            stack.append(None if minion_types_unknown else False)
    if any(value is True for value in stack):
        return True
    if any(value is None for value in stack):
        return None
    return False


def _kleene_and(left: Optional[bool], right: Optional[bool]) -> Optional[bool]:
    if left is False or right is False:
        return False
    if left is None or right is None:
        return None
    return True


def _kleene_or(left: Optional[bool], right: Optional[bool]) -> Optional[bool]:
    if left is True or right is True:
        return True
    if left is None or right is None:
        return None
    return False


def describe_type_expression(expression: Sequence[str]) -> str:
    """A reverse-Polish type expression in words: "(Attack and Hit) or Minion"."""
    stack: List[Tuple[str, bool]] = []  # (text, needs brackets inside another operator)
    for token in expression:
        if token in ("AND", "OR") and len(stack) >= 2:
            pair = [f"({text})" if compound else text for text, compound in stack[-2:]]
            stack[-2:] = [(f" {token.lower()} ".join(pair), True)]
        elif token == "NOT" and stack:
            text, compound = stack.pop()
            stack.append((f"not ({text})" if compound else f"not {text}", False))
        elif token not in _OPERATORS:
            stack.append((token, False))
    if len(stack) == 1:
        return stack[0][0]
    return " or ".join(f"({text})" if " and " in text else text for text, _ in stack)


def template_gem_name(name: str) -> str:
    """The game's record name for a gem that carries a monster's name.

    "Companion: Plague Harvester" -> "Companion: {0}"; other names unchanged.
    """
    prefix, colon, rest = str(name).strip().partition(": ")
    if colon and rest and prefix.lower() in ("companion", "spectre", "soul crystal"):
        return f"{prefix}: {{0}}"
    return name


@dataclass
class ActiveSkillEffect:
    """One granted effect of an active skill, with its game skill types."""

    name: str
    effect_id: str
    skill_types: List[str]
    source: str
    # Types of the skill's minions; None when the game record is not available.
    minion_types: Optional[List[str]] = None
    cannot_be_supported: bool = False
    # The gem this skill comes from, when it is not the gem's own skill.
    granted_by: Optional[str] = None

    @property
    def minion_types_unknown(self) -> bool:
        return self.minion_types is None and bool(set(self.skill_types) & _MINION_MARKERS)


@dataclass
class SupportRuleData:
    """Indexed support and active-skill records used by the validator."""

    supports_by_key: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    actives_by_key: Dict[str, List[ActiveSkillEffect]] = field(default_factory=dict)
    # Effect id of the plain gem for a display name shared by several gems.
    main_effect_by_key: Dict[str, str] = field(default_factory=dict)
    # support_rules.json: {"skills", "additional", "supports"}.
    rules: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Names of all support gems in skill_gems.json; empty when that file is not loaded.
    support_gem_names: Set[str] = field(default_factory=set)

    @classmethod
    def from_records(
        cls,
        support_gems: Dict[str, Dict[str, Any]],
        skill_gems: Iterable[Dict[str, Any]] = (),
        skills_v2: Optional[Dict[str, Dict[str, Any]]] = None,
        rules: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> "SupportRuleData":
        """Build the index from canonical-format records (also used by tests)."""
        data = cls(rules=rules or {})
        exceptions = data.rules.get("supports") or {}
        for support_id, record in support_gems.items():
            if not isinstance(record, dict):
                continue
            record = dict(record)
            record.setdefault("id", support_id)
            record.update(exceptions.get(record["id"]) or {})
            for key in (record.get("gem_name"), record.get("name"), support_id):
                if key:
                    data.supports_by_key.setdefault(fold_name(key), record)

        for gem in skill_gems:
            if gem.get("gem_type") == "Support":
                data.support_gem_names.add(fold_name(gem.get("name") or ""))
                continue
            granted = gem.get("granted_effect") or {}
            effect = ActiveSkillEffect(
                name=gem.get("name") or "",
                effect_id=granted.get("effect_id") or gem.get("variant_id") or "",
                skill_types=list(granted.get("skill_types") or []),
                source="skill_gems.json",
            )
            data._apply_rule(effect)
            name_key = fold_name(gem.get("name") or "")
            if fold_name(gem.get("variant_id") or "") == name_key.replace(" ", ""):
                data.main_effect_by_key[name_key] = effect.effect_id
            for key in (gem.get("name"), gem.get("variant_id"), granted.get("effect_id")):
                if key:
                    data._add_active(fold_name(key), effect)

        for effect_id, record in (skills_v2 or {}).items():
            if not isinstance(record, dict) or not record.get("skillTypes"):
                continue
            effect = ActiveSkillEffect(
                name=record.get("name") or effect_id,
                effect_id=effect_id,
                skill_types=list(record["skillTypes"]),
                source="skill_gems_v2.json",
            )
            data._apply_rule(effect)
            for key in (record.get("name"), effect_id):
                if key:
                    data._add_active(fold_name(key), effect)
        return data

    def _add_active(self, key: str, effect: ActiveSkillEffect) -> None:
        bucket = self.actives_by_key.setdefault(key, [])
        if all(existing.effect_id != effect.effect_id for existing in bucket):
            bucket.append(effect)

    def _apply_rule(self, effect: ActiveSkillEffect) -> None:
        rule = (self.rules.get("skills") or {}).get(effect.effect_id)
        if rule:
            effect.minion_types = list(rule.get("minion_types") or [])
            effect.cannot_be_supported = bool(rule.get("cannot_be_supported"))

    def granted_with(self, effect_id: str, gem_name: str) -> List[ActiveSkillEffect]:
        """Further skills granted by the gem whose main effect is ``effect_id``."""
        found = []
        for extra_id in (self.rules.get("additional") or {}).get(effect_id) or []:
            rule = (self.rules.get("skills") or {}).get(extra_id)
            if rule:
                effect = ActiveSkillEffect(
                    name=(rule.get("name") or extra_id).replace("{0}", gem_name).strip(),
                    effect_id=extra_id,
                    skill_types=list(rule["types"]),
                    source="support_rules.json",
                    granted_by=gem_name,
                )
                self._apply_rule(effect)
                found.append(effect)
        return found

    def find_gem_skills(self, name: str) -> List[ActiveSkillEffect]:
        """The named skill plus every further skill its gem grants."""
        found = self.find_active(name)
        seen = {effect.effect_id for effect in found}
        for effect in list(found):
            for extra in self.granted_with(effect.effect_id, effect.name):
                if extra.effect_id not in seen:
                    seen.add(extra.effect_id)
                    found.append(extra)
        return found

    def has_no_gem(self, support: Dict[str, Any]) -> bool:
        """Whether the game files hold this support's rules but no gem for it.

        Leftovers and plans such as "Coming Soon" or "Aftershock III". Players cannot get them,
        and Path of Building does not list them either.
        """
        name = fold_name(support.get("gem_name") or support.get("name") or "")
        return bool(self.support_gem_names) and name not in self.support_gem_names

    def find_support(self, name: str) -> Optional[Dict[str, Any]]:
        return self.supports_by_key.get(fold_name(name))

    def find_active(self, name: str) -> List[ActiveSkillEffect]:
        key = fold_name(name)
        found = self.actives_by_key.get(key)
        if not found:
            found = self.actives_by_key.get(fold_name(template_gem_name(name)))
        found = list(found or [])
        # skill_gems_v2.json also holds monster and minion skills that share a
        # player skill's display name (Arc -> ArcSkeletonMageMinion,
        # JellyfishNettlerArc). A support valid on one of those must not make
        # it valid on the player's Arc, so when any player effect
        # (granted-effect id containing "Player") exists, keep only those.
        player = [eff for eff in found if "player" in eff.effect_id.lower()]
        # Uniques and supports grant their own Spark or Lightning Bolt. The
        # plain name means the plain gem; the others keep their effect id.
        main_id = self.main_effect_by_key.get(key)
        plain = [eff for eff in player if eff.effect_id == main_id]
        return plain or player or found

    def suggest_supports(self, name: str, limit: int = 5) -> List[str]:
        """Close support names for an unknown input (prefix, then substring)."""
        key = fold_name(name)
        if not key:
            return []
        names = sorted(
            {
                rec.get("gem_name") or rec.get("name")
                for rec in self._unique_supports()
                if not self.has_no_gem(rec)
            }
        )
        prefix = [n for n in names if n and fold_name(n).startswith(key)]
        contains = [n for n in names if n and key in fold_name(n) and n not in prefix]
        return (prefix + contains)[:limit]

    def _unique_supports(self) -> List[Dict[str, Any]]:
        seen: Dict[str, Dict[str, Any]] = {}
        for record in self.supports_by_key.values():
            seen.setdefault(record.get("id", ""), record)
        return list(seen.values())


_DEFAULT_DATA: Optional[SupportRuleData] = None


def load_rule_data(game_data_dir: Optional[Path] = None) -> SupportRuleData:
    """Load (and cache, for the default directory) the canonical game data."""
    global _DEFAULT_DATA
    if game_data_dir is None and _DEFAULT_DATA is not None:
        return _DEFAULT_DATA
    base = game_data_dir or GAME_DATA_DIR

    def _read(path: Path) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning(f"Support validation: cannot read {path}: {exc}")
            return {}

    supports = _read(base / "support_gems" / "support_gems.json").get("support_gems", {})
    skill_gems = _read(base / "skill_gems" / "skill_gems.json").get("skill_gems", [])
    skills_v2 = _read(base / "skill_gems" / "skill_gems_v2.json").get("skills", {})
    rules = _read(base / "skill_gems" / "support_rules.json")
    data = SupportRuleData.from_records(supports, skill_gems, skills_v2, rules)
    if game_data_dir is None:
        _DEFAULT_DATA = data
    return data


def with_first_tier(names: Sequence[str]) -> Tuple[List[str], Dict[str, str]]:
    """'Brutality' -> 'Brutality I', for families where players leave the tier out.

    Returns the names to check and {name as asked: name used}.
    """
    data = load_rule_data()
    used, changed = [], {}
    for name in names:
        record = None if data.find_support(name) else data.find_support(f"{name} I")
        if record:
            changed[name] = record.get("gem_name") or f"{name} I"
        used.append(changed.get(name, name))
    return used, changed


def support_applies(
    support: Dict[str, Any],
    skill_types: Set[str],
    minion_types_unknown: bool = False,
    minion_types: Iterable[str] = (),
) -> Tuple[Optional[bool], str]:
    """Can this support apply to a skill with these types?

    Per PoB ``calcLib.canGrantedEffectSupportActiveSkill`` (CalcTools.lua,
    76a451c47): exclusions are checked against the skill's own types only;
    requirements may also match minion types, unless the support ignores them.
    Returns (verdict, reason) with verdict True, False or None (undecidable:
    the skill's minion types are not in the game data we have).
    """
    if support.get("ignore_minion_types"):
        minion_types, minion_types_unknown = (), False
    exclude = list(support.get("exclude_skill_types") or [])
    require = list(support.get("require_skill_types") or [])
    if exclude and eval_type_expression(exclude, skill_types) is True:
        return False, f"skill matches exclude_skill_types {exclude}"
    if not require:
        return True, "no require_skill_types"
    if eval_type_expression(require, skill_types) is True:
        return True, f"skill matches require_skill_types {require}"
    verdict = eval_type_expression(require, skill_types | set(minion_types), minion_types_unknown)
    if verdict is True:
        return True, f"the skill's minions match require_skill_types {require}"
    if verdict is None:
        return None, (
            f"require_skill_types {require} not met by the skill's own types; it may "
            f"match its minions' skill types, which are not in the extracted data"
        )
    return False, f"skill does not match require_skill_types {require}"


def evaluate_supports_on_skill(
    supports: List[Dict[str, Any]], effect: ActiveSkillEffect
) -> Tuple[Dict[str, Tuple[Optional[bool], str]], List[str]]:
    """Apply supports to one skill effect with the add-types fixpoint.

    Per PoB ``calcs.createActiveSkill`` (CalcActiveSkill.lua, 76a451c47):
    every support that applies adds its ``add_skill_types`` to the skill, and
    rejected supports are re-checked until nothing changes. Returns
    ({support_id: (verdict, reason)}, final skill types).
    """
    types: Set[str] = set(effect.skill_types)
    if effect.cannot_be_supported:
        return {s["id"]: (False, "this skill cannot be supported") for s in supports}, sorted(types)
    minion_types = effect.minion_types or []
    verdicts: Dict[str, Tuple[Optional[bool], str]] = {}
    applied: Set[str] = set()
    changed = True
    while changed:
        changed = False
        for support in supports:
            sid = support["id"]
            if sid in applied:
                continue
            verdict = support_applies(support, types, effect.minion_types_unknown, minion_types)
            verdicts[sid] = verdict
            if verdict[0] is True:
                applied.add(sid)
                types |= set(support.get("add_skill_types") or [])
                changed = True
    return verdicts, sorted(types)


def validate_support_rules(
    support_names: List[str],
    active_skills: Optional[Sequence[str]] = None,
    data: Optional[SupportRuleData] = None,
) -> Dict[str, Any]:
    """Validate a support-gem group against game data.

    A group is invalid when a name is unknown, a support has no gem, two supports share a gem
    family, or (with active skills given) a support applies to none of them.
    With several active skills (one socket group can hold a curse, a meta gem
    or a support-granted skill) a support is valid when it applies to at least
    one of them, as in the game. Skills that the given gems grant on top of
    their own count too.

    Returns a dict with ``valid``, ``reason``, ``errors``, ``conflicts``
    (support pairs), ``conflict_details``, ``incompatible``, ``unverified``,
    ``warnings``, ``unknown_supports``, ``unknown_skills``, ``resolved``,
    ``active_skills`` and ``spell_tags`` (types of the first skill, for
    backward compatibility).
    """
    data = data or load_rule_data()
    errors: List[str] = []
    resolved: Dict[str, str] = {}
    supports: List[Tuple[str, Dict[str, Any]]] = []
    unknown_supports: List[Dict[str, Any]] = []

    for name in support_names:
        record = data.find_support(name)
        if record is None:
            hint = data.suggest_supports(name)
            is_active = bool(data.find_active(name))
            unknown_supports.append({"name": name, "suggestions": hint, "is_active": is_active})
            if is_active:
                errors.append(f"'{name}' is an active skill, not a support gem")
            else:
                msg = f"Unknown support gem '{name}' (not in support_gems.json)"
                if hint:
                    msg += f"; did you mean: {', '.join(hint)}"
                errors.append(msg)
            continue
        resolved[name] = record["id"]
        supports.append((name, record))
        if data.has_no_gem(record):
            errors.append(f"{name}: {NO_GEM_NOTE}")

    # --- Gem-family conflicts (support_gems.json gem_family).
    conflicts: List[Tuple[str, str]] = []
    conflict_details: List[Dict[str, Any]] = []
    for i, (name_a, rec_a) in enumerate(supports):
        fam_a = set(rec_a.get("gem_family") or [])
        for name_b, rec_b in supports[i + 1 :]:
            if rec_a["id"] == rec_b["id"]:
                shared = sorted(fam_a) or ["(same gem)"]
            else:
                shared = sorted(fam_a & set(rec_b.get("gem_family") or []))
            if shared:
                conflicts.append((name_a, name_b))
                conflict_details.append(
                    {"supports": [name_a, name_b], "gem_family": shared, "field": FIELD_GEM_FAMILY}
                )
                errors.append(
                    f"{name_a} + {name_b} conflict: same gem family {shared} ({FIELD_GEM_FAMILY})"
                )

    # --- Skill-type compatibility against the given active skill(s).
    skill_reports: List[Dict[str, Any]] = []
    unknown_skills: List[str] = []
    incompatible: List[Dict[str, Any]] = []
    unverified: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    effects: List[ActiveSkillEffect] = []
    for skill_name in [s for s in (active_skills or []) if s]:
        found = data.find_gem_skills(skill_name)
        if not found:
            unknown_skills.append(skill_name)
            errors.append(
                f"Unknown active skill '{skill_name}' (not in skill_gems.json or skill_gems_v2.json)"
            )
            continue
        effects.extend(found)

    if effects:
        known = {effect.effect_id for effect in effects}
        for name, rec in supports:
            for extra in data.granted_with(rec["id"], name):
                if extra.effect_id not in known:
                    known.add(extra.effect_id)
                    effects.append(extra)

    if effects and supports:
        records = [rec for _, rec in supports]
        per_effect = []
        for effect in effects:
            verdicts, final_types = evaluate_supports_on_skill(records, effect)
            per_effect.append((effect, verdicts))
            skill_reports.append(
                {
                    "name": effect.name,
                    "effect_id": effect.effect_id,
                    "source": effect.source,
                    "granted_by": effect.granted_by,
                    "minion_types": list(effect.minion_types or []),
                    "skill_types": list(effect.skill_types),
                    "skill_types_with_supports": final_types,
                    "supported_by": [
                        n for n, rec in supports if verdicts.get(rec["id"], (False,))[0] is True
                    ],
                }
            )
        for name, rec in supports:
            outcomes = [(eff, verdicts[rec["id"]]) for eff, verdicts in per_effect]
            if any(v[0] is True for _, v in outcomes):
                continue
            details = [
                {"skill": eff.name, "effect_id": eff.effect_id, "reason": v[1]}
                for eff, v in outcomes
            ]
            entry = {
                "support": name,
                "require_skill_types": list(rec.get("require_skill_types") or []),
                "exclude_skill_types": list(rec.get("exclude_skill_types") or []),
                "fields": [FIELD_REQUIRE, FIELD_EXCLUDE, FIELD_SKILL_TYPES, FIELD_RULES],
                "details": details,
            }
            skills_txt = ", ".join(sorted({eff.name for eff, _ in outcomes if not eff.granted_by}))
            if any(v[0] is None for _, v in outcomes):
                unverified.append(entry)
                warnings.append(
                    {
                        "support": name,
                        "message": (
                            f"{name} on {skills_txt}: unverified - "
                            + next(v[1] for _, v in outcomes if v[0] is None)
                        ),
                    }
                )
            else:
                incompatible.append(entry)
                errors.append(f"{name} cannot support {skills_txt}: " + details[0]["reason"])

    valid = not errors
    if valid:
        if effects:
            reason = (
                f"All supports are compatible with each other ({FIELD_GEM_FAMILY}) and "
                f"with {', '.join(sorted({e.name for e in effects if not e.granted_by}))} "
                f"({FIELD_REQUIRE} / {FIELD_EXCLUDE})"
            )
        else:
            reason = f"All supports are compatible with each other ({FIELD_GEM_FAMILY})"
        if warnings:
            reason += f"; {len(warnings)} unverified (see warnings)"
    else:
        reason = "; ".join(errors)

    return {
        "valid": valid,
        "reason": reason,
        "errors": errors,
        "conflicts": conflicts,
        "conflict_details": conflict_details,
        "incompatible": incompatible,
        "unverified": unverified,
        "warnings": warnings,
        "unknown_supports": unknown_supports,
        "unknown_skills": unknown_skills,
        "resolved": resolved,
        "active_skills": skill_reports,
        "spell_tags": skill_reports[0]["skill_types"] if skill_reports else None,
    }


def support_damage_multiplier(effects: Dict[str, Any]) -> Tuple[float, Dict[str, float]]:
    """Product of a support's listed "more"/"less" damage stats.

    Multiplies (1 + value/100) over every ``effects`` stat whose id ends with
    ``damage_+%_final`` (the game's final-damage multiplier stats). Stun and
    pin "damage" stats are buildup, not damage, and are skipped; so are
    per-stack / capped variants whose id does not end with the suffix.
    Conditional stats (while enraged, vs frozen enemies ...) count at their
    listed value, so this ranks supports by what they list, not by DPS on a
    given build. Returns (multiplier, {stat_id: value}); 1.0 with no stats.
    """
    multiplier = 1.0
    used: Dict[str, float] = {}
    for stat_id, value in (effects or {}).items():
        if not stat_id.endswith("damage_+%_final"):
            continue
        if "stun_damage" in stat_id or "pin_damage" in stat_id:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        multiplier *= 1.0 + float(value) / 100.0
        used[stat_id] = float(value)
    return multiplier, used
