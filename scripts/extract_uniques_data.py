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
      words (64 B): Text@4      uniquestashtypes (53 B): Name@28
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
        out[name] = {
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
            variant = next((v for v in block.variants if csdm._matches(v, lo_raw)), None) or next(
                (v for v in block.variants if csdm._matches(v, hi_raw)), None
            )
            if variant is None:
                continue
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
            text = text.replace("%%", "%")
            lines.extend(part for part in text.split("\\n") if part)
        return lines, undescribed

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
        "base_implicits": True,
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
        if theirs is None or not u["mods"]:
            continue
        compared += 1
        ours_c = Counter(_cmp_norm(x) for x in u["mods"])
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

# PoB-side misspellings of game-shipped unique names. Game spelling wins.
POB_NAME_ALIASES = {
    "byrnabas": "Brynabas",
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
    if not rec.get("mod_membership_source"):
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

    def lines_for(mid: str) -> List[str]:
        out = renderer.render(mid)
        return [f"[{alt[mid]}] {ln}" for ln in out] if mid in alt else out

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
    rec["league"], rec["source"], rec["sockets"] = (
        export["league"],
        export["source"],
        export["sockets"],
    )
    rec["mod_text_source"] = "game_files" if rec["mods"] else None
    rec["mod_membership_source"] = "pob2_export_mod_ids"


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
    args = ap.parse_args()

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
        rec = _game_record(name, g)
        e = exp_by_norm.pop(_norm(name), None)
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

    base_counts = Counter(u["base"] for u in uniques if u["base"])
    for u in uniques:
        u["rarity"] = classify_rarity(u, base_counts)
    uniques.sort(key=lambda r: r["name"].lower())

    pob_text = {} if args.game_only else parse_pob_text()
    recon = reconcile(uniques, pob_text)
    with_mods = [u for u in uniques if u["mods"]]
    payload = {
        "_meta": {
            "patch_version": "1.0",
            "patch_name": "1.0 Full Release",
            "patch_released": "2026-12-11",
            "source": "game files: roster/stash/art/flavour/origin from .datc64; every mod line "
            "rendered from 1.0 mods.datc64 values via stat_descriptions.csd. Membership "
            "(which mod ids + base a unique has) from PoB2 Export mod-id lists -- the client "
            "does not ship it (see unique_mod_link_investigation).",
            "mod_text_source": "game_files",
            "membership_source": None if args.game_only else f"{POB_DIR.name}/src/Export/Uniques",
            "unique_mod_link_investigation": LINK_INVESTIGATION,
            "total": len(uniques),
            "confirmed_in_game_data": sum(1 for u in uniques if u["confirmed_in_game_data"]),
            "with_mod_text": len(with_mods),
            "with_flavour_text": sum(1 for u in uniques if u.get("flavour_text")),
            "no_mod_text": sorted(u["name"] for u in uniques if not u["mods"]),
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
