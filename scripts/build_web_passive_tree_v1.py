"""
Build the web Timeless Jewel calculator's static data from 1.0 game-file extracts.

Regenerates the two files the Svelte app in ``web/`` fetches at startup:

  web/static/data/passive_tree.json        node-id -> node (main tree only)
  web/static/data/abyss_spawn_weights.json Undying Hate (Abyss, tree_version 7) pool

and mirrors the spawn-weight file to ``data/abyss_spawn_weights.json`` (the copy
``src/calculator/timeless_seed_mapper.py`` reads) so the web app and the Python
calculator always agree.

Data flow (game files only -- PoB is NOT a source here):

  data/psg_passive_nodes.json            positions (x/y) + group ids from passiveskillgraph.psg
  data/game/passive_tree/tree.json       names / stats / flags from passiveskills.datc64 + .csd
      -> join on node_id, drop ascendancy nodes -> passive_tree.json

  data/extracted/Data/balance/alternatepassiveskills.datc64
                                         abyss_* rows: name, spawn weight, keystone stat, flavour
  data/game/stats/stats.json             stat row -> stat id (keystone_<leader>s_* gives the leader)
  data/game/mods/mods.json               UniqueJewelAlternateTreeInRadiusAbyssal (seed range, radius)
      -> abyss_spawn_weights.json

Both inputs above are produced by scripts/extract_passive_tree_v2.py and the 1.0
extraction pipeline; this script only reshapes them.

Node fields written (the web app reads name/x/y/is_keystone/is_notable/stats; the
rest are extra metadata the app may use):
  name, x, y, is_keystone, is_notable, stats,
  is_jewel_socket, is_mastery, class_start, group_id

Usage:
    python scripts/build_web_passive_tree_v1.py            # write all outputs
    python scripts/build_web_passive_tree_v1.py --dry-run  # validate + report only
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

PSG_NODES = DATA / "psg_passive_nodes.json"
TREE_JSON = DATA / "game" / "passive_tree" / "tree.json"
STATS_JSON = DATA / "game" / "stats" / "stats.json"
MODS_JSON = DATA / "game" / "mods" / "mods.json"
ALT_PASSIVES_REL = "Data/balance/alternatepassiveskills.datc64"
ALT_PASSIVES = DATA / "extracted" / ALT_PASSIVES_REL  # --extracted overrides the root

OUT_TREE = ROOT / "web" / "static" / "data" / "passive_tree.json"
OUT_WEIGHTS_WEB = ROOT / "web" / "static" / "data" / "abyss_spawn_weights.json"
OUT_WEIGHTS_PY = DATA / "abyss_spawn_weights.json"

# The web view's default viewBox is +/-15000; anything outside it would be off-screen.
VIEW_HALF_EXTENT = 15000.0

# alternatepassiveskills.datc64 layout (verified against the 1.0 table: 231 rows x 168 bytes)
ALT_ROW_SIZE = 168
ALT_OFF_ID = 0  # string ptr
ALT_OFF_TREE_VERSION = 8  # u64
ALT_OFF_NAME = 24  # string ptr
ALT_OFF_STATS_COUNT = 48  # list<stat> count
ALT_OFF_STATS_PTR = 56  # list<stat> offset (16-byte keys into stats.datc64)
ALT_OFF_SPAWN_WEIGHT = 112  # u32
ALT_OFF_FLAVOUR = 128  # string ptr
DAT_MAGIC = b"\xbb" * 8

ABYSS_TREE_VERSION = 7
ABYSS_MOD_ID = "UniqueJewelAlternateTreeInRadiusAbyssal"


# --------------------------------------------------------------------------- passive tree


def load_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Required input missing: {path.relative_to(ROOT)}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_tree() -> Dict[str, Dict[str, Any]]:
    """Join PSG positions with tree.json node data; keep main-tree (non-ascendancy) nodes."""
    psg: Dict[str, Dict[str, Any]] = load_json(PSG_NODES)
    tree_nodes: Dict[str, Dict[str, Any]] = load_json(TREE_JSON)["nodes"]
    by_node_id = {n["node_id"]: n for n in tree_nodes.values() if n.get("node_id") is not None}

    out: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []
    for key in sorted(psg, key=int):
        g = psg[key]
        if g.get("is_ascendancy"):
            continue  # ascendancy subtrees live in a separate coordinate space
        row = by_node_id.get(int(key))
        if row is None:
            missing.append(key)
            row = g  # fall back to the PSG copy (same extractor, same fields)
        out[key] = {
            "name": row.get("name", ""),
            "x": round(float(g["x"]), 1),
            "y": round(float(g["y"]), 1),
            "is_keystone": bool(row.get("is_keystone")),
            "is_notable": bool(row.get("is_notable")),
            "stats": list(row.get("stats") or []),
            "is_jewel_socket": bool(row.get("is_jewel_socket")),
            "is_mastery": str(row.get("id", "")).startswith("mastery_"),
            "class_start": list(row.get("class_start") or []),
            "group_id": g.get("group_id"),
        }
    if missing:
        print(f"[!] {len(missing)} PSG nodes not in tree.json (used PSG fields): {missing[:10]}")
    return out


def validate_tree(tree: Dict[str, Dict[str, Any]]) -> List[str]:
    """Return a list of problems; empty means the file is safe to ship."""
    problems: List[str] = []
    if len(tree) < 4000:
        problems.append(f"only {len(tree)} nodes (expected ~4.9k main-tree nodes)")
    sockets = [k for k, n in tree.items() if n["name"] == "Jewel Socket"]
    if not sockets:
        problems.append("no 'Jewel Socket' nodes -- the calculator keys sockets on this name")
    off_view = [
        k
        for k, n in tree.items()
        if abs(n["x"]) > VIEW_HALF_EXTENT or abs(n["y"]) > VIEW_HALF_EXTENT
    ]
    if off_view:
        problems.append(f"{len(off_view)} nodes outside the +/-{VIEW_HALF_EXTENT:.0f} view")
    unnamed = [k for k, n in tree.items() if not n["name"]]
    if unnamed:
        problems.append(f"{len(unnamed)} unnamed nodes: {unnamed[:10]}")
    return problems


# --------------------------------------------------------------------------- spawn weights


class DatReader:
    """Minimal fixed-row .datc64 reader (row block + variable-data section)."""

    def __init__(self, path: Path, row_size: int):
        if not path.exists():
            raise FileNotFoundError(f"Required input missing: {path.relative_to(ROOT)}")
        self.data = path.read_bytes()
        self.row_count = struct.unpack_from("<I", self.data, 0)[0]
        self.var_start = self.data.find(DAT_MAGIC)
        if self.var_start < 0:
            raise ValueError(f"{path.name}: variable-data marker not found")
        actual = (self.var_start - 4) // self.row_count
        if actual != row_size:
            raise ValueError(
                f"{path.name}: row size {actual} != expected {row_size} -- layout changed, "
                "re-verify the ALT_OFF_* offsets before trusting this output"
            )
        self.row_size = row_size

    def row(self, idx: int) -> bytes:
        start = 4 + idx * self.row_size
        return self.data[start : start + self.row_size]

    def string(self, ptr: int) -> str:
        off = self.var_start + ptr
        if ptr <= 0 or off >= len(self.data):
            return ""
        end = off
        while end + 1 < len(self.data) and self.data[end : end + 2] != b"\x00\x00":
            end += 2
        return self.data[off:end].decode("utf-16le", errors="replace")

    def key_list(self, count: int, ptr: int) -> List[int]:
        off = self.var_start + ptr
        return [struct.unpack_from("<Q", self.data, off + i * 16)[0] for i in range(count)]


def leader_from_stat(stat_id: str) -> Optional[str]:
    """keystone_kulemaks_sovereignty -> Kulemak."""
    m = re.match(r"keystone_([a-z]+?)s_", stat_id)
    return m.group(1).capitalize() if m else None


def load_stat_ids() -> Dict[int, str]:
    stats = load_json(STATS_JSON)["stats"]
    rows = stats.values() if isinstance(stats, dict) else stats
    return {s["row_index"]: s["stat_id"] for s in rows}


def load_abyss_mod() -> Dict[str, Tuple[int, int]]:
    """Seed range / keystone range / radius from the Undying Hate mod row."""
    mods = load_json(MODS_JSON)
    rows = mods["mods"] if isinstance(mods, dict) and "mods" in mods else mods
    rows = rows.values() if isinstance(rows, dict) else rows
    for mod in rows:
        if mod.get("mod_id") == ABYSS_MOD_ID:
            return {
                s["stat_id"]: (s["min_value"], s["max_value"])
                for s in mod["stats"]
                if not s.get("is_empty") and s.get("stat_id")
            }
    raise ValueError(f"{ABYSS_MOD_ID} not found in {MODS_JSON.relative_to(ROOT)}")


def build_spawn_weights() -> Dict[str, Any]:
    dat = DatReader(ALT_PASSIVES, ALT_ROW_SIZE)
    stat_ids = load_stat_ids()
    mod_stats = load_abyss_mod()

    keystones: List[Dict[str, Any]] = []
    notables: List[Dict[str, Any]] = []
    small: Optional[Dict[str, Any]] = None

    for i in range(dat.row_count):
        row = dat.row(i)
        tree_version = struct.unpack_from("<Q", row, ALT_OFF_TREE_VERSION)[0]
        pid = dat.string(struct.unpack_from("<Q", row, ALT_OFF_ID)[0])
        if tree_version != ABYSS_TREE_VERSION or not pid.startswith("abyss_"):
            continue
        name = dat.string(struct.unpack_from("<Q", row, ALT_OFF_NAME)[0])
        weight = struct.unpack_from("<I", row, ALT_OFF_SPAWN_WEIGHT)[0]

        if pid.startswith("abyss_keystone_"):
            count = struct.unpack_from("<Q", row, ALT_OFF_STATS_COUNT)[0]
            ptr = struct.unpack_from("<Q", row, ALT_OFF_STATS_PTR)[0]
            stats = [stat_ids.get(k, "") for k in dat.key_list(count, ptr)]
            leader = next((ld for ld in map(leader_from_stat, stats) if ld), None)
            if leader is None:
                raise ValueError(f"{pid}: no keystone_<leader>s_* stat in {stats}")
            flavour = dat.string(struct.unpack_from("<Q", row, ALT_OFF_FLAVOUR)[0])
            keystones.append(
                {
                    "id": pid,
                    "name": name,
                    "leader": leader,
                    "spawn_weight": weight,
                    "flavor_text": flavour[:200] or None,
                    "stat_id": stats[0] if stats else None,
                }
            )
        elif pid.startswith("abyss_notable_"):
            notables.append({"id": pid, "name": name, "spawn_weight": weight})
        elif pid == "abyss_small_tribute":
            small = {"id": pid, "name": name, "spawn_weight": weight}

    keystones.sort(key=lambda k: int(k["id"].rsplit("_", 1)[-1]))
    notables.sort(key=lambda n: int(n["id"].rsplit("_", 1)[-1]))
    if len(keystones) != 5 or not notables or small is None:
        raise ValueError(
            f"Unexpected Abyss pool: {len(keystones)} keystones, "
            f"{len(notables)} notables, small={'yes' if small else 'no'}"
        )

    seed_min, seed_max = mod_stats.get("local_unique_jewel_alternate_tree_seed", (None, None))
    radius = mod_stats.get("local_jewel_effect_base_radius", (None, None))[0]
    return {
        "metadata": {
            "source_file": f"data/extracted/{ALT_PASSIVES_REL}",
            "patch_version": "1.0",
            "tree_version": ABYSS_TREE_VERSION,
            "faction": "Abyss",
            "jewel_name": "Undying Hate",
            "jewel_mod": ABYSS_MOD_ID,
            "seed_min": seed_min,
            "seed_max": seed_max,
            "radius": radius,
            "total_keystones": len(keystones),
            "total_notables": len(notables),
        },
        "keystones": keystones,
        "notables": notables,
        "small_passive": small,
    }


# --------------------------------------------------------------------------- output


def write_json(path: Path, payload: Any, compact: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        if compact:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[+] wrote {path.relative_to(ROOT)} ({path.stat().st_size:,} bytes)")


def report_tree(tree: Dict[str, Dict[str, Any]]) -> None:
    def count(pred: Any) -> int:
        return sum(1 for n in tree.values() if pred(n))

    print(f"[*] main-tree nodes: {len(tree)}")
    print(
        f"    keystones={count(lambda n: n['is_keystone'])} notables={count(lambda n: n['is_notable'])}"
    )
    print(
        f"    'Jewel Socket'={count(lambda n: n['name'] == 'Jewel Socket')} "
        f"all sockets={count(lambda n: n['is_jewel_socket'])} "
        f"masteries={count(lambda n: n['is_mastery'])} "
        f"class starts={count(lambda n: n['class_start'])}"
    )
    xs = [n["x"] for n in tree.values()]
    ys = [n["y"] for n in tree.values()]
    print(f"    extent x[{min(xs):.0f},{max(xs):.0f}] y[{min(ys):.0f},{max(ys):.0f}]")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="validate and report, write nothing")
    parser.add_argument(
        "--extracted",
        type=Path,
        default=None,
        help="extraction root holding Data/balance (default: data/extracted)",
    )
    args = parser.parse_args()
    if args.extracted:
        global ALT_PASSIVES
        ALT_PASSIVES = args.extracted / ALT_PASSIVES_REL

    try:
        tree = build_tree()
        weights = build_spawn_weights()
    except (FileNotFoundError, ValueError, KeyError) as e:
        print(f"[!] build failed: {e}")
        return 1

    report_tree(tree)
    problems = validate_tree(tree)
    for p in problems:
        print(f"[!] {p}")
    meta = weights["metadata"]
    print(
        f"[*] Abyss pool: {meta['total_keystones']} keystones, {meta['total_notables']} notables, "
        f"seeds {meta['seed_min']}-{meta['seed_max']}, radius {meta['radius']}"
    )
    for k in weights["keystones"]:
        print(f"    {k['leader']:<8} -> {k['name']} ({k['stat_id']})")
    if problems:
        return 1
    if args.dry_run:
        print("[*] dry run -- nothing written")
        return 0

    write_json(OUT_TREE, tree, compact=True)
    write_json(OUT_WEIGHTS_WEB, weights, compact=True)
    write_json(OUT_WEIGHTS_PY, weights, compact=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
