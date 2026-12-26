#!/usr/bin/env python3
"""
Passive tree + ascendancy node extractor, v2 (PoE2 1.0, patched 2026-12-11).

Replaces scripts/extract_complete_passive_tree.py, which:
  * read node "graph_id" from @16 — that is actually the Stats list COUNT,
    not a node id (so tree.json never carried real node ids),
  * guessed ascendancy membership from @20/@24 and found none,
  * pulled stat TEXT from stale PoB-derived files.

Sources (all local game files — see CLAUDE.md Data Source Policy):
  data/extracted/Data/balance/passiveskills.datc64   nodes, flags, stats, ascendancy
  data/extracted/Data/balance/stats.datc64           stat key -> stat id
  data/extracted/Data/balance/ascendancy.datc64      ascendancy key -> name/class
  data/extracted/Data/balance/characters.datc64      ClassStart key -> class name
  data/extracted/Data/balance/skillgems.datc64 (+ baseitemtypes)  GrantedSkill names
  data/extracted/Data/balance/passiveskillmasteryeffects.datc64
  data/extracted/Data/statdescriptions/*.csd         stat id+value -> English text
  data/extracted/metadata/passiveskillgraph.psg      graph: groups, orbits, edges

psg+pob precedent (documented exception): node x/y are derived from PSG group
coordinates + orbit/orbit-index using the orbit RADII constants that live in
PoB's tree exporter (they are client-side rendering constants, not in any
.datc64). Angles per orbit are computed from the PSG itself the same way the
exporter does. No PoB *values* (names, stats, flags) are consumed.

Data flow:
  passiveskills rows --(node_id @48)--> join PSG nodes --> render stat text
    |-> data/game/passive_tree/tree.json (+metadata.json)     canonical, keyed by string id
    |-> data/complete_models/passive_tree_complete.json       same payload (release bundle path)
    |-> data/psg_passive_nodes.json                           PassiveTreeResolver input (node-id keyed, graph)
    |-> data/game/passive_tree/allocation_rules.json          nodes that need others first, picture-only nodes
    |-> data/merged_passive_tree.json                         PassiveOptimizer input (legacy shape)
    '-> data/game/ascendancies/nodes.json                     AscendancyResolver node data

Usage:  python scripts/extract_passive_tree_v2.py [--dry-run]
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.csd_renderer import CsdRenderer, clean_markup  # noqa: E402
from src.parsers.specifications.passiveskills_spec import (  # noqa: E402
    DatTable,
    parse_psg,
    read_passive_skills,
    read_passive_variants,
    read_skill_gem_names,
    read_string_ids,
)

PATCH_VERSION = "1.0"
PATCH_NAME = "1.0 Full Release"
PATCH_RELEASED = "2026-12-11"

DATA = PROJECT_ROOT / "data"
BALANCE = DATA / "extracted" / "Data" / "balance"
STATDESC = DATA / "extracted" / "Data" / "statdescriptions"
PSG_FILE = DATA / "extracted" / "metadata" / "passiveskillgraph.psg"


def set_extracted_root(root: Path) -> None:
    """Point the readers at another extraction root (e.g. a main checkout from a worktree)."""
    global BALANCE, STATDESC, PSG_FILE
    root = Path(root)
    BALANCE = root / "Data" / "balance"
    STATDESC = root / "Data" / "statdescriptions"
    PSG_FILE = root / "metadata" / "passiveskillgraph.psg"


OUT_TREE = DATA / "game" / "passive_tree" / "tree.json"
OUT_TREE_META = DATA / "game" / "passive_tree" / "metadata.json"
OUT_COMPLETE = DATA / "complete_models" / "passive_tree_complete.json"
OUT_PSG_NODES = DATA / "psg_passive_nodes.json"
OUT_MERGED = DATA / "merged_passive_tree.json"
OUT_RULES = DATA / "game" / "passive_tree" / "allocation_rules.json"
OUT_ASC_NODES = DATA / "game" / "ascendancies" / "nodes.json"

# Client rendering constants (psg+pob precedent — see module docstring).
ORBIT_RADII = [0, 82, 162, 335, 493, 662, 846, 251, 1080, 1322]
_SPECIAL_ANGLES = {
    16: [0, 30, 45, 60, 90, 120, 135, 150, 180, 210, 225, 240, 270, 300, 315, 330],
    40: [
        0,
        10,
        20,
        30,
        40,
        45,
        50,
        60,
        70,
        80,
        90,
        100,
        110,
        120,
        130,
        135,
        140,
        150,
        160,
        170,
        180,
        190,
        200,
        210,
        220,
        225,
        230,
        240,
        250,
        260,
        270,
        280,
        290,
        300,
        310,
        315,
        320,
        330,
        340,
        350,
    ],
}

# Scopes tried (in order) for stats the passive_skill chain leaves undescribed.
FALLBACK_SCOPES = [
    "atlas_stat_descriptions",
    "passive_skill_variant_stat_descriptions",
    "passive_skill_aura_stat_descriptions",
]


def skills_per_orbit(psg: Dict[str, Any]) -> List[int]:
    """Per-orbit slot counts, derived from the max orbit index seen (exporter rule)."""
    max_idx: Dict[int, int] = {}
    for g in psg["groups"]:
        for n in g["passives"]:
            max_idx[n["orbit"]] = max(max_idx.get(n["orbit"], 1), n["orbit_index"])
    out = []
    for orbit in range(max(max_idx) + 1):
        v = max_idx.get(orbit, 1)
        out.append(v if orbit == 0 else math.ceil(v / 12) * 12)
    return out


def orbit_angle(slots: int, index: int) -> float:
    if slots in _SPECIAL_ANGLES:
        return math.radians(_SPECIAL_ANGLES[slots][index % slots])
    return 2 * math.pi * index / slots


def base_class_of(asc_id: str) -> str:
    m = re.match(r"^([A-Za-z]+?)\d+[a-z]*$", asc_id or "")
    return m.group(1) if m else ""


def load_ascendancies() -> Dict[int, Dict[str, Any]]:
    t = DatTable(BALANCE / "ascendancy.datc64")
    out = {}
    for i in range(t.row_count):
        asc_id = t.string(i, 0)
        name = t.string(i, 44)  # display name @44 (EXTRACTION_PIPELINE.md gotcha)
        out[i] = {
            "row_index": i,
            "id": asc_id,
            "display_name": name,
            "base_class": base_class_of(asc_id),
            "is_unused": name.startswith("[DNT-UNUSED]"),
        }
    return out


OVERRIDES_ROW_SIZE = 48
DNT_NAME = re.compile(r"^\[?DNT", re.IGNORECASE)


def load_ascendancy_overrides() -> List[Dict[str, Optional[int]]]:
    """Swap-in ascendancy node overrides (ascendancypassiveskilloverrides.datc64).

    Row layout (48 bytes, three 16-byte foreign keys):
      @0  Ascendancy key     -> ascendancy.datc64 row (the swap-in ascendancy)
      @16 PassiveSkill key   -> passiveskills row of the BASE graph node
      @32 PassiveSkill key   -> passiveskills row of the OVERRIDE node
    1.0: 13 rows, all Abyssal Lich (Witch3b) swapping Lich graph nodes. Nine of
    the override rows carry no Ascendancy key in passiveskills itself, so this
    table is the only game-file link between them and their ascendancy.
    """
    path = BALANCE / "ascendancypassiveskilloverrides.datc64"
    if not path.exists():
        return []
    t = DatTable(path)
    if t.row_count and t.row_size != OVERRIDES_ROW_SIZE:
        raise SystemExit(
            f"ascendancypassiveskilloverrides row_size {t.row_size} != {OVERRIDES_ROW_SIZE}: "
            "layout drifted, update load_ascendancy_overrides()"
        )
    return [
        {"ascendancy_key": t.key(i, 0), "base_row": t.key(i, 16), "override_row": t.key(i, 32)}
        for i in range(t.row_count)
    ]


def find_cut_content(nodes: Dict[str, Dict[str, Any]], adjacency: Dict[int, set]) -> set:
    """Graph-placed ascendancy nodes that are cut content, not allocatable.

    GGG leaves cut nodes on passiveskillgraph.psg: DNT-named nodes, plus small
    path nodes whose only purpose was leading to one (1.0: Blood Mage's
    'DNT Risen Flesh' and the 'Minion Damage' small in front of it). A small
    node is cut when it bordered a cut node and is left as a dead-end leaf.
    """
    cut = {int(nid) for nid, v in nodes.items() if v["in_tree_graph"] and DNT_NAME.match(v["name"])}
    if not cut:
        return cut
    on_graph = {int(nid) for nid, v in nodes.items() if v["in_tree_graph"]}
    for nid in sorted(on_graph - cut):
        v = nodes[str(nid)]
        if v["kind"] != "small" or not (adjacency.get(nid, set()) & cut):
            continue
        live_neighbours = (adjacency.get(nid, set()) & on_graph) - cut
        if len(live_neighbours) <= 1:
            cut.add(nid)
    return cut


def load_class_names() -> Dict[int, str]:
    t = DatTable(BALANCE / "characters.datc64")
    return {i: t.string(i, 8) for i in range(t.row_count)}  # Name @8


def load_mastery_effects() -> List[Dict[str, Any]]:
    path = BALANCE / "passiveskillmasteryeffects.datc64"
    if not path.exists():
        return []
    return [{"row_index": i, "id": s} for i, s in enumerate(read_string_ids(path)) if s]


BULLET = re.compile(r"^\s*\u2022\s*")


def strip_bullet(line: str) -> str:
    """Drop the leading '\u2022 ' list bullet GGG puts on sub-lines of some
    descriptions (Infiltrator targets); tools print their own bullets."""
    return BULLET.sub("", line)


def stats_source_of(
    stats: List[str], options: List[Any], undescribed: List[str], is_choice_option: bool = False
) -> str:
    """Where a node's text came from.

    datc64+csd      own stats rendered from the game's stat descriptions
    choice_options  no own stats; the player picks one of `options`
    data_gap        the row has stats but none has a description we can render, or
                    it is a choice option with no stats at all (its effect is not
                    in the row: The Grand Heist's Maligaro's Perfection grants an
                    item, which passiveskills does not link)
    none            the row has no stats at all (e.g. ascendancy start nodes)
    """
    if stats:
        return "datc64+csd"
    if options:
        return "choice_options"
    if undescribed or is_choice_option:
        return "data_gap"
    return "none"


def render_stats(
    row: Dict[str, Any], stat_ids: List[str], renderer: CsdRenderer, gem_names: Dict[int, str]
) -> Dict[str, Any]:
    """Stat text for one node: csd-rendered stats + structural grant lines."""
    stat_map: Dict[str, int] = {}
    for key, value in zip(row["stat_keys"], row["stat_values"]):
        sid = stat_ids[key] if key < len(stat_ids) else f"stat_row_{key}"
        stat_map[sid] = stat_map.get(sid, 0) + value
    # join_wrapped: one line per whole statement (GGG hard-wraps long sentences).
    lines, undescribed = renderer.render(stat_map, join_wrapped=True)
    # Non-player-tree rows (atlas / map-device / league trees) describe their
    # stats in other .csd scopes; retry only what the passive chain couldn't.
    for scope in FALLBACK_SCOPES:
        if not undescribed:
            break
        extra, undescribed = renderer.render(
            {k: stat_map[k] for k in undescribed}, scope, join_wrapped=True
        )
        lines += extra
    lines = [strip_bullet(ln.strip()) for ln in lines if ln.strip()]
    lines = [ln for ln in lines if ln]
    granted = (
        gem_names.get(row["granted_skill_key"]) if row["granted_skill_key"] is not None else None
    )
    if granted:
        lines.append(f"Grants Skill: {granted}")
    pts = row["passive_points_granted"]
    if pts:
        lines.append(f"Grants {pts} Passive Skill Point{'s' if pts != 1 else ''}")
    wpts = row["weapon_points_granted"]
    if wpts:
        lines.append(f"{wpts} Passive Skill Points become Weapon Set Skill Points")
    return {
        "stats": lines,
        "stat_values": stat_map,
        "undescribed_stats": undescribed,
        "granted_skill": granted,
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, payload: Any, dry: bool, indent: Optional[int] = 2) -> None:
    if dry:
        print(f"  [dry-run] would write {path.relative_to(PROJECT_ROOT)}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=indent, ensure_ascii=False), encoding="utf-8")
    print(f"  wrote {path.relative_to(PROJECT_ROOT)} ({path.stat().st_size:,} bytes)")


def build_unlock_requirements(
    rows: List[Dict[str, Any]], ascs: Dict[int, Dict[str, Any]], graph_ids: Any
) -> Dict[str, Dict[str, Any]]:
    """Graph nodes that can only be allocated once other nodes are (passiveskills
    ConstraintNode @327), e.g. the Oracle nodes behind The Unseen Path."""
    by_index = {r["row_index"]: r for r in rows}
    result: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if not r["constraint_rows"] or r["node_id"] not in graph_ids:
            continue
        needed = [by_index[k] for k in r["constraint_rows"]]
        asc = ascs.get(r["ascendancy_unlock_key"])
        result[str(r["node_id"])] = {
            "requires": [
                {"node_id": n["node_id"], "name": clean_markup(n["name"]) or n["id"]}
                for n in needed
            ],
            "ascendancy": asc["display_name"] if asc else "",
        }
    return dict(sorted(result.items(), key=lambda kv: int(kv[0])))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--extracted",
        type=Path,
        default=None,
        help="extraction root holding Data/balance, Data/statdescriptions and "
        "metadata/passiveskillgraph.psg (default: data/extracted)",
    )
    args = ap.parse_args()
    if args.extracted:
        set_extracted_root(args.extracted)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    rows = read_passive_skills(BALANCE)
    stat_ids = read_string_ids(BALANCE / "stats.datc64")
    ascs = load_ascendancies()
    overrides = load_ascendancy_overrides()
    override_by_row = {o["override_row"]: o for o in overrides if o["override_row"] is not None}
    row_by_index = {r["row_index"]: r for r in rows}
    class_names = load_class_names()
    gem_names = read_skill_gem_names(BALANCE)
    variants = read_passive_variants(BALANCE)
    masteries = load_mastery_effects()
    psg = parse_psg(PSG_FILE)
    renderer = CsdRenderer(STATDESC)
    print(
        f"passiveskills: {len(rows)} rows | psg: {len(psg['groups'])} groups, "
        f"{sum(len(g['passives']) for g in psg['groups'])} nodes | ascendancy rows: {len(ascs)}"
    )

    # --- PSG geometry -------------------------------------------------------
    slots = skills_per_orbit(psg)
    geo: Dict[int, Dict[str, Any]] = {}
    for gi, g in enumerate(psg["groups"]):
        for n in g["passives"]:
            r = ORBIT_RADII[n["orbit"]] if n["orbit"] < len(ORBIT_RADII) else 0
            ang = orbit_angle(slots[n["orbit"]], n["orbit_index"])
            geo[n["id"]] = {
                "group_id": gi + 1,  # 1-based, matches PoB/poe.ninja group numbering
                "x": g["x"] + math.sin(ang) * r,
                "y": g["y"] - math.cos(ang) * r,
                "orbit": n["orbit"],
                "orbit_index": n["orbit_index"],
                "connections": [c["id"] for c in n["connections"]],
            }

    # --- per-row assembly ---------------------------------------------------
    nodes_by_string: Dict[str, Dict[str, Any]] = {}
    psg_nodes: Dict[str, Dict[str, Any]] = {}
    asc_nodes: Dict[str, Dict[str, Dict[str, Any]]] = collections.defaultdict(dict)
    undescribed_counter: collections.Counter = collections.Counter()
    row_by_node_id = {r["node_id"]: r for r in rows if r["id"]}
    rendered_by_row: Dict[int, Dict[str, Any]] = {
        r["row_index"]: render_stats(r, stat_ids, renderer, gem_names) for r in rows if r["id"]
    }

    def option_payload(row_index: int) -> Optional[Dict[str, Any]]:
        orow = row_by_index.get(row_index)
        if not orow or not orow["id"]:
            return None
        rend = rendered_by_row[row_index]
        return {
            "node_id": orow["node_id"],
            "name": clean_markup(orow["name"]) or orow["id"],
            "stats": rend["stats"],
            "granted_skill": rend["granted_skill"],
        }

    # Multiple-choice nodes: VariantType @419 -> passiveskillvariants options.
    options_by_row: Dict[int, List[Dict[str, Any]]] = {}
    choice_parent: Dict[int, int] = {}  # option row -> choosing node's node_id
    for r in rows:
        vtype = r["variant_type_key"]
        if not r["id"] or vtype is None or vtype not in variants:
            continue
        opts = [o for o in (option_payload(ri) for ri in variants[vtype]) if o]
        if opts:
            options_by_row[r["row_index"]] = opts
            for ri in variants[vtype]:
                choice_parent.setdefault(ri, r["node_id"])
    # Other choice nodes link to their options in the tree itself (Path Seeker
    # since 1.0.1): the game flags both sides, and the .psg holds the links.
    row_by_node = {r["node_id"]: r for r in rows if r["id"]}
    for r in rows:
        if not r["is_multiple_choice"] or r["row_index"] in options_by_row:
            continue
        linked = [row_by_node.get(n) for n in (geo.get(r["node_id"]) or {}).get("connections", [])]
        picks = [o["row_index"] for o in linked if o and o["is_multiple_choice_option"]]
        if picks:
            options_by_row[r["row_index"]] = [o for o in map(option_payload, picks) if o]
            for ri in picks:
                choice_parent.setdefault(ri, r["node_id"])

    # Swap-in ascendancies (Abyssal Lich): base graph row -> {asc name: override}.
    overridden_by: Dict[int, Dict[str, Dict[str, Any]]] = collections.defaultdict(dict)
    for o in overrides:
        if o["base_row"] is None or o["override_row"] is None:
            continue
        oasc = ascs.get(o["ascendancy_key"]) if o["ascendancy_key"] is not None else None
        payload = option_payload(o["override_row"])
        if oasc and payload:
            overridden_by[o["base_row"]][oasc["display_name"]] = payload
    # Ascendancies that reuse another ascendancy's graph (base asc name -> variants).
    variant_ascendancies: Dict[str, List[str]] = collections.defaultdict(list)
    for o in overrides:
        brow = row_by_index.get(o["base_row"]) if o["base_row"] is not None else None
        oasc = ascs.get(o["ascendancy_key"]) if o["ascendancy_key"] is not None else None
        basc = (
            ascs.get(brow["ascendancy_key"])
            if brow and brow["ascendancy_key"] is not None
            else None
        )
        if oasc and basc and oasc["display_name"] not in variant_ascendancies[basc["display_name"]]:
            variant_ascendancies[basc["display_name"]].append(oasc["display_name"])

    for r in rows:
        if not r["id"]:
            continue
        rendered = rendered_by_row[r["row_index"]]
        undescribed_counter.update(rendered["undescribed_stats"])
        override = override_by_row.get(r["row_index"])
        asc_key = r["ascendancy_key"]
        if asc_key is None and override:
            asc_key = override["ascendancy_key"]  # override rows may lack their own key
        asc = ascs.get(asc_key) if asc_key is not None else None
        asc_name = asc["display_name"] if asc and not asc["is_unused"] else ""
        base_row = row_by_index.get(override["base_row"]) if override else None
        g = geo.get(r["node_id"])
        class_start = [class_names.get(k, "") for k in r["class_start_keys"]]
        node = {
            "row_index": r["row_index"],
            "id": r["id"],
            "node_id": r["node_id"],
            "name": clean_markup(r["name"]) or r["id"],
            "icon": r["icon"],
            "is_keystone": r["is_keystone"],
            "is_notable": r["is_notable"],
            "is_jewel_socket": r["is_jewel_socket"],
            "is_ascendancy_start": r["is_ascendancy_start"],
            "ascendancy": asc_name,
            "ascendancy_id": asc["id"] if asc else "",
            "ascendancy_unused": bool(asc and asc["is_unused"]),
            "class_start": class_start,
            "in_tree_graph": g is not None,
            "stats": rendered["stats"],
            "stat_values": rendered["stat_values"],
            "granted_skill": rendered["granted_skill"],
            "flavour_text": clean_markup(r["flavour_text"]),
            "stats_source": stats_source_of(
                rendered["stats"],
                options_by_row.get(r["row_index"], []),
                rendered["undescribed_stats"],
                is_choice_option=r["row_index"] in choice_parent,
            ),
        }
        if r["row_index"] in options_by_row:
            node["options"] = options_by_row[r["row_index"]]
        if r["row_index"] in choice_parent:
            node["choice_of"] = choice_parent[r["row_index"]]
        if r["row_index"] in overridden_by:
            node["ascendancy_overrides"] = overridden_by[r["row_index"]]
        if asc_name in variant_ascendancies and g is not None:
            node["shared_with_ascendancies"] = variant_ascendancies[asc_name]
        if base_row:
            node["replaces"] = base_row["node_id"]
            node["replaces_name"] = clean_markup(base_row["name"]) or base_row["id"]
        nodes_by_string[r["id"]] = node

        if asc_name:
            kind = (
                "start"
                if r["is_ascendancy_start"]
                else "keystone" if r["is_keystone"] else "notable" if r["is_notable"] else "small"
            )
            asc_nodes[asc_name][str(r["node_id"])] = {
                "name": node["name"],
                "kind": kind,
                "stats": node["stats"],
                "stats_source": node["stats_source"],
                "in_tree_graph": node["in_tree_graph"],
            }
            for extra in (
                "options",
                "choice_of",
                "ascendancy_overrides",
                "shared_with_ascendancies",
            ):
                if extra in node:
                    asc_nodes[asc_name][str(r["node_id"])][extra] = node[extra]
            if base_row:
                asc_nodes[asc_name][str(r["node_id"])].update(
                    {"replaces": node["replaces"], "replaces_name": node["replaces_name"]}
                )

    # PSG-keyed resolver dataset: every graph node, joined to its row.
    missing_rows = []
    for nid, g in geo.items():
        r = row_by_node_id.get(nid)
        base = {
            "psg_id": nid,
            "x": g["x"],
            "y": g["y"],
            "radius": g["orbit"],
            "position": g["orbit_index"],
            "connections": g["connections"],
            "group_id": g["group_id"],
            "source": "psg+datc64",
        }
        if r is None:
            missing_rows.append(nid)
            psg_nodes[str(nid)] = base
            continue
        n = nodes_by_string[r["id"]]
        base.update(
            {
                "id": n["id"],
                "name": n["name"],
                "stats": n["stats"],
                "icon": n["icon"],
                "is_notable": n["is_notable"],
                "is_keystone": n["is_keystone"],
                "is_jewel_socket": n["is_jewel_socket"],
                # True for unused ([DNT-UNUSED]) ascendancy nodes too, so main-tree
                # analysis (regions, connectivity) never counts them.
                "is_ascendancy": bool(n["ascendancy_id"]),
                "is_ascendancy_start": n["is_ascendancy_start"],
                "ascendancy": n["ascendancy"],
                "class_start": n["class_start"],
                "granted_skill": n["granted_skill"],
                "stats_source": n["stats_source"],
            }
        )
        for extra in ("options", "ascendancy_overrides", "shared_with_ascendancies"):
            if extra in n:
                base[extra] = n[extra]
        psg_nodes[str(nid)] = base
    psg_nodes = dict(sorted(psg_nodes.items(), key=lambda kv: int(kv[0])))

    keystones = sum(1 for n in nodes_by_string.values() if n["is_keystone"])
    notables = sum(1 for n in nodes_by_string.values() if n["is_notable"])
    graph_keystones = sum(1 for n in psg_nodes.values() if n.get("is_keystone"))
    graph_notables = sum(1 for n in psg_nodes.values() if n.get("is_notable"))
    asc_node_total = sum(len(v) for v in asc_nodes.values())
    print(f"rows kept: {len(nodes_by_string)} | keystones {keystones} | notables {notables}")
    print(
        f"graph nodes: {len(psg_nodes)} (unjoined {len(missing_rows)}) | graph keystones "
        f"{graph_keystones} | graph notables {graph_notables}"
    )
    print(f"ascendancy nodes: {asc_node_total} across {len(asc_nodes)} ascendancies")
    print(f"top undescribed stats: {undescribed_counter.most_common(8)}")

    # --- tree.json ----------------------------------------------------------
    active_ascs = {k: v for k, v in ascs.items()}
    tree = {
        "metadata": {
            "total_nodes": len(nodes_by_string),
            "graph_nodes": len(psg_nodes),
            "keystones": keystones,
            "notables": notables,
            "ascendancy_classes": len(ascs),
            "ascendancy_nodes": asc_node_total,
            "mastery_effects": len(masteries),
            "source": "passiveskills.datc64 + stats.datc64 + statdescriptions/*.csd + passiveskillgraph.psg",
            "patch_version": PATCH_VERSION,
            "extraction_date": now[:10],
        },
        "ascendancy_classes": {str(k): v for k, v in active_ascs.items()},
        "nodes": nodes_by_string,
        "mastery_effects": masteries,
    }
    write_json(OUT_TREE, tree, args.dry_run)
    write_json(OUT_COMPLETE, tree, args.dry_run)
    write_json(OUT_PSG_NODES, psg_nodes, args.dry_run)

    unlocks = build_unlock_requirements(rows, ascs, geo)
    write_json(
        OUT_RULES,
        {
            "metadata": {
                "source": "passiveskills.datc64 ConstraintNode @327, AscendancyUnlock @343, "
                "IsOnlyImage @84",
                "unlocks": "Every node in `requires` must be allocated first",
                "image_only": "Mastery art: linked on the tree but never allocatable",
                "patch_version": PATCH_VERSION,
            },
            "unlocks": unlocks,
            "image_only": sorted(
                r["node_id"] for r in rows if r["is_only_image"] and r["node_id"] in geo
            ),
        },
        args.dry_run,
    )

    merged = {
        sid: {
            "id": n["id"],
            "name": n["name"],
            "is_keystone": n["is_keystone"],
            "is_notable": n["is_notable"],
            "is_jewel_socket": n["is_jewel_socket"],
            "icon": n["icon"],
            "stats": n["stats"],
            "stats_source": n["stats_source"],
            "pob_id": str(n["node_id"]) if n["in_tree_graph"] else None,
            "ascendancy": n["ascendancy"],
        }
        for sid, n in nodes_by_string.items()
        # Player tree only: PassiveOptimizer recommends from this file, so atlas /
        # league-tree / unused-ascendancy rows would be noise.
        if (n["in_tree_graph"] and not n["ascendancy_unused"]) or n["ascendancy"]
    }
    print(f"merged_passive_tree: {len(merged)} player-tree rows")
    write_json(OUT_MERGED, merged, args.dry_run)

    # Split allocatable (PSG-placed) nodes from off-graph rows. Off-graph rows are
    # choice/option payloads (Infernalist covenants, Master at Arms weapon
    # masteries, Knight banners...) plus cut content; they are kept separately
    # so notable_nodes mirrors what a player can click on the tree. An
    # ascendancy with NO graph nodes (Abyssal Lich: a Lich swap-in variant)
    # keeps its rows in the main map.
    # Swap-in ascendancies (Abyssal Lich) list their override rows here, each
    # carrying `replaces` = the base-ascendancy graph node it takes the place of.
    # Cut content still sitting on the graph (DNT nodes and the dead-end smalls
    # leading to them) is moved to the off-graph map with cut_content=true.
    adjacency: Dict[int, set] = collections.defaultdict(set)
    for nid, g in geo.items():
        for other in g["connections"]:
            adjacency[nid].add(other)
            adjacency[other].add(nid)
    on_graph: Dict[str, Dict[str, Any]] = collections.defaultdict(dict)
    off_graph: Dict[str, Dict[str, Any]] = collections.defaultdict(dict)
    cut_total = 0
    for asc_name, nodes in asc_nodes.items():
        has_graph = any(v["in_tree_graph"] for v in nodes.values())
        cut = find_cut_content(nodes, adjacency)
        cut_total += len(cut)
        for nid, v in nodes.items():
            if int(nid) in cut:
                off_graph[asc_name][nid] = dict(v, cut_content=True)
            elif v["in_tree_graph"] or not has_graph:
                on_graph[asc_name][nid] = v
            else:
                off_graph[asc_name][nid] = v
    print(f"ascendancy overrides: {len(overrides)} | cut-content graph nodes: {cut_total}")
    asc_node_total = sum(len(v) for v in on_graph.values())
    off_graph_total = sum(len(v) for v in off_graph.values())
    print(f"ascendancy nodes: {asc_node_total} allocatable + {off_graph_total} off-graph")

    asc_payload = {
        "metadata": {
            "source": "passiveskills.datc64 (Ascendancy key @102) + stats/csd text, PoE2 1.0 local extraction",
            "provenance": (
                "Canonical game data. Since the 1.0 refresh the ascendancy node set comes "
                "from passiveskills.datc64's Ascendancy foreign key (previously misread as "
                "absent, which is why 0.5 used the PoB tree under the psg+pob precedent). "
                "Node ids are real graph ids (PassiveSkillNodeId @48). Nodes with "
                "in_tree_graph=false are not placed in passiveskillgraph.psg: "
                "they live under ascendancy_off_graph_nodes (choice options such as "
                "Infernalist covenants / Master at Arms weapon masteries, plus cut "
                "content), except for graph-less swap-in ascendancies (Abyssal Lich). "
                "Abyssal Lich's 13 nodes come from ascendancypassiveskilloverrides.datc64; "
                "each carries `replaces` = the Lich graph node it swaps in for. An "
                "Abyssal Lich allocates the whole Lich graph (ascendancy_variants), and "
                "Lich graph nodes it swaps carry `ascendancy_overrides`. Multiple-choice "
                "nodes (passiveskills VariantType @419 -> passiveskillvariants.datc64) "
                "carry `options`; each option row carries `choice_of`. "
                "Graph nodes that are cut content (DNT-named, plus dead-end smalls "
                "leading to them) sit in the off-graph map with cut_content=true."
            ),
            "override_count": len(overrides),
            "cut_content_count": cut_total,
            "extractor": "scripts/extract_passive_tree_v2.py",
            "patch_version": PATCH_VERSION,
            "generated_at": now,
            "ascendancy_count": len(on_graph),
            "node_count": asc_node_total,
            "off_graph_node_count": off_graph_total,
        },
        # Swap-in ascendancies that play on another ascendancy's graph: the
        # variant gets every base graph node, with `ascendancy_overrides` applied.
        "ascendancy_variants": {
            variant: {"base_ascendancy": base}
            for base, vs in sorted(variant_ascendancies.items())
            for variant in vs
        },
        "ascendancy_nodes": {
            k: dict(sorted(v.items(), key=lambda kv: int(kv[0])))
            for k, v in sorted(on_graph.items())
        },
        "ascendancy_off_graph_nodes": {
            k: dict(sorted(v.items(), key=lambda kv: int(kv[0])))
            for k, v in sorted(off_graph.items())
        },
    }
    write_json(OUT_ASC_NODES, asc_payload, args.dry_run)

    if not args.dry_run:
        meta = {
            "dataset": "passive_tree",
            "filename": "tree.json",
            "patch_version": PATCH_VERSION,
            "patch_name": PATCH_NAME,
            "patch_released": PATCH_RELEASED,
            "extracted_at": now,
            "extracted_by": "HivemindMinion (Claude Code) from HivemindOverlord's licensed PoE2 install",
            "source_files": [
                "Data/balance/passiveskills.datc64",
                "Data/balance/stats.datc64",
                "Data/balance/ascendancy.datc64",
                "Data/balance/ascendancypassiveskilloverrides.datc64",
                "Data/balance/characters.datc64",
                "Data/balance/skillgems.datc64",
                "Data/balance/baseitemtypes.datc64",
                "Data/balance/passiveskillmasteryeffects.datc64",
                "Data/statdescriptions/passive_skill_stat_descriptions.csd (+ includes)",
                "metadata/passiveskillgraph.psg",
            ],
            "source_row_count": len(rows),
            "source_row_size": 500,
            "extractor": "scripts/extract_passive_tree_v2.py",
            "record_count": len(nodes_by_string),
            "graph_node_count": len(psg_nodes),
            "keystones": keystones,
            "notables": notables,
            "graph_keystones": graph_keystones,
            "graph_notables": graph_notables,
            "ascendancy_classes_iterated": len(ascs),
            "ascendancy_nodes": asc_node_total,
            "mastery_effects": len(masteries),
            "sha256": sha256(OUT_TREE),
            "bytes": OUT_TREE.stat().st_size,
            "schema_notes": [
                "Top-level keys: metadata, ascendancy_classes, nodes (dict keyed by string Id), mastery_effects.",
                "node_id is PassiveSkillNodeId (@48) - the poe.ninja / PSG / PoB node id. The pre-1.0 'graph_id' "
                "field was the Stats list COUNT misread as an id and has been removed.",
                "stats are rendered from stat ids+values via the game's .csd stat descriptions "
                "(src/parsers/csd_renderer.py); stat_values keeps the raw {stat_id: value} map.",
                "'Grants Skill', 'Grants N Passive Skill Points' and weapon-set point lines are composed "
                "from the GrantedSkill / PassivePointsGranted / WeaponPointsGranted columns.",
                "ascendancy is the display name for active ascendancies, '' for none or [DNT-UNUSED].",
                "replaces / replaces_name (swap-in override rows only, e.g. Abyssal Lich) name the base "
                "ascendancy graph node the row takes the place of (ascendancypassiveskilloverrides.datc64).",
                "in_tree_graph=false rows are not placed on passiveskillgraph.psg (anoint-only, atlas, quest, "
                "swap-in variants...).",
                "stats_source: datc64+csd (own stats rendered) | choice_options (no own stats; see options) | "
                "data_gap (stats present but none describable) | none (row has no stats).",
                "options (multiple-choice nodes): [{node_id, name, stats, granted_skill}] from passiveskills "
                "VariantType @419 -> passiveskillvariants.datc64; option rows carry choice_of = the choosing node.",
                "ascendancy_overrides (base graph nodes a swap-in ascendancy replaces): {ascendancy: {node_id, "
                "name, stats, granted_skill}}; shared_with_ascendancies lists swap-in ascendancies that also "
                "allocate the node (Abyssal Lich on the Lich graph).",
                "Leading '\u2022 ' list bullets are stripped from stat lines.",
                "1.0 layout: passiveskills row 487->500 bytes (ReminderTexts list removed at @119; 7 trailing "
                "columns added). See src/parsers/specifications/passiveskills_spec.py.",
            ],
            "known_caveats": [
                f"{len(undescribed_counter)} stat ids have no description in the passive csd chain "
                "(mostly *_no_display / internal stack caps); they remain in stat_values only.",
                "x/y in data/psg_passive_nodes.json use PSG group coordinates + client orbit radii "
                "(psg+pob precedent). Ascendancy groups keep raw PSG coordinates, not PoB's "
                "re-arranged display layout.",
            ],
            "data_policy": "Extracted exclusively from the maintainer's licensed PoE2 install via the "
            "in-repo extraction pipeline. No third-party wiki / scraped data.",
        }
        write_json(OUT_TREE_META, meta, False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
