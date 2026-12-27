"""
Path of Building import functionality
Complete XML parser for PoB builds
"""

import base64
import binascii
import json
import logging
import re
import xml.etree.ElementTree as ET
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

try:
    from . import untrusted_text
    from .skill_settings import (
        gem_attributes,
        group_attributes,
        read_elements,
    )
except ImportError:
    from src.pob import untrusted_text
    from src.pob.skill_settings import (
        gem_attributes,
        group_attributes,
        read_elements,
    )

logger = logging.getLogger(__name__)

# Standard base64 alphabet (post URL-safe normalisation) — used to pinpoint
# corrupt characters in share codes instead of surfacing a raw binascii error.
_B64_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")

# --- Item text parsing (#230) -------------------------------------------
# "Implicits: N" separates PoB item metadata from mod lines.
_IMPLICITS_RE = re.compile(r"^Implicits:\s*\d+$")
# PoB inline tags on mod lines: {range:0.5}{crafted}{rune}{tags:...}
_MOD_TAG_RE = re.compile(r"^(?:\{[^}]*\})+")
# "Item Level: 80" / "LevelReq: 65" style metadata (fallback path only)
_METADATA_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z ]*:\s")
_ITEM_TRAILER_LINES = frozenset({"Corrupted", "Twice Corrupted", "Mirrored", "Sanctified"})

# Trailer lines that decide what can still be done to an item -> output key.
_ITEM_FLAGS = {
    "Corrupted": "corrupted",
    "Twice Corrupted": "corrupted",
    "Mirrored": "mirrored",
    "Sanctified": "sanctified",
}

_TreeNodeSets = Dict[str, Any]
_tree_node_sets: Optional[_TreeNodeSets] = None

# Label for every value read from <PlayerStat>/<MinionStat>: PoB writes the
# numbers it last calculated into the build file when it saves/exports.
POB_STATS_SOURCE = "as last calculated by PoB at export"

# Quest rewards PoB models as config checkboxes (useConfig = true with a fixed
# Stat), per PoB src/Data/QuestRewards.lua and the config key built in
# src/Modules/ConfigOptions.lua addQuestModsRewardsConfigOptions
# ("quest" .. Description .. Area .. Info), PoB2 commit 76a451c47.
# PoB defaults each to ON; a saved "false" means PoB's stats leave it out.
QUEST_REWARD_CONFIG: Dict[str, Dict[str, Any]] = {
    "questAct 1ClearfellBeira": {"text": "+10% to Cold Resistance", "bonus": {"cold_res": 10}},
    "questAct 1FreythornKing In The Mists": {"text": "+30 to Spirit", "bonus": {"spirit": 30}},
    "questAct 1Ogham ManorCandlemass": {"text": "+20 to maximum Life", "bonus": {"life": 20}},
    "questAct 2Spires of DesharSisters of Garukhan Shrine": {
        "text": "+10% to Lightning Resistance",
        "bonus": {"lightning_res": 10},
    },
    "questAct 3Azak BogIgnagduk": {"text": "+30 to Spirit", "bonus": {"spirit": 30}},
    "questAct 3Jiquani's MachinariumBlackjaw": {
        "text": "+10% to Fire Resistance",
        "bonus": {"fire_res": 10},
    },
    "questAct 4Eye of HinekoraSilent Hall": {
        "text": "5% increased Maximum Mana",
        "bonus": {"mana_inc_pct": 5},
    },
    "questInterlude 2Khari CrossingMolten Shrine": {
        "text": "5% increased maximum Life",
        "bonus": {"life_inc_pct": 5},
    },
    "questInterlude 3Kriar VillageLythara": {"text": "+40 to Spirit", "bonus": {"spirit": 40}},
}


def _load_tree_node_sets() -> _TreeNodeSets:
    """
    Node data needed to split, count and name a PoB ``nodes`` list, cached:

    - ``ascendancy``: every ascendancy node (data/game/ascendancies/nodes.json)
    - ``choice``: off-graph ascendancy choice options (Master at Arms weapon
      masteries, Infernalist covenants); PoB does not charge points for them
    - ``free``: class and ascendancy start nodes (data/game/passive_tree/tree.json);
      PoB saves them as allocated but does not charge points for them
    - ``keystones``: node id -> keystone name for main-tree keystones, used to
      name allocated keystones and to spot keystone lines on items/jewels

    Mirrors PoB's PassiveSpec:CountAllocNodes. Missing data gives empty sets,
    so the parse falls back to "every node is a main-tree point".
    """
    global _tree_node_sets
    if _tree_node_sets is not None:
        return _tree_node_sets

    game_dir = Path(__file__).resolve().parents[2] / "data" / "game"
    ascendancy: set = set()
    choice: set = set()
    free: set = set()
    keystones: Dict[int, str] = {}

    nodes_path = game_dir / "ascendancies" / "nodes.json"
    try:
        data = json.loads(nodes_path.read_text(encoding="utf-8"))
        for nodes in data.get("ascendancy_nodes", {}).values():
            ascendancy.update(int(node_id) for node_id in nodes)
        for nodes in data.get("ascendancy_off_graph_nodes", {}).values():
            choice.update(int(node_id) for node_id in nodes)
        ascendancy |= choice
    except (OSError, ValueError) as e:
        logger.warning(f"Ascendancy node data unavailable ({nodes_path}): {e}")

    tree_path = game_dir / "passive_tree" / "tree.json"
    try:
        tree = json.loads(tree_path.read_text(encoding="utf-8"))
        for node in tree.get("nodes", {}).values():
            if node.get("class_start") or node.get("is_ascendancy_start"):
                free.add(int(node["node_id"]))
            if node.get("is_keystone") and node.get("in_tree_graph") and node.get("name"):
                keystones[int(node["node_id"])] = node["name"]
    except (OSError, ValueError, KeyError) as e:
        logger.warning(f"Passive tree data unavailable ({tree_path}): {e}")

    _tree_node_sets = {
        "ascendancy": frozenset(ascendancy),
        "choice": frozenset(choice),
        "free": frozenset(free),
        "keystones": keystones,
        "keystone_names": frozenset(keystones.values()),
    }
    return _tree_node_sets


def _parse_pob_number(raw: Optional[str]) -> Any:
    """PoB stat value -> float. Non-finite values ("inf", e.g. chaos max hit
    under Chaos Inoculation) stay strings so the output remains valid JSON."""
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return raw
    if value != value or value in (float("inf"), float("-inf")):
        return raw.strip().lower()
    return int(value) if value.is_integer() else value


def _ids_from_csv(raw: Optional[str]) -> List[int]:
    return [int(n) for n in (raw or "").split(",") if n.strip().isdigit()]


@lru_cache(maxsize=1)
def _equipment_base_names() -> FrozenSet[str]:
    """Names of every base item a character can equip or socket."""
    try:
        from ..data.fresh_data_provider import get_fresh_data_provider
        from ..data.item_search import EQUIPMENT_CLASSES
    except ImportError:
        from src.data.fresh_data_provider import get_fresh_data_provider
        from src.data.item_search import EQUIPMENT_CLASSES
    bases = get_fresh_data_provider().get_all_base_items().values()
    return frozenset(b["name"] for b in bases if b.get("item_class") in EQUIPMENT_CLASSES)


def _base_in_name(name: str) -> str:
    """The base type inside a Normal or Magic item's one-line name, or "".

    These have no separate base line: "Potent Ultimate Life Flask of the Medic"
    is an Ultimate Life Flask. The longest base name found wins.
    """
    words = name.split()
    bases = _equipment_base_names()
    for size in range(len(words), 0, -1):
        for start in range(len(words) - size + 1):
            candidate = " ".join(words[start : start + size])
            if candidate in bases:
                return candidate
    return ""


def format_build_json(build_data: Dict[str, Any]) -> str:
    """JSON with one line per item and skill group.

    Full indentation nearly doubled the size of an import for a client that
    pays for every character.
    """
    parts = []
    for key, value in build_data.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            body = "[\n" + ",\n".join(json.dumps(v, separators=(",", ":")) for v in value) + "\n]"
        else:
            body = json.dumps(value, separators=(",", ":"))
        parts.append(f"{json.dumps(key)}: {body}")
    return "{\n" + ",\n".join(parts) + "\n}"


def minion_only_dps(stats: Dict[str, Any]) -> float:
    """The minion's saved DPS when the character itself deals none, else 0."""
    player, minion = stats.get("player") or {}, stats.get("minion") or {}
    if player.get("CombinedDPS") or player.get("TotalDPS"):
        return 0.0
    return float(minion.get("CombinedDPS") or minion.get("TotalDPS") or 0)


class PoBImporter:
    """Import builds from Path of Building format"""

    def _decode_pob_code(self, pob_code: str) -> str:
        """
        Decode a PoB share code (base64 + zlib) into the XML string.

        Tolerates whitespace/newlines and PoB's URL-safe base64 variant
        ('-'/'_' for '+'/'/') and missing padding. Failures raise ValueError
        with diagnostics (length, corrupt-char position, truncation hint)
        rather than raw binascii/zlib errors — agent callers reproduce long
        codes imperfectly and need to know WHERE it broke.
        """
        code = "".join(pob_code.split())
        if not code:
            raise ValueError("PoB code is empty after stripping whitespace")

        # PoB share codes use URL-safe base64; standard alphabet never
        # contains '-'/'_' so this translation is lossless either way.
        code = code.replace("-", "+").replace("_", "/")

        bad = [(i, c) for i, c in enumerate(code) if c not in _B64_CHARS]
        if bad:
            idx, char = bad[0]
            raise ValueError(
                f"PoB code contains {len(bad)} non-base64 character(s); first is "
                f"{char!r} at position {idx} of {len(code)}. The code was corrupted "
                f"in transit — pass the export via a file (pob_file_path) instead "
                f"of inline text."
            )

        code += "=" * (-len(code) % 4)

        try:
            decoded = base64.b64decode(code)
        except binascii.Error as e:
            raise ValueError(f"Base64 decode failed for PoB code ({len(code)} chars): {e}")

        try:
            decompressed = untrusted_text.inflate(decoded)
        except zlib.error as e:
            raise ValueError(
                f"PoB code base64-decoded cleanly ({len(decoded)} bytes) but zlib "
                f"decompression failed: {e}. The code is truncated or corrupted "
                f"mid-stream — a single wrong character breaks the whole stream. "
                f"Save the exact export to a file and import via pob_file_path, "
                f"or supply the uncompressed XML directly."
            )

        return decompressed.decode("utf-8")

    def _build_data_from_root(self, root: ET.Element) -> Dict[str, Any]:
        """Extract the build dictionary from a parsed PoB XML root."""
        tree = self._parse_tree(root)
        items = self._parse_items(root)
        skills = self._parse_skills(root)
        config = self._parse_config(root)
        build_data = {
            "name": self._get_build_name(root),
            "level": self._get_build_level(root),
            "class": self._get_build_class(root),
            "ascendancy": self._get_ascendancy(root),
            "items": items,
            "rune_slots": self._parse_rune_slots(root),
            "active_weapon_set": self._get_active_weapon_set(root),
            "skills": skills,
            "main_socket_group": self._get_main_socket_group(root),
            "main_skill": self._main_skill_summary(skills),
            "tree": tree,
            "keystones": self._collect_keystones(tree, items),
            "config": config,
            "config_types": self._parse_config_types(root),
            "custom_modifiers": self._parse_custom_modifiers(root),
            "minion_library": self._parse_minion_library(root),
            "quest_rewards": self._quest_reward_status(config),
            "stats": self._extract_stats(root),
            "notes": self._get_notes(root),
            "version": root.get("version", "Unknown"),
        }
        build_data["warnings"] = self._build_warnings(build_data)
        return build_data

    def import_build_sync(self, pob_code: str) -> Dict[str, Any]:
        """
        Synchronously import a PoB build code. PoB import is entirely
        CPU-bound (base64 + zlib + XML parsing), so a sync entry point lets
        callers invoke it from sync code paths (e.g. the character data
        normaliser at fetch time, #132). Same return shape as ``import_build``.

        Args:
            pob_code: Base64-encoded PoB build (whitespace and URL-safe
                base64 tolerated)

        Returns:
            Build data dictionary
        """
        try:
            xml_str = self._decode_pob_code(pob_code)
            return self.import_xml_sync(xml_str)
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"PoB import failed: {e}", exc_info=True)
            raise ValueError(f"Invalid PoB code: {str(e)}")

    def import_xml_sync(self, xml_str: str) -> Dict[str, Any]:
        """
        Import a build from raw (uncompressed) PoB XML.

        Args:
            xml_str: PoB build XML as a string (BOM tolerated)

        Returns:
            Build data dictionary
        """
        untrusted_text.check_size(len(xml_str))
        try:
            root = ET.fromstring(xml_str.lstrip("﻿").strip())
        except ET.ParseError as e:
            raise ValueError(f"Invalid PoB XML: {e}")
        invisible = untrusted_text.clean_tree(root)

        try:
            build_data = self._build_data_from_root(root)
        except Exception as e:
            logger.error(f"PoB XML parse failed: {e}", exc_info=True)
            raise ValueError(f"Failed to parse PoB build XML: {str(e)}")

        if invisible:
            build_data["warnings"].append(
                f"Removed {invisible} invisible character(s) from this build's text. PoB does not "
                "write them; they can hide text that a person cannot see."
            )

        logger.info(f"Successfully imported build: {build_data['name']}")
        return build_data

    async def import_build(self, pob_code: str) -> Dict[str, Any]:
        """
        Import a PoB build code (async wrapper around ``import_build_sync``).

        Args:
            pob_code: Base64-encoded PoB build

        Returns:
            Build data dictionary
        """
        return self.import_build_sync(pob_code)

    async def import_xml(self, xml_str: str) -> Dict[str, Any]:
        """Import raw PoB XML (async wrapper around ``import_xml_sync``)."""
        return self.import_xml_sync(xml_str)

    async def import_from_file(self, file_path: str) -> Dict[str, Any]:
        """
        Import a PoB build from a local file. The file may contain either
        the raw build XML (a saved .xml build) or a base64 share code
        (e.g. a .txt the export was pasted into) — auto-detected.

        Args:
            file_path: Path to the PoB build file

        Returns:
            Build data dictionary
        """
        path = Path(file_path).expanduser()
        try:
            untrusted_text.check_size(path.stat().st_size)
            # utf-8-sig strips a BOM if present (Notepad saves leave one)
            content = path.read_text(encoding="utf-8-sig")
        except OSError as e:
            raise ValueError(f"Cannot read PoB file {path}: {e}")

        try:
            if content.lstrip().startswith("<"):
                build_data = self.import_xml_sync(content)
            else:
                build_data = self.import_build_sync(content)
        except ValueError as e:
            raise ValueError(f"Failed to import build from {path}: {e}")

        logger.info(f"Successfully imported build from file: {file_path}")
        return build_data

    def _get_build_name(self, root: ET.Element) -> str:
        """Extract build name"""
        build_elem = root.find("./Build")
        if build_elem is not None:
            return build_elem.get("name", "Unnamed Build")
        return root.get("name", "Unnamed Build")

    def _get_build_level(self, root: ET.Element) -> int:
        """Extract character level"""
        build_elem = root.find("./Build")
        if build_elem is not None:
            return int(build_elem.get("level", 0))
        return 0

    def _get_build_class(self, root: ET.Element) -> str:
        """Extract character class"""
        build_elem = root.find("./Build")
        if build_elem is not None:
            return build_elem.get("className", "Unknown")
        return "Unknown"

    def _get_ascendancy(self, root: ET.Element) -> Optional[str]:
        """Extract ascendancy class"""
        build_elem = root.find("./Build")
        if build_elem is None:
            return None
        name = (build_elem.get("ascendClassName") or "").strip()
        # PoB writes ascendClassName="None" for unascended characters
        # (PassiveTree.lua classes[0] = { name = "None" }); that is not an ascendancy.
        return None if name.lower() in ("", "none") else name

    def _get_notes(self, root: ET.Element) -> str:
        """Extract build notes"""
        notes_elem = root.find("./Notes")
        if notes_elem is not None and notes_elem.text:
            return notes_elem.text
        return ""

    def _parse_items(self, root: ET.Element) -> List[Dict[str, Any]]:
        """
        Parse items from PoB XML.

        Items live in <Items> as <Item id=N> elements WITHOUT slot
        attributes. Gear placement lives in the ACTIVE <ItemSet>
        (<Slot name="Gloves" itemId="9"/>, swap weapons included as
        "Weapon 1 Swap"); jewel placement lives in the active passive
        <Spec><Sockets><Socket nodeId=... itemId=...>, which PoB names
        "Jewel <nodeId>". Items in neither stay slot=None (spares).
        """
        items: List[Dict[str, Any]] = []
        items_elem = root.find("./Items")

        if items_elem is None:
            return items

        slot_by_item_id: Dict[str, str] = {}
        slot_active: Dict[str, bool] = {}
        item_set = self._get_active_item_set(items_elem)
        if item_set is not None:
            for slot_elem in item_set.findall("Slot"):
                item_id = slot_elem.get("itemId")
                slot_name = slot_elem.get("name")
                if item_id and item_id != "0" and slot_name and item_id not in slot_by_item_id:
                    slot_by_item_id[item_id] = slot_name
                    if slot_elem.get("active") is not None:
                        slot_active[item_id] = slot_elem.get("active") == "true"

        socket_by_item_id: Dict[str, int] = {}
        tree_elem = root.find("./Tree")
        spec_elem = self._get_active_spec(tree_elem) if tree_elem is not None else None
        if spec_elem is not None:
            for socket in spec_elem.findall("./Sockets/Socket"):
                item_id = socket.get("itemId")
                node_id = socket.get("nodeId", "")
                if item_id and item_id != "0" and node_id.isdigit():
                    socket_by_item_id[item_id] = int(node_id)

        for item_elem in items_elem.findall("Item"):
            item_id = item_elem.get("id")
            socket_node_id = socket_by_item_id.get(item_id)
            slot = (
                self._get_item_slot(item_elem)
                or slot_by_item_id.get(item_id)
                or (f"Jewel {socket_node_id}" if socket_node_id is not None else None)
            )
            item_data = {
                "id": item_id,
                "slot": slot,
                "equipped": slot is not None,
                "weapon_set": self._weapon_set_for_slot(slot),
                "socket_node_id": socket_node_id,
                "raw_text": item_elem.text or "",
                "enabled": item_elem.get("enabled", "1") == "1",
            }
            extra_attrs = {k: v for k, v in item_elem.attrib.items() if k != "id"}
            if extra_attrs:
                item_data["pob_attributes"] = extra_attrs  # variant / variantAlt*
            mod_ranges = [
                {"id": int(mr.get("id")), "range": float(mr.get("range", "1"))}
                for mr in item_elem.findall("ModRange")
                if (mr.get("id") or "").isdigit()
            ]
            if mod_ranges:
                item_data["mod_ranges"] = mod_ranges
            if item_id in slot_active:
                # Flask/charm slots carry PoB's "active" toggle (counted as in use)
                item_data["slot_active"] = slot_active[item_id]

            # Parse item text to extract properties
            if item_data["raw_text"]:
                item_data.update(self._parse_item_text(item_data["raw_text"]))

            items.append(item_data)

        return items

    @staticmethod
    def _get_active_item_set(items_elem: ET.Element) -> Optional[ET.Element]:
        """The ItemSet PoB marks active (Items activeItemSet), else the first."""
        item_sets = items_elem.findall("ItemSet")
        if not item_sets:
            return None
        active_id = items_elem.get("activeItemSet", "1")
        return next((s for s in item_sets if s.get("id") == active_id), item_sets[0])

    def _get_active_weapon_set(self, root: ET.Element) -> Optional[int]:
        """Weapon set PoB had selected at export (ItemSet/Items weaponSet attr)."""
        items_elem = root.find("./Items")
        if items_elem is None:
            return None
        item_set = self._get_active_item_set(items_elem)
        raw = (item_set.get("weaponSet") if item_set is not None else None) or items_elem.get(
            "weaponSet"
        )
        return int(raw) if raw and raw.isdigit() else None

    @staticmethod
    def _weapon_set_for_slot(slot: Optional[str]) -> Optional[int]:
        """Map a PoB slot name to its weapon set.

        PoE2 weapon swap: "Weapon 1"/"Weapon 2" are weapon set 1;
        "Weapon 1 Swap"/"Weapon 2 Swap" are weapon set 2 (PoB also keeps
        empty "Weapon N Set 3" slots). Only ONE set is
        active at a time, so set-specific weapon stats (e.g. a staff's
        +%% chaos, +spirit) apply only while that set is equipped — a
        consumer flattening both sets into one gear list will wrongly
        attribute swap-set stats to the active build (the #182-era
        analyze_character bug). Non-weapon slots return None (always
        equipped, set-independent).
        """
        if not slot or not slot.startswith("Weapon"):
            return None
        if "Swap" in slot:
            return 2
        set_match = re.search(r"Set (\d+)$", slot)
        if set_match:
            return int(set_match.group(1))
        return 1

    def _get_item_slot(self, item_elem: ET.Element) -> Optional[str]:
        """Determine which slot an item is equipped in"""
        # PoB uses item set slots like "Weapon 1", "Body Armour", etc.
        return item_elem.get("slot")

    def _parse_item_text(self, text: str) -> Dict[str, Any]:
        """
        Parse PoB item text format (in-game tooltip shape):

            Rarity: UNIQUE
            The Dark Defiler          <- item NAME
            Rattling Sceptre          <- base type
            ...stats/mods...

        The name is the line AFTER the Rarity line (the old code took the
        first line, which IS the Rarity line — every item rendered as
        'Rarity: UNIQUE'). Lines arrive indented/blank-padded in real
        exports, so each is stripped first.
        """
        lines = [ln.strip() for ln in text.strip().split("\n") if ln.strip()]
        if not lines:
            return {}

        name = "Unknown"
        base_type = ""
        # Locate the Rarity line; name and base type follow it
        rarity_idx = next(
            (i for i, ln in enumerate(lines) if ln.lower().startswith("rarity:")),
            None,
        )
        if rarity_idx is not None and rarity_idx + 1 < len(lines):
            name = lines[rarity_idx + 1]
            candidate = lines[rarity_idx + 2] if rarity_idx + 2 < len(lines) else ""
            # The base-type line never contains ':' (metadata lines do) and
            # Normal/Magic items have no separate name line to follow
            if candidate and ":" not in candidate:
                base_type = candidate
        elif lines:
            name = lines[0]
        if not base_type:
            base_type = _base_in_name(name)

        return {
            "name": name,
            "type_line": base_type,
            "base_type": base_type,
            "item_level": self._extract_item_level(text),
            "rarity": self._extract_rarity(text),
            "requirements": self._extract_requirements(text),
            "mods": self._extract_mods(text),
            **{flag: True for line, flag in _ITEM_FLAGS.items() if line in lines},
        }

    def _extract_item_level(self, text: str) -> int:
        """Extract item level from text"""
        import re

        match = re.search(r"Item Level: (\d+)", text)
        return int(match.group(1)) if match else 0

    def _extract_rarity(self, text: str) -> str:
        """Extract item rarity"""
        if "Rarity: UNIQUE" in text or "Rarity: Unique" in text:
            return "Unique"
        elif "Rarity: RARE" in text or "Rarity: Rare" in text:
            return "Rare"
        elif "Rarity: MAGIC" in text or "Rarity: Magic" in text:
            return "Magic"
        return "Normal"

    def _extract_requirements(self, text: str) -> Dict[str, int]:
        """Extract stat requirements"""
        import re

        reqs = {}

        str_match = re.search(r"Requires Level \d+.*?(\d+) Str", text)
        if str_match:
            reqs["strength"] = int(str_match.group(1))

        dex_match = re.search(r"(\d+) Dex", text)
        if dex_match:
            reqs["dexterity"] = int(dex_match.group(1))

        int_match = re.search(r"(\d+) Int", text)
        if int_match:
            reqs["intelligence"] = int(int_match.group(1))

        return reqs

    def _extract_mods(self, text: str) -> List[str]:
        """
        Extract item mod lines (implicits + explicits).

        PoB's Item:BuildRaw writes metadata lines, then ``Implicits: N``,
        then every rune/enchant/implicit/explicit mod line, then optional
        trailer flags (Corrupted, Mirrored...). Everything after the
        Implicits line is a mod, so take it wholesale; this keeps flat
        lines like "Adds 6 to 13 Physical Damage" that a digit/+/%
        heuristic dropped (#230). PoB's {range:..}/{rune}/{crafted} tags
        are stripped. Text without an Implicits line (in-game copy) falls
        back to "any line with a digit that is not Key: value metadata".
        """
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        implicits_idx = next((i for i, ln in enumerate(lines) if _IMPLICITS_RE.match(ln)), None)

        if implicits_idx is not None:
            candidates = [ln for ln in lines[implicits_idx + 1 :] if ln not in _ITEM_TRAILER_LINES]
        else:
            candidates = [
                ln
                for ln in lines
                if any(c.isdigit() for c in ln) and not _METADATA_LINE_RE.match(ln)
            ]

        mods = []
        for line in candidates:
            clean = _MOD_TAG_RE.sub("", line).strip()
            if clean:
                mods.append(clean)
        return mods

    def _parse_skills(self, root: ET.Element) -> List[Dict[str, Any]]:
        """
        Parse skill (socket) groups from PoB XML, keeping PoB's own choice of
        main skill: <Build mainSocketGroup> is the 1-based group index in the
        ACTIVE SkillSet, and each group's mainActiveSkill is the 1-based index
        of the active skill PoB calculates for that group.
        """
        skills: List[Dict[str, Any]] = []
        skills_elem = root.find("./Skills")

        if skills_elem is None:
            return skills

        main_group = self._get_main_socket_group(root)
        skill_sets = skills_elem.findall("SkillSet")
        active_set_id = skills_elem.get("activeSkillSet", "1")
        if skill_sets and not any(ss.get("id") == active_set_id for ss in skill_sets):
            active_set_id = skill_sets[0].get("id")
        # Very old files put <Skill> directly under <Skills>
        groups_by_set = [(ss.get("id"), ss.findall("Skill")) for ss in skill_sets] or [
            (None, skills_elem.findall("Skill"))
        ]

        for set_id, groups in groups_by_set:
            in_active_set = set_id is None or set_id == active_set_id
            for index, skill in enumerate(groups, 1):
                gems = [self._parse_gem(gem) for gem in skill.findall("Gem")]
                main_active = self._optional_int(skill.get("mainActiveSkill"))
                actives = [g for g in gems if not g["is_support"] and g["enabled"]]
                main_active_name = None
                if main_active and 0 < main_active <= len(actives):
                    main_active_name = actives[main_active - 1]["name"]
                elif actives:
                    main_active_name = actives[0]["name"]

                pob_attributes = group_attributes(skill)
                skills.append(
                    {
                        "index": index,
                        "skill_set": set_id,
                        "in_active_skill_set": in_active_set,
                        "is_main": in_active_set and index == main_group,
                        "label": skill.get("label", ""),
                        # "Tree:30726" / "Item:..." for granted skills; None if added by hand
                        "source": skill.get("source"),
                        "enabled": skill.get("enabled", "true") == "true",
                        "slot": skill.get("slot"),
                        "main_active_skill": main_active,
                        # Resolved as the Nth enabled non-support gem; a support
                        # that grants its own skill can shift PoB's real list.
                        "main_active_skill_name": main_active_name,
                        "include_in_full_dps": skill.get("includeInFullDPS") == "true",
                        **({"pob_attributes": pob_attributes} if pob_attributes else {}),
                        "gems": gems,
                    }
                )

        return skills

    def _parse_gem(self, gem: ET.Element) -> Dict[str, Any]:
        gem_id = gem.get("gemId") or ""
        skill_id = gem.get("skillId") or ""
        parsed = {
            "name": gem.get("nameSpec") or gem_id or "Unknown",
            "level": self._optional_int(gem.get("level")) or 1,
            "quality": self._optional_int(gem.get("quality")) or 0,
            "enabled": gem.get("enabled", "true") == "true",
            "skill_id": gem.get("skillId"),
            "gem_id": gem.get("gemId"),
            "is_support": "SupportGem" in gem_id or skill_id.startswith("Support"),
        }
        # Settings that change PoB's result: weapon sets, minion, variant, ...
        for key, value in (
            ("pob_attributes", gem_attributes(gem)),
            ("pob_elements", read_elements(gem)),
        ):
            if value:
                parsed[key] = value
        return parsed

    @staticmethod
    def _optional_int(raw: Optional[str]) -> Optional[int]:
        """PoB writes Lua nil as the string "nil"; anything non-numeric -> None."""
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None

    def _get_main_socket_group(self, root: ET.Element) -> Optional[int]:
        build_elem = root.find("./Build")
        if build_elem is None:
            return None
        return self._optional_int(build_elem.get("mainSocketGroup"))

    @staticmethod
    def _main_skill_summary(skills: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """The group PoB marks as main, in a compact form."""
        main = next((g for g in skills if g.get("is_main")), None)
        if main is None:
            return None
        return {
            "socket_group": main["index"],
            "active_skill": main["main_active_skill_name"],
            "supports": [g["name"] for g in main["gems"] if g["is_support"] and g["enabled"]],
            "slot": main["slot"],
            "source": main["source"],
        }

    def _parse_tree(self, root: ET.Element) -> Dict[str, Any]:
        """
        Parse the ACTIVE passive tree spec.

        PoB writes ascendancy node ids into the same ``nodes`` list as the
        main tree (#230), so they are split out against the canonical
        ascendancy node set (data/game/ascendancies/nodes.json).
        Point counts skip class/ascendancy start nodes and ascendancy choice
        options, as PoB's own counter does. Weapon-set nodes, mastery
        effects, attribute choices and variant overrides are kept so that
        export_pob can write the same tree back.
        """
        tree_elem = root.find("./Tree")
        if tree_elem is None:
            return {}

        spec_elem = self._get_active_spec(tree_elem)
        all_nodes: List[int] = []
        if spec_elem is not None:
            all_nodes = _ids_from_csv(spec_elem.get("nodes"))

        sets = _load_tree_node_sets()
        main_nodes = [n for n in all_nodes if n not in sets["ascendancy"]]
        ascendancy_nodes = [n for n in all_nodes if n in sets["ascendancy"]]
        uncharged = sets["free"] | sets["choice"]

        weapon_set_nodes: Dict[str, List[int]] = {}
        attribute_overrides: Dict[str, List[int]] = {}
        variant_overrides: List[Dict[str, int]] = []
        jewel_sockets: Dict[str, int] = {}
        if spec_elem is not None:
            for ws in ("WeaponSet1", "WeaponSet2"):
                ws_elem = spec_elem.find(ws)
                if ws_elem is not None:
                    weapon_set_nodes[ws[-1]] = _ids_from_csv(ws_elem.get("nodes"))
            attr = spec_elem.find("./Overrides/AttributeOverride")
            if attr is not None:
                for key in ("str", "dex", "int"):
                    ids = _ids_from_csv(attr.get(f"{key}Nodes"))
                    if ids:
                        attribute_overrides[key] = ids
            for vo in spec_elem.findall("./Overrides/VariantOverride"):
                node_id, effect_id = vo.get("nodeId", ""), vo.get("effectId", "")
                if node_id.isdigit() and effect_id.isdigit():
                    variant_overrides.append({"node_id": int(node_id), "effect_id": int(effect_id)})
            for socket in spec_elem.findall("./Sockets/Socket"):
                node_id, item_id = socket.get("nodeId", ""), socket.get("itemId", "")
                if node_id.isdigit() and item_id.isdigit() and item_id != "0":
                    jewel_sockets[node_id] = int(item_id)

        return {
            "allocated_nodes": main_nodes,
            "total_points": sum(1 for n in main_nodes if n not in uncharged),
            "ascendancy_nodes": ascendancy_nodes,
            "ascendancy_points": sum(1 for n in ascendancy_nodes if n not in uncharged),
            "tree_version": spec_elem.get("treeVersion") if spec_elem is not None else None,
            "weapon_set_nodes": weapon_set_nodes,
            "jewel_sockets": jewel_sockets,
            "attribute_overrides": attribute_overrides,
            "variant_overrides": variant_overrides,
            "mastery_effects": (
                spec_elem.get("masteryEffects", "") if spec_elem is not None else ""
            ),
        }

    @staticmethod
    def _get_active_spec(tree_elem: ET.Element) -> Optional[ET.Element]:
        """Return the Spec PoB marks active (Tree activeSpec, 1-based), else the first."""
        specs = tree_elem.findall("Spec")
        if not specs:
            return None
        try:
            idx = int(tree_elem.get("activeSpec", "1")) - 1
        except ValueError:
            idx = 0
        return specs[idx] if 0 <= idx < len(specs) else specs[0]

    def _parse_config(self, root: ET.Element) -> Dict[str, Any]:
        """
        Parse configuration options (boss, quest rewards, map mods, ...).

        Current PoB nests <Input> inside <ConfigSet id=N> and marks the
        active set via <Config activeConfigSet=N> (#230); older files put
        <Input> directly under <Config>. Read the active set when present,
        falling back to direct children.
        """
        config: Dict[str, Any] = {}
        config_elem = root.find("./Config")
        if config_elem is None:
            return config

        source = config_elem
        config_sets = config_elem.findall("ConfigSet")
        if config_sets:
            active_id = config_elem.get("activeConfigSet", "1")
            source = next((cs for cs in config_sets if cs.get("id") == active_id), config_sets[0])

        for input_elem in source.findall("Input"):
            name = input_elem.get("name")
            value = (
                input_elem.get("string") or input_elem.get("number") or input_elem.get("boolean")
            )
            if name:
                config[name] = value

        return config

    @staticmethod
    def _parse_custom_modifiers(root: ET.Element) -> List[Dict[str, Any]]:
        """Modifier text the player typed into PoB's Configuration tab
        (<CustomModifierBlock> of the active ConfigSet), empty blocks left out."""
        config_elem = root.find("./Config")
        if config_elem is None:
            return []
        active_id = config_elem.get("activeConfigSet", "1")
        config_sets = config_elem.findall("ConfigSet")
        source = next(
            (cs for cs in config_sets if cs.get("id") == active_id),
            config_sets[0] if config_sets else config_elem,
        )
        return [
            {
                "title": block.get("title", "Default"),
                "enabled": block.get("enabled", "true") == "true",
                "text": (block.text or "").strip(),
            }
            for block in source.findall("CustomModifierBlock")
            if (block.text or "").strip()
        ]

    @staticmethod
    def _parse_minion_library(root: ET.Element) -> Dict[str, List[str]]:
        """Spectres and companion beasts added to the build, which a minion
        gem's choice refers to: {"Spectre": [ids], "BeastCompanion": [ids]}."""
        library: Dict[str, List[str]] = {}
        for tag in ("Spectre", "BeastCompanion"):
            ids = [e.get("id") for e in root.findall(f"./Build/{tag}") if e.get("id")]
            if ids:
                library[tag] = ids
        return library

    def _parse_rune_slots(self, root: ET.Element) -> Dict[str, str]:
        """Runes chosen in the active ItemSet's own rune slots ("Helmet Rune #1"),
        which are not part of any item's text."""
        items_elem = root.find("./Items")
        item_set = self._get_active_item_set(items_elem) if items_elem is not None else None
        if item_set is None:
            return {}
        return {
            slot.get("slotName", ""): slot.get("runeName", "")
            for slot in item_set.findall("RuneSlot")
            if slot.get("slotName") and slot.get("runeName") not in (None, "", "None")
        }

    @staticmethod
    def _parse_config_types(root: ET.Element) -> Dict[str, str]:
        """PoB input type (boolean/number/string) per config key, so export_pob
        can write each value back with the attribute PoB expects."""
        types_by_name: Dict[str, str] = {}
        config_elem = root.find("./Config")
        if config_elem is None:
            return types_by_name
        source = config_elem
        config_sets = config_elem.findall("ConfigSet")
        if config_sets:
            active_id = config_elem.get("activeConfigSet", "1")
            source = next((cs for cs in config_sets if cs.get("id") == active_id), config_sets[0])
        for input_elem in source.findall("Input"):
            name = input_elem.get("name")
            for kind in ("boolean", "number", "string"):
                if name and input_elem.get(kind) is not None:
                    types_by_name[name] = kind
                    break
        return types_by_name

    def _extract_stats(self, root: ET.Element) -> Dict[str, Any]:
        """
        Read the stats PoB saved into <Build> (<PlayerStat stat= value=/>,
        plus <MinionStat> for minion builds). These are PoB's own results for
        the main skill and config the build was exported with: they are not
        recomputed here, and some exports omit entries (e.g. CombinedDPS).
        """
        build_elem = root.find("./Build")
        player: Dict[str, Any] = {}
        minion: Dict[str, Any] = {}
        if build_elem is not None:
            for tag, target in (("PlayerStat", player), ("MinionStat", minion)):
                for elem in build_elem.findall(tag):
                    name = elem.get("stat")
                    value = _parse_pob_number(elem.get("value"))
                    if name and value is not None:
                        target[name] = value

        if not player and not minion:
            return {
                "source": None,
                "player": {},
                "note": (
                    "This build file has no saved PlayerStat values. Load it in "
                    "Path of Building (or pob_load_build + pob_get_calcs) to calculate."
                ),
            }

        stats: Dict[str, Any] = {
            "source": POB_STATS_SOURCE,
            "note": (
                "Values PoB saved at export for its main skill and config. They "
                "are not recalculated here; compare DPS on CombinedDPS, not TotalDPS."
            ),
            "player": player,
        }
        if minion:
            stats["minion"] = minion
        return stats

    def _collect_keystones(
        self, tree: Dict[str, Any], items: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Keystones from allocated tree nodes, plus keystones granted by
        equipped items and socketed jewels (a mod line that is exactly a
        keystone name, e.g. "Whispers of Doom" or "{mutated}Chaos Inoculation")."""
        sets = _load_tree_node_sets()
        keystone_ids: Dict[int, str] = sets["keystones"]
        names = sets["keystone_names"]
        from_tree = [keystone_ids[n] for n in tree.get("allocated_nodes", []) if n in keystone_ids]
        from_items = []
        for item in items:
            if not item.get("equipped"):
                continue
            for mod in item.get("mods", []):
                if mod in names:
                    from_items.append(
                        {
                            "keystone": mod,
                            "item_id": item.get("id"),
                            "item_name": item.get("name"),
                            "slot": item.get("slot"),
                        }
                    )
        all_names = sorted(set(from_tree) | {k["keystone"] for k in from_items})
        return {"all": all_names, "from_tree": from_tree, "from_items": from_items}

    @staticmethod
    def _quest_reward_status(config: Dict[str, Any]) -> Dict[str, Any]:
        """Which PoB quest-reward checkboxes are saved as off, and what they add."""
        off = []
        missing: Dict[str, float] = {}
        for key, reward in QUEST_REWARD_CONFIG.items():
            if str(config.get(key, "")).lower() == "false":
                off.append(reward["text"])
                for stat, amount in reward["bonus"].items():
                    missing[stat] = missing.get(stat, 0) + amount
        return {"off": off, "missing_bonus": missing}

    @staticmethod
    def _build_warnings(build_data: Dict[str, Any]) -> List[str]:
        warnings: List[str] = []
        quests = build_data.get("quest_rewards") or {}
        if quests.get("off"):
            warnings.append(
                f"{len(quests['off'])} quest reward(s) are switched off in this build's "
                f"PoB config ({'; '.join(quests['off'])}). PoB's saved stats leave them "
                "out, so a character that has done these quests has more Spirit, "
                "resistance, Life and Mana than shown. Pass quests_completed=true to "
                "validate_build_constraints to count them."
            )
        if build_data.get("main_skill") is None and build_data.get("skills"):
            warnings.append("PoB's mainSocketGroup did not match any skill group.")
        if not (build_data.get("stats") or {}).get("player"):
            warnings.append("No PoB-calculated stats were saved in this build.")
        minion_dps = minion_only_dps(build_data.get("stats") or {})
        if minion_dps:
            skill = (build_data.get("main_skill") or {}).get("active_skill") or "The main skill"
            warnings.append(
                f"{skill} deals its damage through a minion: {minion_dps:,.0f} DPS for ONE "
                "minion (stats.minion). The 0 DPS under stats.player is the character's own."
            )
        return warnings
