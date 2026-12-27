#!/usr/bin/env python3
"""
Passive Tree Resolver - Resolves poe.ninja node IDs to full passive data.

Provides high-level API for:
- Resolving node IDs to names, stats, and metadata
- Pathfinding between nodes
- Finding nearest notables from a build
- Analyzing build connectivity

Uses data from data/psg_passive_nodes.json, generated for PoE2 1.0 by
scripts/extract_passive_tree_v2.py:
- passiveskillgraph.psg (authoritative node IDs, groups, connections)
- passiveskills.datc64 + stats.datc64 + statdescriptions/*.csd
  (names, flags, ascendancy membership, rendered stat text, icons)
"""

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

try:
    from ..data.installed_game import note_if_game_is_newer
except ImportError:
    from src.data.installed_game import note_if_game_is_newer

logger = logging.getLogger(__name__)


@dataclass
class ResolvedNode:
    """A fully resolved passive tree node."""

    node_id: int
    name: str
    stats: List[str] = field(default_factory=list)
    is_notable: bool = False
    is_keystone: bool = False
    is_jewel_socket: bool = False
    x: float = 0.0
    y: float = 0.0
    connections: List[int] = field(default_factory=list)
    icon: str = ""
    # Ascendancy display name ('' for main-tree nodes).
    ascendancy: str = ""
    # datc64+csd | choice_options | data_gap | none (see extract_passive_tree_v2.py)
    stats_source: str = ""
    # Multiple-choice nodes: [{node_id, name, stats, granted_skill}] the player picks one of.
    options: List[Dict[str, Any]] = field(default_factory=list)
    # Swap-in ascendancies replacing this node: {ascendancy: {node_id, name, stats}}.
    ascendancy_overrides: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Swap-in ascendancies that also allocate this node unchanged (Abyssal Lich).
    shared_with_ascendancies: List[str] = field(default_factory=list)
    # Set when resolve(ascendancy=...) swapped in an override row: the base node's name.
    overridden_from: Optional[str] = None

    @property
    def search_stats(self) -> List[str]:
        """Own stats plus every option's stats (for text filters on choice nodes)."""
        return list(self.stats) + [s for o in self.options for s in o.get("stats", [])]

    @property
    def node_type(self) -> str:
        """Return the node type as a string."""
        if self.is_keystone:
            return "keystone"
        elif self.is_notable:
            return "notable"
        elif self.is_jewel_socket:
            return "jewel_socket"
        else:
            return "small"


@dataclass
class PathResult:
    """Result of a pathfinding operation."""

    start: int
    end: int
    path: List[int]
    distance: int
    nodes: List[ResolvedNode] = field(default_factory=list)


@dataclass
class BuildAnalysis:
    """Analysis of allocated passive nodes."""

    total_nodes: int
    keystones: List[ResolvedNode]
    notables: List[ResolvedNode]
    small_nodes: List[ResolvedNode]
    jewel_sockets: List[ResolvedNode]
    is_connected: bool
    nearest_notables: List[Tuple[ResolvedNode, int]]  # (node, distance)
    class_start: Optional[str] = None
    unresolved_nodes: List[int] = field(
        default_factory=list
    )  # Node IDs not in database (e.g., ascendancy)
    tree_region: Optional[str] = None  # Estimated tree region based on coordinate analysis
    connectivity_note: Optional[str] = None  # Explanation of connectivity status


class PassiveTreeResolver:
    """
    Resolves poe.ninja passive node IDs to full node data.

    Usage:
        resolver = PassiveTreeResolver()

        # Resolve single node
        node = resolver.resolve(6178)
        print(f"{node.name}: {node.stats}")

        # Resolve character's passives
        analysis = resolver.analyze_build([6178, 41210, ...])
        print(f"Notables: {[n.name for n in analysis.notables]}")

        # Find path to notable
        path = resolver.find_path(50986, 6178)
        print(f"Distance: {path.distance} nodes")
    """

    # Class starting node IDs (PoE2)
    # PoE2 1.0 has 10 playable classes but only 6 starting positions (hexagon pattern).
    # 1.0 brought back Duelist (shares Mercenary's start) and Shadow (shares Monk's);
    # verified via passiveskills.ClassStart -> characters.datc64.
    # Classes with the same attribute(s) share a starting position.
    # Position naming uses PSG/PoE1 internal names for the node IDs.
    #
    # Hexagon layout (Y negative = top, Y positive = bottom):
    #                SORCERESS/WITCH (54447) - INT top
    #               /                        \
    #   DRUID (61525)                        MONK (44683)
    #   STR/INT top-left                     DEX/INT top-right
    #              |                          |
    #   WARRIOR (47175)                      RANGER/HUNTRESS (50459)
    #   STR bottom-left                      DEX bottom-right
    #               \                        /
    #                MERCENARY (50986) - STR/DEX bottom
    CLASS_STARTS = {
        47175: "WARRIOR",  # MARAUDER position - Pure STR (bottom-left)
        50459: "RANGER",  # RANGER position - Pure DEX (bottom-right) - shared by Ranger & Huntress
        54447: "SORCERESS",  # WITCH position - Pure INT (top) - shared by Sorceress & Witch
        50986: "MERCENARY",  # DUELIST position - STR/DEX hybrid (bottom-center)
        61525: "DRUID",  # TEMPLAR position - STR/INT hybrid (top-left)
        44683: "MONK",  # SHADOW position - DEX/INT hybrid (top-right)
    }

    # Reverse mapping: class name to starting node ID
    # Multiple classes can map to the same node (shared positions)
    CLASS_TO_START_NODE = {
        "WARRIOR": 47175,
        "RANGER": 50459,
        "HUNTRESS": 50459,  # Huntress (DEX) shares Ranger's starting position
        "SORCERESS": 54447,
        "WITCH": 54447,  # Witch (INT) shares Sorceress's starting position
        "MERCENARY": 50986,
        "DRUID": 61525,
        "MONK": 44683,
        "DUELIST": 50986,  # 1.0: Duelist (STR/DEX) shares Mercenary's starting position
        "SHADOW": 44683,  # 1.0: Shadow (DEX/INT) shares Monk's starting position
    }

    # PoE2 Ascendancies mapped to base class
    ASCENDANCY_TO_CLASS = {
        # Warrior ascendancies (STR)
        "Titan": "WARRIOR",
        "Warbringer": "WARRIOR",
        "Smith of Kitava": "WARRIOR",
        # Ranger ascendancies (DEX)
        "Deadeye": "RANGER",
        "Pathfinder": "RANGER",
        # Huntress ascendancies (DEX) - shares tree position with Ranger
        "Amazon": "HUNTRESS",
        "Ritualist": "HUNTRESS",
        "Spirit Walker": "HUNTRESS",
        # Sorceress ascendancies (INT)
        "Stormweaver": "SORCERESS",
        "Chronomancer": "SORCERESS",
        "Disciple of Varashta": "SORCERESS",
        # Witch ascendancies (INT) - shares tree position with Sorceress
        "Infernalist": "WITCH",
        "Blood Mage": "WITCH",
        "Bloodmage": "WITCH",  # Alternate spelling
        "Lich": "WITCH",
        "Abyssal Lich": "WITCH",
        # Mercenary ascendancies (STR/DEX)
        # Duelist ascendancies (STR/DEX, 1.0) - shares tree position with Mercenary
        "Master at Arms": "DUELIST",
        "Knight": "DUELIST",
        # Mercenary ascendancies (STR/DEX)
        "Witchhunter": "MERCENARY",
        "Gemling Legionnaire": "MERCENARY",
        "Tactician": "MERCENARY",
        # Druid ascendancies (STR/INT)
        "Oracle": "DRUID",
        "Shaman": "DRUID",
        # Monk ascendancies (DEX/INT)
        "Invoker": "MONK",
        "Acolyte of Chayula": "MONK",
        "Martial Artist": "MONK",
        # Shadow ascendancies (DEX/INT, 1.0) - shares tree position with Monk
        "Assassin": "SHADOW",
        "Infiltrator": "SHADOW",
    }

    # Tree region boundaries (Voronoi clustering of the 1.0 non-ascendancy graph nodes;
    # regenerate with scripts/compute_tree_regions.py after scripts/extract_passive_tree_v2.py)
    # Each node is assigned to its nearest class starting position.
    # Positive Y = bottom of tree, Negative Y = top
    # Positive X = right, Negative X = left
    # Boundaries represent the actual min/max coordinates of assigned nodes.
    #
    # NOTE: Multiple classes share the same region when they share the same starting position.
    # E.g., Ranger and Huntress both use the RANGER region, Sorceress and Witch both use SORCERESS.
    TREE_REGIONS = {
        "MONK": {
            "x_range": (817.375, 12078.7),
            "y_range": (-9954.9, -132.4),
            "centroid": (6771.4, -3929.9),
            "node_count": 761,
            "description": "Top-right, DEX/INT hybrid, elemental martial arts",
        },
        "MERCENARY": {
            "x_range": (-5688.5, 5864.4),
            "y_range": (1450.9, 12655.0),
            "centroid": (61.9, 8119.2),
            "node_count": 811,
            "description": "Bottom-center, STR/DEX hybrid, crossbow and grenades",
        },
        "RANGER": {
            "x_range": (814.3, 12637.875),
            "y_range": (-3.5, 10328.9),
            "centroid": (6795.0, 3889.8),
            "node_count": 841,
            "description": "Bottom-right, pure DEX, bows and evasion (also Huntress)",
        },
        "SORCERESS": {
            "x_range": (-6126.7, 5787.6),
            "y_range": (-12391.8, -1490.6),
            "centroid": (-76.6, -7997.9),
            "node_count": 840,
            "description": "Top-center, pure INT, elemental spells (also Witch)",
        },
        "WARRIOR": {
            "x_range": (-12806.7, -880.4),
            "y_range": (-152.4, 9957.0),
            "centroid": (-6818.8, 3891.1),
            "node_count": 739,
            "description": "Bottom-left, pure STR, melee and armor",
        },
        "DRUID": {
            "x_range": (-12562.6, -813.7),
            "y_range": (-10530.6, -17.0),
            "centroid": (-6915.5, -3946.6),
            "node_count": 943,
            "description": "Top-left, STR/INT hybrid, shapeshifting and nature magic",
        },
    }

    # Alias regions for classes that share positions
    # These map the alternate class name to the canonical region
    REGION_ALIASES = {
        "HUNTRESS": "RANGER",  # Huntress (DEX) shares Ranger's region
        "WITCH": "SORCERESS",  # Witch (INT) shares Sorceress's region
        "DUELIST": "MERCENARY",  # 1.0: Duelist shares Mercenary's region
        "SHADOW": "MONK",  # 1.0: Shadow shares Monk's region
    }

    # Class starting positions (authoritative coordinates from PSG data)
    # Note: Multiple classes share the same starting coordinates
    CLASS_START_COORDS = {
        "RANGER": {"x": 1274.675, "y": 735.845},  # Also Huntress
        "HUNTRESS": {"x": 1274.675, "y": 735.845},  # Same as Ranger
        "WARRIOR": {"x": -1271.185, "y": 733.095},
        "MERCENARY": {"x": 1.945, "y": 1469.815},  # Bottom center (was DUELIST)
        "DRUID": {"x": -1245.175, "y": -728.895},  # Top-left (was TEMPLAR)
        "SORCERESS": {"x": 0.005, "y": -1490.585},  # Also Witch
        "WITCH": {"x": 0.005, "y": -1490.585},  # Same as Sorceress
        "MONK": {"x": 1270.425, "y": -728.835},  # Top-right (also Shadow)
        "SHADOW": {"x": 1270.425, "y": -728.835},  # 1.0: same as Monk
        "DUELIST": {"x": 1.945, "y": 1469.815},  # 1.0: same as Mercenary
    }

    def __init__(self, data_dir: Optional[Path] = None):
        """
        Initialize the resolver.

        Args:
            data_dir: Path to data directory containing psg_passive_nodes.json
        """
        if data_dir is None:
            # Default to project data directory
            data_dir = Path(__file__).parent.parent.parent / "data"

        self.data_dir = Path(data_dir)
        self._nodes: Dict[int, dict] = {}
        self._adjacency: Dict[int, Set[int]] = {}
        self._node_regions: Dict[int, str] = {}  # Cached node -> region mapping
        self._unlocks: Dict[int, Dict[str, Any]] = {}
        self._image_only: Set[int] = set()
        self._loaded = False
        self._regions_loaded = False

    def _ensure_loaded(self):
        """Load node database if not already loaded."""
        if self._loaded:
            return

        db_path = self.data_dir / "psg_passive_nodes.json"
        if not db_path.exists():
            logger.warning(f"PSG database not found at {db_path}")
            self._loaded = True
            return

        try:
            with open(db_path, "r", encoding="utf-8") as f:
                raw_nodes = json.load(f)

            # Convert string keys to int and build adjacency
            for str_id, node_data in raw_nodes.items():
                node_id = int(str_id)
                self._nodes[node_id] = node_data

                # Build adjacency graph
                connections = node_data.get("connections", [])
                if node_id not in self._adjacency:
                    self._adjacency[node_id] = set()
                for conn in connections:
                    self._adjacency[node_id].add(conn)
                    if conn not in self._adjacency:
                        self._adjacency[conn] = set()
                    self._adjacency[conn].add(node_id)

            self._load_allocation_rules()
            logger.info(f"Loaded {len(self._nodes)} passive nodes")
            self._loaded = True

        except Exception as e:
            logger.error(f"Failed to load PSG database: {e}")
            self._loaded = True

    def _load_allocation_rules(self) -> None:
        """Load which nodes need others first and which are only pictures
        (written by scripts/extract_passive_tree_v2.py)."""
        path = self.data_dir / "game" / "passive_tree" / "allocation_rules.json"
        if not path.exists():
            logger.warning(f"{path} not found: locked passive nodes will look reachable")
            return
        with open(path, "r", encoding="utf-8") as f:
            rules = json.load(f)
        self._unlocks = {int(k): v for k, v in rules["unlocks"].items()}
        self._image_only = set(rules["image_only"])

    def _ensure_regions_loaded(self):
        """Load precomputed node region mappings if available."""
        if self._regions_loaded:
            return

        regions_path = self.data_dir / "passive_tree_regions.json"
        if not regions_path.exists():
            logger.info("Region mapping file not found - will compute regions on-the-fly")
            self._regions_loaded = True
            return

        try:
            with open(regions_path, "r", encoding="utf-8") as f:
                regions_data = json.load(f)

            # Load precomputed node -> region mapping
            node_regions = regions_data.get("node_regions", {})
            for str_id, region in node_regions.items():
                self._node_regions[int(str_id)] = region

            logger.info(f"Loaded {len(self._node_regions)} node region mappings")
            self._regions_loaded = True

        except Exception as e:
            logger.error(f"Failed to load region mappings: {e}")
            self._regions_loaded = True

    def _compute_node_region(self, x: float, y: float) -> str:
        """
        Compute the region for a node based on its coordinates.

        Uses Voronoi-style nearest-neighbor assignment to the closest
        class starting position.

        Args:
            x: Node X coordinate
            y: Node Y coordinate

        Returns:
            Region name (class name)
        """
        import math

        best_region = "UNKNOWN"
        best_distance = float("inf")

        for region_name, coords in self.CLASS_START_COORDS.items():
            distance = math.sqrt((x - coords["x"]) ** 2 + (y - coords["y"]) ** 2)
            if distance < best_distance:
                best_distance = distance
                best_region = region_name

        return best_region

    def get_node_region(self, node_id: int) -> Optional[str]:
        """
        Get the tree region for a specific node.

        Uses precomputed region mappings if available, otherwise computes
        the region based on distance to class starting positions.

        Args:
            node_id: The passive node ID

        Returns:
            Region name (e.g., "RANGER", "WARRIOR") or None if node not found
        """
        self._ensure_loaded()
        self._ensure_regions_loaded()

        # Check precomputed mapping first
        if node_id in self._node_regions:
            return self._node_regions[node_id]

        # Fall back to on-the-fly computation
        node_data = self._nodes.get(node_id)
        if not node_data:
            return None

        x = node_data.get("x", 0.0)
        y = node_data.get("y", 0.0)

        # Check if this is an ascendancy node (they have different coordinate systems)
        if node_data.get("is_ascendancy", False):
            # Ascendancy nodes don't belong to main tree regions
            return None

        region = self._compute_node_region(x, y)
        # Cache the result
        self._node_regions[node_id] = region
        return region

    def get_nodes_in_region(self, region: str, notable_only: bool = False) -> List[int]:
        """
        Get all node IDs that belong to a specific region.

        Args:
            region: Region name (e.g., "RANGER", "WARRIOR")
            notable_only: If True, only return notable nodes

        Returns:
            List of node IDs in the region
        """
        self._ensure_loaded()
        self._ensure_regions_loaded()

        result = []
        for node_id in self._nodes:
            node_region = self.get_node_region(node_id)
            if node_region == region:
                if notable_only:
                    if self._nodes[node_id].get("is_notable", False):
                        result.append(node_id)
                else:
                    result.append(node_id)

        return result

    def resolve(self, node_id: int, ascendancy: Optional[str] = None) -> Optional[ResolvedNode]:
        """
        Resolve a single node ID to full data.

        Args:
            node_id: The poe.ninja/PSG numeric node ID
            ascendancy: The character's ascendancy, if known. A swap-in
                ascendancy (Abyssal Lich) allocates the base ascendancy's graph
                ids, so its overridden nodes resolve to the override's name and
                stats (e.g. 23352 Rupture the Soul -> Rupture the Flesh).

        Returns:
            ResolvedNode with full data, or None if not found
        """
        self._ensure_loaded()

        node_data = self._nodes.get(node_id)
        if not node_data:
            return None

        overrides = node_data.get("ascendancy_overrides") or {}
        name = node_data.get("name", f"Unknown-{node_id}")
        stats = node_data.get("stats", [])
        node_asc = node_data.get("ascendancy", "") or ""
        overridden_from = None
        if ascendancy:
            # Callers pass display names from several sources ("Abyssal Lich",
            # "abyssal lich"); match case- and whitespace-insensitively.
            want = " ".join(ascendancy.split()).lower()
            ovr_key = next((k for k in overrides if k.lower() == want), None)
            shared = node_data.get("shared_with_ascendancies") or []
            shared_key = next((a for a in shared if a.lower() == want), None)
            if ovr_key:
                ovr = overrides[ovr_key]
                overridden_from = name
                name = ovr.get("name") or name
                stats = ovr.get("stats", [])
                node_asc = ovr_key
            elif shared_key:
                node_asc = shared_key

        return ResolvedNode(
            node_id=node_id,
            name=name,
            stats=stats,
            is_notable=node_data.get("is_notable", False),
            is_keystone=node_data.get("is_keystone", False),
            is_jewel_socket="Jewel Socket" in node_data.get("name", ""),
            x=node_data.get("x", 0.0),
            y=node_data.get("y", 0.0),
            connections=node_data.get("connections", []),
            icon=node_data.get("icon", ""),
            ascendancy=node_asc,
            stats_source=node_data.get("stats_source", ""),
            options=node_data.get("options", []),
            ascendancy_overrides=overrides,
            shared_with_ascendancies=node_data.get("shared_with_ascendancies", []),
            overridden_from=overridden_from,
        )

    def resolve_many(
        self, node_ids: List[int], ascendancy: Optional[str] = None
    ) -> List[ResolvedNode]:
        """
        Resolve multiple node IDs.

        Args:
            node_ids: List of node IDs
            ascendancy: Optional character ascendancy (see ``resolve``)

        Returns:
            List of ResolvedNode objects (only includes found nodes)
        """
        nodes = []
        for nid in node_ids:
            node = self.resolve(nid, ascendancy=ascendancy)
            if node:
                nodes.append(node)
        return nodes

    def _is_start(self, node_id: int) -> bool:
        """True for class start and ascendancy start nodes."""
        node = self._nodes.get(node_id) or {}
        return node_id in self.CLASS_STARTS or bool(node.get("is_ascendancy_start"))

    def missing_requirements(self, node_id: int, allocated: Set[int]) -> List[Dict[str, Any]]:
        """Nodes that must be allocated before ``node_id`` can be, and are not.

        From passiveskills.datc64 ConstraintNode: e.g. 197 Oracle nodes need
        The Unseen Path. Each entry is {node_id, name}.
        """
        self._ensure_loaded()
        needed = (self._unlocks.get(node_id) or {}).get("requires") or []
        return [n for n in needed if n["node_id"] not in allocated]

    def _can_step(self, current: int, neighbor: int, allocated: Set[int]) -> bool:
        """Whether a path may go from ``current`` to the unallocated ``neighbor``.

        Same rules as PoB2 src/Classes/PassiveSpec.lua BuildNodePathsToRootNodes
        (commit 76a451c47): never through a class or ascendancy start, never into
        another ascendancy, and only to nodes whose requirements are met. Mastery
        icons are linked in the graph but are only pictures.
        """
        if neighbor in self._image_only or self._is_start(neighbor):
            return False
        here = (self._nodes.get(current) or {}).get("ascendancy") or ""
        there = (self._nodes.get(neighbor) or {}).get("ascendancy") or ""
        if here != there and (there or current not in allocated):
            return False
        return not self.missing_requirements(neighbor, allocated)

    def _ascendancy_start(self, ascendancy: Optional[str]) -> Optional[int]:
        """Start node of an ascendancy; swap-in ones (Abyssal Lich) share one."""
        want = " ".join((ascendancy or "").split()).lower()
        if not want:
            return None
        for node_id, data in self._nodes.items():
            if data.get("is_ascendancy_start"):
                node = self.resolve(node_id, ascendancy=ascendancy)
                if node and node.ascendancy.lower() == want:
                    return node_id
        return None

    def _split_allocation(
        self, node_ids: Iterable[int], ascendancy: Optional[str] = None
    ) -> Tuple[Set[int], List[int]]:
        """Split allocated nodes into path roots and loose nodes.

        A group of linked nodes is anchored when it holds or touches a class or
        ascendancy start. Loose nodes belong to no anchored group: a jewel or
        passive can allow that, but nothing else can be allocated from them.
        A class start that is not in the list but anchors a separate group (a
        jewel or passive can grant a second start) becomes a root as well, and so
        does the start of ``ascendancy``: PoB leaves that one out of its lists.
        """
        allocated = {n for n in node_ids if n in self._adjacency}
        groups: List[Set[int]] = []
        seen: Set[int] = set()
        for node_id in node_ids:
            if node_id not in allocated or node_id in seen:
                continue
            group = {node_id}
            queue = deque([node_id])
            while queue:
                for neighbor in self._adjacency[queue.popleft()]:
                    if neighbor in allocated and neighbor not in group:
                        group.add(neighbor)
                        queue.append(neighbor)
            seen |= group
            groups.append(group)

        roots: Set[int] = set()
        loose: List[Set[int]] = []
        for group in groups:
            if any(self._is_start(n) for n in group):
                roots |= group
                continue
            touched = {s for n in group for s in self._adjacency[n] if self._is_start(s)}
            if touched:
                roots |= group | touched
            else:
                loose.append(group)
        if not roots and loose:
            # No start anywhere (a partial list): treat the largest group as the build
            loose.sort(key=len, reverse=True)
            roots = set(allocated)
            loose = loose[1:]
        ascendancy_start = self._ascendancy_start(ascendancy)
        if ascendancy_start is not None:
            roots.add(ascendancy_start)
        return roots, sorted(n for group in loose for n in group)

    def _search(self, roots: Iterable[int], allocated: Set[int]) -> Iterator[Tuple[int, int]]:
        """Breadth-first walk outward from ``roots``: yields (node, previous node)
        nearest first."""
        visited = set(roots)
        queue = deque(sorted(visited))
        while queue:
            current = queue.popleft()
            for neighbor in sorted(self._adjacency.get(current, ())):
                if neighbor in visited or not self._can_step(current, neighbor, allocated):
                    continue
                visited.add(neighbor)
                yield neighbor, current
                queue.append(neighbor)

    def find_path(self, start: int, end: int) -> Optional[PathResult]:
        """
        Find the shortest legal path between two nodes, as if only ``start`` were
        allocated. See ``find_path_from_build`` for a whole build.

        Args:
            start: Starting node ID
            end: Target node ID

        Returns:
            PathResult with path details, or None if no path exists
        """
        return self.find_path_from_build([start], end)

    def find_path_from_build(
        self, node_ids: List[int], end: int, ascendancy: Optional[str] = None
    ) -> Optional[PathResult]:
        """
        Find the shortest legal path from a build's allocated nodes to a node.

        ``distance`` is the number of points to spend; ``path`` starts with the
        allocated node it leaves from.

        Args:
            node_ids: Allocated node IDs
            end: Target node ID
            ascendancy: Optional character ascendancy (see ``resolve``)

        Returns:
            PathResult, or None if the node cannot be reached from this build
        """
        self._ensure_loaded()
        if end not in self._adjacency:
            return None
        allocated = set(node_ids)
        if end in allocated:
            return PathResult(
                start=end,
                end=end,
                path=[end],
                distance=0,
                nodes=self.resolve_many([end], ascendancy=ascendancy),
            )
        roots, _ = self._split_allocation(node_ids, ascendancy)
        previous: Dict[int, int] = {}
        for node_id, came_from in self._search(roots, allocated):
            previous[node_id] = came_from
            if node_id == end:
                path = [end]
                while path[-1] in previous:
                    path.append(previous[path[-1]])
                path.reverse()
                return PathResult(
                    start=path[0],
                    end=end,
                    path=path,
                    distance=len(path) - 1,
                    nodes=self.resolve_many(path, ascendancy=ascendancy),
                )
        return None

    def find_nearest_notables(
        self,
        from_nodes: List[int],
        limit: int = 5,
        exclude: Optional[Set[int]] = None,
        ascendancy: Optional[str] = None,
    ) -> List[Tuple[ResolvedNode, int]]:
        """
        Find the nearest notable nodes a build can still allocate.

        Args:
            from_nodes: List of allocated node IDs to search from
            limit: Maximum number of notables to return
            exclude: Set of node IDs to exclude
            ascendancy: Optional character ascendancy (see ``resolve``)

        Returns:
            List of (ResolvedNode, distance) tuples sorted by distance
        """
        self._ensure_loaded()
        excluded = set(exclude or ()) | set(from_nodes)
        roots, _ = self._split_allocation(from_nodes, ascendancy)
        distance = {node_id: 0 for node_id in roots}
        found: List[Tuple[ResolvedNode, int]] = []
        for node_id, came_from in self._search(roots, set(from_nodes)):
            distance[node_id] = distance[came_from] + 1
            if node_id in excluded:
                continue
            node = self.resolve(node_id, ascendancy=ascendancy)
            if node and node.is_notable:
                found.append((node, distance[node_id]))
                if len(found) >= limit:
                    break
        return found

    def class_names(self) -> List[str]:
        return sorted(name.title() for name in self.CLASS_TO_START_NODE)

    def start_node(self, name: str) -> Optional[int]:
        """Where a class, or the class of an ascendancy, starts on the tree."""
        wanted = " ".join(name.split()).lower()
        for ascendancy, class_name in self.ASCENDANCY_TO_CLASS.items():
            if ascendancy.lower() == wanted:
                return self.CLASS_TO_START_NODE.get(class_name)
        return self.CLASS_TO_START_NODE.get(wanted.upper())

    def on_main_tree(self, node_ids: Iterable[int]) -> bool:
        """True when one of the nodes is outside every ascendancy."""
        nodes = (self.resolve(node_id) for node_id in node_ids)
        return any(node and not node.ascendancy for node in nodes)

    def find_by_name(self, name: str) -> List[ResolvedNode]:
        """Notables and keystones on the tree with this name (case-insensitive).
        Some names are shared by two nodes."""
        want = " ".join(name.split()).lower()
        candidates = self.get_all_keystones() + self.get_all_notables()
        # Some names carry a trailing space in the game data ("Shuriken ")
        return [n for n in candidates if n and " ".join(n.name.split()).lower() == want]

    def analyze_build(
        self,
        node_ids: List[int],
        find_recommendations: bool = True,
        ascendancy: Optional[str] = None,
    ) -> BuildAnalysis:
        """
        Analyze a character's allocated passive nodes.

        Args:
            node_ids: List of allocated node IDs from poe.ninja
            find_recommendations: Whether to find nearest unallocated notables
            ascendancy: Character ascendancy; swap-in ascendancies (Abyssal
                Lich) then resolve their overridden nodes (see ``resolve``)

        Returns:
            BuildAnalysis with categorized nodes and recommendations
        """
        self._ensure_loaded()

        keystones = []
        notables = []
        small_nodes = []
        jewel_sockets = []
        unresolved = []

        node_set = set(node_ids)

        for nid in node_ids:
            node = self.resolve(nid, ascendancy=ascendancy)
            if not node:
                unresolved.append(nid)
                continue

            if node.is_keystone:
                keystones.append(node)
            elif node.is_notable:
                notables.append(node)
            elif node.is_jewel_socket:
                jewel_sockets.append(node)
            else:
                small_nodes.append(node)

        # Check connectivity (only among resolved nodes)
        _, loose_ids = self._split_allocation(node_ids)
        loose_nodes = self.resolve_many(loose_ids, ascendancy=ascendancy)
        is_connected = not loose_ids

        # Find nearest unallocated notables
        nearest_notables = []
        if find_recommendations:
            nearest_notables = self.find_nearest_notables(
                node_ids, limit=5, exclude=node_set, ascendancy=ascendancy
            )

        # Determine likely class start
        all_resolved = keystones + notables + small_nodes + jewel_sockets
        class_start = self._identify_class(node_set, all_resolved, ascendancy)

        # Estimate tree region based on node coordinates
        tree_region = self.estimate_tree_region(all_resolved)

        # Generate connectivity note
        connectivity_note = None
        if not is_connected:
            names = ", ".join(n.name for n in loose_nodes[:10])
            more = f" and {len(loose_nodes) - 10} more" if len(loose_nodes) > 10 else ""
            connectivity_note = (
                f"{len(loose_nodes)} allocated node(s) are not linked to the rest: {names}{more}. "
                "That is legal if a jewel or passive lets you allocate them unconnected; "
                "otherwise the node list is incomplete or the tree is invalid."
            )
        if unresolved:
            # Also behind most "not linked" notes: the link ran through them.
            shown = ", ".join(str(n) for n in unresolved[:10])
            unknown_note = (
                f"{len(unresolved)} allocated node(s) are not in this server's tree data "
                f"(ids {shown}), so their stats and the paths through them are missing here."
            )
            newer = note_if_game_is_newer()
            if newer:
                unknown_note += f" {newer}."
            connectivity_note = " ".join(filter(None, (connectivity_note, unknown_note)))

        return BuildAnalysis(
            total_nodes=len(node_ids),
            keystones=keystones,
            notables=notables,
            small_nodes=small_nodes,
            jewel_sockets=jewel_sockets,
            is_connected=is_connected,
            nearest_notables=nearest_notables,
            class_start=class_start,
            unresolved_nodes=unresolved,
            tree_region=tree_region,
            connectivity_note=connectivity_note,
        )

    def _identify_class(
        self, node_set: Set[int], nodes: List[ResolvedNode], ascendancy: Optional[str]
    ) -> Optional[str]:
        """Name the class that allocated these nodes, or None.

        Two classes share each start node, so only an ascendancy names one for
        certain. Without it both are given ("Duelist or Mercenary").
        """
        for name in [ascendancy, *(n.ascendancy for n in nodes)]:
            if name in self.ASCENDANCY_TO_CLASS:
                return self.ASCENDANCY_TO_CLASS[name].title()

        starts = [s for s in self.CLASS_STARTS if s in node_set]
        if not starts:
            # Some sources leave the start node out: accept a neighbour of it.
            starts = [
                s
                for s in self.CLASS_STARTS
                if any(n in node_set for n in self._adjacency.get(s, ()))
            ]
        if len(starts) != 1:
            return None
        sharing = [c.title() for c, s in self.CLASS_TO_START_NODE.items() if s == starts[0]]
        return " or ".join(sorted(sharing))

    def get_node_count(self) -> int:
        """Return total number of nodes in database."""
        self._ensure_loaded()
        return len(self._nodes)

    def node_names(self) -> List[str]:
        """Display name of every node, for name matching."""
        self._ensure_loaded()
        return [node.get("name") or "" for node in self._nodes.values()]

    def get_all_notables(self) -> List[ResolvedNode]:
        """Return all notable nodes."""
        self._ensure_loaded()
        return [
            self.resolve(nid) for nid in self._nodes if self._nodes[nid].get("is_notable", False)
        ]

    def get_all_keystones(self) -> List[ResolvedNode]:
        """Return all keystone nodes."""
        self._ensure_loaded()
        return [
            self.resolve(nid) for nid in self._nodes if self._nodes[nid].get("is_keystone", False)
        ]

    def estimate_tree_region(self, nodes: List[ResolvedNode]) -> Optional[str]:
        """
        Estimate which tree region a build is primarily located in.

        Uses the average coordinates of allocated nodes to determine
        which class region the build is centered in.

        Returns:
            Region name or None if cannot be determined
        """
        if not nodes:
            return None

        # Calculate centroid of allocated nodes
        total_x = sum(n.x for n in nodes if n.x != 0)
        total_y = sum(n.y for n in nodes if n.y != 0)
        count = sum(1 for n in nodes if n.x != 0 or n.y != 0)

        if count == 0:
            return None

        avg_x = total_x / count
        avg_y = total_y / count

        # Find which region the centroid is closest to
        best_region = None
        best_score = float("inf")

        for region_name, bounds in self.TREE_REGIONS.items():
            x_min, x_max = bounds["x_range"]
            y_min, y_max = bounds["y_range"]

            # Calculate distance to region center
            region_center_x = (x_min + x_max) / 2
            region_center_y = (y_min + y_max) / 2

            distance = ((avg_x - region_center_x) ** 2 + (avg_y - region_center_y) ** 2) ** 0.5

            if distance < best_score:
                best_score = distance
                best_region = region_name

        return best_region

    def get_region_notables(self, region: str, limit: int = 10) -> List[ResolvedNode]:
        """
        Get notable nodes that are within a specific tree region.

        Args:
            region: Region name (e.g., "WARRIOR", "RANGER", "HUNTRESS")
            limit: Maximum notables to return

        Returns:
            List of notable nodes in that region
        """
        self._ensure_loaded()

        # Handle region aliases (e.g., HUNTRESS -> RANGER, WITCH -> SORCERESS)
        canonical_region = self.REGION_ALIASES.get(region, region)

        if canonical_region not in self.TREE_REGIONS:
            return []

        bounds = self.TREE_REGIONS[canonical_region]
        x_min, x_max = bounds["x_range"]
        y_min, y_max = bounds["y_range"]

        region_notables = []
        for nid, node_data in self._nodes.items():
            if not node_data.get("is_notable", False):
                continue

            x = node_data.get("x", 0)
            y = node_data.get("y", 0)

            if x_min <= x <= x_max and y_min <= y <= y_max:
                node = self.resolve(nid)
                if node:
                    region_notables.append(node)

            if len(region_notables) >= limit:
                break

        return region_notables

    def get_class_for_ascendancy(self, ascendancy: str) -> Optional[str]:
        """
        Get the base class for a given ascendancy.

        Args:
            ascendancy: Ascendancy name (e.g., "Deadeye", "Infernalist")

        Returns:
            Base class name or None if unknown
        """
        return self.ASCENDANCY_TO_CLASS.get(ascendancy)


# Singleton instance for convenience
_resolver: Optional[PassiveTreeResolver] = None


def get_resolver() -> PassiveTreeResolver:
    """Get the singleton PassiveTreeResolver instance."""
    global _resolver
    if _resolver is None:
        _resolver = PassiveTreeResolver()
    return _resolver


if __name__ == "__main__":
    # Demo usage
    resolver = PassiveTreeResolver()

    # Test character nodes
    char_nodes = [
        2455,
        2847,
        3717,
        6178,
        7062,
        8092,
        13081,
        19998,
        21755,
        28556,
        30082,
        31763,
        33415,
        41210,
        43155,
        43578,
        44430,
        44605,
        48588,
        48635,
        49657,
        52125,
        53683,
        54127,
        54282,
        55802,
        59028,
        59881,
        59915,
        63526,
    ]

    print("=== PASSIVE TREE RESOLVER DEMO ===\n")

    # Resolve single node
    power_shots = resolver.resolve(6178)
    if power_shots:
        print(f"Single node: {power_shots.name}")
        print(f"  Stats: {power_shots.stats}")
        print(f"  Type: {power_shots.node_type}")

    # Analyze full build
    print("\n--- Build Analysis ---")
    analysis = resolver.analyze_build(char_nodes)
    print(f"Total: {analysis.total_nodes} nodes")
    print(f"Keystones: {len(analysis.keystones)}")
    print(f"Notables ({len(analysis.notables)}): {[n.name for n in analysis.notables]}")
    print(f"Connected: {analysis.is_connected}")
    print(f"Class: {analysis.class_start}")

    if analysis.nearest_notables:
        print(f"\nNearest unallocated notables:")
        for node, dist in analysis.nearest_notables:
            print(f"  - {node.name} ({dist} nodes away)")

    # Pathfinding
    print("\n--- Pathfinding ---")
    path = resolver.find_path(50986, 6178)  # DUELIST to Power Shots
    if path:
        print(f"DUELIST -> Power Shots: {path.distance} nodes")
        for i, node in enumerate(path.nodes[:5]):
            print(f"  {i+1}. {node.name} ({node.node_type})")
        if len(path.nodes) > 5:
            print(f"  ... and {len(path.nodes) - 5} more")
