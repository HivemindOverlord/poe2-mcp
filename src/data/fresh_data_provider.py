"""
FRESH DATA PROVIDER - Single Source of Truth
Provides game data directly from .datc64 files - NO PoB dependency.
December 12, 2025 - Full independence implementation.
"""

import json
import logging
import struct
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Data paths
BASE_DIR = Path(__file__).parent.parent.parent
EXTRACTED_DATA_PATH = BASE_DIR / "data" / "extracted" / "data"
CACHE_PATH = BASE_DIR / "data" / "fresh_gamedata"
COMPLETE_MODELS_PATH = BASE_DIR / "data" / "complete_models"
GAME_DATA_PATH = BASE_DIR / "data" / "game"
SUPPORT_GEMS_CANONICAL = GAME_DATA_PATH / "support_gems" / "support_gems.json"
BASE_ITEMS_CANONICAL = GAME_DATA_PATH / "base_items" / "base_items.json"
ACTIVE_SKILLS_CANONICAL = GAME_DATA_PATH / "skill_gems" / "skill_gems.json"


def load_canonical_active_skills(path: Path = ACTIVE_SKILLS_CANONICAL) -> Dict[str, Dict]:
    """Active skill gems from data/game/skill_gems/skill_gems.json (1.0 .datc64).

    Built by scripts/extract_gems_datc64_v3.py. Returns {granted_effect_id:
    record}; support gems are skipped (they load from support_gems.json).
    Each record keeps the legacy complete_models keys (``id``,
    ``display_name``, ``tags``, ``is_support``) so existing lookups work, and
    adds ``skill_types``, ``cast_time``, ``levels`` and ``stat_sets`` from the
    gem's granted effect. Returns {} if the file is missing or unreadable.
    """
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            gems = json.load(f).get("skill_gems", [])
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"Failed to load canonical skill_gems: {e}")
        return {}

    skills: Dict[str, Dict] = {}
    for gem in gems:
        if not isinstance(gem, dict) or gem.get("gem_type") == "Support":
            continue
        granted = gem.get("granted_effect") or {}
        effect_id = granted.get("effect_id") or gem.get("variant_id")
        name = gem.get("name")
        if not effect_id or not name:
            continue
        skills[effect_id] = {
            "id": effect_id,
            "name": name,
            "display_name": name,
            "is_support": False,
            "gem_id": gem.get("gem_id"),
            "variant_id": gem.get("variant_id"),
            "gem_type": gem.get("gem_type"),
            "tier": gem.get("tier"),
            "tags": list(gem.get("tags") or []),
            "requirements": gem.get("requirements") or {},
            "skill_types": list(granted.get("skill_types") or []),
            "cast_time": granted.get("cast_time"),
            "levels": granted.get("levels") or {},
            "stat_sets": granted.get("stat_sets") or [],
            "source": "data/game/skill_gems/skill_gems.json",
        }
    return skills


class Datc64Parser:
    """Parser for .datc64 binary files with corrected pointer handling."""

    POINTER_CORRECTION = 8  # All string pointers need -8 adjustment

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.content = filepath.read_bytes()
        self.row_count = struct.unpack("<I", self.content[:4])[0]

        bbbb = self.content.find(b"\xbb\xbb\xbb\xbb\xbb\xbb\xbb\xbb")
        self.bbbb_pos = bbbb
        self.row_size = (bbbb - 4) // self.row_count if self.row_count > 0 else 0
        self.data_section = self.content[bbbb + 8 :] if bbbb > 0 else b""

    def read_string(self, raw_ptr: int) -> str:
        """Read UTF-16LE string from data section with pointer correction."""
        corrected = raw_ptr - self.POINTER_CORRECTION
        if corrected < 0 or corrected >= len(self.data_section):
            return ""

        end = corrected
        while end < len(self.data_section) - 1:
            if self.data_section[end] == 0 and self.data_section[end + 1] == 0:
                break
            end += 2

        if end > corrected:
            try:
                return self.data_section[corrected:end].decode("utf-16-le", errors="ignore")
            except:
                pass
        return ""

    def read_row(self, row_idx: int) -> bytes:
        """Get raw bytes for a row."""
        if row_idx >= self.row_count:
            return b""
        offset = 4 + (row_idx * self.row_size)
        return self.content[offset : offset + self.row_size]

    def read_int32(self, row: bytes, offset: int) -> int:
        if offset + 4 > len(row):
            return 0
        return struct.unpack("<i", row[offset : offset + 4])[0]

    def read_int64(self, row: bytes, offset: int) -> int:
        if offset + 8 > len(row):
            return 0
        return struct.unpack("<Q", row[offset : offset + 8])[0]

    def read_float(self, row: bytes, offset: int) -> float:
        if offset + 4 > len(row):
            return 0.0
        return struct.unpack("<f", row[offset : offset + 4])[0]


class FreshDataProvider:
    """
    Provides game data from fresh .datc64 extractions.
    Single Source of Truth - replaces all PoB JSON dependencies.
    """

    _instance = None
    _initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._passive_skills: Dict[int, Dict] = {}
        self._passive_by_id: Dict[str, Dict] = {}
        self._passive_by_name: Dict[str, Dict] = {}
        self._support_gems: Dict[str, Dict] = {}
        self._active_skills: Dict[str, Dict] = {}
        self._granted_effects: Dict[str, Dict] = {}
        self._stats: Dict[int, str] = {}
        self._base_items: Dict[str, Dict] = {}
        self._uniques: Optional[List[Dict]] = None  # lazy-loaded (see get_all_uniques)

        self._load_all_data()
        # Canonical 1.0 active skills override the cascade's set: the
        # git-tracked complete_models/active_skills.json is a pre-1.0
        # grantedeffects dump (0.x names such as "Concentrated Effect").
        self._load_active_skills_canonical()
        # Same for support gems. This must not depend on complete_models/: the
        # pip package does not ship that folder, so a call inside the cascade
        # left every pip install with no support gems (#270).
        self._load_support_gems_canonical()
        # Canonical base items override whatever the load path above produced
        # (complete_models carries none; the legacy cache/raw path mis-read Name).
        self._load_base_items_canonical()

    def _load_all_data(self):
        """Load all game data from fresh extractions."""
        logger.info("Loading fresh game data...")

        # Base items load from their own canonical file independently of the
        # passives/skills/stats priority cascade below: _load_from_complete_models
        # returns (and short-circuits everything after it) as soon as its 4
        # required files are present, so a call placed inside that cascade would
        # never run on a normal install (#205 — base items were never populated
        # anywhere, on any install, because of exactly this short-circuit).
        self._load_base_items_canonical()

        # Priority 1: Try to load from complete models (most detailed)
        if self._load_from_complete_models():
            logger.info("Loaded from complete_models successfully")
            return

        # Priority 2: Try to load from fresh_gamedata cache
        if self._load_from_cache():
            logger.info("Loaded from cache successfully")
            return

        # Priority 3: Extract from raw files
        self._extract_passive_skills()
        self._extract_support_gems()
        self._extract_active_skills()
        self._extract_granted_effects()
        self._extract_stats()
        self._extract_base_items()

        # Save to cache
        self._save_to_cache()
        logger.info("Fresh data extraction complete")

    def _load_from_complete_models(self) -> bool:
        """Load from complete_models directory (best quality data)."""
        try:
            model_files = [
                COMPLETE_MODELS_PATH / "active_skills.json",
                COMPLETE_MODELS_PATH / "support_gems.json",
                COMPLETE_MODELS_PATH / "passive_tree.json",
                COMPLETE_MODELS_PATH / "stats.json",
            ]

            # Check all required files exist
            for mf in model_files:
                if not mf.exists():
                    logger.debug(f"Complete model file not found: {mf}")
                    return False

            # Load active skills
            with open(COMPLETE_MODELS_PATH / "active_skills.json", "r", encoding="utf-8") as f:
                data = json.load(f)
                for skill_id, skill_data in data.get("active_skills", {}).items():
                    self._active_skills[skill_id] = skill_data
                    # Also add to granted_effects for compatibility
                    self._granted_effects[skill_id] = skill_data

            # Load support gems (pre-0.5, 551 entries). Only a fallback:
            # __init__ replaces them with data/game/support_gems/ when present.
            with open(COMPLETE_MODELS_PATH / "support_gems.json", "r", encoding="utf-8") as f:
                data = json.load(f)
                for gem_id, gem_data in data.get("support_gems", {}).items():
                    self._support_gems[gem_id] = gem_data

            # Load passive tree
            with open(COMPLETE_MODELS_PATH / "passive_tree.json", "r", encoding="utf-8") as f:
                data = json.load(f)
                for node_id, node_data in data.get("nodes", {}).items():
                    row_idx = node_data.get("row_index", 0)
                    self._passive_skills[row_idx] = node_data
                    self._passive_by_id[node_id] = node_data
                    name = node_data.get("display_name", "")
                    if name:
                        self._passive_by_name[name] = node_data

            # Load stats
            with open(COMPLETE_MODELS_PATH / "stats.json", "r", encoding="utf-8") as f:
                data = json.load(f)
                stats_data = data.get("stats", data)  # Handle both formats
                for stat_id, stat_name in stats_data.items():
                    try:
                        self._stats[int(stat_id)] = stat_name
                    except ValueError:
                        pass

            logger.info(
                f"Loaded complete models: {len(self._active_skills)} active skills, "
                f"{len(self._support_gems)} support gems, {len(self._passive_skills)} passives"
            )
            return True

        except Exception as e:
            logger.warning(f"Failed to load from complete_models: {e}")
            return False

    def _load_base_items_canonical(self) -> bool:
        """Load base items from data/game/base_items/ (.datc64-extracted SSoT).

        Built by scripts/extract_base_items_v1.py. Records carry item class,
        size, drop level, tags, implicit mod ids and armour/weapon/block/
        requirement blocks. Returns False (leaving any existing set) if absent.
        """
        if not BASE_ITEMS_CANONICAL.exists():
            return False
        try:
            with open(BASE_ITEMS_CANONICAL, "r", encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("base_items", [])
            # Accept both the list form (extract_base_items_v1.py) and the
            # older {id: record} dict form (#205) so a stale file still loads.
            if isinstance(items, dict):
                items = [dict(v, id=v.get("id", k)) for k, v in items.items()]
            self._base_items = {i["id"]: i for i in items if i.get("id")}
            logger.info(
                f"Loaded {len(self._base_items)} base items from canonical data/game/base_items/"
            )
            return True
        except Exception as e:
            logger.warning(f"Failed to load canonical base_items: {e}")
            return False

    def _load_active_skills_canonical(self) -> bool:
        """Replace active skills with data/game/skill_gems/ (1.0 SSoT).

        Returns False (leaving the cascade's set) if the file is absent.
        """
        skills = load_canonical_active_skills(ACTIVE_SKILLS_CANONICAL)
        if not skills:
            return False
        self._active_skills = skills
        logger.info(f"Loaded {len(skills)} active skills from canonical data/game/skill_gems/")
        return True

    def _load_support_gems_canonical(self) -> bool:
        """Replace support gems with data/game/support_gems/ (.datc64-extracted SSoT).

        Returns False (leaving the cascade's set) if the file is absent, empty
        or unreadable.

        Schema: canonical records carry 'name'; complete_models records carry
        'display_name'. We mirror 'name' → 'display_name' on load so existing
        get_support_gem_by_name / search_support_gems (which prefer
        display_name) keep working.
        """
        if not SUPPORT_GEMS_CANONICAL.exists():
            return False
        try:
            with open(SUPPORT_GEMS_CANONICAL, "r", encoding="utf-8") as f:
                data = json.load(f)
            gems: Dict[str, Dict] = {}
            for gem_id, gem_data in data.get("support_gems", {}).items():
                record = dict(gem_data)
                if "display_name" not in record and "name" in record:
                    record["display_name"] = record["name"]
                gems[gem_id] = record
            if not gems:
                return False
            self._support_gems = gems
            logger.info(f"Loaded {len(gems)} support gems from canonical data/game/support_gems/")
            return True
        except Exception as e:
            logger.warning(f"Failed to load canonical support_gems: {e}")
            return False

    def _load_from_cache(self) -> bool:
        """Try to load from JSON cache."""
        try:
            cache_files = [
                (CACHE_PATH / "passive_skills.json", "_passive_skills"),
                (CACHE_PATH / "support_gems_fresh.json", "_support_gems"),  # Fresh extraction
                (CACHE_PATH / "active_skills.json", "_active_skills"),
                (CACHE_PATH / "granted_effects.json", "_granted_effects"),
                (CACHE_PATH / "stats.json", "_stats"),
                (CACHE_PATH / "base_items.json", "_base_items"),
            ]

            for cache_file, attr in cache_files:
                if not cache_file.exists():
                    return False

            # Load passive skills
            with open(CACHE_PATH / "passive_skills.json", "r", encoding="utf-8") as f:
                passives = json.load(f)
                for p in passives:
                    self._passive_skills[p["row_index"]] = p
                    self._passive_by_id[p["id"]] = p
                    if p.get("name"):
                        self._passive_by_name[p["name"]] = p

            # Load support gems (fresh extraction format)
            with open(CACHE_PATH / "support_gems_fresh.json", "r", encoding="utf-8") as f:
                data = json.load(f)
                # Handle both old list format and new dict format
                if isinstance(data, dict) and "support_gems" in data:
                    # New format: {metadata: {...}, support_gems: {id: {...}}}
                    for gem_id, gem_data in data["support_gems"].items():
                        self._support_gems[gem_id] = gem_data
                elif isinstance(data, list):
                    # Old format: [{...}, {...}]
                    for s in data:
                        self._support_gems[s["id"]] = s

            # Load active skills
            with open(CACHE_PATH / "active_skills.json", "r", encoding="utf-8") as f:
                skills = json.load(f)
                for s in skills:
                    self._active_skills[s["id"]] = s

            # Load granted effects
            with open(CACHE_PATH / "granted_effects.json", "r", encoding="utf-8") as f:
                effects = json.load(f)
                for e in effects:
                    self._granted_effects[e["id"]] = e

            # Load stats
            with open(CACHE_PATH / "stats.json", "r", encoding="utf-8") as f:
                self._stats = {int(k): v for k, v in json.load(f).items()}

            # Load base items
            with open(CACHE_PATH / "base_items.json", "r", encoding="utf-8") as f:
                items = json.load(f)
                for i in items:
                    self._base_items[i["id"]] = i

            return True
        except Exception as e:
            logger.warning(f"Failed to load from cache: {e}")
            return False

    def _save_to_cache(self):
        """Save extracted data to JSON cache."""
        if not self._passive_skills:  # an empty file would be read instead of the real data
            return
        try:
            CACHE_PATH.mkdir(parents=True, exist_ok=True)
            with open(CACHE_PATH / "passive_skills.json", "w", encoding="utf-8") as f:
                json.dump(list(self._passive_skills.values()), f, indent=2, ensure_ascii=False)
        except OSError as e:  # a write-protected data folder; only the cache is lost
            logger.warning(f"Could not save the extracted data: {e}")

        # Other files are saved during extraction

    def _extract_passive_skills(self):
        """Extract passive skills from passiveskills.datc64."""
        filepath = EXTRACTED_DATA_PATH / "passiveskills.datc64"
        if not filepath.exists():
            logger.error(f"File not found: {filepath}")
            return

        parser = Datc64Parser(filepath)
        logger.info(f"Parsing passiveskills: {parser.row_count} rows")

        for i in range(parser.row_count):
            row = parser.read_row(i)

            id_ptr = parser.read_int64(row, 0)
            name_ptr = parser.read_int64(row, 50)

            skill_id = parser.read_string(id_ptr)
            name = parser.read_string(name_ptr)

            is_keystone = row[74] == 1 if len(row) > 74 else False
            is_notable = row[75] == 1 if len(row) > 75 else False

            if not skill_id:
                continue

            passive = {
                "row_index": i,
                "id": skill_id,
                "name": name if name else skill_id,
                "is_keystone": is_keystone,
                "is_notable": is_notable,
            }

            self._passive_skills[i] = passive
            self._passive_by_id[skill_id] = passive
            if name:
                self._passive_by_name[name] = passive

    def _extract_support_gems(self):
        """Extract support gems from grantedeffects.datc64."""
        filepath = EXTRACTED_DATA_PATH / "grantedeffects.datc64"
        if not filepath.exists():
            logger.error(f"File not found: {filepath}")
            return

        parser = Datc64Parser(filepath)

        for i in range(parser.row_count):
            row = parser.read_row(i)

            id_ptr = parser.read_int64(row, 0)
            skill_id = parser.read_string(id_ptr)

            is_support = row[8] == 1 if len(row) > 8 else False
            cast_time = parser.read_int32(row, 75) if len(row) > 79 else 0

            if is_support and skill_id and not skill_id.startswith("Art/"):
                name = skill_id.replace("Support", " Support").replace("Player", "").strip()
                name = name.replace("  ", " ")

                self._support_gems[skill_id] = {
                    "row_index": i,
                    "id": skill_id,
                    "name": name,
                    "cast_time_ms": cast_time if 0 < cast_time < 10000 else None,
                    "is_support": True,
                }

    def _extract_active_skills(self):
        """Extract active skills from activeskills.datc64."""
        filepath = EXTRACTED_DATA_PATH / "activeskills.datc64"
        if not filepath.exists():
            return

        parser = Datc64Parser(filepath)

        for i in range(parser.row_count):
            row = parser.read_row(i)

            id_ptr = parser.read_int64(row, 0)
            name_ptr = parser.read_int64(row, 8)

            skill_id = parser.read_string(id_ptr)
            name = parser.read_string(name_ptr)

            if skill_id:
                self._active_skills[skill_id] = {
                    "row_index": i,
                    "id": skill_id,
                    "name": name if name else skill_id,
                }

    def _extract_granted_effects(self):
        """Extract granted effects from grantedeffects.datc64."""
        filepath = EXTRACTED_DATA_PATH / "grantedeffects.datc64"
        if not filepath.exists():
            return

        parser = Datc64Parser(filepath)

        for i in range(parser.row_count):
            row = parser.read_row(i)

            id_ptr = parser.read_int64(row, 0)
            skill_id = parser.read_string(id_ptr)

            is_support = row[8] == 1 if len(row) > 8 else False
            cast_time = parser.read_int32(row, 75) if len(row) > 79 else 0

            if skill_id:
                self._granted_effects[skill_id] = {
                    "row_index": i,
                    "id": skill_id,
                    "is_support": is_support,
                    "cast_time_ms": cast_time if 0 < cast_time < 10000 else None,
                }

    def _extract_stats(self):
        """Extract stat definitions from stats.datc64."""
        filepath = EXTRACTED_DATA_PATH / "stats.datc64"
        if not filepath.exists():
            return

        parser = Datc64Parser(filepath)

        for i in range(parser.row_count):
            row = parser.read_row(i)
            id_ptr = parser.read_int64(row, 0)
            stat_id = parser.read_string(id_ptr)
            if stat_id:
                self._stats[i] = stat_id

    def _extract_base_items(self):
        """Extract base item types from baseitemtypes.datc64."""
        filepath = EXTRACTED_DATA_PATH / "baseitemtypes.datc64"
        if not filepath.exists():
            return

        parser = Datc64Parser(filepath)

        for i in range(parser.row_count):
            row = parser.read_row(i)
            # BaseItemTypes: Id String@0, ItemClass Key@8, Name String@32
            # (stable 0.5 -> 1.0). Offset 8 is the ItemClass key, not the name.
            id_ptr = parser.read_int64(row, 0)
            name_ptr = parser.read_int64(row, 32)

            item_id = parser.read_string(id_ptr)
            name = parser.read_string(name_ptr)

            if item_id:
                self._base_items[item_id] = {
                    "row_index": i,
                    "id": item_id,
                    "name": name if name else item_id,
                }

    # =========================================================================
    # PUBLIC API - These methods replace PoB JSON lookups
    # =========================================================================

    def get_passive_node_name(self, node_id: int) -> str:
        """Get passive node display name by row index."""
        if node_id in self._passive_skills:
            return self._passive_skills[node_id].get("name", f"Node_{node_id}")
        return f"Node_{node_id}"

    def get_passive_by_id(self, skill_id: str) -> Optional[Dict]:
        """Get passive node data by skill ID string."""
        return self._passive_by_id.get(skill_id)

    def get_passive_by_name(self, name: str) -> Optional[Dict]:
        """Get passive node data by display name."""
        return self._passive_by_name.get(name)

    def get_all_passive_nodes(self) -> Dict[int, Dict]:
        """Get all passive nodes indexed by row index."""
        return self._passive_skills.copy()

    def get_keystones(self) -> List[Dict]:
        """Get all keystone passives."""
        keystones = []
        for p in self._passive_skills.values():
            if p.get("is_keystone"):
                # Normalize field names for compatibility
                result = p.copy()
                if "display_name" in result and "name" not in result:
                    result["name"] = result["display_name"]
                keystones.append(result)
        return keystones

    def get_notables(self) -> List[Dict]:
        """Get all notable passives."""
        notables = []
        for p in self._passive_skills.values():
            if p.get("is_notable"):
                # Normalize field names for compatibility
                result = p.copy()
                if "display_name" in result and "name" not in result:
                    result["name"] = result["display_name"]
                notables.append(result)
        return notables

    def get_support_gem(self, gem_id: str) -> Optional[Dict]:
        """Get support gem data by ID."""
        return self._support_gems.get(gem_id)

    @staticmethod
    def _fold_accents(text: str) -> str:
        """'Oisín's Oath' -> 'Oisin's Oath'. 1.0 .datc64 names carry accents
        (Oisín, Mórrigan); players and PoB type them without."""
        return "".join(
            c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
        )

    def get_support_gem_by_name(self, name: str, exact_only: bool = False) -> Optional[Dict]:
        """Get support gem data by display name (case- and accent-insensitive).

        Exact matches are checked across ALL gems before any substring match,
        so "Splash" can never shadow an exact "Splash" that sits later in the
        file. ``exact_only=True`` skips the substring pass entirely.
        """
        name = self._fold_accents(name)
        name_lower = name.lower().replace(" support", "").replace("support ", "").strip()
        normalized = []
        for gem_id, gem_data in self._support_gems.items():
            # Use 'display_name' field - this is what complete_models/support_gems.json uses
            gem_name = self._fold_accents(
                gem_data.get("display_name", gem_data.get("name", ""))
            ).lower()
            if gem_name == name_lower or gem_name == name.lower():
                return gem_data
            gem_normalized = gem_name.replace(" player", "").replace("player", "").strip()
            gem_normalized = gem_normalized.replace(" support", "").strip()
            normalized.append((gem_normalized, gem_data))
        for gem_normalized, gem_data in normalized:
            if gem_normalized == name_lower:
                return gem_data
        if exact_only:
            return None
        for gem_normalized, gem_data in normalized:
            if name_lower in gem_normalized:
                return gem_data
        return None

    def get_all_support_gems(self) -> Dict[str, Dict]:
        """Get all support gems."""
        return self._support_gems.copy()

    def search_support_gems(self, query: str) -> List[Dict]:
        """Search support gems by partial name match."""
        query_lower = self._fold_accents(query).lower()
        results = []
        for gem_id, gem_data in self._support_gems.items():
            # Use 'display_name' field - this is what complete_models/support_gems.json uses
            name = self._fold_accents(
                gem_data.get("display_name", gem_data.get("name", ""))
            ).lower()
            if query_lower in name or query_lower in gem_id.lower():
                results.append(gem_data)
        return results

    def get_active_skill(self, skill_id: str) -> Optional[Dict]:
        """Get active skill data by ID."""
        return self._active_skills.get(skill_id)

    def get_all_active_skills(self) -> Dict[str, Dict]:
        """Get all active skills."""
        return self._active_skills.copy()

    def get_granted_effect(self, effect_id: str) -> Optional[Dict]:
        """Get granted effect data by ID."""
        return self._granted_effects.get(effect_id)

    def get_stat_name(self, stat_id: int) -> str:
        """Get stat name by ID."""
        return self._stats.get(stat_id, f"stat_{stat_id}")

    def get_base_item(self, item_id: str) -> Optional[Dict]:
        """Get base item data by ID."""
        return self._base_items.get(item_id)

    def get_all_base_items(self) -> Dict[str, Dict]:
        """Get all base items."""
        return self._base_items.copy()

    # =========================================================================
    # UNIQUE ITEMS
    # =========================================================================

    def _load_uniques(self) -> List[Dict]:
        """Lazily load unique items from data/game/uniques/uniques.json.

        Roster, flavour text and every mod line are rendered from 1.0 game
        files; only the unique->mod-id membership (server-side, absent from the
        client) comes from PoB2 Export lists, flagged per record via
        'mod_membership_source'. Built by scripts/extract_uniques_data.py.
        Cached after first access.
        """
        if self._uniques is not None:
            return self._uniques
        path = GAME_DATA_PATH / "uniques" / "uniques.json"
        if not path.exists():
            logger.warning(f"Uniques data not found: {path}")
            self._uniques = []
            return self._uniques
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._uniques = data.get("uniques", [])
            logger.info(f"Loaded {len(self._uniques)} unique items")
        except Exception as e:
            logger.warning(f"Failed to load uniques: {e}")
            self._uniques = []
        return self._uniques

    def get_all_uniques(self) -> List[Dict]:
        """Get all unique items (copy)."""
        return list(self._load_uniques())

    def get_unique_by_name(self, name: str) -> Optional[Dict]:
        """Get a unique item by name (case- and punctuation-insensitive)."""
        import re

        def norm(s: str) -> str:
            return re.sub(r"[^a-z0-9]", "", s.lower())

        target = norm(name)
        uniques = self._load_uniques()
        for u in uniques:
            if norm(u.get("name", "")) == target:
                return u
        # Second spellings / former names (words.datc64 Text2, PoB names).
        for u in uniques:
            aliases = list(u.get("alternate_names") or []) + [u.get("pob_name") or ""]
            if any(a and norm(a) == target for a in aliases):
                return u
        return None

    # =========================================================================
    # STATISTICS
    # =========================================================================

    def get_stats_summary(self) -> Dict[str, int]:
        """Get summary of loaded data."""
        return {
            "passive_nodes": len(self._passive_skills),
            "keystones": len(self.get_keystones()),
            "notables": len(self.get_notables()),
            "support_gems": len(self._support_gems),
            "active_skills": len(self._active_skills),
            "granted_effects": len(self._granted_effects),
            "stats": len(self._stats),
            "base_items": len(self._base_items),
            "uniques": len(self._load_uniques()),
        }


# Singleton accessor
def get_fresh_data_provider() -> FreshDataProvider:
    """Get the singleton FreshDataProvider instance."""
    return FreshDataProvider()
