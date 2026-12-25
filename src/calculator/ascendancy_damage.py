"""
Class and ascendancy damage from the 1.0 passive tree.

Data:
    data/game/passive_tree/tree.json  -> ascendancy classes, node stats
    data/psg_passive_nodes.json       -> node connections (graph)

Data flow:
    ascendancy -> its nodes whose stats translate to unconditional Mods
                  (v2_stat_translate, boss mode) + a short curated list of
                  effects that are on whenever you use the skill
      -> path cost from the ascendancy start (union of shortest paths in
         the ascendancy's own graph; the start node is free)
      -> every reachable node set within the point budget (8 at level 80
         after all four trials), scored by the caller's DPS function
      -> best set + the damage nodes we could not count, with reasons

Not counted (named in results): granted skills, charge / rage / stack /
"against X enemies" effects, minion and totem damage, and nodes whose
stats are missing from the export. Master at Arms weapon-mastery subtrees
and Abyssal Lich are not on the exported graph, so they are skipped.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

from .v2_damage_model import Mod
from .v2_stat_translate import stat_id_mods

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parent.parent.parent
_TREE_PATH = _REPO / "data" / "game" / "passive_tree" / "tree.json"
_PSG_PATH = _REPO / "data" / "psg_passive_nodes.json"

ASCENDANCY_POINTS = 8

# Effects that are on whenever the skill is used, so they count even
# though the stat id names a condition. node_id -> (mods, note)
ALWAYS_ON: Dict[int, Tuple[Tuple[Mod, ...], str]] = {
    58932: (
        (Mod("Damage", "MORE", 30.0, frozenset({"Spell"}), source="Eldritch Empowerment"),),
        "Lich Eldritch Empowerment: every spell sacrifices energy shield, so 30% more "
        "spell damage is always on (needs energy shield).",
    ),
    10987: (
        (Mod("Damage", "MORE", 20.0, frozenset({"Spell"}), source="Now and Again"),),
        "Chronomancer Now and Again: 20% chance for spells to happen again, counted as "
        "20% more spell damage on average.",
    ),
}

_DAMAGE_WORDS = ("damage", "crit", "speed", "gem_level", "gain_as", "more", "final")

_DATA: Optional[Dict[str, Any]] = None


def _load() -> Dict[str, Any]:
    global _DATA
    if _DATA is not None:
        return _DATA
    with open(_TREE_PATH, "r", encoding="utf-8") as f:
        tree = json.load(f)
    with open(_PSG_PATH, "r", encoding="utf-8") as f:
        psg = json.load(f)
    classes = {
        a["display_name"]: a
        for a in (tree.get("ascendancy_classes") or {}).values()
        if not a.get("is_unused")
    }
    by_asc: Dict[str, List[Dict[str, Any]]] = {}
    for node in (tree.get("nodes") or {}).values():
        asc = node.get("ascendancy")
        if asc in classes and not node.get("ascendancy_unused"):
            by_asc.setdefault(asc, []).append(node)
    _DATA = {"classes": classes, "nodes": by_asc, "psg": psg}
    return _DATA


def ascendancy_classes() -> Dict[str, str]:
    """Active ascendancy name -> base class."""
    return {name: a.get("base_class", "") for name, a in _load()["classes"].items()}


def _graph(asc: str) -> Tuple[Optional[int], Dict[int, Set[int]]]:
    data = _load()
    psg = data["psg"]
    ids = {int(n["node_id"]) for n in data["nodes"].get(asc, []) if str(n["node_id"]) in psg}
    adj: Dict[int, Set[int]] = {i: set() for i in ids}
    start = None
    for i in ids:
        rec = psg[str(i)]
        if rec.get("is_ascendancy_start"):
            start = i
        for j in rec.get("connections") or []:
            if j in ids:
                adj[i].add(j)
                adj[j].add(i)
    if start is None:
        for n in data["nodes"].get(asc, []):
            if n.get("is_ascendancy_start") and int(n["node_id"]) in ids:
                start = int(n["node_id"])
    return start, adj


def _paths_from(start: int, adj: Dict[int, Set[int]]) -> Dict[int, FrozenSet[int]]:
    """Node -> nodes on one shortest path from start (start excluded)."""
    prev: Dict[int, Optional[int]] = {start: None}
    q = deque([start])
    while q:
        cur = q.popleft()
        for nxt in sorted(adj.get(cur, ())):
            if nxt not in prev:
                prev[nxt] = cur
                q.append(nxt)
    out: Dict[int, FrozenSet[int]] = {}
    for node in prev:
        path: List[int] = []
        cur: Optional[int] = node
        while cur is not None and cur != start:
            path.append(cur)
            cur = prev[cur]
        out[node] = frozenset(path)
    return out


@dataclass
class AscNode:
    node_id: int
    name: str
    mods: List[Mod]
    path: FrozenSet[int]
    note: str = ""


@dataclass
class AscendancyOption:
    ascendancy: str
    base_class: str
    nodes: List[AscNode] = field(default_factory=list)  # countable damage nodes
    not_counted: List[str] = field(default_factory=list)


def ascendancy_option(asc: str) -> AscendancyOption:
    """Countable damage nodes of one ascendancy, plus what was left out and why."""
    data = _load()
    opt = AscendancyOption(asc, data["classes"].get(asc, {}).get("base_class", ""))
    start, adj = _graph(asc)
    if start is None:
        opt.not_counted.append(f"{asc}: no passive graph in the 1.0 export, skipped.")
        return opt
    paths = _paths_from(start, adj)
    for node in data["nodes"].get(asc, []):
        nid = int(node["node_id"])
        sv = node.get("stat_values") or {}
        mods, unmapped = stat_id_mods(sv, source=node.get("name", ""), vs_unique=True)
        note = ""
        if nid in ALWAYS_ON:
            mods = list(mods) + list(ALWAYS_ON[nid][0])
            note = ALWAYS_ON[nid][1]
        reachable = nid in paths
        if mods and reachable:
            opt.nodes.append(AscNode(nid, node.get("name", ""), list(mods), paths[nid], note))
        elif mods:
            opt.not_counted.append(f"{node.get('name')}: not on the exported graph.")
        if node.get("is_notable") and not mods:
            dmg = [s for s in unmapped if any(w in s for w in _DAMAGE_WORDS)]
            granted = any("Grants Skill" in s for s in node.get("stats") or [])
            if dmg:
                opt.not_counted.append(f"{node.get('name')}: conditional ({', '.join(dmg[:2])}).")
            elif granted:
                opt.not_counted.append(f"{node.get('name')}: grants a skill (not modelled).")
    return opt


@dataclass
class AscendancyChoice:
    ascendancy: str
    base_class: str
    nodes: List[AscNode]
    points_used: int
    score: float
    mods: List[Mod]
    not_counted: List[str]

    @property
    def node_names(self) -> List[str]:
        return [n.name for n in self.nodes]


def best_allocation(
    asc: str,
    score_fn: Callable[[List[Mod]], float],
    points: int = ASCENDANCY_POINTS,
) -> AscendancyChoice:
    """Highest-scoring set of damage nodes reachable within the point budget."""
    opt = ascendancy_option(asc)
    base = score_fn([])
    # Only nodes that help this skill on their own (gain-as and crit nodes
    # always do something, so nothing useful is lost by this filter).
    useful = [n for n in opt.nodes if len(n.path) <= points and score_fn(n.mods) > base * 1.0001]
    useful.sort(key=lambda n: -score_fn(n.mods))
    useful = useful[:14]

    best: Tuple[float, Tuple[int, ...], FrozenSet[int]] = (base, (), frozenset())

    def dfs(i: int, chosen: Tuple[int, ...], used: FrozenSet[int]) -> None:
        nonlocal best
        if chosen:
            mods = [m for j in chosen for m in useful[j].mods]
            sc = score_fn(mods)
            if sc > best[0] or (sc == best[0] and len(used) < len(best[2])):
                best = (sc, chosen, used)
        for j in range(i, len(useful)):
            nu = used | useful[j].path
            if len(nu) <= points:
                dfs(j + 1, chosen + (j,), nu)

    dfs(0, (), frozenset())
    nodes = [useful[j] for j in best[1]]
    return AscendancyChoice(
        ascendancy=asc,
        base_class=opt.base_class,
        nodes=nodes,
        points_used=len(best[2]),
        score=best[0],
        mods=[m for n in nodes for m in n.mods],
        not_counted=opt.not_counted,
    )


__all__ = [
    "ALWAYS_ON",
    "ASCENDANCY_POINTS",
    "AscendancyChoice",
    "AscendancyOption",
    "ascendancy_classes",
    "ascendancy_option",
    "best_allocation",
]
