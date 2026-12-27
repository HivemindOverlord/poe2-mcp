"""
Path of Building XML Generator
Converts character data to PoB-compatible XML format.

https://github.com/HivemindOverlord/poe2-mcp
"""

import base64
import logging
import re
import xml.etree.ElementTree as ET
import zlib
from typing import Any, Dict, List, Optional, Tuple

try:
    from .skill_settings import (
        GEM_ATTRIBUTES,
        GEM_DEFAULTS,
        GROUP_ATTRIBUTES,
        GROUP_DEFAULTS,
        write_attributes,
        write_elements,
    )
    from .untrusted_text import inflate, one_line
except ImportError:
    from src.pob.skill_settings import (
        GEM_ATTRIBUTES,
        GEM_DEFAULTS,
        GROUP_ATTRIBUTES,
        GROUP_DEFAULTS,
        write_attributes,
        write_elements,
    )
    from src.pob.untrusted_text import inflate, one_line

logger = logging.getLogger(__name__)


class PoBXMLGenerator:
    """
    Generates Path of Building XML from character data.

    Supports conversion from poe.ninja character format to PoB XML.
    """

    # PoB build-XML format constants (reconciled against PoB-PoE2 upstream
    # src/GameVersions.lua for the 1.0 release). targetVersion is the GAME
    # version slot (PoB's liveTargetVersion), NOT the tree version — any other
    # value makes PoB null it and park the build on its "convert" screen.
    TARGET_VERSION = "0_1"
    TREE_VERSION = "1_0"

    # Class name -> PoB classId. PoB re-keys tree classes by their
    # ``integerId`` (PassiveTree.lua), so classId == integerId in TreeData/1_0.
    CLASS_IDS = {
        "Witch": 1,
        "Ranger": 2,
        "Duelist": 3,
        "Shadow": 4,
        "Warrior": 6,
        "Sorceress": 7,
        "Huntress": 8,
        "Mercenary": 9,
        "Monk": 10,
        "Druid": 11,
    }

    # Ascendancy name -> (ascendClassId within its class, PoB internalId).
    # ascendClassId is the 1-based index in the 1_0 tree's class.ascendancies;
    # internalId is emitted as ``ascendancyInternalId`` (PoB's "new format",
    # which wins over the numeric id on load and survives tree re-ordering).
    ASCENDANCIES = {
        # Witch
        "Infernalist": (1, "Witch1"),
        "Blood Mage": (2, "Witch2"),
        "Lich": (3, "Witch3"),
        "Abyssal Lich": (4, "Witch3b"),
        # Ranger
        "Deadeye": (1, "Ranger1"),
        "Pathfinder": (2, "Ranger3"),
        # Duelist
        "Master at Arms": (1, "Duelist1"),
        "Knight": (2, "Duelist2"),
        # Shadow
        "Assassin": (1, "Shadow1"),
        "Infiltrator": (2, "Shadow2"),
        # Warrior
        "Titan": (1, "Warrior1"),
        "Warbringer": (2, "Warrior2"),
        "Smith of Kitava": (3, "Warrior3"),
        # Sorceress
        "Stormweaver": (1, "Sorceress1"),
        "Chronomancer": (2, "Sorceress2"),
        "Disciple of Varashta": (3, "Sorceress3"),
        # Huntress
        "Amazon": (1, "Huntress1"),
        "Spirit Walker": (2, "Huntress2"),
        "Ritualist": (3, "Huntress3"),
        # Mercenary
        "Tactician": (1, "Mercenary1"),
        "Witchhunter": (2, "Mercenary2"),
        "Gemling Legionnaire": (3, "Mercenary3"),
        # Monk
        "Martial Artist": (1, "Monk1"),
        "Invoker": (2, "Monk2"),
        "Acolyte of Chayula": (3, "Monk3"),
        # Druid
        "Oracle": (1, "Druid1"),
        "Shaman": (2, "Druid2"),
    }

    # Back-compat view: ascendancy name -> ascendClassId
    ASCENDANCY_IDS = {name: ids[0] for name, ids in ASCENDANCIES.items()}

    # Ascendancy name -> base class, derived from the internalId prefix
    # ("Witch3b" -> "Witch") so it can never drift from ASCENDANCIES.
    ASCENDANCY_TO_CLASS = {
        name: re.sub(r"\d+[a-z]*$", "", internal) for name, (_, internal) in ASCENDANCIES.items()
    }

    # Spellings seen in poe.ninja / older PoB exports.
    ASCENDANCY_ALIASES = {"bloodmage": "Blood Mage", "master-at-arms": "Master at Arms"}

    # What PoB writes for "no ascendancy" (PassiveTree.lua classes[0] = "None").
    NO_ASCENDANCY = {"", "none"}

    # Slot name mapping from poe.ninja to PoB
    SLOT_MAPPING = {
        "Helm": "Helmet",
        "BodyArmour": "Body Armour",
        "Gloves": "Gloves",
        "Boots": "Boots",
        "Weapon": "Weapon 1",
        "Weapon2": "Weapon 1 Swap",
        "Offhand": "Weapon 2",
        "Offhand2": "Weapon 2 Swap",
        "Amulet": "Amulet",
        "Ring": "Ring 1",
        "Ring2": "Ring 2",
        "Belt": "Belt",
    }

    def __init__(self):
        """Initialize the XML generator."""

    @classmethod
    def _canonical_ascendancy(cls, name: Optional[str]) -> Optional[str]:
        """Exact PoB ascendancy name for `name` (case/alias-insensitive), else None."""
        if not name or name.strip().lower() in cls.NO_ASCENDANCY:
            return None
        key = name.strip().lower()
        key = cls.ASCENDANCY_ALIASES.get(key, key).lower()
        return next((a for a in cls.ASCENDANCIES if a.lower() == key), None)

    @classmethod
    def _canonical_class(cls, name: Optional[str]) -> Optional[str]:
        """Exact PoB class name for `name` (case-insensitive), else None."""
        if not name:
            return None
        key = name.strip().lower()
        return next((c for c in cls.CLASS_IDS if c.lower() == key), None)

    @classmethod
    def resolve_class_identity(cls, data: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        """Return (base class, ascendancy or None) for character data.

        Accepts every shape the MCP sees: {"class": "Witch", "ascendancy":
        "Infernalist"}, poe.ninja's {"class": "Infernalist"} (ascendancy name in
        the class field), PoB's ascendClassName "None" for unascended, and an
        ascendancy with no class. Raises ValueError for an unknown class or a
        class/ascendancy mismatch instead of silently exporting a Warrior.
        """
        raw_class = data.get("class")
        raw_asc = data.get("ascendancy")

        ascendancy = cls._canonical_ascendancy(raw_asc)
        if raw_asc and raw_asc.strip().lower() not in cls.NO_ASCENDANCY and not ascendancy:
            raise ValueError(
                f"Unknown ascendancy '{one_line(raw_asc)}'. Known 1.0 ascendancies: "
                f"{', '.join(sorted(cls.ASCENDANCIES))}"
            )

        base = cls._canonical_class(raw_class)
        if base is None and raw_class:
            as_asc = cls._canonical_ascendancy(raw_class)
            if as_asc is None:
                raise ValueError(
                    f"Unknown class '{one_line(raw_class)}'. Known 1.0 classes: "
                    f"{', '.join(sorted(cls.CLASS_IDS))}"
                )
            if ascendancy and ascendancy != as_asc:
                raise ValueError(
                    f"class '{one_line(raw_class)}' is the {as_asc} ascendancy but ascendancy "
                    f"'{one_line(raw_asc)}' was also given"
                )
            ascendancy = as_asc
        if base is None:
            if ascendancy is None:
                raise ValueError("Character data needs a 'class' (or an 'ascendancy').")
            base = cls.ASCENDANCY_TO_CLASS[ascendancy]
        if ascendancy and cls.ASCENDANCY_TO_CLASS[ascendancy] != base:
            raise ValueError(
                f"{ascendancy} is a {cls.ASCENDANCY_TO_CLASS[ascendancy]} ascendancy, "
                f"not {base}"
            )
        return base, ascendancy

    @staticmethod
    def _pob_tree(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The import_pob ``tree`` dict (allocated_nodes + ascendancy_nodes + ...),
        whether under "tree" (import_pob output) or "passive_tree" (a
        character normalised from a PoB export)."""
        for key in ("tree", "passive_tree"):
            tree = data.get(key)
            if isinstance(tree, dict) and ("allocated_nodes" in tree or "ascendancy_nodes" in tree):
                return tree
        return None

    @classmethod
    def _passive_hashes(cls, data: Dict[str, Any]) -> List[int]:
        """Allocated node ids from {"passives": {"hashes": [...]}}, import_pob's
        "tree" (main + ascendancy nodes), or a normalised character's
        "passive_tree" (a plain id list or a dict with nodes/hashes)."""
        passives = data.get("passives")
        if isinstance(passives, dict):
            return list(passives.get("hashes", []))
        if isinstance(passives, list):
            return list(passives)
        pob_tree = cls._pob_tree(data)
        if pob_tree is not None:
            nodes = list(pob_tree.get("allocated_nodes") or [])
            nodes += [n for n in pob_tree.get("ascendancy_nodes") or [] if n not in nodes]
            return nodes
        tree = data.get("passive_tree")
        if isinstance(tree, dict):
            return list(tree.get("hashes") or tree.get("nodes") or [])
        if isinstance(tree, list):
            return [n for n in tree if isinstance(n, int) or str(n).isdigit()]
        return []

    @staticmethod
    def _is_pob_item_list(items: Any) -> bool:
        """import_pob items carry PoB's own item text under "raw_text"."""
        return (
            isinstance(items, list)
            and bool(items)
            and all(isinstance(i, dict) and "raw_text" in i for i in items)
        )

    def generate(self, character_data: Dict[str, Any]) -> str:
        """
        Generate PoB XML from character data.

        Args:
            character_data: Character data dict with keys:
                - name: Character name
                - level: Character level
                - class: Class name
                - ascendancy: Ascendancy name (optional)
                - account: Account name (optional)
                - passives: Dict with 'hashes' list of node IDs
                - equipment: List of item dicts
                - skills: List of skill group dicts

        Returns:
            XML string compatible with Path of Building
        """
        base_class, ascendancy = self.resolve_class_identity(character_data)
        character_data = dict(
            character_data, **{"class": base_class, "ascendancy": ascendancy or ""}
        )

        root = ET.Element("PathOfBuilding2")

        # Build section
        self._add_build_section(root, character_data)

        # Import section (for reference)
        self._add_import_section(root, character_data)

        # Tree section. Never add a second, top-level <Spec>: PoB's loader for
        # old files (Build.lua legacyLoaders) then replaces this whole tree with
        # it, losing attribute choices, jewels and weapon-set nodes.
        self._add_tree_section(root, character_data)

        # Items section: poe.ninja "equipment", or import_pob "items" (PoB text)
        if "equipment" in character_data:
            self._add_items_section(root, character_data)
        elif self._is_pob_item_list(character_data.get("items")):
            self._add_pob_items_section(root, character_data)

        # Skills section
        if "skills" in character_data:
            self._add_skills_section(root, character_data)

        # Config section
        self._add_config_section(root, character_data)

        # Notes section
        self._add_notes_section(root, character_data)

        # Convert to string
        return ET.tostring(root, encoding="unicode")

    def _add_build_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Build element with character metadata."""
        build = ET.SubElement(root, "Build")
        build.set("targetVersion", self.TARGET_VERSION)
        build.set("level", str(data.get("level", 1)))
        build.set("className", data["class"])
        # PoB writes "None" for an unascended character (PassiveTree.lua classes[0]).
        build.set("ascendClassName", data.get("ascendancy") or "None")

        main_group = data.get("main_socket_group")
        build.set("mainSocketGroup", str(main_group) if main_group else "1")
        build.set("viewMode", "TREE")
        for tag in ("Spectre", "BeastCompanion"):
            for minion_id in (data.get("minion_library") or {}).get(tag) or []:
                ET.SubElement(build, tag).set("id", str(minion_id))

    def _add_import_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Import element with source reference."""
        import_elem = ET.SubElement(root, "Import")
        account = data.get("account", "")
        character = data.get("name", "")
        if account and character:
            import_elem.set(
                "importLink", f"https://poe.ninja/poe2/builds/char/{account}/{character}"
            )

    def _set_spec_identity(self, spec: ET.Element, data: Dict[str, Any]):
        """Set nodes / class / ascendancy / treeVersion on the Tree's Spec.

        Without ``treeVersion`` PoB's TreeTab:Load falls back to
        ``defaultTreeVersion`` ("0_1"), loading the build on the wrong tree.
        """
        hashes = self._passive_hashes(data)
        spec.set("nodes", ",".join(str(h) for h in hashes))

        # generate() has already resolved/validated class + ascendancy.
        class_id = self.CLASS_IDS[data["class"]]
        spec.set("classId", str(class_id))
        spec.set("classInternalId", str(class_id))

        ascendancy = data.get("ascendancy", "")
        ascend_id, ascend_internal = self.ASCENDANCIES.get(ascendancy, (0, ""))
        spec.set("ascendClassId", str(ascend_id))
        spec.set("ascendancyInternalId", ascend_internal)

        spec.set("treeVersion", self.TREE_VERSION)

    def _add_tree_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Tree element (wrapper for spec list)."""
        tree = ET.SubElement(root, "Tree")
        tree.set("activeSpec", "1")

        spec = ET.SubElement(tree, "Spec")
        spec.set("title", "Main")
        self._set_spec_identity(spec, data)
        self._add_pob_spec_details(spec, data)

        # Socketed jewels of {"passives": {"jewel_data": {node_id: {"itemId": ...}}}}
        passives = data.get("passives")
        jewel_data = passives.get("jewel_data") if isinstance(passives, dict) else None
        if jewel_data and spec.find("Sockets") is None:
            sockets = ET.SubElement(spec, "Sockets")
            for node_id, jewel_info in jewel_data.items():
                socket_elem = ET.SubElement(sockets, "Socket")
                socket_elem.set("nodeId", str(node_id))
                if "itemId" in jewel_info:
                    socket_elem.set("itemId", str(jewel_info["itemId"]))

    def _add_pob_spec_details(self, spec: ET.Element, data: Dict[str, Any]):
        """Write back what import_pob kept from the PoB Spec: mastery effects,
        weapon-set nodes, socketed jewels and attribute/variant overrides.
        Without these PoB reloads a different tree (no jewels, every
        attribute node on its default choice)."""
        pob_tree = self._pob_tree(data)
        if pob_tree is None:
            return
        if pob_tree.get("mastery_effects"):
            spec.set("masteryEffects", str(pob_tree["mastery_effects"]))
        for set_id, nodes in sorted((pob_tree.get("weapon_set_nodes") or {}).items()):
            ws = ET.SubElement(spec, f"WeaponSet{set_id}")
            ws.set("nodes", ",".join(str(n) for n in nodes))

        sockets: Dict[str, Any] = dict(pob_tree.get("jewel_sockets") or {})
        for item in data.get("items") or []:
            if isinstance(item, dict) and item.get("socket_node_id") and item.get("id"):
                sockets.setdefault(str(item["socket_node_id"]), item["id"])
        if sockets:
            sockets_elem = ET.SubElement(spec, "Sockets")
            for node_id, item_id in sockets.items():
                socket_elem = ET.SubElement(sockets_elem, "Socket")
                socket_elem.set("nodeId", str(node_id))
                socket_elem.set("itemId", str(item_id))

        attribute_overrides = pob_tree.get("attribute_overrides") or {}
        variant_overrides = pob_tree.get("variant_overrides") or []
        if attribute_overrides or variant_overrides:
            overrides = ET.SubElement(spec, "Overrides")
            for vo in variant_overrides:
                elem = ET.SubElement(overrides, "VariantOverride")
                elem.set("nodeId", str(vo["node_id"]))
                elem.set("effectId", str(vo["effect_id"]))
            if attribute_overrides:
                elem = ET.SubElement(overrides, "AttributeOverride")
                for key in ("str", "dex", "int"):
                    elem.set(
                        f"{key}Nodes",
                        ",".join(str(n) for n in attribute_overrides.get(key, [])),
                    )

    def _add_items_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Items element with equipment."""
        items_elem = ET.SubElement(root, "Items")
        items_elem.set("activeItemSet", "1")

        equipment = data.get("equipment", [])

        # Create item set
        item_set = ET.SubElement(items_elem, "ItemSet")
        item_set.set("id", "1")
        item_set.set("title", "Default")

        # Add each item
        for idx, item in enumerate(equipment, 1):
            # Create Item element with full text
            item_elem = ET.SubElement(items_elem, "Item")
            item_elem.set("id", str(idx))
            item_elem.text = self._format_item_text(item)

            # Create Slot reference
            slot_name = item.get("inventoryId", "")
            pob_slot = self.SLOT_MAPPING.get(slot_name, slot_name)

            if pob_slot:
                slot = ET.SubElement(item_set, "Slot")
                slot.set("name", pob_slot)
                slot.set("itemId", str(idx))

    def _add_pob_items_section(self, root: ET.Element, data: Dict[str, Any]):
        """Write import_pob items back: PoB item text, ids, gear slots (swap
        weapons included). Items are written before the ItemSet, as PoB does;
        jewels are placed through the Spec's <Sockets>, not a Slot."""
        items_elem = ET.SubElement(root, "Items")
        items_elem.set("activeItemSet", "1")
        weapon_set = data.get("active_weapon_set")
        if weapon_set:
            items_elem.set("weaponSet", str(weapon_set))

        slots = []
        for idx, item in enumerate(data.get("items") or [], 1):
            item_id = str(item.get("id") or idx)
            item_elem = ET.SubElement(items_elem, "Item")
            item_elem.set("id", item_id)
            for key, value in (item.get("pob_attributes") or {}).items():
                if value is not None:
                    item_elem.set(key, str(value))
            lines = [ln.strip() for ln in str(item.get("raw_text") or "").splitlines()]
            item_elem.text = "\n".join(ln for ln in lines if ln)
            for mod_range in item.get("mod_ranges") or []:
                mr = ET.SubElement(item_elem, "ModRange")
                mr.set("id", str(mod_range["id"]))
                mr.set("range", str(mod_range["range"]))
            slot = item.get("slot")
            if slot and not str(slot).startswith("Jewel "):
                slots.append((slot, item_id, item.get("slot_active")))

        item_set = ET.SubElement(items_elem, "ItemSet")
        item_set.set("id", "1")
        item_set.set("title", "Default")
        if weapon_set:
            item_set.set("weaponSet", str(weapon_set))
        for slot_name, item_id, active in slots:
            slot_elem = ET.SubElement(item_set, "Slot")
            slot_elem.set("name", str(slot_name))
            slot_elem.set("itemId", item_id)
            if active:
                slot_elem.set("active", "true")
        for slot_name, rune_name in (data.get("rune_slots") or {}).items():
            rune_elem = ET.SubElement(item_set, "RuneSlot")
            rune_elem.set("slotName", str(slot_name))
            rune_elem.set("runeName", str(rune_name))

    def _format_item_text(self, item: Dict[str, Any]) -> str:
        """Format item data as PoB item text block."""
        lines = []

        # Rarity
        rarity = item.get("frameType", 0)
        rarity_names = {0: "NORMAL", 1: "MAGIC", 2: "RARE", 3: "UNIQUE"}
        lines.append(f"Rarity: {rarity_names.get(rarity, 'RARE')}")

        # Name (for rares/uniques)
        name = item.get("name", "")
        if name:
            # Strip prefix like "<<set:MS>><<set:M>><<set:S>>"
            name = name.split(">>")[-1] if ">>" in name else name
            lines.append(name)

        # Base type
        base_type = item.get("typeLine", "")
        if base_type:
            base_type = base_type.split(">>")[-1] if ">>" in base_type else base_type
            lines.append(base_type)

        # Level requirement
        requirements = item.get("requirements", [])
        for req in requirements:
            if req.get("name") == "Level":
                values = req.get("values", [])
                if values:
                    lines.append(f"LevelReq: {values[0][0]}")
                break

        # Implicits
        implicit_mods = item.get("implicitMods", [])
        if implicit_mods:
            lines.append(f"Implicits: {len(implicit_mods)}")
            for mod in implicit_mods:
                lines.append(mod)

        # Explicit mods
        explicit_mods = item.get("explicitMods", [])
        for mod in explicit_mods:
            lines.append(mod)

        # Crafted mods
        crafted_mods = item.get("craftedMods", [])
        for mod in crafted_mods:
            lines.append(f"{{crafted}}{mod}")

        return "\n".join(lines)

    def _add_skills_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Skills element with gem setups."""
        skills_elem = ET.SubElement(root, "Skills")
        skills_elem.set("activeSkillSet", "1")
        skills_elem.set("defaultGemLevel", "20")
        skills_elem.set("defaultGemQuality", "0")

        skill_set = ET.SubElement(skills_elem, "SkillSet")
        skill_set.set("id", "1")
        skill_set.set("title", "Default")

        skills = data.get("skills", [])

        for skill_group in skills:
            # import_pob keeps every SkillSet; only the active one is exported
            if skill_group.get("in_active_skill_set") is False:
                continue
            skill = ET.SubElement(skill_set, "Skill")
            # Optional attributes are omitted when absent: ElementTree cannot
            # serialise None (export_pob crashed on every import_pob build).
            for attr, key in (("slot", "slot"), ("source", "source"), ("label", "label")):
                if skill_group.get(key):
                    skill.set(attr, str(skill_group[key]))
            skill.set("enabled", "false" if skill_group.get("enabled") is False else "true")
            # PoB saves Lua nil as "nil" for groups whose main skill was never chosen
            main_active = skill_group.get("main_active_skill", 1)
            skill.set("mainActiveSkill", str(main_active) if main_active else "nil")
            if skill_group.get("include_in_full_dps"):
                skill.set("includeInFullDPS", "true")
            write_attributes(
                skill, skill_group.get("pob_attributes"), GROUP_ATTRIBUTES, GROUP_DEFAULTS
            )

            gems = skill_group.get("gems", [])
            for gem_data in gems:
                gem = ET.SubElement(skill, "Gem")
                gem.set("nameSpec", str(gem_data.get("name") or ""))
                gem.set("level", str(gem_data.get("level") or 20))
                gem.set("quality", str(gem_data.get("quality") or 0))
                gem.set("enabled", "false" if gem_data.get("enabled") is False else "true")

                skill_id = gem_data.get("skillId") or gem_data.get("skill_id")
                if skill_id:
                    gem.set("skillId", str(skill_id))
                if gem_data.get("gem_id"):
                    gem.set("gemId", str(gem_data["gem_id"]))
                write_attributes(gem, gem_data.get("pob_attributes"), GEM_ATTRIBUTES, GEM_DEFAULTS)
                write_elements(gem, gem_data.get("pob_elements"))

    def _add_config_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Config element with build configuration.

        import_pob returns every config value as a string plus its PoB type in
        "config_types"; each Input is written back with that attribute
        (boolean/number/string). Without a type, bools and numbers are
        inferred. The Pinnacle boss default applies only when the build sets
        no boss itself.
        """
        config = ET.SubElement(root, "Config")
        config_data = data.get("config") or {}
        config_types = data.get("config_types") or {}

        # A PoB import (config_types present) keeps PoB's own default boss
        if "enemyIsBoss" not in config_data and "config_types" not in data:
            input_elem = ET.SubElement(config, "Input")
            input_elem.set("name", "enemyIsBoss")
            input_elem.set("string", "Pinnacle")

        for key, value in config_data.items():
            if value is None:
                continue
            inp = ET.SubElement(config, "Input")
            inp.set("name", key)
            kind = config_types.get(key) or self._infer_config_type(value)
            if kind == "boolean":
                inp.set("boolean", str(value).lower())
            elif kind == "number":
                inp.set("number", str(value))
            else:
                inp.set("string", str(value))

        for block in data.get("custom_modifiers") or []:
            block_elem = ET.SubElement(config, "CustomModifierBlock")
            block_elem.set("title", str(block.get("title") or "Default"))
            block_elem.set("enabled", "false" if block.get("enabled") is False else "true")
            block_elem.text = str(block.get("text") or "")

    @staticmethod
    def _infer_config_type(value: Any) -> str:
        if isinstance(value, bool) or str(value).lower() in ("true", "false"):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        return "string"

    def _add_notes_section(self, root: ET.Element, data: Dict[str, Any]):
        """Add Notes element with build description."""
        notes = ET.SubElement(root, "Notes")
        # A PoB import (config_types present) keeps its own notes, even empty
        # ones, instead of gaining generated "Account: Unknown" text.
        if isinstance(data.get("notes"), str) and (data["notes"].strip() or "config_types" in data):
            notes.text = data["notes"]
            return

        account = data.get("account", "Unknown")
        name = data.get("name", "Unknown")
        level = data.get("level", 1)
        char_class = data.get("class", "Unknown")
        ascendancy = data.get("ascendancy", "")

        notes_text = f"""Generated by poe2-mcp
Account: {account}
Character: {name}
Level {level} {ascendancy + ' ' if ascendancy else ''}{char_class}

https://github.com/HivemindOverlord/poe2-mcp"""

        notes.text = notes_text

    def to_pob_code(self, xml_text: str) -> str:
        """
        Convert XML to PoB share code.

        Args:
            xml_text: XML string

        Returns:
            Base64-encoded, compressed PoB code
        """
        # Compress with zlib
        compressed = zlib.compress(xml_text.encode("utf-8"), 9)

        # Encode to base64
        encoded = base64.b64encode(compressed).decode("ascii")

        # Convert to URL-safe base64 (PoB format)
        return encoded.replace("+", "-").replace("/", "_")

    def from_pob_code(self, code: str) -> str:
        """
        Convert PoB share code to XML.

        Args:
            code: PoB share code

        Returns:
            XML string
        """
        # Reverse URL-safe base64
        encoded = code.replace("-", "+").replace("_", "/")

        # Decode base64
        compressed = base64.b64decode(encoded)

        # Decompress
        return inflate(compressed).decode("utf-8")

    def generate_pob_code(self, character_data: Dict[str, Any]) -> str:
        """
        Generate a PoB share code from character data.

        Convenience method that combines generate() and to_pob_code().

        Args:
            character_data: Character data dict

        Returns:
            PoB share code string
        """
        xml = self.generate(character_data)
        return self.to_pob_code(xml)
