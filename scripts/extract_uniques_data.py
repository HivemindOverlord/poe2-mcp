#!/usr/bin/env python3
"""Extract PoE2 unique-item data into a canonical JSON.

DATA SOURCE POLICY (commander-ratified 2026-07-17):
  * Names + in-game existence come from the LOCAL extracted game files
    (uniquestashlayout.datc64 -> words.datc64). This is the authority for
    "does this unique actually exist in the game right now", and every
    stash-layout unique is in the roster even when PoB has no block for it
    (those records carry mods=[] and mod_text_source=None).
  * Mod TEXT / base type / league / drop source come from the PoB2 community
    clone's ``src/Data/Uniques/*.lua`` -- used as an ORACLE only, exactly like
    the tree/ascendancy "psg+pob" precedent, because the .datc64 tables do not
    carry standard unique explicit mods. NO PoB data is fed back into other
    canonical files.

Output: data/game/uniques/uniques.json

Run:  python scripts/extract_uniques_data.py
"""
from __future__ import annotations

import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
GAME_BALANCE = BASE_DIR / "data" / "extracted" / "Data" / "balance"
OUT_PATH = BASE_DIR / "data" / "game" / "uniques" / "uniques.json"
# Second copy consumed by the static GitHub Pages unique-browser
# (web/static/uniques.html). Kept in lockstep with OUT_PATH so the two never
# drift -- both are written from the same payload on every extraction run.
WEB_OUT_PATH = BASE_DIR / "web" / "static" / "data" / "uniques.json"

# PoB2 clone location (oracle). Overridable via env for other machines.
import os

# Prefer the 1.0-aware oracle checkout when present; fall back to the older
# community clone. POB2_CLONE_DIR always wins.
_POB_CANDIDATES = [
    Path(r"C:/Users/tanki/ClaudesPathOfExile2EnhancementService/pob2-oracle-1.0"),
    Path(r"C:/Users/tanki/ClaudesPathOfExile2EnhancementService/PathOfBuilding-PoE2"),
]
POB_DIR = Path(
    os.environ.get(
        "POB2_CLONE_DIR",
        next((str(p) for p in _POB_CANDIDATES if p.exists()), str(_POB_CANDIDATES[-1])),
    )
)
POB_UNIQUES = POB_DIR / "src" / "Data" / "Uniques"

# Metadata keys that appear as "Key: value" lines inside a PoB unique block.
META_KEYS = {
    "league",
    "variant",
    "implicits",
    "sockets",
    "source",
    "requires",
    "radius",
    "levelreq",
    "has alt variant",
    "has alt variant two",
    "has alt variant three",
    "limited to",
    "upgrade",
}


# --------------------------------------------------------------------------- #
# Game-file side: authoritative name set from uniquestashlayout -> words
# --------------------------------------------------------------------------- #
NULL_KEY = 0xFEFEFEFEFEFEFEFE


def _load_datc64(path: Path):
    """Return (bytes, row_count, row_width, var_base). String/list pointers are
    offsets from var_base (the start of the 8x 0xBB marker)."""
    d = path.read_bytes()
    n = struct.unpack("<I", d[:4])[0]
    sep = d.find(b"\xbb" * 8)
    width = (sep - 4) // n if n else 0
    return d, n, width, sep


def _read_utf16(d: bytes, var_base: int, ptr: int) -> str | None:
    p = var_base + ptr
    if ptr < 8 or p >= len(d):
        return None
    end = p
    while end + 1 < len(d) and d[end : end + 2] != b"\x00\x00":
        end += 2
    try:
        s = d[p:end].decode("utf-16-le")
    except UnicodeDecodeError:
        return None
    return s if s and s.isprintable() else None


def game_file_unique_stash() -> dict[str, str | None]:
    """{unique name: stash category} for every slot in the in-game unique stash.

    Layouts (PoB spec.lua used as offset oracle only; stable 0.5 -> 1.0):
      uniquestashlayout: WordsKey Key@0, UniqueStashTypes Key@32 (row 83 bytes)
      words:             Text String@4                            (row 64 bytes)
      uniquestashtypes:  Name String@28                           (row 53 bytes)
    (Pre-1.0 this read words@20+8 -- the middle of the SpawnWeight_Tags list --
    which produced name fragments and missed ~half the real uniques.)
    """
    wpath = GAME_BALANCE / "words.datc64"
    lpath = GAME_BALANCE / "uniquestashlayout.datc64"
    tpath = GAME_BALANCE / "uniquestashtypes.datc64"
    if not (wpath.exists() and lpath.exists()):
        print(f"[warn] game files missing under {GAME_BALANCE}; skipping cross-check")
        return {}

    dW, nW, wW, vW = _load_datc64(wpath)
    dL, nL, wL, _ = _load_datc64(lpath)
    types: list[str | None] = []
    if tpath.exists():
        dT, nT, wT, vT = _load_datc64(tpath)
        for r in range(nT):
            types.append(_read_utf16(dT, vT, struct.unpack_from("<Q", dT, 4 + r * wT + 28)[0]))

    out: dict[str, str | None] = {}
    for r in range(nL):
        base = 4 + r * wL
        wk = struct.unpack_from("<Q", dL, base)[0]
        tk = struct.unpack_from("<Q", dL, base + 32)[0]
        if wk == NULL_KEY or wk >= nW:
            continue
        name = _read_utf16(dW, vW, struct.unpack_from("<Q", dW, 4 + wk * wW + 4)[0])
        if name:
            out.setdefault(name, types[tk] if tk < len(types) else None)
    return out


def game_file_unique_names() -> set[str]:
    """Names of every unique that has a slot in the in-game unique stash tab."""
    return set(game_file_unique_stash())


# --------------------------------------------------------------------------- #
# PoB oracle side: parse Uniques/*.lua blocks for mod text
# --------------------------------------------------------------------------- #
def parse_pob_block(block: str, slot: str) -> dict | None:
    lines = [ln.rstrip() for ln in block.strip("\n").split("\n")]
    lines = [ln for ln in lines if ln.strip() != ""]
    if len(lines) < 2:
        return None

    name = lines[0].strip()
    base = lines[1].strip()

    league = None
    source = None
    implicits = 0
    sockets = None
    variants: list[str] = []
    mods: list[str] = []

    for ln in lines[2:]:
        stripped = ln.strip()
        key = stripped.split(":", 1)[0].strip().lower() if ":" in stripped else ""
        if key in META_KEYS:
            val = stripped.split(":", 1)[1].strip()
            if key == "league":
                league = val
            elif key == "source":
                source = val
            elif key == "implicits":
                try:
                    implicits = int(val)
                except ValueError:
                    implicits = 0
            elif key == "sockets":
                sockets = val
            elif key == "variant":
                variants.append(val)
            # other meta keys (requires/radius/etc.) are kept out of mods
            continue
        # everything else is a mod line (variant tags kept intact)
        mods.append(stripped)

    grants_skill = None
    for m in mods:
        gm = re.search(r"Grants Skill:\s*(?:Level\s*\([\d\- ]+\)\s*)?(.+)", m)
        if gm:
            grants_skill = gm.group(1).strip()
            break

    return {
        "name": name,
        "base": base,
        "slot": slot,
        "league": league,
        "source": source,
        "implicits": implicits,
        "sockets": sockets,
        "variants": variants,
        "grants_skill": grants_skill,
        "mods": mods,
    }


def parse_pob_uniques() -> list[dict]:
    if not POB_UNIQUES.exists():
        print(f"[error] PoB uniques dir not found: {POB_UNIQUES}")
        print("        Set POB2_CLONE_DIR to your PathOfBuilding-PoE2 clone.")
        return []
    out = []
    for lua in sorted(POB_UNIQUES.glob("*.lua")):
        slot = lua.stem
        txt = lua.read_text(encoding="utf-8")
        for block in re.findall(r"\[\[(.*?)\]\]", txt, re.S):
            rec = parse_pob_block(block, slot)
            if rec and rec["name"] and not rec["name"].startswith("--"):
                out.append(rec)
    return out


# --------------------------------------------------------------------------- #
# Merge + rarity classification
# --------------------------------------------------------------------------- #
def classify_rarity(rec: dict, base_counts: Counter) -> dict:
    """Rarity is emergent in PoE2, not a stored stat. We expose proxies.

    drop_tier:
      "boss"    - Source names a specific boss/encounter (very rare)
      "league"  - restricted to a league mechanic
      "vendor"  - Source is a vendor/quest reward
      "general" - drops from the shared unique pool for its base
    base_competition: how many uniques share this exact base (higher = each
      individual unique is rarer to hit off that base).
    """
    src = (rec.get("source") or "").lower()
    if "drops from unique" in src or "boss" in src:
        tier = "boss"
    elif rec.get("league"):
        tier = "league"
    elif src:
        tier = "vendor"
    else:
        tier = "general"
    return {
        "drop_tier": tier,
        "base_competition": base_counts[rec["base"]],
    }


def _norm(s: str) -> str:
    """Normalize a unique name for cross-source matching (apostrophe-insensitive)."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


# Unique-stash category -> PoB Uniques/*.lua slot stem (the slot vocabulary the
# MCP tools filter on). Unlisted categories are lower-cased as-is.
STASH_TO_SLOT = {"body armour": "body", "charm": "flask", "quarterstaff": "staff"}


# PoB-side misspellings of game-shipped unique names. Game spelling wins; the
# PoB record is merged onto it (reconciliation, never the other way round).
POB_NAME_ALIASES = {
    "byrnabas": "Brynabas",
    "splinteroflorrata": "Splinter of Loratta",
}


def _slot_from_stash(category: str | None) -> str | None:
    if not category:
        return None
    c = category.lower()
    return STASH_TO_SLOT.get(c, c)


def _game_only_record(name: str, category: str | None) -> dict:
    """Roster entry for a unique the game ships but PoB has no block for yet
    (e.g. new 1.0 uniques). No mod text -- the .datc64 tables don't carry it."""
    return {
        "name": name,
        "base": None,
        "slot": _slot_from_stash(category),
        "league": None,
        "source": None,
        "implicits": 0,
        "sockets": None,
        "variants": [],
        "grants_skill": None,
        "mods": [],
        "confirmed_in_game_data": True,
        "stash_category": category,
        "mod_text_source": None,
        "rarity": {"drop_tier": "unknown", "base_competition": 0},
    }


def main() -> int:
    game_stash = game_file_unique_stash()
    print(f"Game-file unique names (stash layout): {len(game_stash)}")

    pob = parse_pob_uniques()
    print(f"PoB oracle unique blocks parsed: {len(pob)}")
    if not pob:
        return 1

    # Roster = game unique stash layout (authoritative: what exists in-game)
    # UNION PoB blocks (oracle: supplies mod text/base/source). Records PoB
    # knows but the stash layout doesn't are kept, flagged unconfirmed;
    # records only the game knows (new-patch uniques PoB hasn't added yet)
    # are kept with empty mods.
    game_by_norm = {_norm(n): (n, cat) for n, cat in game_stash.items()}
    base_counts = Counter(r["base"] for r in pob)

    uniques = []
    for rec in pob:
        rec = dict(rec)
        alias = POB_NAME_ALIASES.get(_norm(rec["name"]))
        if alias and _norm(alias) in game_by_norm:
            rec["pob_name"] = rec["name"]
            rec["name"] = alias
        hit = game_by_norm.get(_norm(rec["name"]))
        rec["confirmed_in_game_data"] = hit is not None
        rec["stash_category"] = hit[1] if hit else None
        rec["mod_text_source"] = "pob2_oracle"
        rec["rarity"] = classify_rarity(rec, base_counts)
        uniques.append(rec)

    pob_norm = {_norm(r["name"]) for r in uniques}
    game_only = sorted(n for k, (n, _) in game_by_norm.items() if k not in pob_norm)
    pob_only = sorted(r["name"] for r in uniques if not r["confirmed_in_game_data"])
    for name in game_only:
        uniques.append(_game_only_record(name, game_stash[name]))

    uniques.sort(key=lambda r: r["name"].lower())
    overlap = len(pob_norm & set(game_by_norm))

    payload = {
        "_meta": {
            "patch_version": "1.0",
            "patch_name": "1.0 Full Release",
            "patch_released": "2026-12-11",
            "source": "roster: uniquestashlayout.datc64->words.datc64 (game) UNION PoB2 Uniques/*.lua; "
            "mod text/base/source: PoB2 clone (oracle, ratified 2026-07-17)",
            "roster_authority": "game unique stash layout + PoB2 oracle",
            "pob_oracle_dir": POB_DIR.name,
            "total": len(uniques),
            "confirmed_in_game_data": sum(1 for u in uniques if u["confirmed_in_game_data"]),
            "with_mod_text": sum(1 for u in uniques if u["mods"]),
            "game_stash_layout_names": len(game_stash),
            "pob_blocks": len(pob),
            "pob_game_overlap": overlap,
            "pob_game_overlap_pct": round(100 * overlap / len(pob_norm), 1) if pob_norm else 0.0,
            "game_only_no_mod_text": game_only,
            "pob_only_unconfirmed": pob_only,
        },
        "uniques": uniques,
    }

    blob = json.dumps(payload, indent=2, ensure_ascii=False)
    for path in (OUT_PATH, WEB_OUT_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(blob, encoding="utf-8")
        print(f"Wrote {len(uniques)} uniques -> {path.relative_to(BASE_DIR)}")
    tiers = Counter(u["rarity"]["drop_tier"] for u in uniques)
    print("drop_tier distribution:", dict(tiers))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
