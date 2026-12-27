"""
Per-part value attribution on the live Path of Building bridge.

For a build (the one open in PoB, or a given code/XML) this measures how much
DPS and EHP each part is worth: it removes one part, reloads the edited XML into
PoB, reads PoB's own numbers, and compares them with the intact build.

Data flow:
    build XML --plan_variants()--> [Variant(edit)]
    for each variant: edit a copy of the XML -> client.load_build -> wait for the
    unique build name -> client.get_output(METRIC_KEYS) -> measurement
    measurements --build_report()--> dict --format_report()--> markdown

Method (fixes the limits found in the 2026-12-15 sweep of 80 live builds):
  * The baseline is the SECOND load of the unedited XML. The first load of a
    build can differ from later reloads by 0.3-1.3%, which made no-op removals
    look like gains. The first-vs-second gap is reported as the noise floor.
  * Copies of the same unique (two Greentusks) are removed together; removing
    one copy shows 0 because the other still applies.
  * Jewels are removed by emptying the socket's item, never by deallocating the
    socket node (which drops every node that hangs off it).
  * Skills granted by an item or passive (Murkshaft's toad, Explosive
    Concoction) are removed through their source; disabling the granted gem does
    nothing because PoB re-creates it.
  * Weapon swap slots are included.
  * The neutral-config variant keeps config conditions that an equipped item
    makes permanent ("You count as on Low Life").
  * CombinedDPS, TotalDPS, ailment/DoT DPS and AverageHit are all reported and
    labelled. When PoB shows an average hit instead of a rate for the main
    skill, CombinedDPS is converted to damage per second and the report says so.
  * Every measurement is of the same skill. PoB shows another skill when a
    removal shifts or drops skill groups; the main skill is then found again by
    name, or counted as 0 damage when it no longer exists.
  * The build's other skills (auras, curses, buffs) are removed one group at a time.
  * Area, projectile and duration supports are labelled "not measured by
    single-target DPS"; negative losses are reported as "costs you DPS".
"""

from __future__ import annotations

import base64
import logging
import re
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

try:
    from .client import settle_numbers
    from .open_build import KeptBuild
    from .untrusted_text import inflate
except ImportError:  # direct execution
    from src.pob.client import settle_numbers  # type: ignore
    from src.pob.open_build import KeptBuild  # type: ignore
    from src.pob.untrusted_text import inflate  # type: ignore

logger = logging.getLogger(__name__)

# This many failures one after the other mean that PoB is gone, not that a part is odd.
MAX_ERRORS_IN_ROW = 5

# Output fields read from PoB for every measurement.
METRIC_KEYS = [
    "CombinedDPS",
    "TotalDPS",
    "FullDPS",
    "AverageHit",
    "AverageDamage",
    "TotalDotDPS",
    "WithDotDPS",
    "PoisonDPS",
    "IgniteDPS",
    "BleedDPS",
    "ImpaleDPS",
    "CullingDPS",
    "ReservationDpsMultiplier",
    "Speed",
    "CritChance",
    "Life",
    "EnergyShield",
    "Mana",
    "TotalEHP",
]

# Metrics a removal is scored on (loss % vs the baseline).
LOSS_METRICS = ["CombinedDPS", "TotalDPS", "TotalDotDPS", "AverageHit", "TotalEHP"]

# Config inputs that assume a favourable situation (enemy ignited, charges,
# buffs up). Removing them gives the "neutral config" number.
FAVOURABLE_CONFIG = re.compile(
    r"^(minions?)?(condition|multiplier|buff|(use|override)\w*charges$|banner(planted|valour)$"
    r"|winddancerstacks$|enemycriticalweaknessstacks$)",
    re.I,
)
# Settings that mean nothing without another one: measured together with it.
_BELONGS_TO = {
    "bannerValour": "bannerPlanted",
    "overridePowerCharges": "usePowerCharges",
    "overrideFrenzyCharges": "useFrenzyCharges",
    "overrideEnduranceCharges": "useEnduranceCharges",
    "enemyCriticalWeaknessStacks": "conditionEnemyCriticalWeakness",
}
RECENTLY_S = 4.0  # keywords.json: "Recently refers to the past 4 seconds."
_SETTING_NOTES = {
    "bannerPlanted": "A banner can only be placed at full Glory, which you gain by attacking "
    "monsters while it is active.",
}

# Item/passive text that makes a config condition permanent, so the neutral
# config must keep that input. (pattern on mod text, config input names)
# Anchored on "You ..." so enemy-side lines ("Enemies in your Presence count as
# being on Low Life", "Targets you Fully Armour Break count as on Full Life")
# do not keep the player's condition. 1.0 game text uses both wordings:
# "You count as on Low Life ..." and "You are considered on Low Life ...".
_YOU_COUNT_AS = r"^you (count as|are considered) (being )?on "
PERMANENT_CONDITION_RULES: List[Tuple[re.Pattern, Tuple[str, ...]]] = [
    (re.compile(_YOU_COUNT_AS + r"low life", re.I), ("conditionLowLife",)),
    (re.compile(_YOU_COUNT_AS + r"full life", re.I), ("conditionFullLife",)),
    (re.compile(_YOU_COUNT_AS + r"full energy shield", re.I), ("conditionFullEnergyShield",)),
    (re.compile(_YOU_COUNT_AS + r"full mana", re.I), ("conditionFullMana",)),
    (
        re.compile(r"fewer enemies to be surrounded", re.I),
        ("conditionSurrounded", "multiplierNearbyEnemies"),
    ),
]

# Support tags whose value single-target DPS cannot see.
UNMEASURED_SUPPORT_TAGS = {"area", "aoe", "projectile", "duration"}
UNMEASURED_NAME_HINT = re.compile(
    r"(area|projectile|pierce|fork|chain|multishot|scattershot|duration|cascade|"
    r"persistence|barrage)",
    re.I,
)

# Variant metadata copied into each report row.
ROW_META_KEYS = (
    "setting",
    "slots",
    "node_id",
    "unmeasured",
    "inactive_weapon_set",
    "dependents",
    "grants",
)

# A 0-change removal within this fraction is reported as "no measurable effect".
DEFAULT_NOISE_FLOOR_PCT = 0.3


# ---------------------------------------------------------------------------
# Decoding and XML helpers
# ---------------------------------------------------------------------------


def decode_pob_code(code: str) -> str:
    """Decode a PoB share code (url-safe base64 + zlib) to XML text."""
    code = re.sub(r"\s+", "", code or "")
    if not code:
        raise ValueError("Empty PoB code")
    padded = code.replace("+", "-").replace("/", "_") + "=" * (-len(code) % 4)
    try:
        return inflate(base64.urlsafe_b64decode(padded)).decode("utf-8")
    except (ValueError, zlib.error) as e:
        raise ValueError(f"Not a valid PoB code: {e}") from e


def _active_child(parent: Optional[ET.Element], tag: str, attr: str) -> Optional[ET.Element]:
    """Return the active <tag> child (by parent's active attr), else the first, else parent."""
    if parent is None:
        return None
    children = parent.findall(tag)
    if not children:
        return parent
    wanted = parent.get(attr)
    for child in children:
        if wanted is not None and child.get("id") == wanted:
            return child
    if wanted and wanted.isdigit() and 0 < int(wanted) <= len(children):
        return children[int(wanted) - 1]
    return children[0]


def item_set_of(root: ET.Element) -> Optional[ET.Element]:
    return _active_child(root.find("Items"), "ItemSet", "activeItemSet")


def spec_of(root: ET.Element) -> Optional[ET.Element]:
    tree = root.find("Tree")
    if tree is None:
        return None
    specs = tree.findall("Spec")
    if not specs:
        return None
    return _active_child(tree, "Spec", "activeSpec")


def skill_set_of(root: ET.Element) -> Optional[ET.Element]:
    return _active_child(root.find("Skills"), "SkillSet", "activeSkillSet")


def config_of(root: ET.Element) -> Optional[ET.Element]:
    return _active_child(root.find("Config"), "ConfigSet", "activeConfigSet")


def item_summary(item_el: ET.Element) -> Dict[str, str]:
    """Rarity, name and base of an <Item> from its text block."""
    lines = [ln.strip() for ln in (item_el.text or "").splitlines() if ln.strip()]
    idx = next((i for i, ln in enumerate(lines) if ln.startswith("Rarity:")), -1)
    rarity = lines[idx].split(":", 1)[1].strip().upper() if idx >= 0 else ""
    name = lines[idx + 1] if 0 <= idx < len(lines) - 1 else ""
    base = name
    if rarity in ("UNIQUE", "RARE") and idx + 2 < len(lines):
        base = lines[idx + 2]
    return {"rarity": rarity, "name": name, "base": base, "text": "\n".join(lines)}


def _item_identity(summary: Dict[str, str]) -> str:
    """Key under which two equipped items count as copies of each other."""
    if summary["rarity"] == "UNIQUE":
        return f"unique:{summary['name']}|{summary['base']}"
    # Non-uniques only match when their full text (minus the unique id) matches.
    text = "\n".join(ln for ln in summary["text"].splitlines() if not ln.startswith("Unique ID:"))
    return f"text:{text}"


def _gem_label(gem: ET.Element) -> str:
    return (
        gem.get("nameSpec")
        or gem.get("skillId")
        or (gem.get("gemId") or "").rsplit("/", 1)[-1]
        or "(unnamed gem)"
    )


# ---------------------------------------------------------------------------
# Build profile (what is in the XML)
# ---------------------------------------------------------------------------


@dataclass
class EquippedGroup:
    """One or more equipped slots holding copies of the same item."""

    label: str
    slots: List[str]
    item_ids: List[str]
    kind: str  # "gear" | "jewel"
    socket_nodes: List[str] = field(default_factory=list)  # tree jewel sockets
    grants: List[str] = field(default_factory=list)


@dataclass
class Variant:
    kind: str
    label: str
    edit: Callable[[ET.Element], None]
    notes: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BuildProfile:
    class_name: str
    ascendancy: str
    level: str
    xml_main_group: int
    groups: List[Dict[str, Any]]
    equipped: List[EquippedGroup]
    item_texts: List[str]
    config_inputs: List[str]
    export_stats: Dict[str, Optional[str]]
    tree_sources: Dict[str, List[str]]  # node id -> skills it grants
    selected_weapon_set: int = 1  # weapon set chosen on PoB's Items tab


def _granted_by_source(skill_set: Optional[ET.Element]) -> Tuple[Dict, Dict]:
    """Map item ids and node ids to the skill groups they grant (XML `source`)."""
    by_item: Dict[str, List[str]] = {}
    by_node: Dict[str, List[str]] = {}
    for grp in skill_set.findall("Skill") if skill_set is not None else []:
        src = grp.get("source") or ""
        gems = grp.findall("Gem")
        name = _gem_label(gems[0]) if gems else grp.get("label") or "granted skill"
        if src.startswith("Item:"):
            parts = src.split(":", 2)
            if len(parts) >= 2:
                by_item.setdefault(parts[1], []).append(name)
        elif src.startswith("Tree:"):
            by_node.setdefault(src.split(":", 1)[1], []).append(name)
    return by_item, by_node


def _load_weapon_set(el: Optional[ET.Element]) -> int:
    """Weapon set selected on the Items tab.

    Per PoB (ItemsTab.lua loadWeaponSet, commit 76a451c47): the active
    <ItemSet>'s weaponSet wins, then the legacy useSecondWeaponSet flag.
    """
    if el is None:
        return 1
    value = el.get("weaponSet") or ""
    if value.isdigit() and int(value) in (1, 2, 3):
        return int(value)
    return 2 if el.get("useSecondWeaponSet") == "true" else 1


def _group_weapon_sets(grp: ET.Element) -> List[bool]:
    """set1..set3 flags of a <Skill>, as PoB's SkillsTab loads them.

    A group saved before set 3 existed (no set3 attribute) is not in set 3 when
    it was limited to set 1 or set 2 (SkillsTab.lua, commit 76a451c47).
    """
    set1 = grp.get("set1") != "false"
    set2 = grp.get("set2") != "false"
    if grp.get("set3") is not None:
        set3 = grp.get("set3") != "false"
    else:
        set3 = set1 and set2
    return [set1, set2, set3]


def profile_build(xml_text: str) -> BuildProfile:
    """Read everything the variant planner needs from the build XML."""
    root = ET.fromstring(xml_text)
    build = root.find("Build")
    if build is None:
        raise ValueError("Not a PoB build XML (no <Build> element)")
    items_root = root.find("Items")
    items = {i.get("id"): i for i in (items_root.findall("Item") if items_root is not None else [])}
    skill_set = skill_set_of(root)
    by_item, by_node = _granted_by_source(skill_set)

    # Equipped slots (all of them, weapon swap included), grouped by copy.
    grouped: Dict[str, EquippedGroup] = {}
    order: List[str] = []
    item_texts: List[str] = []

    def add(key: str, slot: str, iid: str, kind: str, summary: Dict, node: Optional[str]):
        if key not in grouped:
            grouped[key] = EquippedGroup(
                label=summary["name"] or summary["base"] or f"item {iid}",
                slots=[],
                item_ids=[],
                kind=kind,
            )
            order.append(key)
        g = grouped[key]
        g.slots.append(slot)
        if iid not in g.item_ids:
            g.item_ids.append(iid)
            for skill in by_item.get(iid, []):
                if skill not in g.grants:
                    g.grants.append(skill)
        if node:
            g.socket_nodes.append(node)

    item_set = item_set_of(root)
    for slot in item_set.findall("Slot") if item_set is not None else []:
        iid = slot.get("itemId")
        if not iid or iid == "0" or iid not in items:
            continue
        summary = item_summary(items[iid])
        item_texts.append(summary["text"])
        kind = "jewel" if "Jewel Socket" in (slot.get("name") or "") else "gear"
        add(f"{kind}:{_item_identity(summary)}", slot.get("name"), iid, kind, summary, None)

    spec = spec_of(root)
    sockets = spec.find("Sockets") if spec is not None else None
    for so in sockets.findall("Socket") if sockets is not None else []:
        iid = so.get("itemId")
        if not iid or iid == "0" or iid not in items:
            continue
        summary = item_summary(items[iid])
        item_texts.append(summary["text"])
        node = so.get("nodeId")
        add(f"jewel:{_item_identity(summary)}", f"jewel socket {node}", iid, "jewel", summary, node)

    groups = []
    for i, grp in enumerate(skill_set.findall("Skill") if skill_set is not None else [], 1):
        groups.append(
            {
                "index": i,
                "source": grp.get("source"),
                "slot": grp.get("slot"),
                "enabled": grp.get("enabled") != "false",
                "gems": [_gem_label(g) for g in grp.findall("Gem")],
                "gem_enabled": [g.get("enabled") != "false" for g in grp.findall("Gem")],
                "sets": _group_weapon_sets(grp),
            }
        )

    config = config_of(root)
    config_inputs = [
        inp.get("name") or "" for inp in (config.iter("Input") if config is not None else [])
    ]
    stats = {p.get("stat"): p.get("value") for p in build.findall("PlayerStat")}
    minion = {p.get("stat"): p.get("value") for p in build.findall("MinionStat")}
    if not _num(stats.get("CombinedDPS")) and _num(minion.get("CombinedDPS")):
        # a summoner: the damage is the minion's, life and defences stay the character's
        stats.update({k: minion.get(k) for k in ("CombinedDPS", "TotalDPS", "AverageHit")})
    try:
        xml_main = int(build.get("mainSocketGroup") or 1)
    except ValueError:
        xml_main = 1
    return BuildProfile(
        class_name=build.get("className") or "",
        ascendancy=build.get("ascendClassName") or "",
        level=build.get("level") or "",
        xml_main_group=xml_main,
        groups=groups,
        equipped=[grouped[k] for k in order],
        item_texts=item_texts,
        config_inputs=config_inputs,
        export_stats={
            k: stats.get(k)
            for k in ("CombinedDPS", "TotalDPS", "AverageHit", "Life", "EnergyShield", "TotalEHP")
        },
        tree_sources=by_node,
        selected_weapon_set=_load_weapon_set(item_set if item_set is not None else items_root),
    )


def permanent_conditions(texts: Iterable[str]) -> Dict[str, str]:
    """Config inputs that equipped items or allocated passives make permanent.

    Returns {config input name: the mod line that makes it permanent}.
    """
    keep: Dict[str, str] = {}
    for text in texts:
        for line in (text or "").splitlines():
            # PoB item lines can carry {tags:...}/{crafted} prefixes.
            line = re.sub(r"^(\{[^}]*\})+", "", line.strip())
            for pattern, inputs in PERMANENT_CONDITION_RULES:
                if pattern.search(line):
                    for name in inputs:
                        keep.setdefault(name, line.strip())
    return keep


# ---------------------------------------------------------------------------
# XML edits (each variant is one edit of a fresh copy of the base XML)
# ---------------------------------------------------------------------------


def _empty_slots(slot_names: List[str], socket_nodes: List[str]) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        item_set = item_set_of(root)
        for slot in item_set.findall("Slot") if item_set is not None else []:
            if slot.get("name") in slot_names:
                slot.set("itemId", "0")
        spec = spec_of(root)
        sockets = spec.find("Sockets") if spec is not None else None
        for so in sockets.findall("Socket") if sockets is not None else []:
            if so.get("nodeId") in socket_nodes:
                so.set("itemId", "0")

    return edit


def _remove_nodes(node_ids: Set[str]) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        spec = spec_of(root)
        if spec is None:
            return
        kept = [n for n in (spec.get("nodes") or "").split(",") if n and n not in node_ids]
        spec.set("nodes", ",".join(kept))

    return edit


def _disable_gem(group_index: int, gem_index: int) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        skill_set = skill_set_of(root)
        groups = skill_set.findall("Skill") if skill_set is not None else []
        if 0 < group_index <= len(groups):
            gems = groups[group_index - 1].findall("Gem")
            if 0 <= gem_index < len(gems):
                gems[gem_index].set("enabled", "false")

    return edit


def _disable_group(group_index: int) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        skill_set = skill_set_of(root)
        groups = skill_set.findall("Skill") if skill_set is not None else []
        if 0 < group_index <= len(groups):
            groups[group_index - 1].set("enabled", "false")

    return edit


def _without_settings(names: Set[str]) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        config = root.find("Config")
        for parent in list(config.iter()) if config is not None else ():
            for inp in parent.findall("Input"):
                if inp.get("name") in names:
                    parent.remove(inp)

    return edit


def setting_labels(client: Any) -> Dict[str, str]:
    """PoB's own label of every config setting; {} when the addon cannot list them."""
    try:
        options = (client.list_config_options(limit=2000) or {}).get("options") or []
    except Exception as e:  # noqa: BLE001 - the setting's name is a usable label
        logger.info(f"PoB did not list its config settings: {e}")
        return {}
    return {
        o["var"]: re.sub(r"\^x[0-9A-Fa-f]{6}|\^\d", "", o["label"]).strip(" :?")
        for o in options
        if o.get("var") and o.get("label")
    }


def _setting_variants(names: List[str], labels: Dict[str, str]) -> List[Variant]:
    """One variant per favourable setting, with the settings that depend on it."""
    together: Dict[str, List[str]] = {}
    for name in dict.fromkeys(names):
        owner = _BELONGS_TO.get(name, name)
        together.setdefault(owner if owner in names else name, []).append(name)
    return [
        Variant(
            "setting",
            labels.get(owner) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", owner),
            _without_settings(set(members)),
            [_SETTING_NOTES[owner]] if owner in _SETTING_NOTES else [],
            {"setting": owner},
        )
        for owner, members in together.items()
    ]


# What a player has to keep up, in the words for a one-line note.
_UPKEEP = {
    "usePowerCharges": "Power Charges",
    "useFrenzyCharges": "Frenzy Charges",
    "useEnduranceCharges": "Endurance Charges",
    "bannerPlanted": "a planted banner",
    "buffArcaneSurge": "Arcane Surge",
    "multiplierRage": "Rage",
}


def upkeep_note(xml_text: str) -> str:
    """One line on the charges and buffs that the PoB settings count as always on."""
    try:
        config = config_of(ET.fromstring(xml_text))
    except ET.ParseError:  # only PoB has to understand the build
        return ""
    on = {
        inp.get("name")
        for inp in (config.iter("Input") if config is not None else ())
        if inp.get("boolean") != "false" and inp.get("number") != "0"
    }
    names = [words for name, words in _UPKEEP.items() if name in on]
    if not names:
        return ""
    return (
        f"The build's PoB settings also count as always on: {', '.join(names)}. "
        "pob_attribute_damage shows what each is worth."
    )


def crit_recently_note(output: Dict[str, Any]) -> str:
    """How likely the main skill is to have crit within the time "Recently" covers."""
    crit, rate = output.get("CritChance") or 0, output.get("Speed") or 0
    if crit <= 0:
        return "PoB shows a 0% critical hit chance for the main skill."
    if rate <= 0:
        return ""
    chance = 1 - (1 - min(crit, 100) / 100) ** (rate * RECENTLY_S)
    return (
        f"With {crit:.1f}% critical hit chance and {rate:.2f} uses per second, true about "
        f"{chance:.0%} of the time (one hit per use; more hits make it likelier)."
    )


def _neutral_config(keep: Set[str]) -> Callable[[ET.Element], None]:
    def edit(root: ET.Element) -> None:
        config = root.find("Config")
        if config is None:
            return
        for parent in list(config.iter()):
            for inp in list(parent.findall("Input")):
                name = inp.get("name") or ""
                if FAVOURABLE_CONFIG.match(name) and name not in keep:
                    parent.remove(inp)

    return edit


def apply_variant(xml_text: str, variant: Variant) -> str:
    root = ET.fromstring(xml_text)
    variant.edit(root)
    return ET.tostring(root, encoding="unicode")


# ---------------------------------------------------------------------------
# Variant planning
# ---------------------------------------------------------------------------


def _support_is_unmeasured(name: str, tags_for: Callable[[str], Set[str]]) -> bool:
    try:
        tags = {t.lower() for t in (tags_for(name) or set())}
    except Exception:  # noqa: BLE001 - tag lookup is best effort
        tags = set()
    if tags:
        return bool(tags & UNMEASURED_SUPPORT_TAGS)
    return bool(UNMEASURED_NAME_HINT.search(name or ""))


def slot_weapon_set(slot_name: str) -> Optional[int]:
    """Weapon set of a slot: 'Weapon 1' -> 1, 'Weapon 1 Swap' -> 2, 'Weapon 1 Set 3' -> 3."""
    m = re.match(r"^Weapon \d( Swap| Set 3)?$", slot_name or "")
    if not m:
        return None
    return {None: 1, " Swap": 2, " Set 3": 3}[m.group(1)]


def main_weapon_set(profile: BuildProfile, main_idx: int) -> int:
    """Weapon set PoB calculates the main skill with.

    Per PoB (CalcSetup.lua initEnv, commit 76a451c47): a group enabled for one
    set uses it; a group enabled for several follows the Items tab selection.
    """
    if 0 < main_idx <= len(profile.groups):
        enabled = [
            n for n, on in zip((1, 2, 3), profile.groups[main_idx - 1].get("sets") or []) if on
        ]
        if len(enabled) == 1:
            return enabled[0]
        if profile.selected_weapon_set in enabled or not enabled:
            return profile.selected_weapon_set
        return enabled[0]
    return profile.selected_weapon_set


def resolve_main_group(profile: BuildProfile, live_skill_name: Optional[str]) -> Tuple[int, str]:
    """Pick the XML group that holds the main skill.

    The XML mainSocketGroup is right for edits of the XML itself, but PoB can
    reorder groups on load (item-granted groups are added/removed), so check it
    against the live main-skill name and search the other groups on a mismatch.
    """
    idx = profile.xml_main_group
    if not live_skill_name or not profile.groups:
        return idx, ""
    want = live_skill_name.strip().lower()

    def holds(group: Dict) -> bool:
        return any((g or "").strip().lower() == want for g in group["gems"])

    if 0 < idx <= len(profile.groups) and holds(profile.groups[idx - 1]):
        return idx, ""
    for group in profile.groups:
        if group["enabled"] and holds(group):
            return group["index"], (
                f"PoB's main skill '{live_skill_name}' is in XML group {group['index']}, "
                f"not the saved mainSocketGroup {idx}; using group {group['index']}."
            )
    return idx, (
        f"PoB's main skill '{live_skill_name}' is created by another gem, item or passive; gem "
        f"rows are for the saved main group {idx}."
    )


def plan_variants(
    xml_text: str,
    tree_nodes: Optional[List[Dict[str, Any]]] = None,
    live_skill_name: Optional[str] = None,
    tags_for: Optional[Callable[[str], Set[str]]] = None,
    include_notables: bool = False,
) -> Tuple[List[Variant], Dict[str, Any]]:
    """Plan every one-part-removed variant of the build.

    Args:
        xml_text: base build XML.
        tree_nodes: allocated nodes from the bridge's get_passive_tree (id, name,
            isKeystone, isNotable, ascendancyName, stats, depends).
        live_skill_name: PoB's main skill name after load.
        tags_for: support name -> gem tags (for the "not measured" label).
        include_notables: also remove every non-ascendancy notable.
    Returns:
        (variants, plan info for the report)
    """
    tags_for = tags_for or (lambda _name: set())
    profile = profile_build(xml_text)
    tree_nodes = tree_nodes or []
    node_by_id = {str(n.get("id")): n for n in tree_nodes}
    variants: List[Variant] = []
    info: Dict[str, Any] = {"warnings": []}

    # 1. Neutral config, keeping conditions that items/passives make permanent.
    passive_texts = ["\n".join(n.get("stats") or []) for n in tree_nodes]
    keep = permanent_conditions(profile.item_texts + passive_texts)
    removed_inputs = [
        n for n in profile.config_inputs if FAVOURABLE_CONFIG.match(n) and n not in keep
    ]
    kept_inputs = {n: why for n, why in keep.items() if n in profile.config_inputs}
    info["neutral_config"] = {"removed": removed_inputs, "kept_permanent": kept_inputs}
    if removed_inputs:
        notes = [f"Removed {len(removed_inputs)} favourable config input(s)."]
        if kept_inputs:
            notes.append(
                "Kept (made permanent by your gear/passives): " + ", ".join(sorted(kept_inputs))
            )
        variants.append(
            Variant(
                "config",
                "neutral config (favourable conditions off)",
                _neutral_config(set(keep)),
                notes,
            )
        )

    # 2. Main skill group gems.
    main_idx, warning = resolve_main_group(profile, live_skill_name)
    if warning:
        info["warnings"].append(warning)
    info["main_group_xml_index"] = main_idx
    if 0 < main_idx <= len(profile.groups):
        group = profile.groups[main_idx - 1]
        for gi, gem_name in enumerate(group["gems"]):
            if not group["gem_enabled"][gi]:
                continue  # already off: removing it changes nothing
            if gi == 0 and group["source"] and not group["source"].startswith("Default"):
                # Granted active skill: PoB re-creates it, so remove its source instead.
                continue
            notes, meta = [], {"group": main_idx, "gem_index": gi}
            if gi > 0 and _support_is_unmeasured(gem_name, tags_for):
                notes.append(
                    "Area/projectile/duration support: single-target DPS does not see "
                    "that part of its value, so it can be worth more than shown."
                )
                meta["unmeasured"] = True
            label = gem_name if gi > 0 else f"{gem_name} (main group's first gem)"
            variants.append(Variant("gem", label, _disable_gem(main_idx, gi), notes, meta))

    # 2b. The other skills the player socketed (auras, curses, buffs), one group at a time.
    # Granted groups are measured through their item or passive instead.
    for group in profile.groups:
        on = [name for name, enabled in zip(group["gems"], group["gem_enabled"]) if enabled]
        granted = group["source"] and not group["source"].startswith("Default")
        if group["index"] == main_idx or granted or not group["enabled"] or not on:
            continue
        notes = [f"Whole group removed, with {', '.join(on[1:])}."] if len(on) > 1 else []
        variants.append(
            Variant(
                "skill", on[0], _disable_group(group["index"]), notes, {"group": group["index"]}
            )
        )

    # 3. Equipped items: copies together, jewels by emptying the socket.
    active_set = main_weapon_set(profile, main_idx)
    info["weapon_set"] = active_set
    for eq in profile.equipped:
        notes = []
        sets = {slot_weapon_set(slot) for slot in eq.slots} - {None}
        if sets and active_set not in sets:
            notes.append(
                f"Weapon set {'/'.join(str(x) for x in sorted(sets))} is not the set the main "
                f"skill uses (set {active_set}), so 0 DPS is expected."
            )
            inactive = True
        else:
            inactive = False
        label = eq.label
        if len(eq.slots) > 1:
            label = f"{len(eq.slots)}x {eq.label}"
            notes.append(f"All copies removed together ({', '.join(eq.slots)}).")
        else:
            label = f"{eq.slots[0]}: {eq.label}"
        if eq.socket_nodes:
            notes.append("Jewel removed by emptying its socket (the socket node stays allocated).")
        if eq.grants:
            notes.append("Also removes the skill(s) it grants: " + ", ".join(eq.grants) + ".")
        variants.append(
            Variant(
                eq.kind,
                label,
                _empty_slots(eq.slots, eq.socket_nodes),
                notes,
                {"slots": eq.slots, "grants": eq.grants, "inactive_weapon_set": inactive},
            )
        )

    # 4. Passive nodes: keystones, ascendancy notables, skill-granting nodes.
    socket_nodes = {n for eq in profile.equipped for n in eq.socket_nodes}
    chosen: List[Tuple[str, Dict[str, Any], str]] = []
    for nid, node in node_by_id.items():
        if node.get("isAscendancyStart") or nid in socket_nodes:
            continue
        if node.get("isKeystone"):
            chosen.append((nid, node, "keystone"))
        elif node.get("ascendancyName") and node.get("isNotable"):
            chosen.append((nid, node, "ascendancy"))
        elif nid in profile.tree_sources:
            chosen.append((nid, node, "passive"))
        elif include_notables and node.get("isNotable"):
            chosen.append((nid, node, "notable"))
    for nid in profile.tree_sources:
        if nid not in node_by_id:
            chosen.append((nid, {"id": nid, "name": f"node {nid}"}, "passive"))

    for nid, node, kind in chosen:
        depends = [str(d) for d in (node.get("depends") or []) if str(d) != nid]
        notes = []
        if depends:
            names = [node_by_id.get(d, {}).get("name") or d for d in depends]
            shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
            notes.append(f"Also removes {len(depends)} node(s) that path through it: {shown}.")
        elif "depends" not in node:
            info["dependents_unknown"] = True
        grants = profile.tree_sources.get(nid, [])
        if grants:
            notes.append("Also removes the skill(s) it grants: " + ", ".join(grants) + ".")
        variants.append(
            Variant(
                kind,
                node.get("name") or f"node {nid}",
                _remove_nodes({nid, *depends}),
                notes,
                {"node_id": nid, "dependents": depends, "grants": grants},
            )
        )

    info["profile"] = {
        "class": profile.class_name,
        "ascendancy": profile.ascendancy,
        "level": profile.level,
        "xml_main_group": profile.xml_main_group,
        "export_stats": profile.export_stats,
    }
    return variants, info


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def minion_note(name: str, limit: Any = None) -> str:
    """Whose damage a summoner's DPS is; PoB calculates it for a single minion."""
    count = f" (the build can have {limit:g})" if (_num(limit) or 0) > 1 else ""
    return f"The damage is that of ONE minion, {name}{count}, not of the character."


TOTEM_NOTE = "The damage is that of ONE totem; more totems at once multiply it."


def describe_dps(output: Dict[str, Any], show_average: Optional[bool] = None) -> Dict[str, Any]:
    """Label what PoB's CombinedDPS means for this skill (``output`` may name the minion).

    PoB sets CombinedDPS = AverageDamage (no rate, no DoT) for skills it shows
    as an average hit (skillData.showAverage). Ranking those by "DPS" silently
    ranks by hit size, so call it out.
    """
    combined = _num(output.get("CombinedDPS")) or 0.0
    total = _num(output.get("TotalDPS")) or 0.0
    avg_dmg = _num(output.get("AverageDamage"))
    dot = _num(output.get("TotalDotDPS")) or 0.0
    per_hit = bool(output.get("PerHitInPoB"))
    if per_hit:
        show_average = False
    elif show_average is None:
        show_average = (
            combined > 0
            and total == 0
            and avg_dmg is not None
            and abs(combined - avg_dmg) <= max(1e-6 * combined, 1e-6)
        )
    if combined <= 0:
        meaning = (
            "PoB computes no damage for the main skill (CombinedDPS is 0 or missing). "
            "Select a damage skill as the main skill in PoB to see DPS values."
        )
        kind = "none"
    elif show_average:
        meaning = (
            "PoB shows an AVERAGE HIT for this skill, not a rate: CombinedDPS equals "
            "AverageDamage, so its losses are losses of hit size, not DPS. PoB leaves "
            "ailment/DoT DPS out of CombinedDPS here; read the DoT DPS column for it."
        )
        kind = "average_hit"
    elif dot > 0 and dot >= 0.5 * combined:
        meaning = "Most damage is ailment/DoT (TotalDotDPS); CombinedDPS includes it."
        kind = "dot"
    else:
        meaning = "CombinedDPS = hit DPS + ailment/DoT DPS (PoB's main number)."
        kind = "dps"
    if per_hit:
        meaning += (
            f" PoB itself shows one average hit ({_fmt(avg_dmg)}) for this skill; here it is "
            "turned into damage per second."
        )
    if kind != "none" and output.get("MinionName"):
        meaning += " " + minion_note(output["MinionName"], output.get("ActiveMinionLimit"))
    if kind != "none" and output.get("UsedByTotem"):
        meaning += " " + TOTEM_NOTE
    return {"kind": kind, "meaning": meaning, "show_average": bool(show_average)}


def per_second(out: Dict[str, Any]) -> Dict[str, Any]:
    """``out`` with CombinedDPS as damage per second, also for skills PoB shows per hit.

    For those (skillData.showAverage: Sunder, Viper Strike...) PoB's CombinedDPS is one
    average hit without damage over time, so attack speed looks worthless, and a support
    that adds a cooldown looks like a huge gain because PoB then switches to a rate.
    Per PoB CalcOffence.lua (76a451c47, "Calculate combined DPS estimate"):
        CombinedDPS = (AverageDamage or TotalDPS + TotalDotDPS, + ImpaleDPS)
                      * cull * ReservationDpsMultiplier
        CullingDPS  = the bracket * (cull - 1)
    Sets "PerHitInPoB" when the number was converted.
    """
    combined = float(out.get("CombinedDPS") or 0)
    average = float(out.get("AverageDamage") or 0)
    if not combined or not average:
        return out
    impale = float(out.get("ImpaleDPS") or 0)
    rate = float(out.get("TotalDPS") or 0) + float(out.get("TotalDotDPS") or 0)
    before_cull = combined / float(out.get("ReservationDpsMultiplier") or 1) - float(
        out.get("CullingDPS") or 0
    )
    close = 1e-6 * combined
    if abs(before_cull - average - impale) > close or abs(before_cull - rate - impale) <= close:
        return out
    rate += impale * float(out.get("Speed") or 0)
    return {**out, "CombinedDPS": rate * combined / before_cull, "PerHitInPoB": True}


def show_skill(client: Any, skill: str, groups: Iterable[int]) -> Optional[int]:
    """Display ``skill`` from the first of ``groups`` that holds it; its group, or None."""
    tried: Set[int] = set()
    for grp in groups:
        if grp in tried:
            continue
        tried.add(grp)
        try:
            skills = (client.get_skill_parts(grp) or {}).get("skills") or []
        except Exception:  # noqa: BLE001 - group does not exist
            continue
        for k, entry in enumerate(skills, 1):
            if entry.get("name") == skill:
                client.set_displayed_skill(grp, k)
                return grp
    return None


# Outputs that belong to the main skill: 0 when a removal leaves the build without it.
SKILL_METRICS = METRIC_KEYS[: METRIC_KEYS.index("Speed") + 1]
SCAN_GROUPS = 30


class BuildLoadTimeout(RuntimeError):
    pass


class LiveMeasurer:
    """Loads XML into the live PoB and reads outputs. Wraps a PoBClient."""

    def __init__(self, client: Any, load_timeout: float = 45.0, poll: float = 0.1):
        self.client = client
        self.load_timeout = load_timeout
        self.poll = poll
        self._counter = 0
        self.loads = 0
        # Decided on the first measurement and kept for every later one, so a
        # row never compares AverageDamage against a baseline AverageHit.
        self.average_hit_from_damage: Optional[bool] = None
        self.skill: Optional[str] = None  # main skill of the first measurement
        self.skill_gone = False  # the last measurement no longer had that skill

    def load(self, xml_text: str, settle: bool = True) -> None:
        """Load XML and block until PoB reports the new build (loads are queued to a frame).

        ``settle=False`` is for callers that select a skill next, which recalculates too.
        """
        self._counter += 1
        name = f"mcp-attribution-{int(time.time())}-{self._counter}"
        self.client.load_build(xml=xml_text, name=name)
        self.loads += 1
        deadline = time.monotonic() + self.load_timeout
        while time.monotonic() < deadline:
            if (self.client.ping() or {}).get("build_name") == name:
                if settle:
                    settle_numbers(self.client)
                return
            time.sleep(self.poll)
        raise BuildLoadTimeout(
            f"Path of Building did not finish loading within {self.load_timeout:.0f}s"
        )

    def measure(self, xml_text: str) -> Dict[str, Optional[float]]:
        self.load(xml_text)
        self._show_main_skill()
        out = self.client.get_output(METRIC_KEYS) or {}
        values = {k: _num(out.get(k)) for k in METRIC_KEYS}
        if self.average_hit_from_damage is None:
            # PoB leaves AverageHit unset for some skills (dual-wield attacks keep it
            # per hand); AverageDamage (average hit x hit chance) is the closest.
            self.average_hit_from_damage = (
                values["AverageHit"] is None and values["AverageDamage"] is not None
            )
        if self.average_hit_from_damage:
            values["AverageHit"] = values["AverageDamage"]
        if self.skill_gone:
            values.update({k: 0.0 for k in SKILL_METRICS})
        return per_second(values)

    def _show_main_skill(self) -> None:
        """Make PoB display the skill of the first measurement; sets ``skill_gone``."""
        self.skill_gone = False
        info = main_skill_info(self.client)
        name = info.get("skill_name")
        if self.skill is None or name == self.skill or (not name and info.get("error")):
            self.skill = self.skill or name
            return
        found = show_skill(self.client, self.skill, range(1, SCAN_GROUPS + 1))
        self.skill_gone = found is None


def main_skill_info(client: Any) -> Dict[str, Any]:
    """PoB's live main skill: name, socket group index and showAverage.

    Uses the bridge's get_main_skill (addon 1.2.0+). Older addons fall back to
    get_skills (PoB's own mainSocketGroup) + get_skill_parts on THAT index;
    never the XML index, which item-granted groups can shift.
    """
    try:
        info = client.get_main_skill()
        if isinstance(info, dict) and info.get("skill_name"):
            return info
    except Exception as e:  # noqa: BLE001 - older addon: fall back
        logger.debug(f"get_main_skill unavailable: {e}")
    info: Dict[str, Any] = {}
    try:
        skills = client.get_skills() or {}
        group = skills.get("mainSocketGroup")
        info["main_socket_group"] = group
        if group:
            parts = client.get_skill_parts(group) or {}
            for skill in parts.get("skills") or []:
                if skill.get("is_main"):
                    info["skill_name"] = skill.get("name")
                    break
    except Exception as e:  # noqa: BLE001 - diagnostic only
        info["error"] = str(e)
    return info


def _loss_pct(base: Optional[float], value: Optional[float]) -> Optional[float]:
    if base is None or value is None or base == 0:
        return None
    return round((base - value) / base * 100.0, 2)


def run_attribution(
    client: Any,
    xml_text: Optional[str] = None,
    *,
    tags_for: Optional[Callable[[str], Set[str]]] = None,
    include_notables: bool = False,
    max_variants: int = 80,
    restore: bool = True,
    load_timeout: float = 45.0,
    measurer: Optional[LiveMeasurer] = None,
) -> Dict[str, Any]:
    """Measure every part of a build on the live PoB bridge.

    Args:
        client: PoBClient (or a compatible fake).
        xml_text: build XML; None = the build currently open in PoB.
        tags_for: support name -> gem tags.
        include_notables: also measure each non-ascendancy notable.
        max_variants: cap on the number of removals measured.
        restore: reload the original build at the end.
    """
    started = time.monotonic()
    original_name = None
    original_xml = None
    if xml_text is None or restore:
        try:
            original_name = (client.ping() or {}).get("build_name")
            original_xml = (client.get_build("xml") or {}).get("xml")
        except Exception as e:  # noqa: BLE001 - no build open is fine when xml is given
            if xml_text is None:
                raise
            logger.info(f"No open build to restore afterwards: {e}")
    if xml_text is None:
        if not original_xml:
            raise ValueError("No build is open in Path of Building (get_build returned no XML)")
        xml_text = original_xml
    profile_build(xml_text)  # validate before touching PoB

    m = measurer or LiveMeasurer(client, load_timeout=load_timeout)
    report: Dict[str, Any] = {}
    with KeptBuild(client, original_xml if restore else None, original_name) as open_build:
        first = m.measure(xml_text)
        baseline = m.measure(xml_text)  # the second load is the baseline
        skill = main_skill_info(client)
        try:
            tree = client.get_passive_tree() or {}
        except Exception as e:  # noqa: BLE001 - nodes are optional
            tree = {}
            logger.warning(f"get_passive_tree failed: {e}")

        variants, info = plan_variants(
            xml_text,
            tree_nodes=tree.get("nodes") or [],
            live_skill_name=skill.get("skill_name"),
            tags_for=tags_for,
            include_notables=include_notables,
        )
        skipped = max(0, len(variants) - max_variants)
        variants = variants[:max_variants]
        # Outside the cap: a build has few settings, and they can decide the whole number.
        removed = info["neutral_config"]["removed"]
        variants += _setting_variants(removed, setting_labels(client) if removed else {})

        noise = 0.0
        for key in ("CombinedDPS", "TotalEHP"):
            gap = _loss_pct(baseline.get(key), first.get(key))
            if gap is not None:
                noise = max(noise, abs(gap))
        noise_floor = max(noise, DEFAULT_NOISE_FLOOR_PCT)

        rows = []
        errors_in_row = 0
        for v in variants:
            row: Dict[str, Any] = {"kind": v.kind, "label": v.label, "notes": list(v.notes)}
            row.update({k: val for k, val in v.meta.items() if k in ROW_META_KEYS})
            try:
                out = m.measure(apply_variant(xml_text, v))
            except BuildLoadTimeout:
                raise
            except Exception as e:  # noqa: BLE001 - one bad variant must not stop the run
                row["error"] = f"{type(e).__name__}: {e}"
                rows.append(row)
                errors_in_row += 1
                if errors_in_row >= MAX_ERRORS_IN_ROW:
                    raise RuntimeError(
                        f"{errors_in_row} measurements failed in a row; last: {e}"
                    ) from e
                continue
            errors_in_row = 0
            row["values"] = out
            row["loss_pct"] = {k: _loss_pct(baseline.get(k), out.get(k)) for k in LOSS_METRICS}
            dps_loss = row["loss_pct"].get("CombinedDPS")
            if v.meta.get("setting") == "conditionCritRecently":
                row["notes"] += filter(None, [crit_recently_note(baseline)])
            if m.skill_gone:
                row["notes"].append("The build no longer has the main skill without this part.")
            if row.get("inactive_weapon_set") and abs(dps_loss or 0) >= noise_floor:
                row["notes"][0] = row["notes"][0].replace(
                    ", so 0 DPS is expected.",
                    ", but it still affects the main skill"
                    + (" (see the skill it grants)." if row.get("grants") else "."),
                )
            if dps_loss is not None and dps_loss < -noise_floor and v.kind != "setting":
                row["notes"].append(
                    f"Removing this RAISES CombinedDPS by {-dps_loss:.1f}%: PoB says this part "
                    "costs you DPS."
                )
            rows.append(row)

        report = {
            "baseline": baseline,
            "first_load": first,
            "noise_floor_pct": round(noise_floor, 2),
            "main_skill": skill,
            "dps_meaning": describe_dps(
                {
                    **baseline,
                    "MinionName": skill.get("minion_name"),
                    "ActiveMinionLimit": skill.get("minion_limit"),
                    "UsedByTotem": skill.get("used_by_totem"),
                },
                skill.get("show_average"),
            ),
            "variants": rows,
            "skipped_variants": skipped,
            "average_hit_from_damage": bool(m.average_hit_from_damage),
            **info,
        }
        neutral = next((r for r in rows if r["kind"] == "config" and "values" in r), None)
        report["neutral_config_dps"] = neutral["values"].get("CombinedDPS") if neutral else None
    report.update(open_build.result)
    report["loads"] = m.loads
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    if abs(value) >= 100:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:+.1f}%"


def _format_settings(report: Dict[str, Any], noise: float) -> List[str]:
    """What each favourable PoB setting is worth on its own."""
    rows = [r for r in report.get("variants") or [] if r["kind"] == "setting" and "values" in r]
    if not rows:
        return []

    def effect(r: Dict[str, Any]) -> float:
        return max(abs(r["loss_pct"].get(k) or 0) for k in ("CombinedDPS", "TotalEHP"))

    shown = sorted((r for r in rows if effect(r) >= noise), key=lambda r: -effect(r))
    idle = [r["label"] for r in rows if effect(r) < noise]
    out = ["", "## What the PoB settings assume, and what each is worth", ""]
    if shown:
        out += [
            "PoB counts these as always true. Check that you keep them up; the numbers do not "
            "add up, because settings work together.",
            "",
            "| Setting | CombinedDPS without it | TotalEHP without it | Notes |",
            "|---|---|---|---|",
        ]
        for r in shown:
            dps, ehp = (r["loss_pct"].get(k) for k in ("CombinedDPS", "TotalEHP"))
            out.append(
                f"| {r['label']} | {_pct(None if dps is None else 0 - dps)} "
                f"| {_pct(None if ehp is None else 0 - ehp)} | {' '.join(r.get('notes') or [])} |"
            )
        out.append("")
    if idle:
        out.append(f"No measurable effect: {', '.join(idle)}.")
    return out


def format_report(report: Dict[str, Any], top: int = 60) -> str:
    """Render the attribution report as markdown."""
    base = report.get("baseline") or {}
    prof = report.get("profile") or {}
    skill = report.get("main_skill") or {}
    meaning = report.get("dps_meaning") or {}
    noise = report.get("noise_floor_pct", DEFAULT_NOISE_FLOOR_PCT)
    lines = [
        "# Per-part value (measured in Path of Building)",
        "",
        f"Build: {prof.get('ascendancy') or prof.get('class') or '?'} level {prof.get('level') or '?'}; "
        f"main skill: {skill.get('skill_name') or 'unknown'}"
        + (
            f" (PoB socket group {skill.get('main_socket_group')})"
            if skill.get("main_socket_group")
            else ""
        ),
        "",
        "## Baseline (second load of the unedited build)",
        f"- CombinedDPS, as imported: {_fmt(base.get('CombinedDPS'))}",
    ]
    neutral = report.get("neutral_config_dps")
    if neutral is not None:
        loss = _loss_pct(base.get("CombinedDPS"), neutral)
        lines.append(
            f"- CombinedDPS, neutral config: {_fmt(neutral)} "
            f"({_pct(None if loss is None else -loss)} vs imported)"
        )
    else:
        lines.append("- CombinedDPS, neutral config: n/a (no favourable config inputs to remove)")
    lines += [
        f"- TotalDPS (hit): {_fmt(base.get('TotalDPS'))}",
        f"- Ailment/DoT DPS (TotalDotDPS): {_fmt(base.get('TotalDotDPS'))}"
        + (
            f" (poison {_fmt(base.get('PoisonDPS'))}, ignite {_fmt(base.get('IgniteDPS'))}, "
            f"bleed {_fmt(base.get('BleedDPS'))})"
            if any(base.get(k) for k in ("PoisonDPS", "IgniteDPS", "BleedDPS"))
            else ""
        ),
        f"- AverageHit: {_fmt(base.get('AverageHit'))}"
        + (
            " (PoB gave no AverageHit for this skill; AverageDamage = hit x hit chance shown)"
            if report.get("average_hit_from_damage")
            else ""
        ),
    ]
    if (base.get("FullDPS") or 0) > 0:
        lines.append(f"- FullDPS: {_fmt(base.get('FullDPS'))}")
    lines += [
        f"- Life {_fmt(base.get('Life'))}, ES {_fmt(base.get('EnergyShield'))}, "
        f"TotalEHP {_fmt(base.get('TotalEHP'))}",
        f"- What CombinedDPS means here: {meaning.get('meaning', 'n/a')}",
        f"- Noise floor: {noise:.2f}% (first load vs second load, minimum "
        f"{DEFAULT_NOISE_FLOOR_PCT}%; smaller changes are noise)",
    ]
    exp = prof.get("export_stats") or {}
    if exp.get("CombinedDPS") or exp.get("TotalDPS"):
        lines.append(
            f"- Saved in the build file (may be from another PoB version): CombinedDPS "
            f"{exp.get('CombinedDPS') or 'not saved'}, TotalDPS {exp.get('TotalDPS') or 'not saved'}"
        )
    nc = report.get("neutral_config") or {}
    if nc.get("kept_permanent"):
        kept = "; ".join(f"{k} ({v})" for k, v in nc["kept_permanent"].items())
        lines.append(f"- Neutral config kept these because your gear makes them permanent: {kept}")
    if report.get("dependents_unknown"):
        lines.append(
            "- Removing a passive also removes the nodes that path only through it; the running "
            "bridge addon cannot list them (restart PoB to load addon 1.2.0)."
        )
    for w in report.get("warnings") or []:
        lines.append(f"- Warning: {w}")

    lines += _format_settings(report, noise)

    rows = [r for r in report.get("variants") or [] if "values" in r and r["kind"] != "setting"]
    idle = [
        r["label"]
        for r in rows
        if r["kind"] == "skill"
        and all(abs(r["loss_pct"].get(k) or 0) < noise for k in ("CombinedDPS", "TotalEHP"))
    ]
    rows = [r for r in rows if not (r["kind"] == "skill" and r["label"] in idle)]
    sort_on_dot = meaning.get("kind") == "average_hit" and (base.get("TotalDotDPS") or 0) > 0

    def sort_key(r: Dict[str, Any]) -> float:
        lp = r["loss_pct"]
        if sort_on_dot:
            return -max(lp.get("CombinedDPS") or 0, lp.get("TotalDotDPS") or 0)
        return -(lp.get("CombinedDPS") or 0)

    rows.sort(key=sort_key)
    lines += [
        "",
        "## Each part, removed one at a time (loss vs baseline; negative = removing it helps)",
        "",
        "Sorted by "
        + (
            "the larger of the CombinedDPS (average hit) and DoT DPS loss."
            if sort_on_dot
            else "CombinedDPS loss."
        ),
        "",
        "| Kind | Part | CombinedDPS | TotalDPS | DoT DPS | AverageHit | TotalEHP | Notes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows[:top]:
        lp = r["loss_pct"]
        notes = list(r.get("notes") or [])
        dps = lp.get("CombinedDPS")
        if (
            dps is not None
            and abs(dps) < noise
            and not (r.get("unmeasured") or r.get("inactive_weapon_set"))
        ):
            notes.append(
                "No measurable DPS effect (it may need a config condition, or another part already "
                "gives the same thing)."
            )
        lines.append(
            f"| {r['kind']} | {r['label']} | {_pct(dps)} | {_pct(lp.get('TotalDPS'))} | "
            f"{_pct(lp.get('TotalDotDPS'))} | {_pct(lp.get('AverageHit'))} | "
            f"{_pct(lp.get('TotalEHP'))} | {' '.join(notes)} |"
        )
    if len(rows) > top:
        lines.append(f"\n{len(rows) - top} more rows omitted.")
    if idle:
        lines += [
            "",
            "Other skills with no measurable effect on the main skill's DPS or on EHP (movement, "
            f"other attacks, or a missing config condition): {', '.join(idle)}.",
        ]
    errors = [r for r in report.get("variants") or [] if "error" in r]
    if errors:
        lines += ["", "## Removals that failed"]
        lines += [f"- {r['kind']} {r['label']}: {r['error']}" for r in errors]
    if report.get("skipped_variants"):
        lines.append(f"\n{report['skipped_variants']} removal(s) skipped (max_variants).")
    lines += [
        "",
        "Method: every row is a fresh PoB load of the build with one part removed. Copies of a "
        "unique are removed together, jewels by emptying the socket, granted skills through "
        "their item or passive, and removing a passive also removes the nodes that path "
        "through it. Single-target DPS does not value area, projectile-count or duration "
        "effects, and conditional parts show 0 unless the config enables their condition.",
        f"{report.get('loads', 0)} loads in {report.get('seconds', 0)} s."
        + (
            " The original build was reloaded."
            if report.get("restored")
            else (
                " Restore failed: " + report["restore_error"] if report.get("restore_error") else ""
            )
        ),
    ]
    return "\n".join(lines)
