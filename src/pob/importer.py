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
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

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

_TreeNodeSets = Dict[str, FrozenSet[int]]
_tree_node_sets: Optional[_TreeNodeSets] = None


def _load_tree_node_sets() -> _TreeNodeSets:
    """
    Node-id sets needed to split and count a PoB ``nodes`` list, cached:

    - ``ascendancy``: every ascendancy node (data/game/ascendancies/nodes.json)
    - ``choice``: off-graph ascendancy choice options (Master at Arms weapon
      masteries, Infernalist covenants); PoB does not charge points for them
    - ``free``: class and ascendancy start nodes (data/game/passive_tree/tree.json);
      PoB saves them as allocated but does not charge points for them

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
    except (OSError, ValueError, KeyError) as e:
        logger.warning(f"Passive tree data unavailable ({tree_path}): {e}")

    _tree_node_sets = {
        "ascendancy": frozenset(ascendancy),
        "choice": frozenset(choice),
        "free": frozenset(free),
    }
    return _tree_node_sets

    ids: set = set()
    path = Path(__file__).resolve().parents[2] / "data" / "game" / "ascendancies" / "nodes.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for section in ("ascendancy_nodes", "ascendancy_off_graph_nodes"):
            for nodes in data.get(section, {}).values():
                ids.update(int(node_id) for node_id in nodes)
    except (OSError, ValueError) as e:
        logger.warning(f"Ascendancy node data unavailable ({path}): {e}")
    _ascendancy_node_ids = frozenset(ids)
    return _ascendancy_node_ids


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
            decompressed = zlib.decompress(decoded)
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
        return {
            "name": self._get_build_name(root),
            "level": self._get_build_level(root),
            "class": self._get_build_class(root),
            "ascendancy": self._get_ascendancy(root),
            "items": self._parse_items(root),
            "skills": self._parse_skills(root),
            "tree": self._parse_tree(root),
            "config": self._parse_config(root),
            "stats": self._extract_stats(root),
            "notes": self._get_notes(root),
            "version": root.get("version", "Unknown"),
        }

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
        try:
            root = ET.fromstring(xml_str.lstrip("﻿").strip())
        except ET.ParseError as e:
            raise ValueError(f"Invalid PoB XML: {e}")

        try:
            build_data = self._build_data_from_root(root)
        except Exception as e:
            logger.error(f"PoB XML parse failed: {e}", exc_info=True)
            raise ValueError(f"Failed to parse PoB build XML: {str(e)}")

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
        attributes — the equipped-slot assignments live separately in
        <ItemSet><Slot name="Gloves" itemId="9"/>. Build the id->slot map
        from the (first/default) ItemSet so equipped items carry their
        slot; unassigned items (spares/swaps) keep slot=None.
        """
        items = []
        items_elem = root.find("./Items")

        if items_elem is None:
            return items

        # id -> slot name from the default ItemSet's Slot assignments
        slot_by_item_id: Dict[str, str] = {}
        item_set = items_elem.find("ItemSet") or root.find(".//ItemSet")
        if item_set is not None:
            for slot_elem in item_set.findall("Slot"):
                item_id = slot_elem.get("itemId")
                slot_name = slot_elem.get("name")
                if item_id and item_id != "0" and slot_name:
                    slot_by_item_id[item_id] = slot_name

        for item_elem in items_elem.findall("Item"):
            item_id = item_elem.get("id")
            slot = self._get_item_slot(item_elem) or slot_by_item_id.get(item_id)
            item_data = {
                "id": item_id,
                "slot": slot,
                "weapon_set": self._weapon_set_for_slot(slot),
                "raw_text": item_elem.text or "",
                "enabled": item_elem.get("enabled", "1") == "1",
            }

            # Parse item text to extract properties
            if item_data["raw_text"]:
                item_data.update(self._parse_item_text(item_data["raw_text"]))

            items.append(item_data)

        return items

    @staticmethod
    def _weapon_set_for_slot(slot: Optional[str]) -> Optional[int]:
        """Map a PoB slot name to its weapon set.

        PoE2 weapon swap: "Weapon 1"/"Weapon 2" are weapon set 1;
        "Weapon 1 Swap"/"Weapon 2 Swap" are weapon set 2. Only ONE set is
        active at a time, so set-specific weapon stats (e.g. a staff's
        +%% chaos, +spirit) apply only while that set is equipped — a
        consumer flattening both sets into one gear list will wrongly
        attribute swap-set stats to the active build (the #182-era
        analyze_character bug). Non-weapon slots return None (always
        equipped, set-independent).
        """
        if not slot:
            return None
        if slot.startswith("Weapon") and "Swap" in slot:
            return 2
        if slot.startswith("Weapon"):
            return 1
        return None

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

        return {
            "name": name,
            "type_line": base_type,
            "base_type": base_type,
            "item_level": self._extract_item_level(text),
            "rarity": self._extract_rarity(text),
            "requirements": self._extract_requirements(text),
            "mods": self._extract_mods(text),
            "full_text": text,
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
        Parse skills from PoB XML
        Skills are grouped with their support gems
        """
        skills = []
        skills_elem = root.find("./Skills")

        if skills_elem is None:
            return skills

        for skill_set in skills_elem.findall("SkillSet"):
            for skill in skill_set.findall("Skill"):
                skill_data = {
                    "label": skill.get("label", ""),
                    # "Tree:30726" / "Item:..." for granted skills; None if added by hand
                    "source": skill.get("source"),
                    "enabled": skill.get("enabled", "true") == "true",
                    "slot": skill.get("slot"),
                    "gems": [],
                }

                # Parse gems in this skill group
                for gem in skill.findall("Gem"):
                    gem_data = {
                        "name": gem.get("nameSpec", gem.get("gemId", "Unknown")),
                        "level": int(gem.get("level", 1)),
                        "quality": int(gem.get("quality", 0)),
                        "enabled": gem.get("enabled", "true") == "true",
                        "skill_id": gem.get("skillId"),
                    }
                    skill_data["gems"].append(gem_data)

                skills.append(skill_data)

        return skills

    def _parse_tree(self, root: ET.Element) -> Dict[str, Any]:
        """
        Parse the ACTIVE passive tree spec.

        PoB writes ascendancy node ids into the same ``nodes`` list as the
        main tree (#230), so they are split out against the canonical
        ascendancy node set (data/game/ascendancies/nodes.json).
        Point counts skip class/ascendancy start nodes and ascendancy choice
        options, as PoB's own counter does.
        """
        tree_elem = root.find("./Tree")
        if tree_elem is None:
            return {}

        spec_elem = self._get_active_spec(tree_elem)
        all_nodes: List[int] = []
        if spec_elem is not None:
            nodes_str = spec_elem.get("nodes", "")
            all_nodes = [int(n) for n in nodes_str.split(",") if n.strip().isdigit()]

        sets = _load_tree_node_sets()
        main_nodes = [n for n in all_nodes if n not in sets["ascendancy"]]
        ascendancy_nodes = [n for n in all_nodes if n in sets["ascendancy"]]
        uncharged = sets["free"] | sets["choice"]

        return {
            "allocated_nodes": main_nodes,
            "total_points": sum(1 for n in main_nodes if n not in uncharged),
            "ascendancy_nodes": ascendancy_nodes,
            "ascendancy_points": sum(1 for n in ascendancy_nodes if n not in uncharged),
            "tree_version": spec_elem.get("treeVersion") if spec_elem is not None else None,
            "mastery_effects": {},  # PoE 2 masteries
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

    def _extract_stats(self, root: ET.Element) -> Dict[str, Any]:
        """
        Extract calculated stats if available
        Note: PoB calculates these, they're not always in the XML
        """
        # This is a placeholder - actual stat extraction would require
        # running PoB's calculation engine or parsing build notes
        return {"note": "Stats must be calculated using PoB engine or extracted from character API"}
