"""Which skills of an import_pob build reserve Spirit, and what each costs.

Data flow: import_pob "skills" (active skill set, enabled groups and gems)
    -> skill id -> data/game/skill_gems/skill_gems_v2.json (HasReservation,
       spiritReservationFlat of the skill and its supports, Blasphemy's cost per curse)
    -> [SpiritUse]

Names and costs match PoB's own reservation list for all 19 of 80 real 1.0 builds
that reserve more Spirit than they have. Not covered: items and passives that make
every skill reserve life instead.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

try:
    from ..calculator.v2_spell_db import _load_v2_skills
except ImportError:  # direct execution
    from src.calculator.v2_spell_db import _load_v2_skills  # type: ignore


CURSE_COST = "blasphemy_base_spirit_reservation_per_socketed_curse"
PAID_WITH_LIFE = "skill_reserves_X_life_permyriad_per_spirit_instead_of_spirit"


@dataclass
class SpiritUse:
    name: str
    cost: Optional[
        float
    ]  # before cost multipliers and efficiency; None when it is not a fixed number
    note: str = ""  # what the cost depends on, when there is no number
    granted_by: str = ""  # item or passive that grants the skill, "" for a socketed gem
    count: int = 1

    def __str__(self) -> str:
        text = self.name + (f" x{self.count}" if self.count > 1 else "")
        each = " each" if self.count > 1 else ""
        text += f" {self.cost:g}{each}" if self.cost is not None else f" ({self.note})"
        return text + (f" (granted by {self.granted_by})" if self.granted_by else "")


def _active(gems: List[Any], support: bool) -> List[Dict[str, Any]]:
    return [
        gem
        for gem in gems
        if isinstance(gem, dict)
        and gem.get("enabled") is not False
        and bool(gem.get("is_support")) == support
    ]


def _flat(record: Dict[str, Any], gem: Dict[str, Any]) -> float:
    levels = record.get("levels") or []
    if not levels:
        return 0.0
    index = min(max(int(gem.get("level") or 1), 1), len(levels)) - 1
    return float(levels[index].get("spiritReservationFlat") or 0)


def _constants(record: Dict[str, Any]) -> Dict[str, float]:
    return {
        stat[0]: stat[1]
        for stat_set in record.get("statSets") or []
        for stat in stat_set.get("constantStats") or []
    }


def _cost(known: Dict[str, Any], gem: Dict[str, Any], gems: List[Any]) -> Tuple[float, str]:
    """(Spirit with the supports' own costs, what else it depends on); (0, "") = free."""
    supports = [(known.get(str(s.get("skill_id") or "")) or {}, s) for s in _active(gems, True)]
    if any(PAID_WITH_LIFE in _constants(record) for record, _ in supports):
        return 0.0, ""
    if str(gem.get("name") or "").startswith("Companion"):
        return 0.0, "a share of maximum Spirit"
    record = known.get(str(gem.get("skill_id") or "")) or {}
    per_curse = float(_constants(record).get(CURSE_COST, 0))
    cost = _flat(record, gem) + per_curse * (len(_active(gems, support=False)) - 1)
    return cost + sum(_flat(record, support) for record, support in supports), ""


def spirit_skills(build: Dict[str, Any]) -> List[SpiritUse]:
    """Enabled skills that reserve Spirit, most expensive first, unknown costs last."""
    known = _load_v2_skills()
    found: Counter = Counter()
    for group in build.get("skills") or []:
        if not isinstance(group, dict) or group.get("enabled") is False:
            continue
        if group.get("in_active_skill_set") is False:
            continue
        kind, _, rest = str(group.get("source") or "").partition(":")
        granted_by = {"Item": str(group.get("slot") or "an item"), "Tree": "a passive"}.get(
            kind if rest else "", ""
        )
        gems = group.get("gems") or []
        for gem in _active(gems, support=False):
            record = known.get(str(gem.get("skill_id") or "")) or {}
            if "HasReservation" in (record.get("skillTypes") or []):
                name = gem.get("name") or record.get("name") or "Unknown"
                cost, note = _cost(known, gem, gems)
                if cost or note:
                    found[(name, cost or None, note, granted_by)] += 1
    uses = [SpiritUse(*key, count) for key, count in found.items()]
    return sorted(uses, key=lambda use: (use.cost is None, -(use.cost or 0), use.name))
