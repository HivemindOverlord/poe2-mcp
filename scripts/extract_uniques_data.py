#!/usr/bin/env python3
"""Extract PoE2 unique-item data into a canonical JSON, rendered from GAME FILES.

DATA SOURCE POLICY (1.0, 2026-12-12 -- "game files only, external sources lag"):

  Game files are the PRIMARY source for every field they can supply:
    * roster / name        uniquestashlayout.datc64 -> words.datc64
    * stash category/slot  uniquestashlayout -> uniquestashtypes
    * internal id + art    uniquestashlayout -> itemvisualidentity (Id, DDSFile)
    * flavour text         flavourtext.datc64 row whose Id == visual-identity Id
    * lore origin          uniqueorigins.datc64 -> origin.datc64
    * EVERY mod line       mods.datc64 (data/game/mods/mods.json) stat ids +
                           1.0 min/max, rendered to English by the game's own
                           .csd stat descriptions (src/parsers/csd_renderer.py)
    * granted skills       modgrantedskills/characterskilldisplaymods/iteminherentskills
                           -> skillgems -> ... -> activeskills.DisplayName
    * base implicits       base_items.json implicit_mods (baseitemtypes), rendered
                           the same way

  What the client files do NOT contain (investigated 2026-12-12, evidence in
  ``_meta.unique_mod_link_investigation``): the unique -> mod-row membership.
  Unique mods are generic rows (``UniqueIncreasedMana9`` ...) shared across
  uniques; no table, .it/.ot file or naming convention links a unique to its
  mods or to its base type -- that assignment is server-side. So the ONLY
  non-game input is the *membership list*: which mod ids (and which base) a
  unique rolls, taken from the PoB2 oracle's ``src/Export/Uniques/*.lua`` (mod
  IDS, not text). Each record is flagged with ``mod_membership_source``; every
  id must resolve against the 1.0 mods table or it is dropped and reported.
  ``--game-only`` disables that layer entirely (records keep game fields only).

  Uniques PoB Export has no list for get a partial membership from the game's
  own ``Unique*`` rows (``mod_membership_source: "game_unique_mod_rows"``,
  ``mod_membership_complete: false``): a row joins only when it is the single
  row explaining a line seen on every live copy, or its id spells the unique's
  name (see GameRowMatcher). Ambiguous lines are listed per record, never guessed.

  PoB's rendered text (``src/Data/Uniques/*.lua``) is NEVER merged -- it is a
  reconciliation report only (``_meta.pob_reconciliation``).

Outputs: data/game/uniques/uniques.json + web/static/data/uniques.json

Run:  python scripts/extract_uniques_data.py [--game-only]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.parsers import csd_renderer as csdm  # noqa: E402
from src.parsers.csd_renderer import CsdRenderer, clean_markup  # noqa: E402

GAME_BALANCE = BASE_DIR / "data" / "extracted" / "Data" / "balance"
STATDESC_DIR = BASE_DIR / "data" / "extracted" / "data" / "statdescriptions"
MODS_JSON = BASE_DIR / "data" / "game" / "mods" / "mods.json"
BASES_JSON = BASE_DIR / "data" / "game" / "base_items" / "base_items.json"
OUT_PATH = BASE_DIR / "data" / "game" / "uniques" / "uniques.json"
# Tooltip text seen on live 1.0 items (scripts/collect_unique_live_text_v1.py).
LIVE_OBS_PATH = BASE_DIR / "data" / "game" / "uniques" / "live_item_observations.json"
# Second copy consumed by the static GitHub Pages unique-browser
# (web/static/uniques.html). Written from the same payload on every run.
WEB_OUT_PATH = BASE_DIR / "web" / "static" / "data" / "uniques.json"
ITEM_SCOPE = "stat_descriptions"

# PoB2 clone (membership ids + reconciliation oracle). POB2_CLONE_DIR wins.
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
POB_EXPORT_UNIQUES = POB_DIR / "src" / "Export" / "Uniques"
POB_TEXT_UNIQUES = POB_DIR / "src" / "Data" / "Uniques"

NULL_KEY = 0xFEFEFEFEFEFEFEFE

# Evidence summary written into _meta (measured 2026-12-12 on the 1.0 client).
LINK_INVESTIGATION = {
    "verdict": "no client-side unique->mod (or unique->base) link exists; membership is server-side",
    "evidence": [
        "uniquestashlayout columns: Words, ItemVisualIdentity, UniqueStashTypes, sizes, flags,"
        " Renamed/BaseVersion -- no Mods or BaseItemTypes key",
        "the only unique-adjacent tables referencing Mods are uniquechests (league chests) and"
        " incursion2mutateduniquemodsclient",
        "unique mods (generation_type 3) are generic shared rows (UniqueIncreasedMana9 ...)",
        "alignment-agnostic scan of all 1,105 .datc64 for adjacent key pairs of any"
        " PoB-verified unique's mods (9,154 ordered pairs, 8- and 16-byte strides): beyond"
        " small-integer collisions, the only real hit is incursion2mutateduniquemodsclient --"
        " ONE row holding an unlabelled list of 269 'OriginalMods', contiguous per unique for"
        " ~50 mutatable uniques but carrying no unique name, Words key or group boundaries",
        "mod-id name anchors fail validation: 49 uniques have their name inside some mod id,"
        " but 74/84 such ids belong to OTHER uniques (Loreweave/Hatched copies)",
        "mod row order is not grouped per unique: median row span of a unique's mods = 1,800",
        "Metadata/Items/**/*.it|.ot (319 files) contain only base-type templates;"
        " no bundle file is named for a FourUnique* id",
    ],
    "game_side_links_used": [
        "itemvisualidentity.Id (FourUnique*) == flavourtext.Id -> flavour text",
        "uniqueorigins -> origin (lore origin)",
        "modgrantedskills / characterskilldisplaymods -> skillgems -> gemeffects ->"
        " grantedeffects -> activeskills.DisplayName (granted skill names)",
        "iteminherentskills (base-type granted skills, e.g. wand/sceptre spells)",
    ],
}


# --------------------------------------------------------------------------- #
# Minimal .datc64 reader
# --------------------------------------------------------------------------- #
class Dat:
    """Row/column access for one .datc64 table (fixed rows + variable section)."""

    def __init__(self, name: str):
        self.data = (GAME_BALANCE / f"{name}.datc64").read_bytes()
        self.rows = struct.unpack("<I", self.data[:4])[0]
        self.var = self.data.find(b"\xbb" * 8)
        self.width = (self.var - 4) // self.rows if self.rows else 0

    def _at(self, row: int, off: int) -> int:
        return 4 + row * self.width + off

    def u64(self, row: int, off: int) -> int:
        return struct.unpack_from("<Q", self.data, self._at(row, off))[0]

    def byte(self, row: int, off: int) -> int:
        return self.data[self._at(row, off)]

    def key(self, row: int, off: int) -> Optional[int]:
        k = self.u64(row, off)
        return None if k == NULL_KEY or k >= 0xFFFFFFFF else k

    def string(self, row: int, off: int) -> Optional[str]:
        ptr = self.u64(row, off)
        p = self.var + ptr
        if ptr < 8 or p >= len(self.data):
            return None
        end = p
        while end + 1 < len(self.data) and self.data[end : end + 2] != b"\x00\x00":
            end += 2
        try:
            s = self.data[p:end].decode("utf-16-le")
        except UnicodeDecodeError:
            return None
        return s or None


# --------------------------------------------------------------------------- #
# Game-file side: roster, art, flavour text, origin
# --------------------------------------------------------------------------- #
def game_file_unique_stash() -> Dict[str, Dict]:
    """{unique name: game record} for every slot in the in-game unique stash.

    Offsets (PoB spec.lua used as layout oracle only; widths verified on 1.0):
      uniquestashlayout (83 B): Words@0, ItemVisualIdentity@16,
                                UniqueStashTypes@32, IsAlternateArt@82
      words (64 B): Text@4, Text2@48 (second spelling; the live item name for
                    e.g. Byrnabas / Reverie)   uniquestashtypes (53 B): Name@28
      itemvisualidentity: Id@0, DDSFile@8     flavourtext (18 B): Id@0, Text@10
    """
    try:
        lay, words = Dat("uniquestashlayout"), Dat("words")
    except FileNotFoundError:
        print(f"[warn] game files missing under {GAME_BALANCE}")
        return {}
    types = Dat("uniquestashtypes")
    ivi = Dat("itemvisualidentity")
    flav = Dat("flavourtext")
    type_names = [types.string(r, 28) for r in range(types.rows)]
    flavour = {flav.string(r, 0): flav.string(r, 10) for r in range(flav.rows)}

    out: Dict[str, Dict] = {}
    for r in range(lay.rows):
        wk, vk, tk = lay.key(r, 0), lay.key(r, 16), lay.key(r, 32)
        if wk is None or wk >= words.rows:
            continue
        name = words.string(wk, 4)
        if not name or not name.isprintable():
            continue
        alt = lay.byte(r, 82) == 1
        if name in out and (alt or not out[name]["_alt"]):
            continue  # keep the primary-art row
        vis_id = ivi.string(vk, 0) if vk is not None and vk < ivi.rows else None
        text = flavour.get(vis_id) if vis_id else None
        text2 = words.string(wk, 48)
        out[name] = {
            "alt_name": text2 if text2 and text2 != name and text2.isprintable() else None,
            "category": type_names[tk] if tk is not None and tk < len(type_names) else None,
            "internal_id": vis_id,
            "art": ivi.string(vk, 8) if vis_id else None,
            "flavour_text": clean_markup(text).replace("\r", "") if text else None,
            "_alt": alt,
        }
    _attach_origins(out, words)
    return out


def _attach_origins(stash: Dict[str, Dict], words: Dat) -> None:
    """uniqueorigins (Unique Words@0, Origin@16) -> origin.Id@0."""
    try:
        uo, origin = Dat("uniqueorigins"), Dat("origin")
    except FileNotFoundError:
        return
    names = [origin.string(r, 0) for r in range(origin.rows)]
    for r in range(uo.rows):
        wk, ok = uo.key(r, 0), uo.key(r, 16)
        if wk is None or ok is None or ok >= len(names):
            continue
        name = words.string(wk, 4)
        if name in stash:
            stash[name]["origin"] = names[ok]


def game_file_unique_names() -> set:
    """Names of every unique that has a slot in the in-game unique stash tab."""
    return set(game_file_unique_stash())


# --------------------------------------------------------------------------- #
# Game-file side: mod rendering (values + text from 1.0 mods + .csd)
# --------------------------------------------------------------------------- #
def _fmt_range(lo: Dict, hi: Dict, sign: str) -> str:
    """One placeholder as PoB-style roll text: "12", "(10-20)", "-(12-6)", "+(-30-30)"."""
    a = csdm._fmt(lo["v"], lo["fmt"])
    b = csdm._fmt(hi["v"], hi["fmt"])
    if a == b:
        return csdm._fmt(lo["v"], lo["fmt"], sign)
    x, y = sorted((lo, hi), key=lambda v: v["v"])
    if y["v"] < 0:  # both negative: "-(12-6)"
        return f"-({csdm._fmt(-x['v'], x['fmt'])}-{csdm._fmt(-y['v'], y['fmt'])})"
    return (
        f"{'+' if sign == '+' else ''}({csdm._fmt(x['v'], x['fmt'])}-{csdm._fmt(y['v'], y['fmt'])})"
    )


def _fill_variant(variant, lo_raw: List[int], hi_raw: List[int]) -> str:
    """Substitute one csd variant's placeholders with roll ranges (lo..hi)."""
    lv = [{"v": x, "fmt": "d"} for x in lo_raw]
    hv = [{"v": x, "fmt": "d"} for x in hi_raw]
    for key, idx in variant.handlers:
        csdm._apply_handler(lv, key, idx)
        csdm._apply_handler(hv, key, idx)

    def sub_indexed(m: re.Match) -> str:
        i = int(m.group(1))
        if i >= len(lv):
            return m.group(0)
        return _fmt_range(lv[i], hv[i], m.group(2) or "")

    text = re.sub(r"\{(\d)(?::([+\-]?)d)?\}", sub_indexed, variant.text)
    text = re.sub(
        r"\{(?::([+\-]?)d)?\}", lambda m: _fmt_range(lv[0], hv[0], m.group(1) or ""), text
    )
    return text.replace("%%", "%")


def _merge_span(low_line: str, high_line: str) -> str:
    """'20% reduced Charm Charges gained' + '20% increased Charm Charges gained'
    -> '20% reduced to 20% increased Charm Charges gained' (shared tail once)."""
    a, b = low_line.split(), high_line.split()
    tail = 0
    while tail < min(len(a), len(b)) - 1 and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    if not tail:
        return f"{low_line} to {high_line}"
    return f"{' '.join(a[:-tail])} to {' '.join(b[:-tail])} {' '.join(a[-tail:])}"


class ModRenderer:
    """Turns 1.0 mod ids into tooltip lines with roll ranges."""

    def __init__(self) -> None:
        mods = json.loads(MODS_JSON.read_text(encoding="utf-8"))["mods"]
        self.mods = {m["mod_id"]: m for m in mods}
        self.csd = CsdRenderer(STATDESC_DIR)
        self._chain = self.csd._chain(ITEM_SCOPE)  # stat-order lookup (tooltip order)
        self.skill_names = self._skill_names()
        self.granted = self._granted_skills()
        self.inherent = self._inherent_skills()
        self.issues: Counter = Counter()

    @staticmethod
    def _skill_names() -> Dict[int, str]:
        """{skillgems row: display name}: skillgems.GemEffects@140 (List) ->
        gemeffects.GrantedEffect@16 -> grantedeffects.ActiveSkill@80 ->
        activeskills.DisplayName@8 (the name the tooltip shows); falls back to
        the gem's baseitemtypes.Name@32."""
        try:
            gems, ge_list, ge, act, bit = (
                Dat("skillgems"),
                Dat("gemeffects"),
                Dat("grantedeffects"),
                Dat("activeskills"),
                Dat("baseitemtypes"),
            )
        except FileNotFoundError:
            return {}
        out: Dict[int, str] = {}
        for r in range(gems.rows):
            name = None
            count, ptr = gems.u64(r, 140), gems.u64(r, 148)
            if 0 < count < 64:
                eff = struct.unpack_from("<Q", gems.data, gems.var + ptr)[0]
                g = ge_list.key(eff, 16) if eff < ge_list.rows else None
                a = ge.key(g, 80) if g is not None and g < ge.rows else None
                name = act.string(a, 8) if a is not None and a < act.rows else None
            if not name:
                b = gems.key(r, 0)
                name = bit.string(b, 32) if b is not None and b < bit.rows else None
            if name:
                out[r] = name
        return out

    def _granted_skills(self) -> Dict[int, str]:
        """{mod row: skill name} from modgrantedskills (Mod@0, SkillGem@16) and
        characterskilldisplaymods (same layout; base-implicit skills like Spear Throw)."""
        out: Dict[int, str] = {}
        for table in ("modgrantedskills", "characterskilldisplaymods"):
            try:
                t = Dat(table)
            except FileNotFoundError:
                continue
            for r in range(t.rows):
                mod, gem = t.key(r, 0), t.key(r, 16)
                if mod is not None and gem in self.skill_names:
                    out.setdefault(mod, self.skill_names[gem])
        return out

    def _inherent_skills(self) -> Dict[int, List[str]]:
        """{baseitemtypes row: [skill names]} via iteminherentskills
        (BaseItemType@0, Skill List<SkillGems>@16)."""
        try:
            iis = Dat("iteminherentskills")
        except FileNotFoundError:
            return {}
        out: Dict[int, List[str]] = {}
        for r in range(iis.rows):
            base = iis.key(r, 0)
            count, ptr = iis.u64(r, 16), iis.u64(r, 24)
            if base is None or count > 16:
                continue
            gems = [
                struct.unpack_from("<Q", iis.data, iis.var + ptr + 16 * i)[0] for i in range(count)
            ]
            out[base] = [self.skill_names[g] for g in gems if g in self.skill_names]
        return out

    def stat_order(self, mod_id: str) -> Tuple[int, int]:
        mod = self.mods.get(mod_id)
        best = (1, 10**9)
        for s in (mod or {}).get("stats", []):
            sid = s.get("stat_id")
            for depth, sc in enumerate(self._chain):
                bi = sc.index.get(sid) if sid else None
                if bi is not None:
                    best = min(best, (-depth, bi))
                    break
        return best

    def render_range(self, lo: Dict[str, int], hi: Dict[str, int]) -> Tuple[List[str], List[str]]:
        """csd render of a min/max stat pair -> (lines with roll ranges, undescribed).

        Mirrors CsdRenderer.render (same block pick + tooltip order) but formats
        every placeholder as a range. The variant is chosen by the MIN roll (else
        the max), matching how the game/PoB word a ranged line ("(35-50)% reduced").
        """
        picked: Dict[Tuple[int, int], object] = {}
        undescribed: List[str] = []
        for sid in hi:
            if not lo.get(sid) and not hi.get(sid):
                continue
            for depth, sc in enumerate(self._chain):
                bi = sc.index.get(sid)
                if bi is not None:
                    if sc.blocks[bi].variants:
                        picked[(depth, bi)] = sc.blocks[bi]
                    break
            else:
                undescribed.append(sid)
        lines: List[str] = []
        for (_d, _b), block in sorted(picked.items(), key=lambda kv: (-kv[0][0], kv[0][1])):
            lo_raw = [int(lo.get(s, 0)) for s in block.stats]
            hi_raw = [int(hi.get(s, 0)) for s in block.stats]
            v_lo = next((v for v in block.variants if csdm._matches(v, lo_raw)), None)
            v_hi = next((v for v in block.variants if csdm._matches(v, hi_raw)), None)
            variant = v_lo or v_hi
            if variant is None:
                continue
            crosses_zero = any(a < 0 < b or a < 0 == b for a, b in zip(lo_raw, hi_raw))
            if crosses_zero and v_lo is not None and v_hi is not None and v_lo is not v_hi:
                # The roll crosses a wording boundary ("reduced" below 0, "increased"
                # above): one "(-20-20)% reduced" range reads backwards, so name both ends.
                lo_parts = _fill_variant(v_lo, lo_raw, lo_raw).split("\\n")
                hi_parts = _fill_variant(v_hi, hi_raw, hi_raw).split("\\n")
                if len(lo_parts) == len(hi_parts):
                    lines.extend(_merge_span(a, b) for a, b in zip(lo_parts, hi_parts) if a or b)
                    continue
            text = _fill_variant(variant, lo_raw, hi_raw)
            lines.extend(part for part in text.split("\\n") if part)
        return lines, undescribed

    def match_keys(self, mod_id: str) -> set:
        """line_key()s a live item rolling this mod could show: the low and the high
        end rendered as single values (so a range crossing 0 matches both wordings)."""
        mod = self.mods.get(mod_id)
        if mod is None:
            return set()
        keys = set()
        skill = self.granted.get(mod["row_index"])
        if skill:
            keys.add(line_key(f"Grants Skill: {skill}"))
        lo: Dict[str, int] = {}
        hi: Dict[str, int] = {}
        for st in mod["stats"]:
            if st.get("is_empty") or not st.get("stat_id"):
                continue
            lo[st["stat_id"]] = lo.get(st["stat_id"], 0) + st["min_value"]
            hi[st["stat_id"]] = hi.get(st["stat_id"], 0) + st["max_value"]
        for end in (lo, hi):
            body, _ = self.render_range(end, end)
            keys.update(line_key(clean_markup(x)) for x in body if x.strip())
        return keys

    def render(self, mod_id: str) -> List[str]:
        """Lines for one mod id ([] if unknown / display-nothing)."""
        mod = self.mods.get(mod_id)
        if mod is None:
            self.issues["mod_id_not_in_1.0_mods"] += 1
            return []
        lines: List[str] = []
        skill = self.granted.get(mod["row_index"])
        if skill:
            lines.append(f"Grants Skill: {skill}")
        lo: Dict[str, int] = {}
        hi: Dict[str, int] = {}
        for s in mod["stats"]:
            if s.get("is_empty") or not s.get("stat_id"):
                continue
            lo[s["stat_id"]] = lo.get(s["stat_id"], 0) + s["min_value"]
            hi[s["stat_id"]] = hi.get(s["stat_id"], 0) + s["max_value"]
        body, undesc = self.render_range(lo, hi)
        if undesc:
            self.issues["undescribed_stat"] += len(undesc)
        lines += [clean_markup(x).strip() for x in body if x.strip()]
        return lines


_NUM = re.compile(r"[+-]?\(?[+-]?\d+(?:\.\d+)?(?:\s*-\s*[+-]?\d+(?:\.\d+)?)?\)?")


def line_key(line: str) -> str:
    """Roll- and wording-insensitive key for comparing a mod line across sources.

    '(15-25)% reduced Cast Speed' and '18% increased Cast Speed' share a key, as do
    'Grants Skill: Level 20 Radiance' and 'Grants Skill: Radiance'.
    """
    s = re.sub(r"^\[[^\]]*\]\s*", "", line.strip())
    s = re.sub(r"\{[^}]*\}", "", s).lower()
    s = re.sub(r"^grants skill: level \S+ ", "grants skill: ", s)
    s = _NUM.sub("#", s)
    s = re.sub(r"\b(increased|reduced)\b", "inc/red", s)
    s = re.sub(r"\b(more|less)\b", "more/less", s)
    s = re.sub(r"\ban additional\b", "# additional", s)
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- #
# Membership layer: PoB Export mod-id lists (ids + base only, never text)
# --------------------------------------------------------------------------- #
_TAG = re.compile(r"\{(variant|version|group):([\d,]+)\}")
_ANY_TAG = re.compile(r"\{[^}]*\}")
_MOD_ID = re.compile(r"^([A-Za-z0-9_]+)((?:\[[-\d]+,[-\d]+\])*)$")
_SPEC = re.compile(r"^([A-Za-z ]+):\s*(.+)$")
_LEGACY = re.compile(r"\bpre\b|^\d+\.\d+(\.\d+)?$", re.I)


def _current_set(labels: List[str]) -> Optional[set]:
    """1-based indices of the variant/version labels that exist today (None = none).

    A "Current" label wins; else legacy labels ("Pre 0.4.0", "Fire (Pre 0.2.1 )",
    bare "0.3.0") drop out and the rest are current; if more than one survives
    they are live alternative forms (e.g. Darkness Enthroned's slot forms).
    """
    if not labels:
        return None
    low = [v.strip().lower() for v in labels]
    if "current" in low:
        return {low.index("current") + 1}
    cur = {i + 1 for i, v in enumerate(low) if not _LEGACY.search(v)}
    return cur or {len(labels)}


def _line_filter(line: str, axes: Dict[str, Tuple[List[str], Optional[set]]]):
    """-> (keep?, alternative label or None, body without tags)."""
    alt = None
    for kind, idx_s in _TAG.findall(line):
        if kind not in axes:
            continue
        labels, current = axes[kind]
        if current is None:
            continue
        idx = {int(x) for x in idx_s.split(",")}
        if not idx & current:
            return False, None, ""
        if len(current) > 1:
            alt = "/".join(labels[i - 1] for i in sorted(idx & current))
    return True, alt, _ANY_TAG.sub("", line).strip()


def parse_export_block(block: str, slot: str) -> Optional[Dict]:
    """One PoB Export/Uniques block -> {name, base, league, source, implicit_ids,
    explicit_ids, alt_labels, literal_lines}. Mod ids only; no PoB text used."""
    lines = [ln.strip() for ln in block.strip("\n").split("\n") if ln.strip()]
    if len(lines) < 2 or lines[0].startswith("--"):
        return None
    rec = {
        "name": lines[0],
        "base": lines[1],
        "slot": slot,
        "league": None,
        "source": None,
        "sockets": None,
        "variants": [],
        "versions": [],
        "implicit_ids": [],
        "explicit_ids": [],
        "literal_lines": [],
        "alt_labels": {},
        "alt_groups": {},  # variant label -> PoB {group:N}; one is rolled per group
        "base_implicits": True,
        "variant_picks": 1,
    }
    tagged: List[Tuple[str, bool]] = []
    implicit_left = 0
    for ln in lines[2:]:
        spec = _SPEC.match(ln)
        if spec and not _TAG.match(ln):
            key, val = spec.group(1).strip().lower(), spec.group(2).strip()
            if key in ("variant", "version"):
                rec[key + "s"].append(val)
            elif key == "league":
                rec["league"] = val
            elif key == "source":
                rec["source"] = val
            elif key == "sockets":
                rec["sockets"] = val
            elif key == "base implicits":
                rec["base_implicits"] = val.lower() != "false"
            elif key == "has alt variant":
                # PoB "alt variant": the item carries two variants at once.
                rec["variant_picks"] = 2 if val.lower() == "true" else 1
            elif key == "implicits":
                implicit_left = int(val) if val.isdigit() else 0
            continue
        tagged.append((ln, implicit_left > 0))
        if implicit_left > 0:
            implicit_left -= 1

    axes = {
        "variant": (rec["variants"], _current_set(rec["variants"])),
        "version": (rec["versions"], _current_set(rec["versions"])),
    }
    for ln, is_implicit in tagged:
        keep, alt, body = _line_filter(ln, axes)
        if not keep:
            continue  # legacy-variant line
        m = _MOD_ID.match(body)
        if not m:
            rec["literal_lines"].append(body)  # PoB literal text -- not game data, dropped
            continue
        mod_id = m.group(1)
        if alt:
            rec["alt_labels"][mod_id] = alt
            group = next((idx for kind, idx in _TAG.findall(ln) if kind == "group"), None)
            if group:
                rec["alt_groups"][alt] = group
        (rec["implicit_ids"] if is_implicit else rec["explicit_ids"]).append(mod_id)
    return rec


def parse_pob_export() -> List[Dict]:
    if not POB_EXPORT_UNIQUES.exists():
        print(f"[warn] PoB Export uniques dir not found: {POB_EXPORT_UNIQUES}")
        return []
    out = []
    for lua in sorted(POB_EXPORT_UNIQUES.glob("*.lua")):
        for block in re.findall(r"\[\[(.*?)\]\]", lua.read_text(encoding="utf-8"), re.S):
            rec = parse_export_block(block, lua.stem)
            if rec:
                out.append(rec)
    return out


# --------------------------------------------------------------------------- #
# PoB rendered text: reconciliation ONLY (never merged)
# --------------------------------------------------------------------------- #
def parse_pob_text() -> Dict[str, List[str]]:
    """{norm name: current-variant mod lines} from PoB's Data/Uniques text."""
    if not POB_TEXT_UNIQUES.exists():
        return {}
    out: Dict[str, List[str]] = {}
    meta = re.compile(
        r"^(league|variant|implicits|sockets|source|requires|radius|levelreq|limited to|"
        r"has alt variant.*|selected( alt)? variant|version|upgrade|requires level)\b.*",
        re.I,
    )
    for lua in sorted(POB_TEXT_UNIQUES.glob("*.lua")):
        for block in re.findall(r"\[\[(.*?)\]\]", lua.read_text(encoding="utf-8"), re.S):
            lines = [ln.strip() for ln in block.strip().split("\n") if ln.strip()]
            if len(lines) < 2:
                continue
            axes = {}
            for kind in ("variant", "version"):
                labels = [
                    ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith(kind + ":")
                ]
                axes[kind] = (labels, _current_set(labels))
            mods = []
            for ln in lines[2:]:
                keep, _alt, body = _line_filter(ln, axes)
                if keep and body and not meta.match(body):
                    mods.append(body)
            out.setdefault(_norm(lines[0]), []).extend(mods)
    return out


def _cmp_norm(line: str) -> str:
    line = re.sub(r"^\[[^\]]*\] ", "", line)
    line = re.sub(r"Grants Skill: Level \([\d\- ]+\) ", "Grants Skill: ", line)
    line = re.sub(r"\{[^}]*\}", "", line)
    return re.sub(r"\s+", " ", line).strip().lower()


def reconcile(uniques: List[Dict], pob_text: Dict[str, List[str]]) -> Dict:
    compared = matched = lines_total = lines_ok = 0
    mismatches = []
    for u in uniques:
        theirs = pob_text.get(_norm(u.get("pob_name") or u["name"]))
        ours_lines = list(u["mods"]) + [ln for v in u.get("variant_mods") or [] for ln in v["mods"]]
        if theirs is None or not ours_lines:
            continue
        compared += 1
        ours_c = Counter(_cmp_norm(x) for x in ours_lines)
        theirs_c = Counter(_cmp_norm(x) for x in theirs)
        lines_total += sum(theirs_c.values())
        lines_ok += sum((ours_c & theirs_c).values())
        if ours_c == theirs_c:
            matched += 1
        else:
            mismatches.append(
                {
                    "name": u["name"],
                    "only_game": sorted((ours_c - theirs_c).elements()),
                    "only_pob": sorted((theirs_c - ours_c).elements()),
                }
            )
    return {
        "pob_text_dir": f"{POB_DIR.name}/src/Data/Uniques",
        "uniques_compared": compared,
        "uniques_exact_match": matched,
        "unique_match_pct": round(100 * matched / compared, 1) if compared else 0.0,
        "pob_lines_total": lines_total,
        "pob_lines_matched": lines_ok,
        "line_match_pct": round(100 * lines_ok / lines_total, 1) if lines_total else 0.0,
        "note": "PoB text is a reconciliation key only; it is never merged into records",
        "mismatches": mismatches,
    }


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #
def _norm(s: str) -> str:
    """Normalize a unique name for cross-source matching (apostrophe-insensitive)."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


# Unique-stash category -> slot vocabulary the MCP tools filter on.
STASH_TO_SLOT = {"body armour": "body", "charm": "flask", "quarterstaff": "staff"}

# PoB-side spellings of game-shipped unique names. Game spelling wins. (Byrnabas
# is the live name: words.Text2, picked up via live observations below.)
POB_NAME_ALIASES = {
    "splinteroflorrata": "Splinter of Loratta",
}


def _slot_from_stash(category: Optional[str]) -> Optional[str]:
    if not category:
        return None
    c = category.lower()
    return STASH_TO_SLOT.get(c, c)


def classify_rarity(rec: Dict, base_counts: Counter) -> Dict:
    """Rarity is emergent in PoE2, not a stored stat. We expose proxies.

    drop_tier: boss / league / vendor / general (from Source/League), or
      "unknown" when no membership-layer metadata exists.
    base_competition: how many uniques share this exact base.
    """
    if rec.get("mod_membership_source") != "pob2_export_mod_ids":
        # Only the PoB layer carries Source/League; game-row records have neither.
        return {"drop_tier": "unknown", "base_competition": 0}
    src = (rec.get("source") or "").lower()
    if "drops from unique" in src or "boss" in src:
        tier = "boss"
    elif rec.get("league"):
        tier = "league"
    elif src:
        tier = "vendor"
    else:
        tier = "general"
    return {"drop_tier": tier, "base_competition": base_counts[rec["base"]] if rec["base"] else 0}


def _load_bases() -> Dict[str, Dict]:
    bases = json.loads(BASES_JSON.read_text(encoding="utf-8"))["base_items"]
    by_name: Dict[str, Dict] = {}
    for b in bases:
        if b.get("name"):
            by_name.setdefault(b["name"], b)
    return by_name


def _game_record(name: str, g: Dict) -> Dict:
    return {
        "name": name,
        "base": None,
        "slot": _slot_from_stash(g.get("category")),
        "league": None,
        "source": None,
        "implicits": 0,
        "sockets": None,
        "variants": [],
        "grants_skill": None,
        "mods": [],
        "implicit_mods": [],
        "explicit_mods": [],
        "mod_ids": [],
        "confirmed_in_game_data": True,
        "stash_category": g.get("category"),
        "internal_id": g.get("internal_id"),
        "art": g.get("art"),
        "flavour_text": g.get("flavour_text"),
        "origin": g.get("origin"),
        "mod_text_source": None,
        "mod_membership_source": None,
    }


def build_mod_lines(rec: Dict, export: Dict, renderer: ModRenderer, bases: Dict) -> None:
    """Fill base/implicit/explicit lines on rec from the membership layer.

    Data flow: export mod ids (+ base name) -> 1.0 mods rows -> csd render.
    Base implicits come from the 1.0 base row (base_items.json implicit_mods +
    iteminherentskills); a unique that re-lists a base implicit id (often with a
    different roll) replaces the base copy rather than duplicating it.
    """
    base = bases.get(export["base"])
    rec["base"] = export["base"]
    rec["base_in_game_data"] = base is not None
    alt = export["alt_labels"]
    listed = set(export["implicit_ids"]) | set(export["explicit_ids"])
    # Variant lines (The Vertex [Equipment], Sunsplinter [Level: ...]) are kept out
    # of `mods` and grouped per label, so labels never leak into mod text.
    variant_lines: Dict[str, List[str]] = {}

    def lines_for(mid: str) -> List[str]:
        out = renderer.render(mid)
        if mid in alt:
            variant_lines.setdefault(alt[mid], []).extend(out)
            return []
        return out

    impl: List[str] = []
    if base and export["base_implicits"]:
        inherent = renderer.inherent.get(base["row_index"], [])
        if len(inherent) == 1:
            impl.append(f"Grants Skill: {inherent[0]}")
        elif inherent:  # base rolls one of several (e.g. Shrine Sceptre purities)
            impl.append(f"Grants Skill: one of {', '.join(inherent)}")
        for mid in base.get("implicit_mods") or []:
            if mid not in listed:
                impl += lines_for(mid)
    impl += [ln for mid in export["implicit_ids"] for ln in lines_for(mid)]
    expl_ids = sorted(export["explicit_ids"], key=renderer.stat_order)
    expl: List[str] = []
    for mid in expl_ids:
        lines = lines_for(mid)
        if base and mid in (base.get("implicit_mods") or []):
            impl += lines  # unique-specific roll of a base implicit
            continue
        # Granted skills sit with implicits on the tooltip.
        impl += [ln for ln in lines if ln.startswith("Grants Skill:")]
        expl += [ln for ln in lines if not ln.startswith("Grants Skill:")]
    impl = sorted(impl, key=lambda ln: not ln.startswith("Grants Skill:"))
    rec["implicit_mods"], rec["explicit_mods"] = impl, expl
    rec["mods"], rec["implicits"] = impl + expl, len(impl)
    if alt:
        rec["variants"] = sorted(set(alt.values()))
        rec["variant_mods"] = _variant_groups(variant_lines, export)
        rec["variant_rule"] = _variant_rule(rec["variant_mods"], export)
    if export.get("alternate_bases"):
        rec["alternate_bases"] = export["alternate_bases"]
    ids = export["implicit_ids"] + expl_ids
    # Bare words ("Corrupted", "Mirrored") are PoB literal state lines, not mod ids.
    rec["mod_ids"] = [m for m in ids if m in renderer.mods or not m.isalpha()]
    rec["unresolved_mod_ids"] = [m for m in rec["mod_ids"] if m not in renderer.mods]
    rec["pob_literal_lines_dropped"] = export["literal_lines"] + [
        m for m in ids if m.isalpha() and m not in renderer.mods
    ]
    rec["grants_skill"] = next(
        (ln.split(":", 1)[1].strip() for ln in impl if ln.startswith("Grants Skill:")), None
    )
    # Keys a live item of this unique may show (all ids, variants included).
    keys = set()
    if base and export["base_implicits"]:
        for skill in renderer.inherent.get(base["row_index"], []):
            keys.add(line_key(f"Grants Skill: {skill}"))
        for mid in base.get("implicit_mods") or []:
            keys |= renderer.match_keys(mid)
    for mid in export["implicit_ids"] + export["explicit_ids"]:
        keys |= renderer.match_keys(mid)
    rec["_match_keys"] = keys
    # Per fixed explicit mod: (display lines, keys) -- a live item must show one key.
    base_impl = set(base.get("implicit_mods") or []) if base else set()
    rec["_explicit_keysets"] = [
        (renderer.render(mid), renderer.match_keys(mid))
        for mid in expl_ids
        if mid not in alt and mid not in base_impl and renderer.match_keys(mid)
    ]
    rec["league"], rec["source"], rec["sockets"] = (
        export["league"],
        export["source"],
        export["sockets"],
    )
    rec["mod_text_source"] = "game_files" if rec["mods"] or rec.get("variant_mods") else None
    rec["mod_membership_source"] = "pob2_export_mod_ids"


def _variant_group(label: str, export: Dict) -> str:
    """'Max Res: 1 Fire, 2 Cold, 3 Lightning' -> 'Max Res' for two-pick uniques."""
    if export.get("alternate_bases"):
        return "Base"
    groups = export.get("alt_groups") or {}
    if len(set(groups.values())) > 1 and label in groups:
        # Named after what its labels share ("Max Res: ..."), else numbered.
        members = [lab for lab, g in groups.items() if g == groups[label]]
        heads = {lab.split(":", 1)[0].strip() if ":" in lab else "" for lab in members}
        return (
            heads.pop()
            if len(heads) == 1 and "" not in heads
            else "Group " + groups[label].replace(",", " or ")
        )
    if export.get("variant_picks", 1) > 1 and ":" in label:
        return label.split(":", 1)[0].strip()
    return ""


def _variant_groups(variant_lines: Dict[str, List[str]], export: Dict) -> List[Dict]:
    order = {lab: i for i, lab in enumerate(export.get("variants") or [])}
    out = []
    for label in sorted(variant_lines, key=lambda lab: (order.get(lab, 10**6), lab)):
        entry = {"label": label, "mods": variant_lines[label]}
        group = _variant_group(label, export)
        if group:
            entry["group"] = group
        out.append(entry)
    return out


def _variant_rule(groups: List[Dict], export: Dict) -> str:
    if export.get("alternate_bases"):
        return "drops on one of the bases " + ", ".join(export["alternate_bases"])
    # "Group 3 or 4" fits either of two groups and is not a further pick.
    named = sorted({g["group"] for g in groups if g.get("group") and " or " not in g["group"]})
    if (export.get("variant_picks", 1) > 1 or len(named) > 1) and named:
        return "rolls one variant from each group: " + ", ".join(named)
    return "rolls one of these variants"


# Live tooltip lines that are item properties, not unique mods.
_LIVE_IGNORE = re.compile(r"^has # charm slots?$")


def load_live_observations(path: Path = LIVE_OBS_PATH) -> Dict[str, Dict]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("uniques", {})
    except (OSError, json.JSONDecodeError) as e:
        print(f"[warn] live observations unreadable ({e}); staleness check skipped")
        return {}


def _observed_lines(obs: Dict) -> List[Dict]:
    """Distinct observed lines by key: [{text, key, seen}] (first text kept as example)."""
    out: Dict[str, Dict] = {}
    for entry in obs.get("implicit_lines", []) + obs.get("explicit_lines", []):
        key = line_key(entry["text"])
        if _LIVE_IGNORE.match(key):
            continue
        if key in out:
            out[key]["seen"] += entry["seen"]
        else:
            out[key] = {"text": entry["text"], "key": key, "seen": entry["seen"]}
    return list(out.values())


_POOL_NUM = re.compile(r"[+-]?\(?[+-]?\d+(?:\.\d+)?(?:-[+-]?\d+(?:\.\d+)?)?\)?")


class UniqueModIndex:
    """Reverse index: rendered unique-mod text -> mod ids, for describing the mod
    pool of uniques that have no membership list (Prism of Belief, Heart of the Well).

    Each 1.0 ``Unique*`` mod line becomes a regex: numbers/ranges match any number,
    and a bare 0 also matches a name (indexable placeholders such as the skill in
    "+(1-3) to Level of all 0 Skills" render as 0).
    """

    def __init__(self, renderer: "ModRenderer") -> None:
        self.entries: List[Tuple[re.Pattern, str, str]] = []
        issues_before = Counter(renderer.issues)  # index-only renders are not record issues
        for mid, mod in renderer.mods.items():
            if not mid.startswith("Unique") or mod.get("generation_type_name") != "IMPLICIT":
                continue
            for line in renderer.render(mid):
                if line.startswith("Grants Skill:"):
                    continue
                self.entries.append((self._pattern(line), mid, line))
        renderer.issues = issues_before

    @staticmethod
    def _pattern(line: str) -> re.Pattern:
        parts, pos = [], 0
        for m in _POOL_NUM.finditer(line):
            parts.append(re.escape(line[pos : m.start()]))
            tok = m.group(0)
            parts.append(r"(?:[+-]?[\d.]+|[A-Z][\w' -]*?)" if tok == "0" else r"[+-]?[\d.]+")
            pos = m.end()
        parts.append(re.escape(line[pos:]))
        body = "".join(parts)
        body = re.sub(r"(increased|reduced)", "(?:increased|reduced)", body)
        return re.compile("^" + body + "$", re.I)

    def match(self, text: str) -> List[Tuple[str, str]]:
        return [(mid, line) for pat, mid, line in self.entries if pat.match(text)]


_RANGE_TOK = re.compile(r"(-)?\((-?[\d.]+)-(-?[\d.]+)\)|(?<![\w.])(-?[\d.]+)(?![\w.])")
# Indexable placeholder (skill/name stat) that renders as a bare 0 before a word.
_PLACEHOLDER_0 = re.compile(r"(?<= )0(?= [A-Z])")


def _line_ranges(line: str) -> List[Tuple[float, float]]:
    """Numeric (lo, hi) spans of a rendered line, by magnitude; placeholders skipped."""
    out = []
    for m in _RANGE_TOK.finditer(_PLACEHOLDER_0.sub("", line)):
        try:
            if m.group(2) is not None:
                a, b = abs(float(m.group(2))), abs(float(m.group(3)))
            else:
                a = b = abs(float(m.group(4)))
        except ValueError:
            continue
        out.append((min(a, b), max(a, b)))
    return out


def _range_holds(line: str, observed_text: str) -> bool:
    """Does the game line's roll range (and increased/reduced wording) cover the
    observed tooltip line? '(30-40)% reduced X' does not cover '6% increased X'."""
    for word in ("increased", "reduced", "more", "less"):
        if (word in line.split()) != (word in observed_text.split()):
            return False
    spans = _line_ranges(line)
    vals = [v for v, _ in _line_ranges(observed_text)]
    if len(spans) != len(vals):
        return False
    return all(lo - 1e-9 <= v <= hi + 1e-9 for (lo, hi), v in zip(spans, vals))


def _name_tokens(unique_name: str) -> List[str]:
    return [w for w in re.findall(r"[a-z]+", unique_name.lower()) if len(w) >= 4]


def describe_mod_pool(
    observed: List[Dict], index: Optional[UniqueModIndex], unique_name: str = ""
) -> List[Dict]:
    """Group live lines of a membership-less unique by the game mod they match.

    -> [{text (game render), mod_ids, observed_examples, seen, range_matches}] plus
    unmatched lines as {text: observed, mod_ids: [], ...}. Families of equal text
    collapse. Text matching ignores numbers, so many unrelated Unique* mods match a
    line; candidates are ranked by (mod id names this unique, e.g. UniqueHeart* for
    Heart of the Well) then (roll range covers the observed value). When no
    candidate's range covers the value, ``text`` is the observed line, not a
    misleading game range.
    """
    if index is None:
        return []
    tokens = _name_tokens(unique_name)
    groups: Dict[str, Dict] = {}
    for o in observed:
        hits = index.match(o["text"])
        ranked = sorted(
            hits,
            key=lambda h: (
                -sum(t in h[0].lower() for t in tokens),
                not _range_holds(h[1], o["text"]),
                h[0],
            ),
        )
        holds = bool(ranked) and _range_holds(ranked[0][1], o["text"])
        if holds:
            key = _PLACEHOLDER_0.sub("<name>", ranked[0][1])
        else:
            key = o["text"]
        ids: List[str] = []
        for mid, _ in ranked:
            if mid not in ids:
                ids.append(mid)
        g = groups.setdefault(
            key,
            {
                "text": key,
                "mod_ids": ids[:6],
                "range_matches": holds,
                "observed_examples": [],
                "seen": 0,
            },
        )
        g["seen"] += o["seen"]
        if len(g["observed_examples"]) < 3:
            g["observed_examples"].append(o["text"])
    return sorted(groups.values(), key=lambda g: (-g["seen"], g["text"]))


# --------------------------------------------------------------------------- #
# Game-row membership layer: Unique* mod rows for uniques PoB Export lacks
# --------------------------------------------------------------------------- #
GAME_ROWS_SOURCE = "game_unique_mod_rows"
# Mod-id families that are random pools or alternate outcomes, never a fixed
# membership: 0 of their ~900 rows sit on any PoB-export membership list (measured
# 2026-12-16). Domhan* are boss-themed rows (UniqueDomhanViper* is Napuatzi, not
# Viper's Pledge), Loreweave* copy other uniques' mods, Heart* is Heart of the
# Well's random pool, MutatedVaal* are corruption outcomes, (Token)Passage* are
# the random Abyss-lord rolls (two live Grip of Kulemak copies share none of them). They still count as
# candidates (so a line they also explain stays ambiguous); they are never assigned.
POOL_MOD_FAMILIES = (
    "UniqueDomhan",
    "UniqueMutatedVaal",
    "UniqueLoreweave",
    "UniqueHeartPrefix",
    "UniqueHeartSuffix",
    "UniqueMap",
    "PassageUnique",
    "TokenOfPassage",
)


def _is_unique_row(mod_id: str) -> bool:
    """Unique mod rows: 'Unique*' ids plus the few '*Unique' ones (GhostflameOnHitUnique)."""
    return "Unique" in mod_id


def _camel_words(mod_id: str) -> List[str]:
    return [w.lower() for w in re.findall(r"[A-Z][a-z]*|[a-z]+|\d+", mod_id)]


def _name_words(unique_name: str) -> List[str]:
    """ "Winter's Bite" -> ['winters', 'bite'] (mod ids drop the apostrophe, keep the s);
    a leading 'The' is dropped (ids say 'Leviathan', not 'TheLeviathan')."""
    words = re.findall(r"[a-z0-9]+", unique_name.lower().replace("'", ""))
    return words[1:] if len(words) > 1 and words[0] == "the" else words


def name_anchored(mod_id: str, unique_name: str) -> bool:
    """Does the id spell the whole unique name on CamelCase word boundaries?

    'UniqueWintersBiteFreezeDuration1' names Winter's Bite; 'UniqueAkoSomething'
    does not name Ako's Answer, and 'ako' inside another word never matches.
    """
    want = _name_words(unique_name)
    if len("".join(want)) < 6:
        return False
    words = _camel_words(mod_id)
    return any(words[i : i + len(want)] == want for i in range(len(words) - len(want) + 1))


class GameRowMatcher:
    """Assigns ``Unique*`` mod rows to uniques that have no membership list.

    Two kinds of evidence, both strict (never a guess between candidates):
      * live_text: a tooltip line seen on live items of THIS unique is rendered,
        with a roll range that covers the observed value, by exactly ONE unique
        mod row in the whole 1.0 table (pool rows included as candidates). Rows can
        be shared between uniques (20 of 2,017 are), so claimed rows stay candidates.
      * name_anchored: the row id spells the unique's full name. On uniques with a
        PoB membership this is right 10/11 times; the miss is a granted-skill row
        named after a skill (UniqueGrantsRequiemSkill is The Last Lament's), so an
        anchored granted-skill row also needs live_text.
    """

    def __init__(self, renderer: "ModRenderer", claimed: Dict[str, List[str]]) -> None:
        self.renderer = renderer
        self.claimed = claimed  # mod id -> uniques whose membership lists it
        issues_before = Counter(renderer.issues)  # index-only renders are not record issues
        self.lines: Dict[str, List[str]] = {}
        self.entries: List[Tuple[re.Pattern, str, str]] = []
        self.skill_rows: Dict[str, List[str]] = {}
        for mid, mod in renderer.mods.items():
            if not _is_unique_row(mid):
                continue
            skill = renderer.granted.get(mod["row_index"])
            if skill:
                self.skill_rows.setdefault(skill.lower(), []).append(mid)
            lines = renderer.render(mid)
            self.lines[mid] = lines
            for line in lines:
                if not line.startswith("Grants Skill:"):
                    self.entries.append((UniqueModIndex._pattern(line), mid, line))
        renderer.issues = issues_before

    @staticmethod
    def assignable(mod_id: str) -> bool:
        return not mod_id.startswith(POOL_MOD_FAMILIES)

    def candidates(self, text: str) -> List[str]:
        """Every unique row that renders this observed line with a covering range."""
        if text.lower().startswith("grants skill:"):
            skill = re.sub(r"^grants skill:\s*(level \S+ )?", "", text.lower()).strip()
            return sorted(set(self.skill_rows.get(skill, [])))
        return sorted(
            {mid for pat, mid, line in self.entries if pat.match(text) and _range_holds(line, text)}
        )

    def coverage(self, mod_id: str, observed: List[Dict]) -> int:
        """Copies a row explains: max over its rendered lines of the summed ``seen``
        of observed lines that line renders (Prism of Belief's one row explains
        every '+N to Level of all <skill> Skills' line, whatever the skill)."""
        best = 0
        skill = self.renderer.granted.get(self.renderer.mods[mod_id]["row_index"])
        if skill:
            best = sum(o["seen"] for o in observed if mod_id in o["candidates"] and o["skill"])
        for line in self.lines.get(mod_id, []):
            if line.startswith("Grants Skill:"):
                continue
            pat = UniqueModIndex._pattern(line)
            best = max(
                best,
                sum(
                    o["seen"]
                    for o in observed
                    if pat.match(o["text"]) and _range_holds(line, o["text"])
                ),
            )
        return best

    def match(
        self, name: str, obs: Dict, all_names: List[str], skip_keys: set
    ) -> Tuple[Dict[str, List[str]], List[Dict], List[str]]:
        """-> ({mod id: [evidence]}, unresolved [{text, seen, candidates}], held-back ids).

        A fixed mod is on every copy: a row is kept only if it explains as many live
        copies as were observed (implicit-only rows: corrupted copies excluded, the
        collector drops their implicits). Random-roll lines fail this.
        """
        implicit_keys = {line_key(e["text"]) for e in obs.get("implicit_lines", [])}
        observed = [o for o in _observed_lines(obs) if o["key"] not in skip_keys]
        for o in observed:
            o["candidates"] = self.candidates(o["text"])
            o["skill"] = o["text"].lower().startswith("grants skill:")
            o["implicit"] = o["key"] in implicit_keys
        copies = obs.get("observations", 0)
        found: Dict[str, List[str]] = {}
        held: List[str] = []
        for o in observed:
            if len(o["candidates"]) == 1 and self.assignable(o["candidates"][0]):
                found.setdefault(o["candidates"][0], []).append("live_text")
        for mid in self.lines:
            if not name_anchored(mid, name) or not self.assignable(mid):
                continue
            if mid in self.claimed or any(name_anchored(mid, n) for n in all_names if n != name):
                continue  # the id names (or is listed on) another unique
            if self.names_a_mechanic(mid, name) and "live_text" not in found.get(mid, []):
                held.append(mid)  # a skill/buff named like the unique (Requiem, Leviathan Scale)
                continue
            found.setdefault(mid, []).append("name_anchored")
        for mid in list(found):
            if not copies:
                continue
            lines = [o for o in observed if mid in o["candidates"]]
            only_implicit = bool(lines) and all(o["implicit"] for o in lines)
            need = copies - (obs.get("corrupted_observations", 0) if only_implicit else 0)
            if self.coverage(mid, observed) < need:
                del found[mid]  # not on every copy: a random roll, not membership
                held.append(mid)
        # A line an assigned row explains is resolved (Prism of Belief's +2 rolls fit
        # Bonus1 and Bonus2; the +3 rolls only fit Bonus1).
        unresolved = [
            {"text": o["text"], "seen": o["seen"], "candidates": o["candidates"][:6]}
            for o in observed
            if not any(m in o["candidates"] for m in found)
        ]
        return found, unresolved, sorted(set(held))

    def names_a_mechanic(self, mod_id: str, unique_name: str) -> bool:
        """Granted-skill row, or the name shows up in the row's own text: the id is
        named after a skill or buff, which may share the unique's name."""
        if self.renderer.granted.get(self.renderer.mods[mod_id]["row_index"]):
            return True
        words = _name_words(unique_name)
        return any(
            all(w.rstrip("s") in line.lower().replace("'", "") for w in words)
            for line in self.lines.get(mod_id, [])
        )


def fill_from_game_rows(
    uniques: List[Dict],
    live: Dict[str, Dict],
    renderer: "ModRenderer",
    bases: Dict[str, Dict],
) -> Dict:
    """Give membership-less uniques the Unique* rows the game data pins on them.

    Data flow: live tooltip lines + unique names -> GameRowMatcher -> mod ids ->
    build_mod_lines (same .csd renderer as the PoB-id layer). Records stay flagged
    ``mod_membership_complete: false``: lines no single row explains are listed in
    ``mod_membership_unresolved``, never guessed. Returns the _meta summary.
    """
    claimed: Dict[str, List[str]] = {}
    for u in uniques:
        for mid in u.get("mod_ids", []):
            claimed.setdefault(mid, []).append(u["name"])
    matcher = GameRowMatcher(renderer, claimed)
    names = [u["name"] for u in uniques]
    filled, partial_only, unresolved_by_name, held_by_name = [], [], {}, {}
    for rec in uniques:
        if rec["mods"] or rec.get("variant_mods"):
            continue
        obs = live.get(rec["name"]) or {}
        base_name = rec.get("base") or obs.get("base")
        base = bases.get(base_name) if base_name else None
        skip = set()
        if base:
            for mid in base.get("implicit_mods") or []:
                skip |= renderer.match_keys(mid)
        found, unresolved, held = matcher.match(rec["name"], obs, names, skip)
        if held:
            held_by_name[rec["name"]] = held
        if unresolved:
            unresolved_by_name[rec["name"]] = unresolved
        if not found:
            continue
        ids = sorted(found)
        export = {
            "base": base_name,
            "base_implicits": True,
            "implicit_ids": [],
            "explicit_ids": ids,
            "alt_labels": {},
            "literal_lines": [],
            "league": None,
            "source": None,
            "sockets": None,
        }
        build_mod_lines(rec, export, renderer, bases)
        for key in ("mods", "implicit_mods", "explicit_mods"):
            # An indexable placeholder (Prism of Belief's skill) renders as a bare 0.
            rec[key] = [_PLACEHOLDER_0.sub("<name>", ln) for ln in rec[key]]
        if base_name and not rec.get("base_source") and obs.get("base") == base_name:
            rec["base_source"] = "live_item_observation"
        rec["mod_membership_source"] = GAME_ROWS_SOURCE
        rec["mod_membership_complete"] = False
        rec["mod_membership_evidence"] = {mid: sorted(set(found[mid])) for mid in ids}
        rec["mod_membership_unresolved"] = unresolved
        filled.append(rec["name"])
        if unresolved:
            partial_only.append(rec["name"])
    return {
        "method": "a Unique* mod row joins a unique only when (a) it is the ONLY row in "
        "the 1.0 mods table whose rendered text and roll range explain a line seen on "
        "live items of that unique, or (b) its id spells the unique's full name (and is "
        "not listed on another unique; granted-skill rows also need (a)). Pool families "
        f"{', '.join(POOL_MOD_FAMILIES)} are candidates but never assigned.",
        "filled": sorted(filled),
        "filled_with_unresolved_lines": sorted(partial_only),
        "rows_held_back": dict(sorted(held_by_name.items())),
        "unresolved_lines": {
            n: [p["text"] for p in v] for n, v in sorted(unresolved_by_name.items())
        },
        "note": "membership from game rows is partial: lines no single row explains "
        "(generic stats, pool mods) stay listed per record, never guessed",
    }


def apply_live_check(
    rec: Dict, obs: Optional[Dict], pool_index: Optional[UniqueModIndex] = None
) -> None:
    """Compare a record with tooltip text seen on live 1.0 items.

    Sets rec["live_check"] = {observations, status, ...} and rec["possibly_stale"].
    status: consistent | possibly_stale | no_membership (no mod list to compare).
    Bases: a record without a base takes the observed one (base_source records it);
    Runemastered/Runeforged prefixes seen live are listed, not used as the base.
    """
    keysets = rec.pop("_explicit_keysets", [])
    ours = rec.pop("_match_keys", set())
    if not obs:
        return
    observed = _observed_lines(obs)
    check: Dict = {"observations": obs.get("observations", 0)}
    if obs.get("base_prefixes"):
        rec["observed_base_prefixes"] = sorted(obs["base_prefixes"])
    if not rec.get("base") and obs.get("base"):
        rec["base"] = obs["base"]
        rec["base_source"] = "live_item_observation"
    if not rec["mods"] and not rec.get("variant_mods"):
        check["status"] = "no_membership"
        check["observed_lines"] = [{"text": o["text"], "seen": o["seen"]} for o in observed]
        pool = describe_mod_pool(observed, pool_index, rec.get("name", ""))
        if pool:
            # Lines seen live, matched to 1.0 game mods where possible. Not membership:
            # the client does not say which of these a unique rolls, or how many.
            rec["observed_mod_pool"] = pool
        rec["live_check"] = check
        rec["possibly_stale"] = False
        return
    if rec.get("mod_membership_source") == GAME_ROWS_SOURCE:
        # Built FROM these live lines: re-checking them against itself proves nothing.
        # What is left is the partial-membership gap, kept as a pool hint.
        check["status"] = "partial_membership"
        rest = {p["text"] for p in rec.get("mod_membership_unresolved", [])}
        pool = describe_mod_pool(
            [o for o in observed if o["text"] in rest], pool_index, rec.get("name", "")
        )
        if pool:
            rec["observed_mod_pool"] = pool
        rec["live_check"] = check
        rec["possibly_stale"] = False
        return
    seen_keys = {o["key"] for o in observed}
    live_only = [o for o in observed if o["key"] not in ours]
    not_seen = [ln for lines, keys in keysets if not keys & seen_keys for ln in lines]
    base_differs = bool(obs.get("base") and rec.get("base") and obs["base"] != rec["base"])
    stale = bool(live_only or not_seen or base_differs)
    check["status"] = "possibly_stale" if stale else "consistent"
    if live_only:
        check["live_only_lines"] = [{"text": o["text"], "seen": o["seen"]} for o in live_only]
    if not_seen:
        check["not_seen_on_live_items"] = not_seen
    if base_differs:
        check["observed_base"] = obs["base"]
    rec["live_check"] = check
    rec["possibly_stale"] = stale


def _merge_alternate_base(first: Dict, other: Dict) -> None:
    """Same unique shipped on several bases (Grand Spectrum: Ruby/Emerald/Sapphire):
    fold into one record whose lines are labelled by base."""
    if not first.get("alternate_bases"):
        first["alternate_bases"] = [first["base"]]
        for mid in first["implicit_ids"] + first["explicit_ids"]:
            first["alt_labels"].setdefault(mid, first["base"])
    first["alternate_bases"].append(other["base"])
    for mid in other["implicit_ids"] + other["explicit_ids"]:
        other["alt_labels"].setdefault(mid, other["base"])
    first["implicit_ids"] += other["implicit_ids"]
    first["explicit_ids"] += other["explicit_ids"]
    first["alt_labels"].update(other["alt_labels"])
    first["literal_lines"] += other["literal_lines"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--game-only",
        action="store_true",
        help="skip the PoB mod-id membership layer (records keep game-file fields only)",
    )
    ap.add_argument(
        "--extracted",
        type=Path,
        default=None,
        help="extraction root holding Data/balance and Data/statdescriptions "
        "(default: data/extracted)",
    )
    ap.add_argument(
        "--live-observations",
        type=Path,
        default=LIVE_OBS_PATH,
        help="live item text (scripts/collect_unique_live_text_v1.py) for staleness flags",
    )
    args = ap.parse_args()
    if args.extracted:
        global GAME_BALANCE, STATDESC_DIR
        GAME_BALANCE = args.extracted / "Data" / "balance"
        STATDESC_DIR = args.extracted / "Data" / "statdescriptions"
    live = load_live_observations(args.live_observations)
    print(f"Live unique observations: {len(live)} uniques")

    game = game_file_unique_stash()
    print(f"Game-file unique names (stash layout): {len(game)}")
    if not game:
        return 1
    renderer = ModRenderer()
    bases = _load_bases()

    export = [] if args.game_only else parse_pob_export()
    print(
        f"PoB Export membership blocks: {len(export)}" + (" (disabled)" if args.game_only else "")
    )
    exp_by_norm: Dict[str, Dict] = {}
    for e in export:
        alias = POB_NAME_ALIASES.get(_norm(e["name"]))
        key = _norm(alias) if alias else _norm(e["name"])
        if key in exp_by_norm:
            _merge_alternate_base(exp_by_norm[key], e)
        else:
            exp_by_norm[key] = e

    uniques = []
    for name, g in game.items():
        alt_name = g.get("alt_name")
        if (
            alt_name
            and name not in live
            and (
                alt_name in live
                or (_norm(alt_name) in exp_by_norm and _norm(name) not in exp_by_norm)
            )
        ):
            # words.Text2 is the name live items carry (Byrnabas, Reverie, Eshtera's
            # Path); where no live item was seen, follow the membership layer's spelling.
            name, alt_name = alt_name, name
        rec = _game_record(name, g)
        if alt_name:
            rec["alternate_names"] = [alt_name]
        e = exp_by_norm.pop(_norm(name), None) or (
            exp_by_norm.pop(_norm(alt_name), None) if alt_name else None
        )
        if e:
            if e["name"] != name:
                rec["pob_name"] = e["name"]
            build_mod_lines(rec, e, renderer, bases)
        uniques.append(rec)
    # Membership-layer uniques with no stash slot (e.g. alt forms) -- kept, flagged.
    for e in exp_by_norm.values():
        rec = _game_record(e["name"], {})
        rec["confirmed_in_game_data"] = False
        rec["slot"] = e["slot"]
        build_mod_lines(rec, e, renderer, bases)
        uniques.append(rec)

    game_rows = fill_from_game_rows(uniques, live, renderer, bases)
    print(
        f"Game-row membership: {len(game_rows['filled'])} uniques filled "
        f"({len(game_rows['filled_with_unresolved_lines'])} with unresolved lines)"
    )
    pool_index = UniqueModIndex(renderer) if live else None
    for u in uniques:
        apply_live_check(u, live.get(u["name"]), pool_index)
    base_counts = Counter(u["base"] for u in uniques if u["base"])
    for u in uniques:
        u["rarity"] = classify_rarity(u, base_counts)
    uniques.sort(key=lambda r: r["name"].lower())

    pob_text = {} if args.game_only else parse_pob_text()
    recon = reconcile(uniques, pob_text)
    with_mods = [u for u in uniques if u["mods"] or u.get("variant_mods")]
    live_checked = [u for u in uniques if u.get("live_check")]
    payload = {
        "_meta": {
            "patch_version": "1.0",
            "patch_name": "1.0 Full Release",
            "patch_released": "2026-12-11",
            "source": "game files: roster/stash/art/flavour/origin from .datc64; every mod line "
            "rendered from 1.0 mods.datc64 values via stat_descriptions.csd. Membership "
            "(which mod ids + base a unique has) from PoB2 Export mod-id lists -- the client "
            "does not ship it (see unique_mod_link_investigation); uniques with no list get a "
            "partial one from Unique* rows the game data pins on them (game_unique_mod_rows).",
            "mod_text_source": "game_files",
            "membership_source": None if args.game_only else f"{POB_DIR.name}/src/Export/Uniques",
            "unique_mod_link_investigation": LINK_INVESTIGATION,
            "total": len(uniques),
            "confirmed_in_game_data": sum(1 for u in uniques if u["confirmed_in_game_data"]),
            "with_mod_text": len(with_mods),
            "membership_sources": dict(
                Counter(u["mod_membership_source"] or "none" for u in uniques)
            ),
            "game_unique_mod_rows": game_rows,
            "with_flavour_text": sum(1 for u in uniques if u.get("flavour_text")),
            "no_mod_text": sorted(
                u["name"] for u in uniques if not u["mods"] and not u.get("variant_mods")
            ),
            "live_check": {
                "source": "data/game/uniques/live_item_observations.json "
                "(scripts/collect_unique_live_text_v1.py)",
                "uniques_checked": len(live_checked),
                "consistent": sorted(
                    u["name"] for u in live_checked if u["live_check"]["status"] == "consistent"
                ),
                "possibly_stale": sorted(u["name"] for u in uniques if u.get("possibly_stale")),
                "no_membership_observed": sorted(
                    u["name"] for u in live_checked if u["live_check"]["status"] == "no_membership"
                ),
                "note": "live items are a check on the PoB-export membership layer; observed "
                "text is never merged into mods",
            },
            "unconfirmed_in_game_data": sorted(
                u["name"] for u in uniques if not u["confirmed_in_game_data"]
            ),
            "unresolved_mod_ids": sorted(
                {m for u in uniques for m in u.get("unresolved_mod_ids", [])}
            ),
            "pob_literal_lines_dropped": sum(
                len(u.get("pob_literal_lines_dropped", [])) for u in uniques
            ),
            "render_issues": dict(renderer.issues),
            "pob_reconciliation": recon,
        },
        "uniques": uniques,
    }

    blob = json.dumps(payload, indent=2, ensure_ascii=False)
    for path in (OUT_PATH, WEB_OUT_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(blob, encoding="utf-8")
        print(f"Wrote {len(uniques)} uniques -> {path.relative_to(BASE_DIR)}")
    print(
        f"with mod text: {len(with_mods)}  no mod text: {len(uniques) - len(with_mods)}  "
        f"flavour: {payload['_meta']['with_flavour_text']}"
    )
    print(
        f"PoB reconciliation: {recon['uniques_exact_match']}/{recon['uniques_compared']} uniques "
        f"({recon['unique_match_pct']}%), lines {recon['line_match_pct']}%"
    )
    print("render issues:", dict(renderer.issues))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
