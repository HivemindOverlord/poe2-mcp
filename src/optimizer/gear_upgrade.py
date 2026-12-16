"""
Best item upgrade for one gear slot, measured in a running Path of Building.

For the build open in PoB (or given XML) this swaps candidate items into one
slot, reloads, and reads PoB's own DPS/EHP for the main skill. Three modes:

  unique                 every unique PoB knows for the slot's item class
                         (current variant, every range at its maximum roll)
  rare_ceiling           best-case rare on the slot's own base: greedy fill of
                         3 prefixes + 3 suffixes from the affixes the base can
                         roll (best tier <= item level 86, maximum roll)
  reroll_keep_specials   re-roll only the plain affixes of the slot's rare and
                         keep its {fractured}/{desecrated}/{crafted} lines

Every candidate must pass the validity rules (same as the tree/support sweeps):
  * TotalEHP >= 90% of the starting build
  * attribute shortfall (Req - attribute) no worse than the starting build's
  * sustain: life+mana spent per second beyond recovery <= start * 1.10 + 25,
    and ManaRegenRecovery >= min(0, starting regen)

Data flow:
    PoB install Data/ (Uniques/*.lua, ModItem.lua, Bases/*.lua) --PoBItemData-->
    candidate item texts --with_item()--> edited build XML
    --SkillMeasurer.measure() (load, re-find main skill, get_output)--> outputs
    --reject_reason()/violation()--> ranked candidates --format_gear_report()--> markdown

Game data comes from the user's own PoB install (src/pob/headless.resolve_runtime),
never vendored here. Ported from the 2026-12 build-sweep prototypes
(gear_uniques_v1, rare_craft_v1, rare_keep_v1, optimize_real_v1).
"""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

try:
    from ..pob.attribution import LiveMeasurer, main_skill_info
except ImportError:  # pragma: no cover - direct execution fallback
    from src.pob.attribution import LiveMeasurer, main_skill_info  # type: ignore

logger = logging.getLogger(__name__)

MODES = ("unique", "rare_ceiling", "reroll_keep_specials")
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
)
SPECIAL_PREFIXES = ("{fractured}", "{desecrated}", "{crafted}")
_UNIQUE_SKIP = (
    "Variant:",
    "League:",
    "Source:",
    "Requires ",
    "Selected Variant",
    "Has Alt Variant",
    "LevelReq",
)
_RANGE = re.compile(r"\(-?[\d.]+--?[\d.]+\)")
_MOD_LINE = re.compile(
    r'\s*\["[^"]+"\] = \{ type = "(Prefix|Suffix)", affix = "[^"]*", (.*?), statOrder = .*?'
    r'level = (\d+), group = "([^"]+)", weightKey = \{ ([^}]*) \}, weightVal = \{ ([^}]*) \}'
)
_MOD_TYPE_LINE = re.compile(
    r'\s*\["[^"]+"\] = \{ type = "(Prefix|Suffix)", affix = "[^"]*", (.*?), statOrder'
)
_LUA_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')


class GearSearchError(RuntimeError):
    """The search cannot run (bad slot/mode, empty slot, no PoB data); the message says why."""


# ---------------------------------------------------------------------------
# PoB data files (pure parsing)
# ---------------------------------------------------------------------------


def parse_uniques(text: str) -> List[Dict[str, Any]]:
    """PoB Data/Uniques/<class>.lua -> [{name, base, header, implicits, explicits}].

    Only the last (current) variant's lines are kept. The ``Implicits: N`` count
    covers the lines of every variant, so it is counted down before the variant
    filter drops a line.
    """
    out = []
    for block in re.findall(r"\[\[\r?\n(.*?)\]\]", text, re.S):
        raw = [line.strip() for line in block.strip().splitlines() if line.strip()]
        if len(raw) < 2:
            continue
        current = str(sum(1 for line in raw if line.startswith("Variant:")) or "")
        header: List[str] = []
        implicits: List[str] = []
        explicits: List[str] = []
        implicit_left: Optional[int] = None
        for line in raw[2:]:
            if line.startswith(_UNIQUE_SKIP):
                continue
            if line.startswith("Implicits:"):
                implicit_left = int(line.split(":")[1])
                continue
            is_header = bool(re.match(r"^[A-Z][A-Za-z ]+: ", line)) and not line.startswith("{")
            if is_header:
                target = header
            elif implicit_left and implicit_left > 0:
                target = implicits
            else:
                target = explicits
            if implicit_left:
                implicit_left -= 1
            m = re.match(r"\{variant:([\d,]+)\}", line)
            if m:
                if not current or current not in m.group(1).split(","):
                    continue
                line = line[m.end() :]
            target.append(line)
        out.append(
            {
                "name": raw[0],
                "base": raw[1],
                "header": header,
                "implicits": implicits,
                "explicits": explicits,
            }
        )
    return out


def parse_bases(text: str) -> Dict[str, Dict[str, Any]]:
    """PoB Data/Bases/<class>.lua -> {base name: {type, tags}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for chunk in text.split("itemBases[")[1:]:
        name = re.search(r'\bname = "((?:[^"\\]|\\.)*)"', chunk)
        if not name:
            continue
        typ = re.search(r'\btype = "([^"]*)"', chunk)
        tags = re.search(r"\btags = \{([^}]*)\}", chunk)
        out.setdefault(
            name.group(1),
            {
                "type": typ.group(1) if typ else "",
                "tags": set(re.findall(r"(\w+) = true", tags.group(1))) if tags else set(),
            },
        )
    return out


def parse_affix_pool(mod_text: str, tags: Set[str], ilvl: int = ILVL) -> Dict[str, Dict[str, Any]]:
    """ModItem.lua -> group -> best tier {type, lines, level, group} the base can roll at ``ilvl``.

    PoB's weight rule: the first weightKey the base has decides the weight; 0 = cannot roll.
    """
    best: Dict[str, Dict[str, Any]] = {}
    for line in mod_text.splitlines():
        m = _MOD_LINE.match(line)
        if not m:
            continue
        typ, strings, level, group = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        keys = re.findall(r'"([^"]+)"', m.group(5))
        vals = [int(v) for v in re.findall(r"-?\d+", m.group(6))]
        weight = next((v for k, v in zip(keys, vals) if k in tags), 0)
        if weight <= 0 or level > ilvl:
            continue
        if group not in best or level > best[group]["level"]:
            best[group] = {
                "type": typ,
                "lines": _LUA_STRING.findall(strings),
                "level": level,
                "group": group,
            }
    return best


def mod_shape(line: str) -> str:
    """A mod line with its tags and numbers blanked, for matching item text to ModItem.lua."""
    line = re.sub(r"^(\{[^}]*\})+", "", line)
    line = _RANGE.sub("#", line)
    return re.sub(r"-?\d+(\.\d+)?", "#", line).strip()


def parse_mod_types(mod_text: str) -> Dict[str, str]:
    """ModItem.lua -> mod shape -> "Prefix"/"Suffix" (first seen wins)."""
    out: Dict[str, str] = {}
    for line in mod_text.splitlines():
        m = _MOD_TYPE_LINE.match(line)
        if m:
            for s in _LUA_STRING.findall(m.group(2)):
                out.setdefault(mod_shape(s), m.group(1))
    return out


@dataclass
class PoBItemData:
    """Lazy reader for the item data files of an installed PoB (its Data/ folder)."""

    data_dir: Path
    _bases: Optional[Dict[str, Dict[str, Any]]] = field(default=None, repr=False)
    _mod_text: Optional[str] = field(default=None, repr=False)
    _mod_types: Optional[Dict[str, str]] = field(default=None, repr=False)
    _uniques: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict, repr=False)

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

    def mod_types(self) -> Dict[str, str]:
        if self._mod_types is None:
            self._mod_types = parse_mod_types(self.mod_text)
        return self._mod_types

    def uniques(self, file_stem: str) -> List[Dict[str, Any]]:
        if file_stem not in self._uniques:
            path = self.data_dir / "Uniques" / f"{file_stem}.lua"
            self._uniques[file_stem] = (
                parse_uniques(path.read_text(encoding="utf-8")) if path.is_file() else []
            )
        return self._uniques[file_stem]

    def affix_pool(self, base: str, ilvl: int = ILVL) -> Dict[str, Dict[str, Any]]:
        info = self.bases.get(base)
        if info is None:
            raise GearSearchError(f"Base '{base}' is not in PoB's base item list")
        return parse_affix_pool(self.mod_text, info["tags"], ilvl)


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


def socketables(old_text: str) -> Tuple[List[str], List[str]]:
    """Sockets/Rune header lines and {enchant} implicit lines of the slot's current item.

    Runes move to a new item in game; corruptions and mutated mods do not.
    """
    lines = [line.strip() for line in (old_text or "").splitlines()]
    head = [line for line in lines if line.startswith(("Sockets:", "Rune:"))]
    enchants = [line for line in lines if line.startswith("{enchant}")]
    return head, enchants


def unique_item_text(unique: Dict[str, Any], old_text: str = "", ilvl: int = ILVL) -> str:
    """Item text PoB's parser accepts: ranges at max roll, the slot's runes carried over."""
    head, enchants = socketables(old_text)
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


def with_item(xml_text: str, slot: str, text: str) -> str:
    """Build XML with ``slot``'s item text replaced ("" when the slot is empty)."""
    root = ET.fromstring(xml_text)
    s, items = _slot_and_items(root, slot)
    if s is None or s.get("itemId") in (None, "0"):
        return ""
    item = next((i for i in items.findall("Item") if i.get("id") == s.get("itemId")), None)
    if item is None:
        return ""
    item.text = text
    return ET.tostring(root, encoding="unicode")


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


def reject_reason(o: Dict[str, Any], base: Dict[str, Any]) -> str:
    """ "" when ``o`` passes every rule against the starting build ``base``; else why not."""
    if not o:
        return "main skill not shown"
    if not o.get("CombinedDPS"):
        return "no DPS"
    if (o.get("TotalEHP") or 0) < (base.get("TotalEHP") or 0) * 0.90:
        return "EHP below 90% of current"
    for a in ATTRS:
        if _short(o, a) > max(0, _short(base, a)):
            return f"{a} requirement unmet"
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
        self.loader.load(xml_text)
        if self.skill is None:
            info = main_skill_info(self.client)
            self.skill = info.get("skill_name")
            if not self.skill:
                raise GearSearchError("PoB reports no main skill for this build")
            self.group = int(info.get("main_socket_group") or 1)
        tried: Set[int] = set()
        for grp in self._groups():
            if grp in tried:
                continue
            tried.add(grp)
            try:
                skills = (self.client.get_skill_parts(grp) or {}).get("skills") or []
            except Exception:  # noqa: BLE001 - group does not exist
                continue
            k = next((j + 1 for j, s in enumerate(skills) if s.get("name") == self.skill), None)
            if k is None:
                continue
            self.group = grp
            self.client.set_displayed_skill(grp, k)
            out = self.client.get_output(OUTPUT_KEYS) or {}
            return {q: (out.get(q) or 0) for q in OUTPUT_KEYS}
        return {}


class _Runner:
    """Measures candidates, counting errors so a dead bridge stops the run instead of looping."""

    def __init__(self, measurer: SkillMeasurer, src: str, slot: str):
        self.m = measurer
        self.src = src
        self.slot = slot
        self.errors_in_row = 0

    def item(self, text: str) -> Tuple[Dict[str, float], str]:
        xml = with_item(self.src, self.slot, text)
        if not xml:
            return {}, "slot is empty"
        try:
            out = self.m.measure(xml)
        except GearSearchError:
            raise
        except Exception as e:  # noqa: BLE001 - one bad item must not end the search
            self.errors_in_row += 1
            if self.errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                raise GearSearchError(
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
        "text": text.strip("\n"),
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
    for stem in files:
        for u in data.uniques(stem):
            text = unique_item_text(u, old_text)
            out, err = run.item(text)
            rows.append(_row(u["name"], u["base"], out, base_out, text, err))
    return {"unique_files": list(files), "rows": rows}


def _screen(run: _Runner, build: Callable[[List[Dict]], str], pool: List[Dict]) -> List[Tuple]:
    screen = []
    for a in pool:
        out, _ = run.item(build([a]))
        screen.append((a, out.get("CombinedDPS") or 0, out.get("TotalEHP") or 0))
    return screen


def _greedy(
    run: _Runner,
    build: Callable[[List[Dict]], str],
    cands: List[Dict],
    max_prefix: int,
    max_suffix: int,
    base_out: Dict[str, float],
) -> Tuple[List, List]:
    """Add one affix at a time: the step closest to passing the rules, then the most DPS."""
    chosen: List[Dict] = []
    steps = []
    for _ in range(max_prefix + max_suffix):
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
            out, _ = run.item(build(chosen + [a]))
            key = (-violation(out, base_out), out.get("CombinedDPS") or 0)
            if best is None or key > best[0]:
                best = (key, a, out)
        if best is None:
            break
        chosen.append(best[1])
        steps.append(
            {
                "added": best[1]["lines"],
                "type": best[1]["type"],
                "dps": round(best[2].get("CombinedDPS") or 0),
                "ehp": round(best[2].get("TotalEHP") or 0),
            }
        )
    return chosen, steps


def _single_top(screen: List[Tuple], top_n: int) -> List[Dict[str, Any]]:
    return [
        {"type": a["type"], "lines": a["lines"], "dps": round(d), "ehp": round(e)}
        for a, d, e in sorted(screen, key=lambda r: -r[1])[:top_n]
    ]


def search_rare_ceiling(
    run: _Runner, data: PoBItemData, parts: ItemParts, base_out: Dict[str, float], top_n: int
) -> Dict[str, Any]:
    pool = list(data.affix_pool(parts.base).values())

    def build(affixes: List[Dict]) -> str:
        return rare_item_text(parts.base, parts.head, parts.implicits, affixes)

    blank, _ = run.item(build([]))
    screen = _screen(run, build, pool)
    cands: List[Dict] = []
    for typ in ("Prefix", "Suffix"):
        rows = [r for r in screen if r[0]["type"] == typ]
        cands += [r[0] for r in sorted(rows, key=lambda r: -r[1])[:SCREEN_DPS]]
        cands += [r[0] for r in sorted(rows, key=lambda r: -r[2])[:SCREEN_EHP] if r[0] not in cands]
    chosen, steps = _greedy(run, build, cands, 3, 3, base_out)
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
        "single_affix_top": _single_top(screen, top_n),
    }


def search_reroll(
    run: _Runner, data: PoBItemData, parts: ItemParts, base_out: Dict[str, float], top_n: int
) -> Dict[str, Any]:
    if parts.rarity != "RARE":
        raise GearSearchError(
            f"reroll_keep_specials needs a rare in the slot (it holds a {parts.rarity.lower()} item)"
        )
    types = data.mod_types()
    kept = [line for line in parts.explicits if line.startswith(SPECIAL_PREFIXES)]
    plain = [line for line in parts.explicits if not line.startswith(SPECIAL_PREFIXES)]
    n_pre = sum(types.get(mod_shape(line)) == "Prefix" for line in plain)
    n_suf = len(plain) - n_pre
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

    screen = _screen(run, build, pool)
    cands = [r[0] for r in sorted(screen, key=lambda r: -r[1])[:REROLL_SCREEN]]
    chosen, steps = _greedy(run, build, cands, n_pre, n_suf, base_out)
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
        "single_affix_top": _single_top(screen, top_n),
    }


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
        slot: PoB slot name, e.g. "Helmet", "Ring 1", "Weapon 2", "Weapon 1 Swap".
        mode: "unique", "rare_ceiling" or "reroll_keep_specials".
        top_n: rows returned (unique mode) / single affixes listed (rare modes).
        xml_text: build XML; None = the build currently open in PoB.
        data: PoB item data; None = read from the PoB install.
        restore: reload the build that was open before the search.

    Returns:
        dict with base outputs, ranked candidates (valid first, by DPS), the
        counts, and per-mode details. Raises GearSearchError for bad input.
    """
    if slot not in GEAR_SLOTS:
        raise GearSearchError(f"Unknown slot '{slot}'. Use one of: {', '.join(GEAR_SLOTS)}")
    if mode not in MODES:
        raise GearSearchError(f"Unknown mode '{mode}'. Use one of: {', '.join(MODES)}")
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

    old_text = slot_item_text(src, slot)
    if data is None:
        data = PoBItemData.from_install()
    parts = split_item(old_text, data.bases.keys()) if old_text.strip() else None
    if parts is None:
        raise GearSearchError(
            f"{slot} is empty in this build (a two-handed weapon leaves Weapon 2 empty)"
        )

    m = measurer or SkillMeasurer(client, load_timeout=load_timeout)
    run = _Runner(m, src, slot)
    report: Dict[str, Any] = {"slot": slot, "mode": mode}
    try:
        m.measure(src)  # first load of a build can differ slightly from later reloads
        base_out = m.measure(src)
        if not base_out.get("CombinedDPS"):
            raise GearSearchError("The build's main skill shows no DPS in PoB")
        if mode == "unique":
            detail = search_uniques(run, data, parts, old_text, base_out)
        elif mode == "rare_ceiling":
            detail = search_rare_ceiling(run, data, parts, base_out, top_n)
        else:
            detail = search_reroll(run, data, parts, base_out, top_n)
        rows = detail.pop("rows")
        rows.sort(key=lambda r: (not r["valid"], -(r["dps"] or 0)))
        report.update(
            {
                "skill": m.skill,
                "base": {
                    "dps": round(base_out.get("CombinedDPS") or 0),
                    "ehp": round(base_out.get("TotalEHP") or 0),
                },
                "current_item": {"rarity": parts.rarity, "name": parts.name, "base": parts.base},
                "tried": len(rows),
                "valid": sum(r["valid"] for r in rows),
                "candidates": rows[:top_n],
                **detail,
            }
        )
    finally:
        if restore and original_xml:
            try:
                client.load_build(xml=original_xml, name=original_name or "Restored build")
                report["restored"] = True
            except Exception as e:  # noqa: BLE001 - report, do not mask the result
                report["restored"] = False
                report["restore_error"] = str(e)
    report["loads"] = m.loads
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def format_gear_report(report: Dict[str, Any]) -> str:
    """Markdown summary of a find_gear_upgrade() result."""
    base = report.get("base") or {}
    cur = report.get("current_item") or {}
    out = [
        f"# Gear upgrade search: {report['slot']} ({report['mode']})",
        "",
        f"Main skill: {report.get('skill')}. Current item: {cur.get('name')} "
        f"({cur.get('rarity', '').lower()} {cur.get('base')}).",
        f"Current build: {base.get('dps', 0):,} DPS, {base.get('ehp', 0):,} EHP.",
        f"Tried {report.get('tried', 0)}, {report.get('valid', 0)} pass the rules "
        "(EHP >= 90% of current, no new attribute shortfall, skill costs still sustained). "
        f"{report.get('loads', 0)} PoB loads in {report.get('seconds', 0)} s.",
        "",
    ]
    if report["mode"] == "reroll_keep_specials":
        out.append(
            f"Kept {len(report.get('kept') or [])} special lines; re-rolled "
            f"{report.get('prefixes')} prefixes / {report.get('suffixes')} suffixes."
        )
        out.append("")
    cands = report.get("candidates") or []
    if report["mode"] == "unique":
        out += [
            "| # | Unique | Base | DPS | Change | EHP | Verdict |",
            "|---|---|---|---|---|---|---|",
        ]
        for i, r in enumerate(cands, 1):
            out.append(
                f"| {i} | {r['name']} | {r['base']} | {r['dps']:,} | {_pct(r['dps_change_pct'])} "
                f"| {r['ehp']:,} | {'valid' if r['valid'] else r['reject']} |"
            )
        best = next((r for r in cands if r["valid"]), None)
    else:
        best = cands[0] if cands else None
        if best:
            out.append(
                f"**{best['name']}**: {best['dps']:,} DPS ({_pct(best['dps_change_pct'])}), "
                f"{best['ehp']:,} EHP, {'valid' if best['valid'] else 'FAILS: ' + best['reject']}."
            )
        steps = report.get("steps") or []
        if steps:
            out += ["", "Affixes added (greedy order):"]
            for s in steps:
                out.append(
                    f"- {s['type']}: {' / '.join(s['added'])} -> {s['dps']:,} DPS, {s['ehp']:,} EHP"
                )
        single = report.get("single_affix_top") or []
        if single:
            out += ["", "Best single affixes on a blank item:"]
            for s in single:
                out.append(f"- {s['type']}: {' / '.join(s['lines'])} -> {s['dps']:,} DPS")
        if best and not best["valid"]:
            best = None
    if best:
        if best["dps"] <= base.get("dps", 0):
            out += ["", "No valid candidate beats the current item's DPS; the best one is below."]
        out += [
            "",
            "Item text of the best valid candidate (paste into PoB: Items > Create custom):",
            "```",
            best["text"],
            "```",
        ]
    else:
        out += ["", "No candidate passes the rules for this slot."]
    if report.get("restored") is False:
        out += ["", f"Warning: the original build was not reloaded: {report.get('restore_error')}"]
    return "\n".join(out)
