"""
Best item upgrade for one gear slot, measured in a running Path of Building.

For the build open in PoB (or given XML) this swaps candidate items into one
slot (or the tree's jewel sockets), reloads, and reads PoB's own DPS/EHP for
the main skill. Six modes:

  unique                 every unique PoB knows for the slot's item class
                         (current variant, every range at its maximum roll)
  rare_ceiling           strong rare on the slot's own base: greedy fill, then swaps, of
                         3 prefixes + 3 suffixes from the affixes the base can
                         roll (best tier <= item level 86, maximum roll)
  reroll_keep_specials   re-roll only the plain affixes of the slot's rare, keep its
                         {fractured}/{desecrated}/{crafted} mods and fill up to 3
                         prefixes + 3 suffixes with them counted in
  jewel_ceiling          every rare jewel socketed in the passive tree re-rolled
                         to 2 prefixes + 2 suffixes (ModJewel.lua), one jewel at
                         a time, each kept only if it beats the jewel it replaces
                         (the slot argument is not used)
  runes                  every rune / soul core / idol that fits the slot's item
                         class (ModRunes.lua), one socket at a time; runes that
                         change what the item may legally hold are locked
  corruption             every corruption implicit the slot's (uncorrupted) base
                         can roll (ModCorrupted.lua), added as one more implicit

``runes`` and ``corruption`` also take slot "all": the per-slot search runs over
every gear slot that holds an item (each slot measured against the unchanged
build), then every subset of the improving slots' best changes is measured
together (at most the top COMBINE_CAP slots by single-slot gain) and the best
valid subset is verified with one more reload.

Every candidate must pass the validity rules (same as the tree/support sweeps),
always measured against the build as it was when the search started, never
against a state reached by earlier changes in the same search (the jewel and
rune modes change the build step by step; the floor must not drift):
  * TotalEHP >= 90% of the starting build
  * attribute shortfall (Req - attribute) no worse than the starting build's
  * Spirit the enabled buffs lack no worse than the starting build's
  * sustain: life+mana spent per second beyond recovery <= start * 1.10 + 25,
    and ManaRegenRecovery >= min(0, starting regen)

Data flow:
    PoB install Data/ (Uniques/*.lua, ModItem.lua, ModJewel.lua, ModRunes.lua,
    ModCorrupted.lua, Bases/*.lua) --PoBItemData--> candidate item texts
    --with_item() / with_item_id()--> edited build XML
    --SkillMeasurer.measure() (load, re-find main skill, get_output)--> outputs
    --reject_reason()/violation()--> ranked candidates --format_gear_report()--> markdown

Game data comes from the user's own PoB install (src/pob/headless.resolve_runtime),
never vendored here. Ported from the 2026-12 build-sweep prototypes
(gear_uniques_v1, rare_craft_v1, rare_keep_v1, optimize_real_v1,
jewel_craft_v1, rune_sweep_v1, corrupt_sweep_v1; the slot "all" sweep follows
corrupt_sweep_v1's per-slot-then-subsets search).
"""

from __future__ import annotations

import itertools
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

try:
    from ..calculator.level_limits import affix_level_cap
    from ..calculator.v2_spell_db import trigger_note
    from ..pob import assumed_ailments, lost_sources
    from ..pob.attribution import (
        TOTEM_NOTE,
        LiveMeasurer,
        config_of,
        main_skill_info,
        minion_note,
        per_second,
        show_skill,
    )
    from ..pob.importer import QUEST_REWARD_CONFIG
    from ..pob.open_build import KeptBuild
    from .unique_variants import variant_choices
except ImportError:  # pragma: no cover - direct execution fallback
    from src.calculator.level_limits import affix_level_cap  # type: ignore
    from src.calculator.v2_spell_db import trigger_note  # type: ignore
    from src.optimizer.unique_variants import variant_choices  # type: ignore
    from src.pob import assumed_ailments, lost_sources  # type: ignore
    from src.pob.attribution import (  # type: ignore
        TOTEM_NOTE,
        LiveMeasurer,
        config_of,
        main_skill_info,
        minion_note,
        per_second,
        show_skill,
    )
    from src.pob.importer import QUEST_REWARD_CONFIG  # type: ignore
    from src.pob.open_build import KeptBuild  # type: ignore

logger = logging.getLogger(__name__)

MODES = (
    "unique",
    "rare_ceiling",
    "reroll_keep_specials",
    "jewel_ceiling",
    "runes",
    "corruption",
)
SLOTLESS_MODES = ("jewel_ceiling",)  # work on the tree's jewel sockets, not a gear slot
ALL_SLOTS = "all"  # slot value for the every-slot sweep
SWEEP_MODES = ("runes", "corruption")  # modes that accept ALL_SLOTS
COMBINE_CAP = 6  # most improving slots combined (2**6 - 1 = 63 subsets)
GEAR_SLOTS = (
    "Weapon 1",
    "Weapon 2",
    "Weapon 1 Swap",
    "Weapon 2 Swap",
    "Helmet",
    "Body Armour",
    "Gloves",
    "Boots",
    "Amulet",
    "Ring 1",
    "Ring 2",
    "Ring 3",
    "Belt",
)
# Unique file for a slot when the current base is not in PoB's base list.
SLOT_UNIQUE_FILES = {
    "Helmet": "helmet",
    "Body Armour": "body",
    "Gloves": "gloves",
    "Boots": "boots",
    "Amulet": "amulet",
    "Ring 1": "ring",
    "Ring 2": "ring",
    "Ring 3": "ring",
    "Belt": "belt",
}
# Item classes that share a hand: a wand user may take a sceptre, a focus user a shield.
UNIQUE_FAMILIES = {
    "wand": ("wand", "sceptre"),
    "sceptre": ("sceptre", "wand"),
    "focus": ("focus", "shield"),
    "shield": ("shield", "focus"),
}

ILVL = 86
SCREEN_DPS, SCREEN_EHP = 25, 8  # rare_ceiling: candidates kept per affix type after the screen
REROLL_SCREEN = 30  # reroll_keep_specials: candidates kept after the screen
SWAP_POOL = 10  # affixes per type tried in place of each chosen one after the greedy fill
JEWEL_SCREEN = 20  # jewel_ceiling: affixes kept after the single-affix screen
JEWEL_PREFIXES = JEWEL_SUFFIXES = 2
# A step in the jewel/rune modes must beat the current state by this factor (PoB noise).
MIN_GAIN = 1.0005
HELD_REPAIRS = 2  # rare modes: rule-breaking affixes for which a second, repairing swap is tried
HELD_SHOWN = 3  # rare modes: rule-breaking affixes named in the report
AFFIX_TYPES = ("Prefix", "Suffix")
MAX_CONSECUTIVE_ERRORS = 5

ATTRS = ("Str", "Dex", "Int")
OUTPUT_KEYS = (
    ["CombinedDPS", "TotalEHP", "Life", "EnergyShield"]
    + list(ATTRS)
    + [f"Req{a}" for a in ATTRS]
    + [
        "LifePerSecondCost",
        "LifeRegenRecovery",
        "LifeLeechGainRate",
        "LifeOnHitRate",
        "ManaPerSecondCost",
        "ManaRegenRecovery",
        "ManaLeechGainRate",
        "ManaOnHitRate",
    ]
    # Only read by per_second(), to undo PoB's damage-per-hit display.
    + [
        "TotalDPS",
        "TotalDotDPS",
        "AverageDamage",
        "ImpaleDPS",
        "Speed",
        "CullingDPS",
        "ReservationDpsMultiplier",
        "SpiritUnreserved",
    ]
)
PER_HIT_NOTE = (
    "PoB shows this skill's damage per hit and leaves damage over time out. The DPS here "
    "is per second: PoB's hit damage times its use rate, plus damage over time."
)
SPECIAL_PREFIXES = ("{fractured}", "{desecrated}", "{crafted}")
_LEVEL_LINE = re.compile(r"(?:Requires:? Level|LevelReq:) (\d+)")
_UNIQUE_SKIP = ("League:", "Source:", "Requires ", "LevelReq", "Base Type Id:")
# Not "Grants Skill: ..." or "Left ring slot: ...": those are mods, and PoB ignores the implicit
# count when a mod comes before it.
_UNIQUE_HEADER = re.compile(r"(?!Grants Skill|Left ring slot|Right ring slot)[A-Z][A-Za-z ]+: ")
_IMPLICIT = "{implicit}"  # our own mark, removed again by parse_uniques()
_RANGE = re.compile(r"\(-?[\d.]+--?[\d.]+\)")
_MOD_LINE = re.compile(
    r'\s*\["[^"]+"\] = \{ type = "(\w+)", affix = "[^"]*", (.*?), statOrder = .*?'
    r'level = (\d+), group = "([^"]+)", weightKey = \{ ([^}]*) \}, weightVal = \{ ([^}]*) \}'
)
_MOD_TYPE_LINE = re.compile(
    r'\s*\["[^"]+"\] = \{ type = "(Prefix|Suffix)", affix = "[^"]*", (.*?), statOrder'
)
# Time-Lost jewel mods: PoB stores the plain stat and adds who gets it from nodeType
# (Modules/Data.lua, 76a451c47).
_NODE_TYPE = re.compile(r"\bnodeType = (\d)")
RADIUS_GRANTS = {
    "1": "Small Passive Skills in Radius also grant ",
    "2": "Notable Passive Skills in Radius also grant ",
}
_LUA_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_STRUCTURAL_RUNE = re.compile(r"additional (Crafted )?Modifier|Modifiers? allowed")
_RUNE_ENTRY = re.compile(r'^\t\["([^"]+)"\] = \{(.*?)^\t\},', re.M | re.S)
_RUNE_KEY = re.compile(r'^\t\t\["([^"]+)"\] = \{', re.M)


# Listed candidates measured again without the ailments that the PoB settings assume.
AILMENT_CHECKS = 5


ALL_JEWELS = "All jewels"


class GearSearchError(RuntimeError):
    """The search cannot run (bad slot/mode, empty slot, no PoB data); the message says why."""


class MeasureFailure(GearSearchError):
    """Too many PoB measurements failed in a row (the bridge is likely gone): the whole
    search stops, including an all-slots sweep that otherwise skips a failing slot."""


# ---------------------------------------------------------------------------
# PoB data files (pure parsing)
# ---------------------------------------------------------------------------


def parse_uniques(text: str) -> List[Dict[str, Any]]:
    """PoB Data/Uniques/<class>.lua -> [{name, variant, base, header, implicits, explicits}].

    Only the current version of a unique is returned, once per variant a player
    can own. The ``Implicits: N`` count covers the lines of every variant, so the
    implicits are marked before the variants are resolved.
    """
    out = []
    for block in re.findall(r"\[\[\r?\n(.*?)\]\]", text, re.S):
        raw = _mark_implicits([line.strip() for line in block.strip().splitlines() if line.strip()])
        for variant, lines in variant_choices(raw) if len(raw) > 1 else []:
            unique: Dict[str, Any] = {"name": lines[0], "variant": variant, "base": lines[1]}
            unique.update({"header": [], "implicits": [], "explicits": [], "level": 0})
            for line in lines[2:]:
                implicit = line.startswith(_IMPLICIT)
                line = line[len(_IMPLICIT) :] if implicit else line
                level = _LEVEL_LINE.match(line)
                if level:
                    unique["level"] = int(level.group(1))
                if line.startswith(_UNIQUE_SKIP):
                    continue
                if _UNIQUE_HEADER.match(line):
                    unique["header"].append(line)
                elif line:
                    unique["implicits" if implicit else "explicits"].append(line)
            out.append(unique)
    return out


def _mark_implicits(raw: List[str]) -> List[str]:
    """The lines without "Implicits: N", with the N lines after it marked."""
    at = next((i for i, line in enumerate(raw) if line.startswith("Implicits:")), None)
    if at is None:
        return raw
    end = at + 1 + int(raw[at].split(":")[1])
    return raw[:at] + [_IMPLICIT + line for line in raw[at + 1 : end]] + raw[end:]


def parse_bases(text: str) -> Dict[str, Dict[str, Any]]:
    """PoB Data/Bases/<class>.lua -> {base name: {type, subType, tags, weapon, armour}}.

    ``weapon`` / ``armour`` say whether the base has a weapon or armour stat block
    (PoB's ``base.weapon`` / ``base.armour``), which decides its rune category.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for chunk in text.split("itemBases[")[1:]:
        name = re.search(r'\bname = "((?:[^"\\]|\\.)*)"', chunk)
        if not name:
            continue
        typ = re.search(r'\btype = "([^"]*)"', chunk)
        sub = re.search(r'\bsubType = "([^"]*)"', chunk)
        tags = re.search(r"\btags = \{([^}]*)\}", chunk)
        limit = re.search(r"\bsocketLimit = (\d+)", chunk)
        level = re.search(r"\breq = \{[^}]*\blevel = (\d+)", chunk)
        out.setdefault(
            name.group(1),
            {
                "type": typ.group(1) if typ else "",
                "subType": sub.group(1) if sub else "",
                "tags": set(re.findall(r"(\w+) = true", tags.group(1))) if tags else set(),
                "weapon": bool(re.search(r"^\s*weapon = \{", chunk, re.M)),
                "armour": bool(re.search(r"^\s*armour = \{", chunk, re.M)),
                "socket_limit": int(limit.group(1)) if limit else None,
                "level": int(level.group(1)) if level else 0,
            },
        )
    return out


def character_level(xml_text: str) -> int:
    """The build's character level; 100 (no limit) when it has none."""
    try:
        build = ET.fromstring(xml_text).find("Build")
    except ET.ParseError:  # only PoB has to understand the build
        return 100
    level = (build.get("level") or "") if build is not None else ""
    return int(level) if level.isdigit() and int(level) > 0 else 100


def parse_affix_pool(
    mod_text: str, tags: Set[str], ilvl: int = ILVL, types: Iterable[str] = AFFIX_TYPES
) -> Dict[str, Dict[str, Any]]:
    """Mod*.lua -> group -> best tier {type, lines, level, group} the base can roll at ``ilvl``.

    ``types`` picks the mod types read: prefixes/suffixes (ModItem.lua, ModJewel.lua)
    or ("Corrupted",) for ModCorrupted.lua.
    PoB's weight rule: the first weightKey the base has decides the weight; 0 = cannot roll.
    """
    wanted = set(types)
    best: Dict[str, Dict[str, Any]] = {}
    for line in mod_text.splitlines():
        m = _MOD_LINE.match(line)
        if not m or m.group(1) not in wanted:
            continue
        typ, strings, level, group = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        keys = re.findall(r'"([^"]+)"', m.group(5))
        vals = [int(v) for v in re.findall(r"-?\d+", m.group(6))]
        weight = next((v for k, v in zip(keys, vals) if k in tags), 0)
        if weight <= 0 or level > ilvl:
            continue
        if group not in best or level > best[group]["level"]:
            node = _NODE_TYPE.search(line)
            grant = RADIUS_GRANTS.get(node.group(1), "") if node else ""
            best[group] = {
                "type": typ,
                "lines": [grant + s for s in _LUA_STRING.findall(strings)],
                "level": level,
                "group": group,
            }
    return best


def mod_shape(line: str) -> str:
    """A mod line with its tags and numbers blanked, for matching item text to ModItem.lua."""
    line = re.sub(r"^(\{[^}]*\})+", "", line)
    line = _RANGE.sub("#", line)
    return re.sub(r"-?\d+(\.\d+)?", "#", line).strip()


def parse_affix_shapes(*mod_texts: str) -> List[Tuple[frozenset, str]]:
    """Mod*.lua files -> every (line shapes of one affix, "Prefix"/"Suffix"), once each."""
    found: Dict[Tuple[frozenset, str], None] = {}
    for text in mod_texts:
        for line in text.splitlines():
            m = _MOD_TYPE_LINE.match(line)
            if m:
                shapes = frozenset(mod_shape(s) for s in _LUA_STRING.findall(m.group(2)))
                found.setdefault((shapes, m.group(1)))
    return list(found)


def open_affixes(
    kept: List[str], affixes: List[Tuple[frozenset, str]], limit: int = 3
) -> Tuple[int, int, int]:
    """(prefixes, suffixes, affixes in total) a rare can still hold besides ``kept`` lines.

    Lines with the same special mark that together form one hybrid affix count once. A line
    that is unknown, or is a prefix on one item and a suffix on another, only counts
    against the total.
    """
    by_mark: Dict[str, List[str]] = {}
    for line in kept:
        mark = "".join(re.findall(r"\{(?:fractured|desecrated|crafted)\}", line))
        by_mark.setdefault(mark, []).append(mod_shape(line))
    used = {"Prefix": 0, "Suffix": 0}
    total = 0
    for shapes in by_mark.values():
        left = list(shapes)
        while left:
            fits = [
                (group, typ)
                for group, typ in affixes
                if left[0] in group and all(s in left for s in group)
            ]
            size = max((len(group) for group, _ in fits), default=0)
            types = {typ for group, typ in fits if len(group) == size}
            group = next((g for g, _ in fits if len(g) == size), frozenset(left[:1]))
            for shape in group:
                left.remove(shape)
            total += 1
            if len(types) == 1:
                used[types.pop()] += 1
    return (
        max(0, limit - used["Prefix"]),
        max(0, limit - used["Suffix"]),
        max(0, 2 * limit - total),
    )


def parse_runes(text: str) -> Dict[str, Dict[str, Any]]:
    """ModRunes.lua -> rune name -> {keys, unique_ok, corrupted_ok, limit, structural}.

    ``keys`` are the item categories the rune has a mod for ("helmet", "caster"...),
    ``limit`` is its "Limited to: N" (None when unlimited), and ``structural`` marks a
    rune whose text changes what the item may legally hold (crafted/affix allowances).
    """
    out: Dict[str, Dict[str, Any]] = {}
    for name, body in _RUNE_ENTRY.findall(text):
        limits = [int(v) for v in re.findall(r"\blimit = (\d+)", body)]
        levels = [int(v) for v in re.findall(r"\blevelReq = (\d+)", body)]
        out[name] = {
            "keys": set(_RUNE_KEY.findall(body)),
            "unique_ok": "canSocketInUniqueItems = true" in body,
            "corrupted_ok": "canSocketInCorruptedSanctified = true" in body,
            "limit": min(limits) if limits else None,
            "level": max(levels, default=0),
            "structural": bool(_STRUCTURAL_RUNE.search(body)),
        }
    return out


def socket_augment_types(info: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """(broad, specific) rune categories of a base, per PoB Classes/Item.lua
    ItemClass:GetSocketedAugmentTypes (PathOfBuilding-PoE2 76a451c47). PoB applies
    a rune's mods for exactly these two keys of its ModRunes.lua entry."""
    sub = (info.get("subType") or "").lower()
    typ = (info.get("type") or "").lower()
    tags = info.get("tags") or set()
    broad: Optional[str] = None
    if info.get("weapon"):
        broad = "weapon"
    elif info.get("armour"):
        broad = "armour"
    elif tags & {"wand", "staff", "sceptre"}:
        broad = "caster"
    shields = {
        "armour": "tower shield",
        "evasion": "buckler",
        "armour/evasion": "targe",
        "armour/energy shield": "crest shield",
    }
    if sub == "warstaff":
        specific = "quarterstaff"
    elif typ == "shield" and sub in shields:
        specific = shields[sub]
    else:
        specific = typ
    return broad, specific


@dataclass
class PoBItemData:
    """Lazy reader for the item data files of an installed PoB (its Data/ folder)."""

    data_dir: Path
    character_level: int = 100  # nothing this character cannot wear yet is proposed
    _bases: Optional[Dict[str, Dict[str, Any]]] = field(default=None, repr=False)
    _mod_text: Optional[str] = field(default=None, repr=False)
    _uniques: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict, repr=False)
    _mod_files: Dict[str, str] = field(default_factory=dict, repr=False)
    _runes: Optional[Dict[str, Dict[str, Any]]] = field(default=None, repr=False)
    _shapes: Optional[List[Tuple[frozenset, str]]] = field(default=None, repr=False)

    @classmethod
    def from_install(cls, pob_path: Optional[Path] = None) -> "PoBItemData":
        """Data/ of the PoB install the repo locates (POB_PATH or auto-detect)."""
        try:
            from ..pob import headless, installer
        except ImportError:  # pragma: no cover
            from src.pob import headless, installer  # type: ignore
        try:
            tree_dir = headless.resolve_runtime(pob_path).tree_dir
        except headless.HeadlessError as e:
            # A source checkout without the native runtime still has the Lua data.
            found = Path(pob_path) if pob_path else installer.find_pob_installation()
            layout = installer._pob_layout(Path(found)) if found else None
            if found is None or layout is None:
                raise GearSearchError(str(e)) from e
            install = Path(found)
            tree_dir = install if layout == "root" else install / "src"
        data_dir = tree_dir / "Data"
        if not (data_dir / "ModItem.lua").is_file():
            raise GearSearchError(f"PoB item data not found in {data_dir}")
        return cls(data_dir)

    def _read(self, rel: str) -> str:
        return (self.data_dir / rel).read_text(encoding="utf-8")

    @property
    def bases(self) -> Dict[str, Dict[str, Any]]:
        """Base name -> {type, tags, file}; ``file`` is the Bases/<file>.lua stem."""
        if self._bases is None:
            self._bases = {}
            for path in sorted((self.data_dir / "Bases").glob("*.lua")):
                for name, info in parse_bases(path.read_text(encoding="utf-8")).items():
                    self._bases.setdefault(name, {**info, "file": path.stem})
        return self._bases

    @property
    def mod_text(self) -> str:
        if self._mod_text is None:
            self._mod_text = self._read("ModItem.lua")
        return self._mod_text

    def affix_shapes(self) -> List[Tuple[frozenset, str]]:
        """Affixes of ModItem.lua plus the desecrated ones of ModVeiled.lua (if present)."""
        if self._shapes is None:
            veiled = self.data_dir / "ModVeiled.lua"
            extra = veiled.read_text(encoding="utf-8") if veiled.is_file() else ""
            self._shapes = parse_affix_shapes(self.mod_text, extra)
        return self._shapes

    def uniques(self, file_stem: str) -> List[Dict[str, Any]]:
        if file_stem not in self._uniques:
            path = self.data_dir / "Uniques" / f"{file_stem}.lua"
            self._uniques[file_stem] = (
                parse_uniques(path.read_text(encoding="utf-8")) if path.is_file() else []
            )
        return self._uniques[file_stem]

    def mod_file(self, name: str) -> str:
        """Text of Data/<name> (ModJewel.lua, ModCorrupted.lua, ModRunes.lua...)."""
        if name == "ModItem.lua":
            return self.mod_text
        if name not in self._mod_files:
            path = self.data_dir / name
            if not path.is_file():
                raise GearSearchError(f"PoB data file {name} not found in {self.data_dir}")
            self._mod_files[name] = path.read_text(encoding="utf-8")
        return self._mod_files[name]

    def runes(self) -> Dict[str, Dict[str, Any]]:
        if self._runes is None:
            self._runes = parse_runes(self.mod_file("ModRunes.lua"))
        return self._runes

    def affix_pool(
        self,
        base: str,
        ilvl: int = ILVL,
        mod_file: str = "ModItem.lua",
        types: Iterable[str] = AFFIX_TYPES,
    ) -> Dict[str, Dict[str, Any]]:
        info = self.bases.get(base)
        if info is None:
            raise GearSearchError(f"Base '{base}' is not in PoB's base item list")
        if tuple(types) == tuple(AFFIX_TYPES):  # a corruption does not raise the requirement
            ilvl = affix_level_cap(self.character_level, ilvl)
        return parse_affix_pool(self.mod_file(mod_file), info["tags"], ilvl, types)

    def too_high(self, unique: Dict[str, Any]) -> str:
        """Why the character cannot wear this unique yet, or ""."""
        base = self.bases.get(unique["base"]) or {}
        needed = max(unique.get("level") or 0, base.get("level") or 0)
        return f"needs level {needed}" if needed > self.character_level else ""


# ---------------------------------------------------------------------------
# Item text
# ---------------------------------------------------------------------------


def ranged(line: str) -> str:
    """Mark a line with a numeric range so PoB rolls it at the maximum."""
    return ("{range:1}" + line) if _RANGE.search(line) else line


@dataclass
class ItemParts:
    rarity: str
    name: str
    base: str
    head: List[str]  # Quality / Sockets / Rune lines (kept on a re-craft)
    implicits: List[str]  # includes {enchant}{rune} lines
    explicits: List[str]  # without Corrupted / Mirrored


def split_item(text: str, known_bases: Optional[Iterable[str]] = None) -> Optional[ItemParts]:
    """PoB item text -> parts; None for an empty or unreadable item."""
    lines = [line.strip() for line in (text or "").strip().splitlines() if line.strip()]
    if len(lines) < 2 or not lines[0].startswith("Rarity:"):
        return None
    rarity = lines[0].split(":", 1)[1].strip().upper()
    name = lines[1]
    if rarity in ("RARE", "UNIQUE") and len(lines) > 2:
        base = lines[2]
    else:  # normal/magic: the base is inside the name line
        matches = [b for b in (known_bases or ()) if b and b in name]
        base = max(matches, key=len) if matches else name
    head = [line for line in lines if line.startswith(("Quality:", "Sockets:", "Rune:"))]
    idx = next((k for k, line in enumerate(lines) if line.startswith("Implicits:")), None)
    implicits: List[str] = []
    explicits: List[str] = []
    if idx is not None:
        try:
            n = int(lines[idx].split(":")[1])
        except ValueError:
            n = 0
        implicits = lines[idx + 1 : idx + 1 + n]
        explicits = [
            line for line in lines[idx + 1 + n :] if not line.startswith(("Corrupted", "Mirrored"))
        ]
    return ItemParts(rarity, name, base, head, implicits, explicits)


def socketables(
    old_text: str,
    limit: Optional[int] = None,
    allowed: Optional[Callable[[str], bool]] = None,
) -> Tuple[List[str], List[str]]:
    """Sockets/Rune header lines and {enchant} implicit lines a replacement item can have.

    The same runes and anointment can be put on a new item; the old item's corruption
    implicit (an {enchant} line that is neither) cannot. ``limit`` is the most sockets the
    new item can have, ``allowed`` says whether a rune may go into it (else: empty socket).
    """
    lines = [line.strip() for line in (old_text or "").splitlines()]
    head = [line for line in lines if line.startswith(("Sockets:", "Rune:"))]
    enchants = [
        line
        for line in lines
        if line.startswith("{enchant}")
        and ("{rune}" in line or re.sub(r"\{[^}]*\}", "", line).startswith("Allocates "))
    ]
    old = item_runes(old_text)
    new = [r if allowed is None or r == "None" or allowed(r) else "None" for r in old]
    if limit is not None:
        new = new[:limit]
    if new != old:
        # PoB rebuilds the rune mod lines from the names, so the old lines can go.
        head = ["Sockets: " + " ".join("S" * len(new))] + [f"Rune: {r}" for r in new]
        enchants = [line for line in enchants if "{rune}" not in line]
    return head, enchants


def unique_item_text(
    unique: Dict[str, Any],
    old_text: str = "",
    ilvl: int = ILVL,
    limit: Optional[int] = None,
    allowed: Optional[Callable[[str], bool]] = None,
) -> str:
    """Item text PoB's parser accepts: ranges at max roll, the slot's runes carried over.

    A unique that states its own sockets keeps exactly those.
    """
    own = next((h for h in unique["header"] if h.startswith("Sockets:")), None)
    if own is not None:
        limit = own.count("S", len("Sockets:"))
    head, enchants = socketables(old_text, limit, allowed)
    if own is not None:
        head = [own] + [line for line in head if line.startswith("Rune:")]
    lines = ["Rarity: UNIQUE", unique["name"], unique["base"], f"Item Level: {ilvl}", "Quality: 20"]
    lines += [h for h in unique["header"] if not h.startswith("Sockets:")] + head
    lines.append(f"Implicits: {len(enchants) + len(unique['implicits'])}")
    lines += enchants + [ranged(line) for line in unique["implicits"] + unique["explicits"]]
    return "\n" + "\n".join(lines) + "\n"


def rare_item_text(
    base: str,
    head: List[str],
    implicits: List[str],
    affixes: List[Dict[str, Any]],
    *,
    title: str = "Crafted Ceiling",
    kept: Iterable[str] = (),
    ilvl: int = ILVL,
) -> str:
    """A rare on ``base`` with its implicits, special lines kept, and the chosen affixes at max roll."""
    lines = ["Rarity: RARE", title, base, f"Item Level: {ilvl}"] + list(head)
    lines += [f"Implicits: {len(implicits)}"] + list(implicits) + list(kept)
    for affix in affixes:
        lines += [ranged(line) for line in affix["lines"]]
    return "\n" + "\n".join(lines) + "\n"


def item_runes(text: str) -> List[str]:
    """Names on the item's "Rune:" lines, in socket order ("None" = empty socket)."""
    return [
        line.strip()[5:].strip()
        for line in (text or "").splitlines()
        if line.strip().startswith("Rune:")
    ]


def set_runes(text: str, runes: List[str]) -> str:
    """Item text with its "Rune:" lines renamed in order. PoB rebuilds the rune mod
    lines from these names on load, so nothing else in the text has to change."""
    out, k = [], 0
    for line in (text or "").strip("\n").splitlines():
        if line.strip().startswith("Rune:") and k < len(runes):
            out.append(f"Rune: {runes[k]}")
            k += 1
        else:
            out.append(line)
    return "\n" + "\n".join(out) + "\n"


def is_corrupted(text: str) -> bool:
    """True for a Corrupted (or Mirrored) item: no further Vaal orb or rune change applies."""
    return any(line.strip() in ("Corrupted", "Mirrored") for line in (text or "").splitlines())


def corrupted_item_text(text: str, lines: List[str]) -> str:
    """The item with ``lines`` added as extra implicits (max roll) and a Corrupted line."""
    rows = [line.strip() for line in (text or "").strip().splitlines()]
    i = next((k for k, line in enumerate(rows) if line.startswith("Implicits:")), None)
    if i is None:
        raise GearSearchError("The item text has no 'Implicits:' line to add a corruption to")
    try:
        n = int(rows[i].split(":")[1])
    except ValueError:
        n = 0
    rows[i] = f"Implicits: {n + len(lines)}"
    rows[i + 1 + n : i + 1 + n] = [ranged(line) for line in lines]
    return "\n" + "\n".join(rows + ["Corrupted"]) + "\n"


# ---------------------------------------------------------------------------
# Build XML
# ---------------------------------------------------------------------------


def _slot_and_items(root: ET.Element, slot: str) -> Tuple[Optional[ET.Element], ET.Element]:
    items = root.find("Items")
    if items is None:
        raise GearSearchError("Build XML has no <Items> section")
    sets = items.findall("ItemSet")
    if not sets:
        return None, items
    try:
        active = sets[int(items.get("activeItemSet") or 1) - 1]
    except (ValueError, IndexError):
        active = sets[0]
    return next((s for s in active.findall("Slot") if s.get("name") == slot), None), items


def slot_item_text(xml_text: str, slot: str) -> str:
    """Item text in ``slot`` of the active item set ("" when the slot is empty)."""
    s, items = _slot_and_items(ET.fromstring(xml_text), slot)
    if s is None or s.get("itemId") in (None, "0"):
        return ""
    item = next((i for i in items.findall("Item") if i.get("id") == s.get("itemId")), None)
    return (item.text or "") if item is not None else ""


def _set_item_text(item: ET.Element, text: str) -> None:
    """Replace an <Item>'s text together with the old item's <ModRange> tags.

    PoB saves the roll of line N as <ModRange id="N" range="0.5"/> and applies it after
    reading the text (Classes/ItemsTab.lua Load), so a tag left behind overrides the new
    line's own {range:1} and a maximum roll is measured as an average one.
    """
    for tag in item.findall("ModRange"):
        item.remove(tag)
    item.text = text


def with_item(xml_text: str, slot: str, text: str) -> str:
    """Build XML with ``slot``'s item text replaced ("" when the slot is empty)."""
    root = ET.fromstring(xml_text)
    s, items = _slot_and_items(root, slot)
    if s is None or s.get("itemId") in (None, "0"):
        return ""
    item = next((i for i in items.findall("Item") if i.get("id") == s.get("itemId")), None)
    if item is None:
        return ""
    _set_item_text(item, text)
    return ET.tostring(root, encoding="unicode")


def with_item_id(xml_text: str, item_id: str, text: str) -> str:
    """Build XML with item ``item_id``'s text replaced (tree jewels have no gear slot)."""
    root = ET.fromstring(xml_text)
    items = root.find("Items")
    if items is None:
        raise GearSearchError("Build XML has no <Items> section")
    for item in items.findall("Item"):
        if item.get("id") == item_id:
            _set_item_text(item, text)
    return ET.tostring(root, encoding="unicode")


def weapon_set_note(xml_text: str, slot: str) -> str:
    """A hint when ``slot`` belongs to the weapon set PoB is not using ("" otherwise)."""
    m = re.match(r"^(Weapon [12])( Swap)?$", slot)
    if not m:
        return ""
    root = ET.fromstring(xml_text)
    items = root.find("Items")
    if items is None or items.get("weaponSet") not in ("1", "2"):
        return ""
    active = " Swap" if items.get("weaponSet") == "2" else ""
    if active == (m.group(2) or ""):
        return ""
    return (
        f"PoB uses weapon set {items.get('weaponSet')} for this build, so {slot} may not affect "
        f"the main skill. Search '{m.group(1)}{active}' for the weapon in use."
    )


def tree_jewels(xml_text: str) -> List[Tuple[str, str, str]]:
    """[(item id, tree node id, item text)] of every item socketed in the active passive spec."""
    root = ET.fromstring(xml_text)
    items_el = root.find("Items")
    tree = root.find("Tree")
    if items_el is None or tree is None:
        return []
    specs = tree.findall("Spec")
    if not specs:
        return []
    try:
        spec = specs[int(tree.get("activeSpec") or 1) - 1]
    except (ValueError, IndexError):
        spec = specs[0]
    items = {i.get("id"): i for i in items_el.findall("Item")}
    out = []
    sockets = spec.find("Sockets")
    for s in sockets.findall("Socket") if sockets is not None else []:
        item = items.get(s.get("itemId"))
        if item is not None and s.get("itemId") != "0":
            out.append((s.get("itemId") or "", s.get("nodeId") or "", item.text or ""))
    return out


def equipped_rune_counts(xml_text: str, skip_slot: str = "") -> Dict[str, int]:
    """Rune name -> how many sockets of the active item set hold it (``skip_slot`` left out)."""
    root = ET.fromstring(xml_text)
    counts: Dict[str, int] = {}
    for slot in GEAR_SLOTS:
        if slot == skip_slot:
            continue
        s, items = _slot_and_items(root, slot)
        if s is None or s.get("itemId") in (None, "0"):
            continue
        item = next((i for i in items.findall("Item") if i.get("id") == s.get("itemId")), None)
        for name in item_runes(item.text or "") if item is not None else []:
            counts[name] = counts.get(name, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Validity rules
# ---------------------------------------------------------------------------


def sustain_deficit(o: Dict[str, Any]) -> float:
    """Life + mana spent per second beyond what regen, leech and on-hit recover (PoB outputs)."""
    total = 0.0
    for res in ("Life", "Mana"):
        cost = o.get(f"{res}PerSecondCost") or 0
        gain = sum(o.get(f"{res}{k}") or 0 for k in ("RegenRecovery", "LeechGainRate", "OnHitRate"))
        total += max(0.0, cost - gain)
    return total


def sustain_ok(o: Dict[str, Any], base_deficit: float, base_regen: float = 0.0) -> bool:
    """No worse at paying for casts than the starting build (10% + 25/s slack), and mana
    regen not driven below zero (curses and other skills are paid from it too)."""
    if (o.get("ManaRegenRecovery") or 0) < min(0.0, base_regen):
        return False
    return sustain_deficit(o) <= base_deficit * 1.10 + 25


def _short(o: Dict[str, Any], attr: str) -> float:
    return (o.get(f"Req{attr}") or 0) - (o.get(attr) or 0)


def minion_dps_note(client: Any) -> str:
    """Whose DPS the report shows when a minion or totem deals it, else ""."""
    info = main_skill_info(client)
    if info.get("used_by_totem"):
        return TOTEM_NOTE
    if not info.get("minion_name"):
        return ""
    return minion_note(info["minion_name"], info.get("minion_limit"))


def quest_spirit(xml_text: str) -> float:
    """Quest Spirit switched off in the build's PoB config: the character has it, PoB does not."""
    try:
        config = config_of(ET.fromstring(xml_text))
    except ET.ParseError:  # only PoB has to understand the build; go by its numbers alone
        return 0.0
    off = {
        i.get("name")
        for i in (config.iter("Input") if config is not None else ())
        if i.get("boolean") == "false"
    }
    return float(
        sum(r["bonus"].get("spirit", 0) for key, r in QUEST_REWARD_CONFIG.items() if key in off)
    )


def _spirit_short(o: Dict[str, Any], base: Dict[str, Any]) -> float:
    """Spirit the enabled buffs lack. PoB keeps counting them, so its DPS does not show it."""
    return max(0.0, -((o.get("SpiritUnreserved") or 0) + (base.get("QuestSpirit") or 0)))


def reject_reason(o: Dict[str, Any], base: Dict[str, Any]) -> str:
    """ "" when ``o`` passes every rule against the starting build ``base``; else why not."""
    if not o:
        return "main skill not shown"
    if not o.get("CombinedDPS"):
        return "no DPS"
    if (o.get("TotalEHP") or 0) < (base.get("TotalEHP") or 0) * 0.90:
        return "EHP below 90% of current"
    unmet = [a for a in ATTRS if _short(o, a) > max(0, _short(base, a))]
    if unmet:
        return f"{', '.join(unmet)} requirement{'s' if len(unmet) > 1 else ''} unmet"
    if _spirit_short(o, base) > _spirit_short(base, base):
        return "not enough Spirit for the build's buffs"
    if not sustain_ok(o, sustain_deficit(base), base.get("ManaRegenRecovery") or 0):
        return "cannot sustain skill costs"
    return ""


def violation(o: Dict[str, Any], base: Dict[str, Any]) -> float:
    """0 when every rule passes; otherwise how far off (for picking the least-bad greedy step)."""
    if not o.get("CombinedDPS"):
        return 1e9
    v = max(0.0, (base.get("TotalEHP") or 0) * 0.90 - (o.get("TotalEHP") or 0))
    for a in ATTRS:
        v += 50 * max(0.0, _short(o, a) - max(0, _short(base, a)))
    v += 50 * max(0.0, _spirit_short(o, base) - _spirit_short(base, base))
    if not sustain_ok(o, sustain_deficit(base), base.get("ManaRegenRecovery") or 0):
        v += 1000
    return v


# ---------------------------------------------------------------------------
# Live measurement
# ---------------------------------------------------------------------------


class SkillMeasurer:
    """Loads XML into PoB and reads the main skill's outputs.

    PoB can renumber socket groups when an item changes (an item's granted
    skills add or drop groups), so the main skill is re-found by name on every
    measurement: the cached group first, then PoB's main group, then a scan.
    """

    SCAN_GROUPS = 20

    def __init__(self, client: Any, load_timeout: float = 45.0):
        self.client = client
        self.loader = LiveMeasurer(client, load_timeout=load_timeout)
        self.group: Optional[int] = None
        self.skill: Optional[str] = None

    @property
    def loads(self) -> int:
        return self.loader.loads

    def _groups(self) -> Iterable[int]:
        if self.group is not None:
            yield self.group
        try:
            main = main_skill_info(self.client).get("main_socket_group")
            if main:
                yield int(main)
        except Exception:  # noqa: BLE001 - fall through to the scan
            pass
        yield from range(1, self.SCAN_GROUPS + 1)

    def measure(self, xml_text: str) -> Dict[str, float]:
        """Outputs of the main skill; {} when PoB no longer shows that skill."""
        self.loader.load(xml_text, settle=False)  # set_displayed_skill below recalculates
        if self.skill is None:
            info = main_skill_info(self.client)
            self.skill = info.get("skill_name")
            if not self.skill:
                raise GearSearchError("PoB reports no main skill for this build")
            self.group = int(info.get("main_socket_group") or 1)
        found = show_skill(self.client, self.skill, self._groups())
        if found is None:
            return {}
        self.group = found
        out = self.client.get_output(OUTPUT_KEYS) or {}
        return per_second({q: (out.get(q) or 0) for q in OUTPUT_KEYS})


class _Runner:
    """Measures candidates, counting errors so a dead bridge stops the run instead of looping."""

    def __init__(self, measurer: SkillMeasurer, src: str, slot: str):
        self.m = measurer
        self.src = src  # the build being edited; the jewel/rune modes move it forward
        self.slot = slot
        self.errors_in_row = 0
        self.zero_since = ""  # first item of the current run of results without DPS

    def item(self, text: str) -> Tuple[Dict[str, float], str]:
        """``text`` in this runner's slot of ``src``, measured."""
        xml = with_item(self.src, self.slot, text)
        if not xml:
            return {}, "slot is empty"
        out, err = self.xml(xml)
        if out.get("CombinedDPS"):
            self.zero_since = ""
        elif not self.zero_since:
            self.zero_since = ", ".join(text.strip().splitlines()[1:3])
        return out, err

    def check_alive(self, xml: str) -> None:
        """After an item PoB cannot read, PoB shows an error and every later result is 0."""
        if self.zero_since and not self.m.measure(xml).get("CombinedDPS"):
            raise GearSearchError(
                f"Path of Building stopped calculating while trying '{self.zero_since}', so the "
                "results are unusable. If its window shows an error, press Enter to dismiss it "
                "(or restart Path of Building), then reload the build"
            )

    def xml(self, xml: str) -> Tuple[Dict[str, float], str]:
        """Any edited build XML, measured; ({}, error) when this one measurement failed."""
        try:
            out = self.m.measure(xml)
        except GearSearchError:
            raise
        except Exception as e:  # noqa: BLE001 - one bad item must not end the search
            self.errors_in_row += 1
            if self.errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                raise MeasureFailure(
                    f"{self.errors_in_row} measurements failed in a row; last: {e}"
                ) from e
            return {}, f"{type(e).__name__}: {e}"
        self.errors_in_row = 0
        return out, ""


def _row(
    name: str,
    base: str,
    out: Dict[str, float],
    base_out: Dict[str, float],
    text: str,
    error: str = "",
    **extra: Any,
) -> Dict[str, Any]:
    dps = out.get("CombinedDPS") or 0
    base_dps = base_out.get("CombinedDPS") or 0
    reason = error or reject_reason(out, base_out)
    return {
        "name": name,
        "base": base,
        "dps": round(dps),
        "ehp": round(out.get("TotalEHP") or 0),
        "dps_change_pct": round((dps / base_dps - 1) * 100, 2) if base_dps and dps else None,
        "valid": not reason,
        "reject": reason,
        "text": "\n".join(line.strip() for line in text.strip().splitlines()),
        **extra,
    }


# ---------------------------------------------------------------------------
# Search modes
# ---------------------------------------------------------------------------


def unique_files_for(data: PoBItemData, slot: str, base: str) -> Tuple[str, ...]:
    """Uniques/<file>.lua stems to try in ``slot`` given the item it holds now."""
    stem = (data.bases.get(base) or {}).get("file") or SLOT_UNIQUE_FILES.get(slot)
    if not stem:
        raise GearSearchError(f"Cannot tell which uniques fit {slot} (base '{base}' unknown)")
    return UNIQUE_FAMILIES.get(stem, (stem,))


def search_uniques(
    run: _Runner, data: PoBItemData, parts: ItemParts, old_text: str, base_out: Dict[str, float]
) -> Dict[str, Any]:
    files = unique_files_for(data, run.slot, parts.base)
    rows = []
    runes = data.runes() if item_runes(old_text) else {}

    def allowed(name: str) -> bool:
        return name not in runes or bool(runes[name]["unique_ok"])

    for stem in files:
        for u in data.uniques(stem):
            limit = (data.bases.get(u["base"]) or {}).get("socket_limit")
            text = unique_item_text(u, old_text, limit=limit, allowed=allowed)
            out, err = run.item(text)
            err = err or data.too_high(u)
            name = u["name"] + (f" ({u['variant']})" if u["variant"] else "")
            rows.append(
                _row(name, u["base"], out, base_out, text, err, level_known=bool(u.get("level")))
            )
    return {"unique_files": list(files), "tried": len(rows), "rows": _merge_equal(rows)}


def _merge_equal(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per unique and result: variants that change nothing would fill the table."""
    first: Dict[Tuple, Dict[str, Any]] = {}
    for r in rows:
        kept = first.setdefault((r["name"].split(" (")[0], r["dps"], r["ehp"], r["reject"]), r)
        if kept is not r:
            kept["equal_variants"] = kept.get("equal_variants", 0) + 1
    for r in first.values():
        if r.get("equal_variants"):
            r["name"] += f" [same result: {r['equal_variants']} more]"
    return list(first.values())


Measure = Callable[[List[Dict]], Dict[str, float]]  # affix list -> PoB outputs


def _item_measure(run: _Runner, build: Callable[[List[Dict]], str]) -> Measure:
    """Affixes -> outputs of the runner's slot holding ``build(affixes)``."""
    return lambda affixes: run.item(build(affixes))[0]


def _screen(measure: Measure, pool: List[Dict]) -> List[Tuple]:
    screen = []
    for a in pool:
        out = measure([a])
        screen.append((a, out.get("CombinedDPS") or 0, out.get("TotalEHP") or 0, out))
    return screen


def _greedy(
    measure: Measure,
    cands: List[Dict],
    max_prefix: int,
    max_suffix: int,
    base_out: Dict[str, float],
    max_total: Optional[int] = None,
    held: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List, List]:
    """Add one affix at a time: the step closest to passing the rules, then the most DPS,
    then the most EHP (so a slot no affix raises DPS in is not wasted).

    Stops early when every remaining affix would break the rules further than the item
    already does: an open affix slot beats a forced affix that makes the item invalid.
    """
    chosen: List[Dict] = []
    steps = []
    prev_v: Optional[float] = None
    total = max_prefix + max_suffix
    for _ in range(total if max_total is None else min(total, max_total)):
        n_pre = sum(a["type"] == "Prefix" for a in chosen)
        n_suf = len(chosen) - n_pre
        best = None
        for a in cands:
            if a in chosen:
                continue
            if (a["type"] == "Prefix" and n_pre >= max_prefix) or (
                a["type"] == "Suffix" and n_suf >= max_suffix
            ):
                continue
            out = measure(chosen + [a])
            key = (
                -violation(out, base_out),
                round(out.get("CombinedDPS") or 0),
                out.get("TotalEHP") or 0,
            )
            if best is None or key > best[0]:
                best = (key, a, out)
        if best is None or (prev_v is not None and -best[0][0] > prev_v):
            break
        prev_v = -best[0][0]
        chosen.append(best[1])
        steps.append(
            {
                "added": best[1]["lines"],
                "type": best[1]["type"],
                "dps": round(best[2].get("CombinedDPS") or 0),
                "ehp": round(best[2].get("TotalEHP") or 0),
            }
        )
    if chosen:
        _swap(measure, cands, chosen, steps, base_out, held=held)
    return chosen, steps


def _swap(
    measure: Measure,
    cands: List[Dict],
    chosen: List[Dict],
    steps: List[Dict[str, Any]],
    base_out: Dict[str, float],
    passes: int = 2,
    held: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Replace single affixes of ``chosen`` (in place) while that gains DPS within the rules.

    The greedy fill picks survival affixes first when a bare item breaks the rules, and
    those can become unnecessary once later affixes are on. ``cands`` is ordered by DPS.
    ``held`` collects, per affix group, the least rule-breaking item that has more DPS.
    """
    out = measure(chosen)
    worst, dps = violation(out, base_out), out.get("CombinedDPS") or 0
    for _ in range(passes):
        improved = False
        for k in range(len(chosen)):
            same = [a for a in cands if a["type"] == chosen[k]["type"]][:SWAP_POOL]
            for a in same:
                if a in chosen:
                    continue
                out = measure(chosen[:k] + [a] + chosen[k + 1 :])
                new = out.get("CombinedDPS") or 0
                broken = violation(out, base_out)
                if broken > worst and new > dps * MIN_GAIN and held is not None:
                    was = held.get(a["group"])
                    if was is None or (-broken, new) > (-was["broken"], was["dps"]):
                        item = chosen[:k] + [a] + chosen[k + 1 :]
                        held[a["group"]] = {
                            "affix": a,
                            "item": item,
                            "dps": new,
                            "broken": broken,
                            "out": out,
                        }
                if broken > worst or new <= dps * MIN_GAIN:
                    continue
                steps.append(
                    {
                        "added": a["lines"],
                        "type": f"{a['type']} instead of {' / '.join(chosen[k]['lines'])}",
                        "dps": round(new),
                        "ehp": round(out.get("TotalEHP") or 0),
                    }
                )
                chosen[k], dps, worst, improved = a, new, violation(out, base_out), True
        if not improved:
            return


RELIEF = ATTRS + tuple(
    f"{res}{k}" for res in ("Life", "Mana") for k in ("RegenRecovery", "LeechGainRate", "OnHitRate")
)


def _relief_affixes(screen: List[Tuple], blank: Dict[str, float]) -> List[Dict]:
    """Affixes that on their own raise an attribute or a recovery the rules look at."""
    return [
        a
        for a, _, _, out in screen
        if any((out.get(key) or 0) > (blank.get(key) or 0) for key in RELIEF)
    ]


def _repair(
    measure: Measure,
    relief: List[Dict],
    chosen: List[Dict],
    steps: List[Dict[str, Any]],
    held: Dict[str, Dict[str, Any]],
    base_out: Dict[str, float],
) -> None:
    """Make a rule-breaking affix legal by a second swap (attack speed plus mana leech), which
    one swap at a time cannot find. Changes ``chosen`` in place when that gains DPS."""
    out = measure(chosen)
    dps, worst = out.get("CombinedDPS") or 0, violation(out, base_out)
    for h in sorted(held.values(), key=lambda h: -h["dps"])[:HELD_REPAIRS]:
        for k, old in enumerate(h["item"]):
            for a in relief:
                if old is h["affix"] or a in h["item"] or a["type"] != old["type"]:
                    continue
                item = h["item"][:k] + [a] + h["item"][k + 1 :]
                out = measure(item)
                new = out.get("CombinedDPS") or 0
                if violation(out, base_out) > worst or new <= dps * MIN_GAIN:
                    continue
                steps.append(
                    {
                        "added": h["affix"]["lines"] + a["lines"],
                        "type": "Two swaps at once",
                        "dps": round(new),
                        "ehp": round(out.get("TotalEHP") or 0),
                    }
                )
                chosen[:], dps, worst = item, new, violation(out, base_out)


def _held_back(
    held: Dict[str, Dict[str, Any]], chosen: List[Dict], dps: float, base_out: Dict[str, float]
) -> List[Dict[str, Any]]:
    """Report rows for the affixes with more DPS than the result that a rule keeps out."""
    rows = []
    for h in sorted(held.values(), key=lambda h: -h["dps"]):
        if h["affix"] in chosen or h["dps"] <= dps * MIN_GAIN:
            continue
        reason = reject_reason(h["out"], base_out)
        if reason.startswith("cannot sustain"):
            reason = (
                f"costs exceed recovery by {sustain_deficit(h['out']):,.0f} life + mana per second "
                f"(your build now: {sustain_deficit(base_out):,.0f})"
            )
        elif reason.startswith("EHP"):
            reason = (
                f"EHP would be {h['out'].get('TotalEHP') or 0:,.0f}, below 90% of your build's "
                f"{base_out.get('TotalEHP') or 0:,.0f}"
            )
        base_dps = base_out.get("CombinedDPS") or 0
        rows.append(
            {
                "lines": h["affix"]["lines"],
                "dps": round(h["dps"]),
                "dps_change_pct": round((h["dps"] / base_dps - 1) * 100, 1) if base_dps else None,
                "reason": reason,
            }
        )
    return rows[:HELD_SHOWN]


def _single_top(screen: List[Tuple], top_n: int) -> List[Dict[str, Any]]:
    return [
        {"type": a["type"], "lines": a["lines"], "dps": round(d), "ehp": round(e)}
        for a, d, e, _ in sorted(screen, key=lambda r: -r[1])[:top_n]
    ]


def search_rare_ceiling(
    run: _Runner,
    data: PoBItemData,
    parts: ItemParts,
    old_text: str,
    base_out: Dict[str, float],
    top_n: int,
) -> Dict[str, Any]:
    pool = list(data.affix_pool(parts.base).values())
    # A new item: the old one's corruption implicit and extra sockets do not come along.
    limit = data.bases[parts.base].get("socket_limit")
    sockets, enchants = socketables(old_text, limit)
    head = [line for line in parts.head if line.startswith("Quality:")] + sockets
    implicits = enchants + [line for line in parts.implicits if not line.startswith("{enchant}")]

    def build(affixes: List[Dict]) -> str:
        return rare_item_text(parts.base, head, implicits, affixes)

    measure = _item_measure(run, build)
    blank = measure([])
    screen = _screen(measure, pool)
    cands: List[Dict] = []
    for typ in ("Prefix", "Suffix"):
        rows = [r for r in screen if r[0]["type"] == typ]
        cands += [r[0] for r in sorted(rows, key=lambda r: -r[1])[:SCREEN_DPS]]
        cands += [r[0] for r in sorted(rows, key=lambda r: -r[2])[:SCREEN_EHP] if r[0] not in cands]
    held: Dict[str, Dict[str, Any]] = {}
    chosen, steps = _greedy(measure, cands, 3, 3, base_out, held=held)
    if held:
        _repair(measure, _relief_affixes(screen, blank), chosen, steps, held, base_out)
    text = build(chosen)
    out, err = run.item(text)
    row = _row(
        "Crafted Ceiling",
        parts.base,
        out,
        base_out,
        text,
        err,
        affixes=[a["lines"] for a in chosen],
    )
    return {
        "rows": [row],
        "pool": len(pool),
        "screened": len(cands),
        "blank_dps": round(blank.get("CombinedDPS") or 0),
        "steps": steps,
        "held_back": _held_back(held, chosen, out.get("CombinedDPS") or 0, base_out),
        "single_affix_top": _single_top(screen, top_n),
    }


def search_reroll(
    run: _Runner,
    data: PoBItemData,
    parts: ItemParts,
    old_text: str,
    base_out: Dict[str, float],
    top_n: int,
) -> Dict[str, Any]:
    if parts.rarity != "RARE":
        raise GearSearchError(
            f"reroll_keep_specials needs a rare in the slot (it holds a {parts.rarity.lower()} item)"
        )
    if is_corrupted(old_text):
        raise GearSearchError(
            f"The item in {run.slot} is corrupted (or mirrored); its affixes cannot be changed. "
            "Use mode 'rare_ceiling' for a new rare on the same base"
        )
    kept = [line for line in parts.explicits if line.startswith(SPECIAL_PREFIXES)]
    plain = [line for line in parts.explicits if not line.startswith(SPECIAL_PREFIXES)]
    n_pre, n_suf, n_all = open_affixes(kept, data.affix_shapes())
    if not plain:
        raise GearSearchError("The rare has no plain affixes to re-roll")
    kept_shapes = {mod_shape(line) for line in kept}
    pool = [
        a
        for a in data.affix_pool(parts.base).values()
        if not any(mod_shape(s) in kept_shapes for s in a["lines"])
    ]

    def build(affixes: List[Dict]) -> str:
        return rare_item_text(
            parts.base, parts.head, parts.implicits, affixes, title="Rerolled Ceiling", kept=kept
        )

    measure = _item_measure(run, build)
    screen = _screen(measure, pool)
    cands = [r[0] for r in sorted(screen, key=lambda r: -r[1])[:REROLL_SCREEN]]
    held: Dict[str, Dict[str, Any]] = {}
    chosen, steps = _greedy(measure, cands, n_pre, n_suf, base_out, n_all, held=held)
    if held:
        _repair(measure, _relief_affixes(screen, measure([])), chosen, steps, held, base_out)
    text = build(chosen)
    out, err = run.item(text)
    row = _row(
        "Rerolled Ceiling",
        parts.base,
        out,
        base_out,
        text,
        err,
        affixes=[a["lines"] for a in chosen],
    )
    return {
        "rows": [row],
        "kept": kept,
        "replaced": plain,
        "prefixes": n_pre,
        "suffixes": n_suf,
        "pool": len(pool),
        "steps": steps,
        "held_back": _held_back(held, chosen, out.get("CombinedDPS") or 0, base_out),
        "single_affix_top": _single_top(screen, top_n),
    }


def _beats(out: Dict[str, float], base_out: Dict[str, float], current_dps: float) -> bool:
    """A step of the jewel/rune modes is taken only when it passes the rules against the
    STARTING build ``base_out`` (never the state after earlier steps, so the EHP floor and
    attribute/sustain limits cannot drift) and beats the current state's DPS."""
    return violation(out, base_out) == 0 and (out.get("CombinedDPS") or 0) > current_dps * MIN_GAIN


def search_jewels(
    run: _Runner, data: PoBItemData, base_out: Dict[str, float], top_n: int
) -> Dict[str, Any]:
    """Each rare tree jewel in turn re-rolled to 2 prefixes + 2 suffixes (ModJewel.lua);
    the new jewel is kept only if it beats the jewel it replaces. Later jewels are
    searched with the earlier upgrades in place (``run.src`` moves forward)."""
    jewels = tree_jewels(run.src)
    if not jewels:
        raise GearSearchError("No jewels are socketed in the active passive tree")
    current = base_out.get("CombinedDPS") or 0
    rows: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    tried = 0
    for item_id, node_id, text in jewels:
        parts = split_item(text, data.bases.keys())
        if parts is None or parts.rarity != "RARE":
            skipped.append(
                {"item_id": item_id, "name": parts.name if parts else "", "reason": "not a rare"}
            )
            continue
        if parts.base not in data.bases:
            skipped.append(
                {"item_id": item_id, "name": parts.name, "reason": f"base '{parts.base}' unknown"}
            )
            continue
        jewel_base = parts.base
        pool = list(data.affix_pool(jewel_base, mod_file="ModJewel.lua").values())
        if not pool:
            skipped.append({"item_id": item_id, "name": parts.name, "reason": "no jewel affixes"})
            continue

        # PoB ignores a radius jewel's mods when the text has no radius; a new one is Small.
        jewel_head = ["Radius: Small"] if "radius_jewel" in data.bases[jewel_base]["tags"] else []

        def build(affixes: List[Dict], base: str = jewel_base, head: List[str] = jewel_head) -> str:
            return rare_item_text(base, head, [], affixes, title="Jewel Ceiling")

        def measure(affixes: List[Dict], iid: str = item_id, b: Any = build) -> Dict[str, float]:
            return run.xml(with_item_id(run.src, iid, b(affixes)))[0]

        before = current
        screen = _screen(measure, pool)
        cands = [r[0] for r in sorted(screen, key=lambda r: -r[1])[:JEWEL_SCREEN]]
        chosen, steps = _greedy(measure, cands, JEWEL_PREFIXES, JEWEL_SUFFIXES, base_out)
        new_text = build(chosen)
        out = measure(chosen)
        tried += len(pool)
        upgraded = _beats(out, base_out, current)
        if upgraded:
            run.src = with_item_id(run.src, item_id, new_text)
            current = out.get("CombinedDPS") or 0
        rows.append(
            _row(
                f"{parts.name} ({parts.base})",
                parts.base,
                out,
                base_out,
                new_text,
                item_id=item_id,
                node=node_id,
                before_dps=round(before),
                upgraded=upgraded,
                affixes=[a["lines"] for a in chosen],
                steps=steps,
            )
        )
    final, err = run.xml(run.src)
    return {
        "rows": rows,
        "tried": tried,
        "skipped": skipped,
        "final": _row(ALL_JEWELS, "", final, base_out, "", err),
    }


def search_runes(
    run: _Runner, data: PoBItemData, parts: ItemParts, old_text: str, base_out: Dict[str, float]
) -> Dict[str, Any]:
    """Each socket of the slot's item in turn: every rune that fits the item class,
    the best one kept if it beats the current rune. PoB rebuilds the rune mods from
    the "Rune:" names on load, so only those names change."""
    runes = item_runes(old_text)
    if not runes:
        raise GearSearchError(f"The item in {run.slot} has no rune sockets")
    info = data.bases.get(parts.base)
    if info is None:
        raise GearSearchError(f"Base '{parts.base}' is not in PoB's base item list")
    broad, specific = socket_augment_types(info)
    keys = {k for k in (broad, specific) if k}
    table = data.runes()
    unique, corrupt = parts.rarity == "UNIQUE", is_corrupted(old_text)
    cands = [
        name
        for name, r in table.items()
        if r["keys"] & keys
        and (r["unique_ok"] or not unique)
        and (r["corrupted_ok"] or not corrupt)
        and r["level"] <= data.character_level
        and not r["structural"]  # never swap in a rune that changes the item's mod allowance
    ]
    if not cands:
        raise GearSearchError(f"PoB has no runes for {info['type'] or parts.base} items")
    # "Limited to: N" is counted over every equipped item (stricter than per item, never illegal).
    elsewhere = equipped_rune_counts(run.src, run.slot)
    text = old_text
    current = base_out.get("CombinedDPS") or 0
    sockets: List[Dict[str, Any]] = []
    held: Dict[str, Dict[str, Any]] = {}
    tried = valid = 0
    for i, old in enumerate(list(runes)):
        if (table.get(old) or {}).get("structural"):
            sockets.append({"socket": i + 1, "before": old, "after": old, "locked": True})
            continue
        best_dps, best_name, n = current, old, 0
        n_ok = 0
        for name in cands:
            limit = table[name]["limit"]
            trial = runes[:i] + [name] + runes[i + 1 :]
            if name == old or (
                limit is not None and trial.count(name) + elsewhere.get(name, 0) > limit
            ):
                continue
            n += 1
            out, _ = run.item(set_runes(text, trial))
            n_ok += violation(out, base_out) == 0
            new = out.get("CombinedDPS") or 0
            if _beats(out, base_out, best_dps):
                best_dps, best_name = new, name
            elif new > best_dps * MIN_GAIN:
                label = {"lines": [f"Socket {i + 1}: {name} instead of {old}"]}
                held[label["lines"][0]] = {"affix": label, "dps": new, "out": out}
        tried += n
        valid += n_ok
        if best_name != old:
            runes[i] = best_name
            text = set_runes(text, runes)
            run.src = with_item(run.src, run.slot, text)
            current = best_dps
        sockets.append(
            {
                "socket": i + 1,
                "before": old,
                "after": best_name,
                "dps": round(current),
                "tried": n,
                "locked": False,
            }
        )
    out, err = run.item(text)
    row = _row(f"{parts.name} (runes)", parts.base, out, base_out, text, err, runes=list(runes))
    return {
        "rows": [row],
        "tried": tried,
        "valid": valid,
        "sockets": sockets,
        "held_back": _held_back(held, [], out.get("CombinedDPS") or 0, base_out),
        "rune_categories": sorted(keys),
        "rune_pool": len(cands),
    }


def search_corruption(
    run: _Runner, data: PoBItemData, parts: ItemParts, old_text: str, base_out: Dict[str, float]
) -> Dict[str, Any]:
    """Every corruption implicit the base can roll (ModCorrupted.lua, best tier <= ilvl 86,
    max roll) added as one more implicit, the item then Corrupted."""
    if is_corrupted(old_text):
        raise GearSearchError(
            f"The item in {run.slot} is already corrupted (or mirrored); "
            "it cannot be corrupted again"
        )
    pool = list(
        data.affix_pool(parts.base, mod_file="ModCorrupted.lua", types=("Corrupted",)).values()
    )
    if not pool:
        raise GearSearchError(f"PoB has no corruption implicits for '{parts.base}'")
    rows = []
    for mod in pool:
        text = corrupted_item_text(old_text, mod["lines"])
        out, err = run.item(text)
        rows.append(
            _row(
                " / ".join(mod["lines"]),
                parts.base,
                out,
                base_out,
                text,
                err,
                implicit=mod["lines"],
            )
        )
    return {"rows": rows, "pool": len(pool)}


def _slot_best(
    mode: str, detail: Dict[str, Any], base_dps: float
) -> Tuple[Optional[Dict[str, Any]], str, bool]:
    """(row, change description, improves) of one slot's per-slot search result.

    corruption: the valid candidate with the most DPS. runes: the slot's item with
    every socket's best rune (it is a change only when some socket changed)."""
    rows = detail["rows"]
    if mode == "runes":
        row = rows[0] if rows else None
        changed = [
            s
            for s in detail.get("sockets") or []
            if not s.get("locked") and s["after"] != s["before"]
        ]
        change = "; ".join(f"socket {s['socket']}: {s['before']} -> {s['after']}" for s in changed)
        improves = bool(row and changed and row["valid"] and row["dps"] > base_dps)
        return row, change, improves
    valid = [r for r in rows if r["valid"]]
    row = max(valid, key=lambda r: r["dps"]) if valid else (rows[0] if rows else None)
    change = " / ".join(row.get("implicit") or []) if row else ""
    improves = bool(row and row["valid"] and row["dps"] > base_dps)
    return row, change, improves


def _over_rune_limit(
    xml_text: str, table: Dict[str, Dict[str, Any]], allowed: Dict[str, int]
) -> List[str]:
    """Runes whose "Limited to: N" the build breaks: counted over every equipped item,
    a rune already over its limit in the starting build may stay at its starting count."""
    out = []
    for name, count in equipped_rune_counts(xml_text).items():
        limit = (table.get(name) or {}).get("limit")
        if limit is not None and count > max(limit, allowed.get(name, 0)):
            out.append(name)
    return out


# Lines that raise how many totems, storms, minions... can be active. PoB reads them, but
# its DPS is mostly for one of them, so they change nothing there.
_LIMIT_LINE = re.compile(
    r"^(?!.*curse limit)[^\n]*(?:\bto (?:[A-Z]\w+ )*Limit\b|maximum number of (?:Summoned|Spectres)"
    r"|Companions of different types)",
    re.IGNORECASE,
)
# Uncounted lines that say nothing about fighting, and Bonded ones, which most characters
# cannot use.
_NO_COMBAT = re.compile(
    r"^(?:Bonded: |Can roll |Can have .* Crafted |Destroys all |Transforms all |Corrupting will )"
    r"|Quantity of Gold"
)


def uncounted_lines(client: Any, text: str) -> List[str]:
    """Combat lines of an item that PoB's DPS and EHP leave out, as PoB's parser sees it."""
    plain = [re.sub(r"\{[^}]*\}", "", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in plain if _LIMIT_LINE.search(ln)]
    try:
        lines += (client.check_item(text) or {}).get("uncounted") or []
    except Exception as e:  # noqa: BLE001 - older addon: the limit lines are still known
        logger.info(f"PoB did not check the item: {e}")
    return [ln for ln in dict.fromkeys(lines) if not _NO_COMBAT.search(ln)]


def uncounted_changes(
    client: Any, swaps: Iterable[Tuple[str, str, str]]
) -> List[Tuple[str, List[str], List[str]]]:
    """(label, uncounted lines lost, uncounted lines gained) per (label, old text, new text)."""
    known: Dict[str, List[str]] = {}
    out = []
    for label, old, new in swaps:
        for text in (old, new):
            if text not in known:
                known[text] = uncounted_lines(client, text)
        lost = [ln for ln in known[old] if ln not in known[new]]
        gained = [ln for ln in known[new] if ln not in known[old]]
        if lost or gained:
            out.append((label, lost, gained))
    return out


def sweep_all_slots(
    run: _Runner, data: PoBItemData, mode: str, src: str, base_out: Dict[str, float]
) -> Dict[str, Any]:
    """The runes/corruption search on every gear slot that holds an item, each against
    the unchanged build ``src``; a slot's GearSearchError skips that slot only (a
    MeasureFailure still stops the sweep). Then the improving slots are combined."""
    base_dps = base_out.get("CombinedDPS") or 0
    slots: List[Dict[str, Any]] = []
    tried = n_valid = 0
    for slot in GEAR_SLOTS:
        text = slot_item_text(src, slot)
        parts = split_item(text, data.bases.keys()) if text.strip() else None
        entry: Dict[str, Any] = {
            "slot": slot,
            "item": parts.name if parts else "",
            "base": parts.base if parts else "",
        }
        skip = ""
        detail: Dict[str, Any] = {}
        if parts is None:
            skip = "empty"
        elif mode == "corruption" and is_corrupted(text):
            skip = "already corrupted (or mirrored)"
        elif mode == "runes" and not item_runes(text):
            skip = "no rune sockets"
        else:
            run.src, run.slot = src, slot
            try:
                if mode == "runes":
                    detail = search_runes(run, data, parts, text, base_out)
                else:
                    detail = search_corruption(run, data, parts, text, base_out)
            except MeasureFailure:
                raise
            except GearSearchError as e:
                skip = str(e)
        if skip:
            slots.append({**entry, "skip": skip})
            continue
        rows = detail["rows"]
        tried += detail.get("tried", len(rows))
        n_valid += detail.get("valid", sum(r["valid"] for r in rows))
        row, change, improves = _slot_best(mode, detail, base_dps)
        entry.update(
            {
                "skip": "",
                "tried": detail.get("tried", len(rows)),
                "change": change,
                "dps": row["dps"] if row else 0,
                "ehp": row["ehp"] if row else 0,
                "gain_pct": row["dps_change_pct"] if row else None,
                "valid": bool(row and row["valid"]),
                "reject": row["reject"] if row else "no candidate",
                "improves": improves,
                "text": row["text"] if row and improves else "",
            }
        )
        slots.append(entry)
    combined = combine_slots(run, data, mode, src, base_out, slots)
    return {"rows": [], "tried": tried, "valid": n_valid, "slots": slots, **combined}


def combine_slots(
    run: _Runner,
    data: PoBItemData,
    mode: str,
    src: str,
    base_out: Dict[str, float],
    slots: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Every subset of the improving slots' best changes, measured together against the
    starting build's rules; the best valid subset is reloaded once more to confirm it."""
    base_dps = base_out.get("CombinedDPS") or 0
    improving = sorted((s for s in slots if s.get("improves")), key=lambda s: -s["dps"])
    used, dropped = improving[:COMBINE_CAP], improving[COMBINE_CAP:]
    order = {name: k for k, name in enumerate(GEAR_SLOTS)}
    used.sort(key=lambda s: order[s["slot"]])
    table = data.runes() if mode == "runes" else {}
    allowed = equipped_rune_counts(src) if mode == "runes" else {}
    best: Optional[Tuple[float, Tuple[Dict[str, Any], ...], str, Dict[str, float]]] = None
    measured = over_limit = 0
    for n in range(1, len(used) + 1):
        for combo in itertools.combinations(used, n):
            xml = src
            for s in combo:
                xml = with_item(xml, s["slot"], s["text"])
            if mode == "runes" and _over_rune_limit(xml, table, allowed):
                over_limit += 1
                continue
            out, err = run.xml(xml)
            measured += 1
            dps = out.get("CombinedDPS") or 0
            if not err and violation(out, base_out) == 0 and dps > (best[0] if best else base_dps):
                best = (dps, combo, xml, out)
    result: Dict[str, Any] = {
        "combined_slots": [s["slot"] for s in used],
        "dropped_slots": [s["slot"] for s in dropped],
        "subsets_measured": measured,
        "subsets_over_rune_limit": over_limit,
        "combined": None,
    }
    if best is None:
        return result
    dps, combo, xml, out = best
    reload_out, _ = run.xml(xml)
    result["combined"] = {
        "slots": [s["slot"] for s in combo],
        "dps": round(dps),
        "ehp": round(out.get("TotalEHP") or 0),
        "gain_pct": round((dps / base_dps - 1) * 100, 2) if base_dps else None,
        "reload_dps": round(reload_out.get("CombinedDPS") or 0),
        "items": {s["slot"]: s["text"] for s in combo},
    }
    return result


def find_gear_upgrade(
    client: Any,
    slot: str,
    mode: str = "unique",
    top_n: int = 10,
    *,
    xml_text: Optional[str] = None,
    data: Optional[PoBItemData] = None,
    restore: bool = True,
    load_timeout: float = 45.0,
    measurer: Optional[SkillMeasurer] = None,
) -> Dict[str, Any]:
    """Search for the best item in ``slot`` of the build open in PoB (or ``xml_text``).

    Args:
        client: PoBClient (or a compatible fake).
        slot: PoB slot name, e.g. "Helmet", "Ring 1", "Weapon 2", "Weapon 1 Swap"
            (not used by "jewel_ceiling", which works on every tree jewel), or
            "all" with mode "runes"/"corruption" to sweep every slot and combine.
        mode: one of MODES.
        top_n: rows returned (unique/corruption) / single affixes listed (rare modes).
        xml_text: build XML; None = the build currently open in PoB.
        data: PoB item data; None = read from the PoB install.
        restore: reload the build that was open before the search.

    Returns:
        dict with base outputs, ranked candidates (valid first, by DPS), the
        counts, and per-mode details. Raises GearSearchError for bad input.
    """
    if mode not in MODES:
        raise GearSearchError(f"Unknown mode '{mode}'. Use one of: {', '.join(MODES)}")
    sweep = slot == ALL_SLOTS and mode not in SLOTLESS_MODES
    if mode in SLOTLESS_MODES:
        slot = "Tree jewels"
    elif sweep:
        if mode not in SWEEP_MODES:
            raise GearSearchError(
                f"slot '{ALL_SLOTS}' works only with modes {', '.join(SWEEP_MODES)}; "
                f"mode '{mode}' needs one slot"
            )
    elif slot not in GEAR_SLOTS:
        raise GearSearchError(
            f"Unknown slot '{slot}'. Use one of: {', '.join(GEAR_SLOTS)} "
            f"(or '{ALL_SLOTS}' for modes {', '.join(SWEEP_MODES)})"
        )
    top_n = max(1, int(top_n))
    started = time.monotonic()

    original_xml = original_name = None
    if xml_text is None or restore:
        try:
            original_name = (client.ping() or {}).get("build_name")
            original_xml = (client.get_build("xml") or {}).get("xml")
        except Exception as e:  # noqa: BLE001 - fine when xml_text is given
            if xml_text is None:
                raise
            logger.info(f"No open build to restore afterwards: {e}")
    src = xml_text or original_xml
    if not src:
        raise GearSearchError("No build is open in Path of Building (get_build returned no XML)")

    if data is None:
        data = PoBItemData.from_install()
    data.character_level = character_level(src)
    old_text = "" if mode in SLOTLESS_MODES or sweep else slot_item_text(src, slot)
    parts = split_item(old_text, data.bases.keys()) if old_text.strip() else None
    if parts is None and mode not in SLOTLESS_MODES and not sweep:
        raise GearSearchError(
            f"{slot} is empty in this build (a two-handed weapon leaves Weapon 2 empty). "
            f"{weapon_set_note(src, slot)}".strip()
        )

    m = measurer or SkillMeasurer(client, load_timeout=load_timeout)
    run = _Runner(m, src, slot)
    report: Dict[str, Any] = {
        "slot": slot,
        "mode": mode,
        "character_level": data.character_level,
    }
    with KeptBuild(client, original_xml if restore else None, original_name) as open_build:
        m.measure(src)  # first load of a build can differ slightly from later reloads
        base_out = m.measure(src)
        if not base_out.get("CombinedDPS"):
            raise GearSearchError("The build's main skill shows no DPS in PoB")
        base_out["QuestSpirit"] = quest_spirit(src)
        report["minion_note"] = minion_dps_note(client)
        if sweep:
            detail = sweep_all_slots(run, data, mode, src, base_out)
        elif mode == "jewel_ceiling":
            detail = search_jewels(run, data, base_out, top_n)
        else:
            assert parts is not None  # checked above for every slot mode
            if mode == "unique":
                detail = search_uniques(run, data, parts, old_text, base_out)
            elif mode == "rare_ceiling":
                detail = search_rare_ceiling(run, data, parts, old_text, base_out, top_n)
            elif mode == "reroll_keep_specials":
                detail = search_reroll(run, data, parts, old_text, base_out, top_n)
            elif mode == "runes":
                detail = search_runes(run, data, parts, old_text, base_out)
            else:
                detail = search_corruption(run, data, parts, old_text, base_out)
        run.check_alive(src)
        rows = detail.pop("rows")
        tried = detail.pop("tried", len(rows))
        n_valid = detail.pop("valid", sum(r["valid"] for r in rows))
        if mode not in ("jewel_ceiling", "runes"):  # those keep the order of the steps
            rows.sort(key=lambda r: (not r["valid"], -(r["dps"] or 0)))
        current = (
            {"rarity": parts.rarity, "name": parts.name, "base": parts.base} if parts else None
        )
        if sweep:
            items = (detail.get("combined") or {}).get("items") or {}
            swaps = [(s, slot_item_text(src, s), text) for s, text in items.items()]
        elif mode == "jewel_ceiling":
            worn = {item_id: text for item_id, _, text in tree_jewels(src)}
            swaps = [(r["name"], worn[r["item_id"]], r["text"]) for r in rows if r["upgraded"]]
        else:
            swaps = [(r["name"], old_text, r["text"]) for r in rows[:top_n] if r.get("text")]
        report["uncounted"] = uncounted_changes(client, swaps)
        shown = [] if sweep or mode in ("jewel_ceiling", "runes") else rows[:top_n]
        edited = {
            r["name"]: with_item(src, slot, r["text"])
            for r in [r for r in shown if r.get("text") and r["dps"]][:AILMENT_CHECKS]
        }
        report["ailments"] = assumed_ailments.compare(m.measure, src, edited)
        if mode == "jewel_ceiling":
            edited = {ALL_JEWELS: run.src}
        report["lost_sources"] = lost_sources.compare(m.measure, src, edited)
        report.update(
            {
                "skill": m.skill,
                "base": {
                    "dps": round(base_out.get("CombinedDPS") or 0),
                    "ehp": round(base_out.get("TotalEHP") or 0),
                },
                "per_hit_in_pob": bool(base_out.get("PerHitInPoB")),
                "slot_note": weapon_set_note(src, slot),
                "current_item": current,
                "tried": tried,
                "valid": n_valid,
                "candidates": rows[:top_n],
                **detail,
            }
        )
    report.update(open_build.result)
    report["loads"] = m.loads
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def _verdict(r: Dict[str, Any]) -> str:
    return "valid" if r["valid"] else r["reject"]


def _item_block(title: str, text: str) -> List[str]:
    return ["", title, "```", text, "```"]


def _format_uncounted(changes: List[Tuple[str, List[str], List[str]]]) -> List[str]:
    """Item lines missing from the numbers above; the same loss for every item is said once."""
    if not changes:
        return []
    out = [
        "",
        "**Not in the DPS and EHP above**, because PoB cannot calculate these lines. Check them "
        "before you swap:",
    ]
    shared = changes[0][1] if all(lost == changes[0][1] for _, lost, _ in changes) else None
    if shared:
        out.append(f"- You would lose: {'; '.join(shared)}")
    for label, lost, gained in changes:
        if lost and not shared:
            out.append(f"- {label}, you would lose: {'; '.join(lost)}")
        if gained:
            out.append(f"- {label}, you would gain: {'; '.join(gained)}")
    return out


def _format_jewels(report: Dict[str, Any]) -> List[str]:
    out = [
        "Each rare jewel in the tree re-rolled to 2 prefixes + 2 suffixes (best tier <= ilvl 86, "
        "max rolls), one at a time; a new jewel is kept only if it beats the one it replaces.",
        "",
        "| # | Jewel | Tree node | Before | Ceiling DPS | EHP | Verdict | Kept |",
        "|---|---|---|---|---|---|---|---|",
    ]
    rows = report.get("candidates") or []
    for i, r in enumerate(rows, 1):
        out.append(
            f"| {i} | {r['name']} | {r.get('node')} | {r.get('before_dps', 0):,} | {r['dps']:,} "
            f"| {r['ehp']:,} "
            f"| {_verdict(r)} | {'yes' if r.get('upgraded') else 'no'} |"
        )
    for s in report.get("skipped") or []:
        out.append(f"- Skipped jewel {s['item_id']} {s['name']}: {s['reason']}")
    final = report.get("final") or {}
    if final:
        out += [
            "",
            f"**All upgrades together**: {final['dps']:,} DPS ({_pct(final['dps_change_pct'])}), "
            f"{final['ehp']:,} EHP, {_verdict(final)}.",
        ]
    upgraded = [r for r in rows if r.get("upgraded")]
    if not rows:
        out += ["", "Nothing was searched: the tree holds no rare jewel to re-roll."]
    elif not upgraded:
        out += ["", "No re-rolled jewel beats the jewels you have."]
    for r in upgraded:
        out += _item_block(
            f"Jewel {r['item_id']} (tree node {r['node']}): replace {r['name']} with:", r["text"]
        )
    return out


def _format_held(report: Dict[str, Any]) -> List[str]:
    """Stronger affixes or runes that a rule keeps out, and what breaks."""
    held = report.get("held_back") or []
    if not held:
        return []
    out = [
        "",
        "**Held back by a rule**: more DPS than the item above, if you solve the problem "
        "elsewhere (another item, gem or flask):",
    ]
    for h in held:
        out.append(
            f"- {' / '.join(h['lines'])}: {h['dps']:,} DPS ({_pct(h['dps_change_pct'])}), "
            f"but {h['reason']}"
        )
    return out


def _format_runes(report: Dict[str, Any]) -> List[str]:
    out = [
        f"Rune categories: {', '.join(report.get('rune_categories') or [])}; "
        f"{report.get('rune_pool', 0)} runes fit. Sockets are tried one at a time.",
        "",
    ]
    for s in report.get("sockets") or []:
        if s.get("locked"):
            out.append(
                f"- Socket {s['socket']}: {s['before']} locked (it changes what the item may hold)"
            )
        elif s["after"] != s["before"]:
            out.append(
                f"- Socket {s['socket']}: {s['before']} -> **{s['after']}** ({s['dps']:,} DPS)"
            )
        else:
            out.append(f"- Socket {s['socket']}: keep {s['before']} ({s['tried']} tried)")
    rows = report.get("candidates") or []
    changed = any(
        s["after"] != s["before"] for s in report.get("sockets") or [] if not s.get("locked")
    )
    if rows:
        r = rows[0]
        out += [
            "",
            f"**{r['name']}**: {r['dps']:,} DPS ({_pct(r['dps_change_pct'])}), {r['ehp']:,} EHP, "
            f"{_verdict(r)}.",
        ]
        if changed and r["valid"]:
            out += _item_block("Item text with the new runes (Items > Create custom):", r["text"])
    if not changed:
        out += ["", "No rune beats the ones socketed now."]
    return out + _format_held(report)


def _format_sweep(report: Dict[str, Any]) -> List[str]:
    """Per-slot table, skipped/empty slots, and the best combination of slots."""
    what = "rune per socket" if report["mode"] == "runes" else "corruption implicit"
    out = [
        f"Best {what} for every gear slot that holds an item, each slot searched on its own "
        "against the build as it was before the search; then every subset of the improving "
        "slots measured together.",
        "",
        "| Slot | Item | Best change | DPS | Gain | EHP | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    searched = [s for s in report.get("slots") or [] if not s.get("skip")]
    for s in searched:
        if s["valid"] and s["improves"]:
            verdict = "valid"
        elif s["valid"]:
            verdict = "no gain"
        else:
            verdict = s["reject"]
        out.append(
            f"| {s['slot']} | {s['item']} | {s['change'] or '-'} | {s['dps']:,} "
            f"| {_pct(s['gain_pct'])} | {s['ehp']:,} | {verdict} |"
        )
    skipped = [s for s in report.get("slots") or [] if s.get("skip") and s["skip"] != "empty"]
    empty = [s["slot"] for s in report.get("slots") or [] if s.get("skip") == "empty"]
    if skipped or empty:
        out.append("")
    for s in skipped:
        out.append(f"- Skipped {s['slot']} ({s['item']}): {s['skip']}")
    if empty:
        out.append(f"- Empty: {', '.join(empty)}")
    dropped = report.get("dropped_slots") or []
    if dropped:
        out += [
            "",
            f"More than {COMBINE_CAP} slots improve: only the top {COMBINE_CAP} by single-slot "
            f"gain were combined; left out: {', '.join(dropped)}.",
        ]
    used = report.get("combined_slots") or []
    combined = report.get("combined")
    if not used:
        out += ["", "No slot improves on its own, so there is nothing to combine."]
        return out
    note = f"{report.get('subsets_measured', 0)} subsets of {len(used)} improving slots measured"
    if report.get("subsets_over_rune_limit"):
        note += f", {report['subsets_over_rune_limit']} skipped for breaking a rune's 'Limited to'"
    out += ["", f"Combination: {note}."]
    if not combined:
        out += ["", "No combination of the improving slots passes the rules."]
        return out
    out += [
        "",
        f"**Best combination**: {', '.join(combined['slots'])}: {combined['dps']:,} DPS "
        f"({_pct(combined['gain_pct'])}), {combined['ehp']:,} EHP; "
        f"reloaded on its own: {combined['reload_dps']:,} DPS.",
    ]
    for slot, text in (combined.get("items") or {}).items():
        out += _item_block(f"{slot} (Items > Create custom):", text)
    return out


def _format_table(report: Dict[str, Any], label: str) -> Tuple[List[str], Optional[Dict]]:
    out = [
        f"| # | {label} | Base | DPS | Change | EHP | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    cands = report.get("candidates") or []
    for i, r in enumerate(cands, 1):
        out.append(
            f"| {i} | {r['name']} | {r['base']} | {r['dps']:,} | {_pct(r['dps_change_pct'])} "
            f"| {r['ehp']:,} | {_verdict(r)} |"
        )
    return out, next((r for r in cands if r["valid"]), None)


def _format_rare(report: Dict[str, Any]) -> Tuple[List[str], Optional[Dict]]:
    out: List[str] = []
    if report["mode"] == "reroll_keep_specials":
        out += [
            f"Kept {len(report.get('kept') or [])} special lines; room for "
            f"up to {report.get('prefixes')} prefixes / {report.get('suffixes')} suffixes.",
            "",
        ]
    cands = report.get("candidates") or []
    best = cands[0] if cands else None
    if best:
        out.append(
            f"**{best['name']}**: {best['dps']:,} DPS ({_pct(best['dps_change_pct'])}), "
            f"{best['ehp']:,} EHP, {'valid' if best['valid'] else 'FAILS: ' + best['reject']}."
        )
        if best["dps"] <= (report.get("base") or {}).get("dps", 0):
            out += [
                "",
                "No DPS gain over your current item. Only affixes the base rolls normally are "
                "tried, so crafted, desecrated or corrupted mods can beat this.",
            ]
    steps = report.get("steps") or []
    if steps:
        out += ["", "Affixes added, in order (later lines may replace earlier ones):"]
        for s in steps:
            out.append(
                f"- {s['type']}: {' / '.join(s['added'])} -> {s['dps']:,} DPS, {s['ehp']:,} EHP"
            )
    out += _format_held(report)
    single = report.get("single_affix_top") or []
    if single:
        out += ["", "Best single affixes on a blank item:"]
        for s in single:
            out.append(f"- {s['type']}: {' / '.join(s['lines'])} -> {s['dps']:,} DPS")
    return out, best if best and best["valid"] else None


def _format_unknown_levels(report: Dict[str, Any]) -> List[str]:
    """Valid uniques whose own level PoB does not list; only while the level still matters."""
    if affix_level_cap(report.get("character_level") or 100, ILVL) >= ILVL:
        return []
    names = [
        r["name"]
        for r in report.get("candidates") or []
        if r["valid"] and r.get("level_known") is False
    ]
    if not names:
        return []
    return [
        "",
        f"Path of Building lists no level for {', '.join(names)}; only the base item's level was "
        "checked. Look at the level on the item before you buy it.",
    ]


def _format_level(level: int) -> List[str]:
    """What the character level rules out; nothing once every affix can be worn."""
    cap = affix_level_cap(level, ILVL)
    if cap >= ILVL:
        return []
    return [
        f"The character is level {level}: uniques and runes it cannot use yet are not valid, and "
        f"rare affixes stop at affix level {cap}, the highest it can wear. Search again after "
        "some levels.",
        "",
    ]


def format_gear_report(report: Dict[str, Any]) -> str:
    """Markdown summary of a find_gear_upgrade() result."""
    base = report.get("base") or {}
    cur = report.get("current_item") or {}
    mode = report["mode"]
    out = [f"# Gear upgrade search: {report['slot']} ({mode})", ""]
    skill = f"Main skill: {report.get('skill')}."
    if cur:
        skill += (
            f" Current item: {cur.get('name')} ({cur.get('rarity', '').lower()} {cur.get('base')})."
        )
    note = trigger_note(report.get("skill"))
    out += [
        skill,
        *([note] if note else []),
        f"Current build: {base.get('dps', 0):,} DPS, {base.get('ehp', 0):,} EHP.",
        f"Tried {report.get('tried', 0)}, {report.get('valid', 0)} pass the rules "
        "(EHP >= 90% of the build as it was before the search, no new attribute "
        "or Spirit shortfall, "
        f"skill costs still sustained). {report.get('loads', 0)} PoB loads in "
        f"{report.get('seconds', 0)} s.",
        "",
    ]
    out += _format_level(report.get("character_level") or 100)
    if report.get("minion_note"):
        out += [report["minion_note"], ""]
    if report.get("per_hit_in_pob"):
        out += [PER_HIT_NOTE, ""]
    if report.get("slot_note"):
        out += [report["slot_note"], ""]
    best: Optional[Dict[str, Any]] = None
    if report["slot"] == ALL_SLOTS:
        out += _format_sweep(report)
    elif mode == "jewel_ceiling":
        out += _format_jewels(report)
    elif mode == "runes":
        out += _format_runes(report)
    else:
        if mode in ("unique", "corruption"):
            lines, best = _format_table(
                report, "Unique" if mode == "unique" else "Corruption implicit"
            )
            lines += _format_unknown_levels(report)
        else:
            lines, best = _format_rare(report)
        out += lines
        if best:
            if best["dps"] <= base.get("dps", 0):
                out += [
                    "",
                    "No valid candidate beats the current item's DPS; the best one is below.",
                ]
            elif best["name"] in (report.get("lost_sources") or {}):
                row = report["lost_sources"][best["name"]]
                if row["dps"] <= base.get("dps", 0):
                    out += [
                        "",
                        f"{best['name']} only looks better because PoB still counts what it "
                        f"replaces: {lost_sources.describe(row['lost'])}. Without that it is no "
                        "upgrade; see 'Lost sources' below.",
                    ]
            out += _item_block(
                "Item text of the best valid candidate (paste into PoB: Items > Create custom):",
                best["text"],
            )
        else:
            out += ["", "No candidate passes the rules for this slot."]
    out += assumed_ailments.format_comparison(
        report.get("ailments") or {},
        base.get("dps", 0),
        {r["name"]: r["dps_change_pct"] for r in report.get("candidates") or []},
    )
    shown_dps = {r["name"]: r["dps"] for r in report.get("candidates") or []}
    if report.get("final"):
        shown_dps[ALL_JEWELS] = report["final"]["dps"]
    out += lost_sources.format_comparison(
        report.get("lost_sources") or {}, base.get("dps", 0), shown_dps
    )
    out += _format_uncounted(report.get("uncounted") or [])
    if report.get("restored") is False:
        out += ["", f"Warning: the original build was not reloaded: {report.get('restore_error')}"]
    return "\n".join(out)
