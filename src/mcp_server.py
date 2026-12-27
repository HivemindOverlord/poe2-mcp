#!/usr/bin/env python3
"""
Path of Exile 2 Build Optimizer MCP Server
Main server implementation with MCP protocol support
"""

import asyncio
import difflib
import json
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Add parent directory to path for imports when run directly
sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp.server.stdio
import mcp.types as types
from mcp.server import NotificationOptions, Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.models import InitializationOptions

# Import with fallback for both direct and module execution
try:
    from . import mcp_content, tool_labels
    from .ai.query_handler import QueryHandler
    from .ai.recommendation_engine import RecommendationEngine
    from .analyzer.character_comparator import CharacterComparator
    from .analyzer.content_readiness_checker import ContentReadinessChecker
    from .analyzer.damage_scaling_analyzer import DamageScalingAnalyzer
    from .analyzer.gear_comparator import GearComparator
    from .analyzer.gear_evaluator import GearEvaluator
    from .analyzer.top_player_fetcher import TopPlayerFetcher
    from .analyzer.weakness_detector import WeaknessDetector
    from .answers_in_docker import add_note as container_note
    from .api.cache_manager import CacheManager
    from .api.character_fetcher import CharacterFetcher

    # Local live-game readers (Client.txt log + client config INI)
    from .api.client_log_reader import ClientLogReader
    from .api.game_config_reader import GameConfigReader
    from .api.poe_api import PoEAPIClient
    from .api.poe_ninja_removed import (
        POE_NINJA_REMOVED_TOOL_NOTE,
        STATUS_REMOVED,
        poe_ninja_removed_markdown,
    )
    from .api.rate_limiter import RateLimiter
    from .api.trade_api import CURRENCIES, TradeAPI, TradeError
    from .calculator.build_scorer import BuildScorer
    from .calculator.damage_calculator import DamageCalculator
    from .calculator.ehp_calculator import EHPCalculator
    from .calculator.level_limits import gem_level_for
    from .calculator.spirit_calculator import SpiritCalculator
    from .config import CACHE_DIR, DATA_DIR, LOGS_DIR, SETTING_PROBLEMS, settings

    # Fresh data provider - Single Source of Truth
    from .data.data_health import TOOLS_WITHOUT_GAME_DATA, DataHealth
    from .data.fresh_data_provider import get_fresh_data_provider
    from .data.item_search import EQUIPMENT_CLASSES, format_search_results
    from .data.item_search import search_items as search_canonical_items
    from .data.keyword_definitions import get_keyword_definitions
    from .data.resistance_penalty import endgame_area_level, get_resistance_penalty
    from .data.skill_damage import (
        SkillBaseDamage,
        get_base_damage,
        level_key,
        load_granted_skills,
        parse_base_damage,
    )
    from .data.unique_sources import OLD_TIERS, SOURCE_TIERS
    from .data.unique_sources import drop_tier as unique_drop_tier
    from .data.unique_sources import source_text
    from .database.manager import DatabaseManager

    # Passive tree resolver for poe.ninja node ID resolution
    from .gem_view import ATTRIBUTES, add_use_details, cost_text, requirement_text, uses_weapon_time
    from .knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase
    from .knowledge.question_topics import find_topics
    from .library_versions import REQUIREMENTS, outdated
    from .name_matching import NameMatcher, name_key
    from .optimizer.gear_optimizer import GearOptimizer
    from .optimizer.gear_upgrade import GEAR_SLOTS as GEAR_UPGRADE_SLOTS
    from .optimizer.gear_upgrade import MODES as GEAR_UPGRADE_MODES

    # New enhancement features
    from .optimizer.gem_synergy_calculator import GemSynergyCalculator
    from .optimizer.passive_optimizer import PassiveOptimizer
    from .optimizer.skill_optimizer import SkillOptimizer
    from .optimizer.support_validation import (
        NO_GEM_NOTE,
        describe_type_expression,
        load_rule_data,
        support_damage_multiplier,
        template_gem_name,
        validate_support_rules,
        with_first_tier,
    )
    from .parsers.passive_tree_resolver import PassiveTreeResolver, ResolvedNode
    from .pob.exporter import PoBExporter
    from .pob.importer import PoBImporter, format_build_json
    from .pob.known_builds import (
        BUILD_ID_OPTION,
        BUILD_ID_TOOLS,
        KnownBuilds,
        id_note,
    )
    from .pob.reply_view import VIEW_NOTE, compact
    from .pob.untrusted_text import (
        AUTHOR_TEXT_NOTICE,
        one_line,
        strip_invisible,
    )
    from .stat_text_match import StatQuery
    from .stat_text_match import pick as pick_by_text
    from .stat_text_match import same_stat, spell_out
    from .utils.list_filters import damage_elements, has_any_tag, words_match
    from .utils.option_names import add_note, rename_options, unused_options
    from .utils.pob_turns import PoBTurns, needs_turn
    from .utils.progress import with_progress
    from .utils.tool_arguments import (
        MAX_REPLY_CHARS,
        PAGED_TOOLS,
        add_minimums,
        normalize_arguments,
    )
    from .utils.value_checks import unknown_tags_note, wrong_dps_value, wrong_tolerance
except ImportError:
    # Fallback for direct execution
    from src import mcp_content, tool_labels
    from src.ai.query_handler import QueryHandler
    from src.ai.recommendation_engine import RecommendationEngine
    from src.analyzer.character_comparator import CharacterComparator
    from src.analyzer.content_readiness_checker import ContentReadinessChecker
    from src.analyzer.damage_scaling_analyzer import DamageScalingAnalyzer
    from src.analyzer.gear_comparator import GearComparator
    from src.analyzer.gear_evaluator import GearEvaluator
    from src.analyzer.top_player_fetcher import TopPlayerFetcher
    from src.analyzer.weakness_detector import WeaknessDetector
    from src.answers_in_docker import add_note as container_note
    from src.api.cache_manager import CacheManager
    from src.api.character_fetcher import CharacterFetcher

    # Local live-game readers (Client.txt log + client config INI)
    from src.api.client_log_reader import ClientLogReader
    from src.api.game_config_reader import GameConfigReader
    from src.api.poe_api import PoEAPIClient
    from src.api.poe_ninja_removed import (
        POE_NINJA_REMOVED_TOOL_NOTE,
        STATUS_REMOVED,
        poe_ninja_removed_markdown,
    )
    from src.api.rate_limiter import RateLimiter
    from src.api.trade_api import CURRENCIES, TradeAPI, TradeError
    from src.calculator.build_scorer import BuildScorer
    from src.calculator.damage_calculator import DamageCalculator
    from src.calculator.ehp_calculator import EHPCalculator
    from src.calculator.level_limits import gem_level_for
    from src.calculator.spirit_calculator import SpiritCalculator
    from src.config import CACHE_DIR, DATA_DIR, LOGS_DIR, SETTING_PROBLEMS, settings

    # Fresh data provider - Single Source of Truth
    from src.data.data_health import TOOLS_WITHOUT_GAME_DATA, DataHealth
    from src.data.fresh_data_provider import get_fresh_data_provider
    from src.data.item_search import EQUIPMENT_CLASSES, format_search_results
    from src.data.item_search import search_items as search_canonical_items
    from src.data.keyword_definitions import get_keyword_definitions
    from src.data.resistance_penalty import endgame_area_level, get_resistance_penalty
    from src.data.skill_damage import (
        SkillBaseDamage,
        get_base_damage,
        level_key,
        load_granted_skills,
        parse_base_damage,
    )
    from src.data.unique_sources import OLD_TIERS, SOURCE_TIERS
    from src.data.unique_sources import drop_tier as unique_drop_tier
    from src.data.unique_sources import source_text
    from src.database.manager import DatabaseManager

    # Passive tree resolver for poe.ninja node ID resolution
    from src.gem_view import (
        ATTRIBUTES,
        add_use_details,
        cost_text,
        requirement_text,
        uses_weapon_time,
    )
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase
    from src.knowledge.question_topics import find_topics
    from src.library_versions import REQUIREMENTS, outdated
    from src.name_matching import NameMatcher, name_key
    from src.optimizer.gear_optimizer import GearOptimizer
    from src.optimizer.gear_upgrade import GEAR_SLOTS as GEAR_UPGRADE_SLOTS
    from src.optimizer.gear_upgrade import MODES as GEAR_UPGRADE_MODES

    # New enhancement features
    from src.optimizer.gem_synergy_calculator import GemSynergyCalculator
    from src.optimizer.passive_optimizer import PassiveOptimizer
    from src.optimizer.skill_optimizer import SkillOptimizer
    from src.optimizer.support_validation import (
        NO_GEM_NOTE,
        describe_type_expression,
        load_rule_data,
        support_damage_multiplier,
        template_gem_name,
        validate_support_rules,
        with_first_tier,
    )
    from src.parsers.passive_tree_resolver import PassiveTreeResolver, ResolvedNode
    from src.pob.exporter import PoBExporter
    from src.pob.importer import PoBImporter, format_build_json
    from src.pob.known_builds import (
        BUILD_ID_OPTION,
        BUILD_ID_TOOLS,
        KnownBuilds,
        id_note,
    )
    from src.pob.reply_view import VIEW_NOTE, compact
    from src.pob.untrusted_text import (
        AUTHOR_TEXT_NOTICE,
        one_line,
        strip_invisible,
    )
    from src.stat_text_match import StatQuery
    from src.stat_text_match import pick as pick_by_text
    from src.stat_text_match import same_stat, spell_out
    from src.utils.list_filters import damage_elements, has_any_tag, words_match
    from src.utils.option_names import add_note, rename_options, unused_options
    from src.utils.pob_turns import PoBTurns, needs_turn
    from src.utils.progress import with_progress
    from src.utils.tool_arguments import (
        MAX_REPLY_CHARS,
        PAGED_TOOLS,
        add_minimums,
        normalize_arguments,
    )
    from src.utils.value_checks import unknown_tags_note, wrong_dps_value, wrong_tolerance

# Setup logging to both file and stderr (for Claude Desktop logs)
import sys

try:
    from .utils.log_text import log_level, short_arguments
except ImportError:
    from src.utils.log_text import log_level, short_arguments

# Configure logging to stderr for Claude Desktop
logging.basicConfig(
    level=log_level(settings.LOG_LEVEL),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stderr),  # Log to stderr for Claude Desktop
    ],
)
logging.getLogger("aiosqlite").setLevel(logging.INFO)  # DEBUG: two lines per cache lookup
logger = logging.getLogger(__name__)


# Also log to stderr directly for immediate visibility
def debug_log(message):
    """Direct logging to stderr for Claude Desktop"""
    print(f"[MCP-SERVER] {message}", file=sys.stderr, flush=True)


# Shared text-search helpers (P2 / #115). Lives in a separate module so test
# files can import the helper without triggering full mcp_server init.
try:
    from .base_item_view import base_level, base_summary, describe_base_items, find_base_items
    from .gem_wording import skill_lines, support_effect_lines, switches
    from .text_search import abbreviated, did_you_mean, rank_name_matches
except ImportError:
    from src.base_item_view import base_level, base_summary, describe_base_items, find_base_items
    from src.gem_wording import skill_lines, support_effect_lines, switches
    from src.text_search import abbreviated, did_you_mean, rank_name_matches

# Provenance banner helper (P3 / #116). Lightweight module — safe to import
# at module top.
try:
    from .provenance import (
        CANONICAL,
        COMPUTED,
        EXTERNAL,
        INTERPRETED,
    )
    from .provenance import format_banner as format_provenance
except ImportError:
    from src.provenance import (
        CANONICAL,
        COMPUTED,
        EXTERNAL,
        INTERPRETED,
    )
    from src.provenance import format_banner as format_provenance

# Mod-data helpers (#118). Inline-stat_id-aware extraction from mods.json.
try:
    from .affix_limits import AFFIX_LIMITS_SOURCE as _AFFIX_LIMITS_SOURCE
    from .affix_limits import check_affix_counts as _check_affix_counts
    from .affix_limits import get_affix_limits as _get_affix_limits
    from .gem_renames import older_names, skill_pairs, support_pairs
    from .item_mod_rules import DOMAIN_NAMES
    from .item_mod_rules import DOMAIN_NAMES as _DOMAIN_NAMES
    from .item_mod_rules import GENESIS_TREE_ONLY
    from .item_mod_rules import MOD_RULES_SOURCE as _MOD_RULES_SOURCE
    from .item_mod_rules import get_item_mod_rules as _get_item_mod_rules
    from .item_mod_rules import load_mods as _load_mods
    from .item_mod_rules import split_numbers as _split_numbers
    from .mod_data import canonical_mods_path as _canonical_mods_path
    from .mod_data import find_mods_file as _find_mods_file
    from .mod_data import iter_resolved_stats as _iter_resolved_stats
    from .mod_data import legacy_mods_path as _legacy_mods_path
    from .mod_data import load_stat_lookup as _load_stat_lookup
    from .mod_data import mod_value_range as _mod_value_range
    from .mod_tiers import describe_mod_tiers as _describe_mod_tiers
except ImportError:
    from src.affix_limits import AFFIX_LIMITS_SOURCE as _AFFIX_LIMITS_SOURCE
    from src.affix_limits import check_affix_counts as _check_affix_counts
    from src.affix_limits import get_affix_limits as _get_affix_limits
    from src.gem_renames import older_names, skill_pairs, support_pairs
    from src.item_mod_rules import DOMAIN_NAMES
    from src.item_mod_rules import DOMAIN_NAMES as _DOMAIN_NAMES
    from src.item_mod_rules import GENESIS_TREE_ONLY
    from src.item_mod_rules import MOD_RULES_SOURCE as _MOD_RULES_SOURCE
    from src.item_mod_rules import get_item_mod_rules as _get_item_mod_rules
    from src.item_mod_rules import load_mods as _load_mods
    from src.item_mod_rules import split_numbers as _split_numbers
    from src.mod_data import canonical_mods_path as _canonical_mods_path
    from src.mod_data import find_mods_file as _find_mods_file
    from src.mod_data import iter_resolved_stats as _iter_resolved_stats
    from src.mod_data import legacy_mods_path as _legacy_mods_path
    from src.mod_data import load_stat_lookup as _load_stat_lookup
    from src.mod_data import mod_value_range as _mod_value_range
    from src.mod_tiers import describe_mod_tiers as _describe_mod_tiers

# Opt-in error reporting (`report_error` tool). Helper module keeps the capture
# buffer + report/link builders unit-testable without full server init.
try:
    from .error_reporter import (
        REPORT_EMAIL,
        ErrorRecorder,
        build_report,
        github_issue_link,
        mailto_link,
        report_to_text,
    )
except ImportError:
    from src.error_reporter import (
        REPORT_EMAIL,
        ErrorRecorder,
        build_report,
        github_issue_link,
        mailto_link,
        report_to_text,
    )


debug_log("=== PoE2 Build Optimizer MCP Server ===")
debug_log(f"Python version: {sys.version}")
debug_log(f"Working directory: {Path.cwd()}")
debug_log(f"Script location: {__file__}")


def _levels_for(args: dict, default_gem_level: int) -> Tuple[int, int]:
    """(character level, gem level) for the offline optimizers."""
    given = args.get("character_level")
    level = max(1, min(int(given), 100)) if given else 80
    usual = gem_level_for(level) if given else default_gem_level
    return level, int(args.get("gem_level") or usual)


def _parse_resistances(raw: Any) -> Dict[str, float]:
    """Enemy resistance argument -> {damage_type: percent}; ignores bad entries."""
    out: Dict[str, float] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                out[str(key).lower()] = float(value)
            except (TypeError, ValueError):
                continue
    return out


NEAREST_WITH_STAT = 12  # notables analyze_passive_tree lists for one filter_stat


class PoE2BuildOptimizerMCP:
    """
    Main MCP server for Path of Exile 2 build optimization
    Provides AI-powered build recommendations through MCP protocol
    """

    def __init__(self) -> None:
        self.server = Server("poe2-build-optimizer")
        self.db_manager: Optional[DatabaseManager] = None
        self.poe_api: Optional[PoEAPIClient] = None
        self.cache_manager: Optional[CacheManager] = None
        self.rate_limiter: Optional[RateLimiter] = None
        self.char_fetcher: Optional[CharacterFetcher] = None
        self.trade_api: Optional[TradeAPI] = None

        # Analyzers and Optimizers
        self.build_scorer: Optional[BuildScorer] = None
        self.gear_optimizer: Optional[GearOptimizer] = None
        self.passive_optimizer: Optional[PassiveOptimizer] = None
        self.skill_optimizer: Optional[SkillOptimizer] = None

        # Comparison System
        self.top_player_fetcher: Optional[TopPlayerFetcher] = None
        self.comparator: Optional[CharacterComparator] = None

        # Phase 1-3 Calculators and Analyzers
        self.weakness_detector: Optional[WeaknessDetector] = None
        self.gear_evaluator: Optional[GearEvaluator] = None
        self.ehp_calculator: Optional[EHPCalculator] = None
        self.spirit_calculator: Optional[SpiritCalculator] = None
        self.damage_calculator: Optional[DamageCalculator] = None

        # New Enhancement Features
        self.gem_synergy_calculator: Optional[GemSynergyCalculator] = None
        self.mechanics_kb: Optional[PoE2MechanicsKnowledgeBase] = None
        self.gear_comparator: Optional[GearComparator] = None
        self.damage_scaling_analyzer: Optional[DamageScalingAnalyzer] = None
        self.content_readiness_checker: Optional[ContentReadinessChecker] = None

        # AI Components
        self.query_handler: Optional[QueryHandler] = None
        self.recommendation_engine: Optional[RecommendationEngine] = None

        # Path of Building
        self.pob_importer: Optional[PoBImporter] = None
        self.pob_exporter: Optional[PoBExporter] = None
        # Live PoB bridge client (lazy — only built when a pob_* tool is called)
        self.pob_client = None
        self.pob_port_used: Optional[int] = None  # the PoB that last answered a tool
        self.pob_notes: List[str] = []  # said once, above the reply that used that PoB
        self.pob_turns = PoBTurns()
        self.known_builds = KnownBuilds(PoBImporter().import_xml_sync)

        # Passive Tree Resolver (for poe.ninja node ID resolution)
        self.passive_tree_resolver: Optional[PassiveTreeResolver] = None

        # Local live-game readers (no API — read the running client's files)
        self.client_log_reader: Optional[ClientLogReader] = None
        self.game_config_reader: Optional[GameConfigReader] = None

        # Conversation context
        self.conversation_contexts: Dict[str, Any] = {}

        # Redacted ring buffer of recent handler errors, packaged on demand by
        # the `report_error` tool. Stores arg keys only — never arg values.
        self._error_recorder = ErrorRecorder()
        self.data_health = DataHealth()
        self._name_matcher = self._create_name_matcher()
        self._tool_options: Dict[str, Dict[str, Any]] = {}

        self._register_tools()
        self._register_resources()
        self._register_prompts()

    async def initialize(self):
        """Initialize all server components"""
        try:
            debug_log("Starting server initialization...")
            logger.info("Initializing PoE2 Build Optimizer MCP Server...")

            # Initialize database
            debug_log("Initializing database manager...")
            self.db_manager = DatabaseManager()
            await self.db_manager.initialize()
            logger.info("Database initialized")
            debug_log("Database initialization complete")

            # Initialize cache
            debug_log("Initializing cache manager...")
            self.cache_manager = CacheManager()
            await self.cache_manager.initialize()
            logger.info("Cache manager initialized")
            debug_log("Cache manager initialization complete")

            # Initialize rate limiter
            self.rate_limiter = RateLimiter()
            logger.info("Rate limiter initialized")

            # Initialize API client
            self.poe_api = PoEAPIClient(
                cache_manager=self.cache_manager, rate_limiter=self.rate_limiter
            )
            logger.info("PoE API client initialized")

            # Initialize character fetcher
            self.char_fetcher = CharacterFetcher(
                cache_manager=self.cache_manager, rate_limiter=self.rate_limiter
            )
            logger.info("Character fetcher initialized")

            # Initialize trade API
            if settings.ENABLE_TRADE_INTEGRATION:
                self.trade_api = TradeAPI()
                logger.info("Trade API initialized")

            # Initialize calculators and optimizers
            self.build_scorer = BuildScorer(self.db_manager)
            self.gear_optimizer = GearOptimizer(self.db_manager)
            self.passive_optimizer = PassiveOptimizer(self.db_manager)
            self.skill_optimizer = SkillOptimizer(self.db_manager)
            logger.info("Optimizers initialized")

            # Initialize comparison system
            self.top_player_fetcher = TopPlayerFetcher(
                cache_manager=self.cache_manager, rate_limiter=self.rate_limiter
            )
            self.comparator = CharacterComparator()
            logger.info("Comparison system initialized")

            # Initialize Phase 1-3 calculators and analyzers
            self.weakness_detector = WeaknessDetector()
            self.gear_evaluator = GearEvaluator()
            self.ehp_calculator = EHPCalculator()
            self.spirit_calculator = SpiritCalculator()
            self.damage_calculator = DamageCalculator()
            logger.info("Advanced calculators and analyzers initialized")

            # Initialize new enhancement features
            self.gem_synergy_calculator = GemSynergyCalculator()
            # Load support gems from SQLite database (authoritative source with display names)
            support_gem_count = await self.gem_synergy_calculator.load_support_gems_from_database(
                self.db_manager
            )
            if support_gem_count > 0:
                logger.info(
                    f"GemSynergyCalculator: Loaded {support_gem_count} support gems from database"
                )
            self.mechanics_kb = PoE2MechanicsKnowledgeBase(
                db_manager=self.db_manager
            )  # Pass db_manager for .datc64 access
            self.gear_comparator = GearComparator()
            self.damage_scaling_analyzer = DamageScalingAnalyzer()
            self.content_readiness_checker = ContentReadinessChecker()
            logger.info("Enhancement features initialized (gem synergy, mechanics KB, etc.)")
            debug_log(
                "Enhancement features ready: gem synergy calculator, mechanics knowledge base, gear comparator, damage scaling analyzer, content readiness checker"
            )

            # Initialize AI components
            if settings.ENABLE_AI_INSIGHTS:
                self.query_handler = QueryHandler()
                self.recommendation_engine = RecommendationEngine(db_manager=self.db_manager)
                logger.info("AI components initialized")

            # Initialize PoB components
            if settings.ENABLE_POB_EXPORT:
                self.pob_importer = PoBImporter()
                self.pob_exporter = PoBExporter()
                logger.info("Path of Building components initialized")

            # Initialize Passive Tree Resolver for poe.ninja node ID resolution
            try:
                self.passive_tree_resolver = PassiveTreeResolver()
                node_count = self.passive_tree_resolver.get_node_count()
                logger.info(f"Passive tree resolver initialized ({node_count} nodes)")
                debug_log(f"Passive tree resolver loaded {node_count} nodes")
            except Exception as e:
                logger.warning(f"Passive tree resolver initialization failed (non-critical): {e}")

            # Initialize local live-game readers (Client.txt + config INI).
            # These are cheap, file-based, and degrade gracefully when the game
            # isn't installed at a known path (is_available() == False).
            try:
                self.client_log_reader = ClientLogReader()
                self.game_config_reader = GameConfigReader()
                log_found = self.client_log_reader.is_available()
                cfg_found = self.game_config_reader.is_available()
                logger.info(
                    f"Local game readers initialized (Client.txt: "
                    f"{'found' if log_found else 'not found'}, "
                    f"config: {'found' if cfg_found else 'not found'})"
                )
            except Exception as e:
                logger.warning(f"Local game reader init failed (non-critical): {e}")

            logger.info("PoE2 Build Optimizer MCP Server initialized successfully")

        except Exception as e:
            debug_log(f"INITIALIZATION ERROR: {e}")
            logger.error(f"Failed to initialize server: {e}")
            import traceback

            debug_log(f"Traceback:\n{traceback.format_exc()}")
            raise

    async def __aenter__(self) -> "PoE2BuildOptimizerMCP":
        """Embed the server in a script: ``async with PoE2BuildOptimizerMCP() as srv``.

        Initializes on entry and always runs cleanup() on exit. Without
        cleanup(), aiosqlite's non-daemon worker thread keeps the Python
        process alive after asyncio.run() returns; run() already cleans up
        for the stdio server, but scripts that call initialize() directly
        would hang.
        """
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.cleanup()

    async def cleanup(self):
        """Cleanup server resources"""
        try:
            logger.info("Cleaning up server resources...")

            if self.trade_api:
                await self.trade_api.close()

            if self.cache_manager:
                await self.cache_manager.close()

            if self.db_manager:
                await self.db_manager.close()

            logger.info("Server cleanup complete")

        except Exception as e:
            logger.error(f"Error during cleanup: {e}")

    async def handle_call_tool(self, name: str, arguments: dict) -> List[types.TextContent]:
        """Public entry point for tool calls (MCP SDK + integration tests).

        Thin wrapper: dispatches to the internal handler, then records any
        handler `Error:` response into the redacted buffer for `report_error`.
        Capture must never break a tool call, so it is fully guarded.
        """
        typed = normalize_arguments(arguments or {})
        options = await self._options_of(name)
        if options is not None:
            typed = rename_options(name, typed, options)
        arguments = self._name_matcher.correct(name, typed)
        try:
            filled = self.known_builds.fill(name, arguments)
        except ValueError as e:
            return [types.TextContent(type="text", text=f"Error: {e}")]
        result = await self._dispatch_in_turn(name, filled)
        if self.pob_notes and result:
            notes, self.pob_notes = "\n".join(self.pob_notes), []
            result = [types.TextContent(type="text", text=f"{notes}\n\n{result[0].text}")]
        incomplete = self.known_builds.missing_parts(name, arguments)
        if incomplete and result:
            result = [types.TextContent(type="text", text=f"{incomplete}\n\n{result[0].text}")]
        # Shorten the page rather than the text: the tool then states the right
        # total and the offset of the next page itself.
        limit = arguments.get("limit") or PAGED_TOOLS.get(name, 0)
        while name in PAGED_TOOLS and limit > 1:
            size = sum(len(getattr(c, "text", "")) for c in result)
            if size <= MAX_REPLY_CHARS:
                break
            limit = max(1, int(limit * 0.9 * MAX_REPLY_CHARS / size))
            result = await self._dispatch_tool(name, {**arguments, "limit": limit})
        if len(result) == 1 and isinstance(result[0], types.TextContent):
            text = result[0].text
            hinted = self._name_matcher.add_suggestions(name, arguments, text)
            if options is not None:
                hinted = add_note(hinted, unused_options(name, arguments, options))
            hinted = container_note(name, arguments, hinted)
            if hinted != text:
                result = [types.TextContent(type="text", text=hinted)]
        if name != "report_error":  # don't let the reporter observe itself
            try:
                self._error_recorder.observe(name, arguments, result)
            except Exception:  # pragma: no cover - defensive
                pass
        if name not in TOOLS_WITHOUT_GAME_DATA:
            warning = await asyncio.to_thread(self.data_health.warning)
            if warning:  # its own block: some replies are JSON
                result = [types.TextContent(type="text", text=warning), *result]
        return result

    async def _dispatch_in_turn(self, name: str, arguments: dict) -> List[types.TextContent]:
        """Dispatch; tools that use the open PoB build run one after the other."""
        if not needs_turn(name):
            return await self._dispatch_tool(name, arguments)
        start = started = time.monotonic()
        waited_for = ""

        async def call() -> List[types.TextContent]:
            nonlocal started, waited_for
            started, waited_for = time.monotonic(), self.pob_turns.waited_for
            return await self._dispatch_tool(name, arguments)

        result = await self.pob_turns.run(name, call)
        waited = started - start
        if waited_for and waited >= 1:
            note = f"> Waited {waited:.0f} s: Path of Building was busy with {waited_for}."
            result = [types.TextContent(type="text", text=f"{note}\n\n{result[0].text}")]
        return result

    async def _options_of(self, tool: str) -> Optional[Dict[str, Any]]:
        """The options ``tool`` declares; None for a tool that is not offered."""
        if not self._tool_options:
            handler = self.server.request_handlers[types.ListToolsRequest]
            await handler(types.ListToolsRequest(method="tools/list"))
        return self._tool_options.get(tool)

    def _passive_names(self) -> List[str]:
        resolver = self.passive_tree_resolver
        return resolver.node_names() if resolver else []

    @staticmethod
    def _skill_names() -> List[str]:
        path = DATA_DIR / "game" / "skill_gems" / "skill_gems.json"
        gems = json.loads(path.read_text(encoding="utf-8"))["skill_gems"] if path.exists() else []
        names = [g.get("name") or "" for g in gems if g.get("gem_type") != "Support"]
        return names + [g.get("name") or "" for g in load_granted_skills()]

    def _create_name_matcher(self) -> NameMatcher:
        """Names per kind; each list is read when a tool first needs it."""

        def supports() -> List[str]:
            gems = get_fresh_data_provider().get_all_support_gems().values()
            return [g.get("display_name") or g.get("name") or "" for g in gems]

        def bases() -> List[str]:
            items = get_fresh_data_provider().get_all_base_items().values()
            return [i.get("name") or "" for i in items]

        def uniques() -> List[str]:
            return [u["name"] for u in get_fresh_data_provider().get_all_uniques()]

        return NameMatcher(
            {
                "support": supports,
                "skill": self._skill_names,
                "node": self._passive_names,
                "unique": uniques,
                "base": bases,
                "item": lambda: bases() + uniques(),
                "mechanic": lambda: get_keyword_definitions().terms,
            },
            renamed_gems=self._older_gem_names,
        )

    @staticmethod
    def _older_gem_names() -> Dict[str, List[str]]:
        gems = DATA_DIR / "game" / "skill_gems" / "skill_gems.json"
        supports = DATA_DIR / "game" / "support_gems" / "support_gems.json"
        return older_names(
            support_pairs(json.loads(supports.read_text(encoding="utf-8"))["support_gems"])
            + skill_pairs(json.loads(gems.read_text(encoding="utf-8"))["skill_gems"])
        )

    async def _dispatch_tool(self, name: str, arguments: dict) -> List[types.TextContent]:
        """
        Dispatches to the appropriate internal handler

        Args:
            name: Tool name
            arguments: Tool arguments dictionary

        Returns:
            List of TextContent responses
        """
        debug_log(f"Tool called: {name}")
        debug_log(f"Arguments: {short_arguments(arguments)}")

        try:
            # DATA ACCESS TOOLS (14 tools)
            if name == "analyze_character":
                return await self._handle_analyze_character(arguments)
            elif name == "search_items":
                return await self._handle_search_items(arguments)
            elif name == "search_trade_items":
                return await self._handle_search_trade_items(arguments)
            elif name == "compare_to_top_players":
                return await self._handle_compare_to_top_players(arguments)
            elif name == "inspect_support_gem":
                return await self._handle_inspect_support_gem(arguments)
            elif name == "inspect_spell_gem":
                return await self._handle_inspect_spell_gem(arguments)
            elif name == "list_all_supports":
                return await self._handle_list_all_supports(arguments)
            elif name == "list_all_spells":
                return await self._handle_list_all_spells(arguments)
            elif name == "import_pob":
                return await self._handle_import_pob(arguments)
            elif name == "export_pob":
                return await self._handle_export_pob(arguments)
            elif name == "get_pob_code":
                return await self._handle_get_pob_code(arguments)
            elif name == "pob_status":
                return await self._handle_pob_status(arguments)
            elif name == "pob_install_addon":
                return await self._handle_pob_install_addon(arguments)
            elif name == "pob_get_passive_tree":
                return await self._handle_pob_get_passive_tree(arguments)
            elif name == "pob_get_build":
                return await self._handle_pob_get_build(arguments)
            elif name == "pob_load_build":
                return await self._handle_pob_load_build(arguments)
            elif name == "pob_get_calcs":
                return await self._handle_pob_get_calcs(arguments)
            elif name == "pob_attribute_damage":
                return await self._handle_pob_attribute_damage(arguments)
            elif name == "pob_find_gear_upgrade":
                return await self._handle_pob_find_gear_upgrade(arguments)
            elif name == "pob_find_best_supports":
                return await self._handle_pob_find_best_supports(arguments)
            elif name == "health_check":
                return await self._handle_health_check(arguments)
            elif name == "clear_cache":
                return await self._handle_clear_cache(arguments)
            elif name == "report_error":
                return await self._handle_report_error(arguments)
            elif name == "check_tree_freshness":
                return await self._handle_check_tree_freshness(arguments)
            elif name == "check_for_updates":
                return await self._handle_check_for_updates(arguments)
            elif name == "setup_trade_auth":
                return await self._handle_setup_trade_auth(arguments)
            # KNOWLEDGE TOOLS (4 tools)
            elif name == "get_formula":
                return await self._handle_get_formula(arguments)
            elif name == "explain_mechanic":
                return await self._handle_explain_mechanic(arguments)
            elif name == "find_stat_sources":
                return await self._handle_find_stat_sources(arguments)
            elif name == "calculate_character_dps":
                return await self._handle_calculate_character_dps(arguments)
            elif name == "find_best_supports":
                return await self._handle_find_best_supports(arguments)
            elif name == "rank_damage_builds":
                return await self._handle_rank_damage_builds(arguments)
            elif name == "validate_support_combination":
                return await self._handle_validate_support_combination(arguments)
            elif name == "validate_build_constraints":
                return await self._handle_validate_build_constraints(arguments)
            elif name == "reconcile_defensive_stats":
                return await self._handle_reconcile_defensive_stats(arguments)
            elif name == "analyze_passive_tree":
                return await self._handle_analyze_passive_tree(arguments)
            elif name == "import_poe_ninja_url":
                return await self._handle_import_poe_ninja_url(arguments)
            # PASSIVE TREE DATA TOOLS (4 new tools)
            elif name == "list_all_keystones":
                return await self._handle_list_all_keystones(arguments)
            elif name == "inspect_keystone":
                return await self._handle_inspect_keystone(arguments)
            elif name == "list_all_notables":
                return await self._handle_list_all_notables(arguments)
            elif name == "inspect_passive_node":
                return await self._handle_inspect_passive_node(arguments)
            # UNIQUE ITEM TOOLS
            elif name == "list_all_uniques":
                return await self._handle_list_all_uniques(arguments)
            elif name == "inspect_unique":
                return await self._handle_inspect_unique(arguments)
            # BASE ITEM DATA TOOLS (2 new tools)
            elif name == "list_all_base_items":
                return await self._handle_list_all_base_items(arguments)
            elif name == "inspect_base_item":
                return await self._handle_inspect_base_item(arguments)
            # MOD DATA TOOLS (4 new tools)
            elif name == "inspect_mod":
                return await self._handle_inspect_mod(arguments)
            elif name == "list_all_mods":
                return await self._handle_list_all_mods(arguments)
            elif name == "search_mods_by_stat":
                return await self._handle_search_mods_by_stat(arguments)
            elif name == "get_mod_tiers":
                return await self._handle_get_mod_tiers(arguments)
            # MOD VALIDATION TOOLS (Tier 2)
            elif name == "validate_item_mods":
                return await self._handle_validate_item_mods(arguments)
            elif name == "get_available_mods":
                return await self._handle_get_available_mods(arguments)
            # LOCAL LIVE-GAME TOOLS (read the running client's local files)
            elif name == "get_live_game_state":
                return await self._handle_get_live_game_state(arguments)
            elif name == "get_game_config":
                return await self._handle_get_game_config(arguments)
            else:
                raise ValueError(f"Unknown tool: {name}")

        except Exception as e:
            debug_log(f"TOOL ERROR in {name}: {e}")
            logger.error(f"Error in tool {name}: {e}")
            import traceback

            debug_log(f"Traceback:\n{traceback.format_exc()}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _register_tools(self):
        """Register MCP tools"""

        @self.server.list_tools()
        async def handle_list_tools() -> List[types.Tool]:
            """List all available tools - 18 focused MCP tools

            MCP Philosophy: MCP = Data Access Layer, Claude = Intelligence Layer
            These tools provide data Claude cannot access natively. Claude handles
            all analysis, optimization, and calculation using the formulas provided.
            """
            tools = [
                # ============================================
                # DATA ACCESS TOOLS (14 tools)
                # ============================================
                # Character Data Access
                types.Tool(
                    name="analyze_character",
                    description=(
                        POE_NINJA_REMOVED_TOOL_NOTE + " Formerly: fetch PoE2 character "
                        "data (stats, gear, skills, passives) from poe.ninja by account "
                        "and character name."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account": {
                                "type": "string",
                                "description": "Path of Exile account name",
                            },
                            "character": {
                                "type": "string",
                                "description": "Character name to fetch",
                            },
                            "league": {
                                "type": "string",
                                "description": "League name (e.g., 'Abyss', 'Standard')",
                                "default": "Standard",
                            },
                        },
                        "required": ["account", "character"],
                    },
                ),
                # Compare to top players
                types.Tool(
                    name="compare_to_top_players",
                    description=(
                        POE_NINJA_REMOVED_TOOL_NOTE + " Formerly: compare a character "
                        "with top poe.ninja ladder builds of the same class. Still shows "
                        "poe.ninja's per-class population overview for the league."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account_name": {"type": "string", "description": "PoE account name"},
                            "character_name": {
                                "type": "string",
                                "description": "Character name to compare",
                            },
                            "league": {
                                "type": "string",
                                "description": "League name",
                                "default": "Conquerors of Wraeclast",
                            },
                            "top_player_limit": {
                                "type": "integer",
                                "description": "Number of top players to fetch",
                                "default": 10,
                            },
                        },
                        "required": ["account_name", "character_name"],
                    },
                ),
                # Database Searches
                types.Tool(
                    name="search_items",
                    description="Search local game data (1.0 base items + unique items) by name, "
                    "base, or item class. Ranked: exact name > prefix > substring > class/base match.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Item name, base type, or class to search "
                                "(e.g. 'Targe', 'Arvil's Wheel', 'tower shield')",
                            },
                            "filters": {
                                "type": "object",
                                "description": "Optional filters: item_class (e.g. 'Targe', "
                                "'Tower Shield', 'Crest Shield'), rarity ('unique' = uniques only; "
                                "'normal'/'magic'/'rare' = bases only), slot (unique slot, e.g. 'boots')",
                            },
                        },
                        "required": ["query"],
                    },
                ),
                types.Tool(
                    name="search_trade_items",
                    description=(
                        "Find items for sale on the official PoE2 trade site, cheapest first, with "
                        "price, mods and a link to buy. No login needed. Give slots and mods to "
                        "find gear, or item_name to see what a unique costs."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "slots": {
                                "type": "array",
                                "items": {"type": "string"},
                                "maxItems": 4,
                                "description": "Slots or item classes to search, e.g. ['helmet', 'ring', 'crossbow', 'charm']. One search each.",
                            },
                            "mods": {
                                "type": "object",
                                "additionalProperties": {"type": "number"},
                                "description": "Mods the item must have, with their lowest value, e.g. {'maximum life': 80, 'fire resistance': 30, 'level of all spell skills': 2}. An item must have all of them, so 2 to 4 work best.",
                            },
                            "item_name": {
                                "type": "string",
                                "description": "Exact name of a unique, e.g. 'Headhunter'",
                            },
                            "max_price": {
                                "type": "number",
                                "description": "Highest price, in `currency`",
                            },
                            "currency": {
                                "type": "string",
                                "enum": list(CURRENCIES),
                                "default": CURRENCIES[0],
                                "description": "Currency of max_price. 'exalted_equivalent' counts every currency by its worth; the others find only items priced in that currency.",
                            },
                            "league": {
                                "type": "string",
                                "description": "League name. Default: the current league.",
                            },
                            "limit": {
                                "type": "integer",
                                "default": 5,
                                "minimum": 1,
                                "maximum": 10,
                                "description": "Items to show per slot",
                            },
                        },
                    },
                ),
                # Gem Inspection
                types.Tool(
                    name="inspect_support_gem",
                    description="Get complete data for a support gem including tags, effects, incompatibilities, spirit cost.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "support_name": {
                                "type": "string",
                                "description": "Name of the support gem",
                            }
                        },
                        "required": ["support_name"],
                    },
                ),
                types.Tool(
                    name="inspect_spell_gem",
                    description="Get complete data for an active skill: spell, attack, or a skill granted by a support, item or ascendancy (e.g. Dark Consequences, Doom Blast). Shows tags, per-level base damage (hits and damage over time for every stat set), attack damage effectiveness and attack speed, cast time, cost, and what grants the skill.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "spell_name": {
                                "type": "string",
                                "description": "Name of the spell gem (e.g. 'Shred', 'Fireball')",
                            },
                            "name": {"type": "string", "description": "Alias for spell_name"},
                            "gem_name": {"type": "string", "description": "Alias for spell_name"},
                            "level": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 40,
                                "description": "Show this gem level only (default: levels 1, 10 and 20)",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="list_all_supports",
                    description="List all support gems with optional filtering by tags, spirit cost, etc.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "filter_tags": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Show gems with any of these tags, e.g. ['aoe', 'fire']",
                            },
                            "max_spirit": {"type": "integer", "description": "Maximum spirit cost"},
                            "sort_by": {
                                "type": "string",
                                "enum": ["name", "spirit_cost", "damage_multiplier"],
                                "default": "name",
                            },
                            "limit": {"type": "integer", "default": 20},
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                types.Tool(
                    name="list_all_spells",
                    description="List all spell gems with optional filtering by element, tags, damage. Set include_granted to add skills granted by supports, items and ascendancies (labelled with their source), and gem_types to list attacks or other skill kinds.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "include_granted": {
                                "type": "boolean",
                                "default": False,
                                "description": "Also list gemless granted skills (support-, item- and ascendancy-granted), each labelled with its source",
                            },
                            "gem_types": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Skill kinds to list (default ['Spell']); e.g. ['Attack'], ['Spell', 'Attack', 'Minion']",
                            },
                            "filter_element": {
                                "type": "string",
                                "enum": ["fire", "cold", "lightning", "physical", "chaos"],
                            },
                            "filter_tags": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Show skills with any of these tags, e.g. ['aoe']",
                            },
                            "min_damage": {
                                "type": "number",
                                "description": "Lowest average base hit at gem level 20. Leaves out weapon attacks and skills with only damage over time.",
                            },
                            "sort_by": {
                                "type": "string",
                                "enum": ["name", "base_damage", "cast_time", "dps"],
                                "default": "name",
                            },
                            "limit": {"type": "integer", "default": 20},
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                # Path of Building Integration
                types.Tool(
                    name="import_pob",
                    description="Import a Path of Building build. Accepts a local file path (most reliable — a saved .xml build or a .txt containing the share code, auto-detected), raw uncompressed PoB XML, or an inline base64 share code. Provide exactly one of the three inputs. Returns parsed build data: class/ascendancy, tree (with jewel sockets and weapon-set nodes), items with their slots (swap weapons and jewel sockets included), skill groups with PoB's main skill marked, keystones (tree and item-granted), config, and PoB's own saved stats (stats.player: CombinedDPS, TotalEHP, max hits, resistances, Spirit...) as last calculated by PoB at export. Warns when the config leaves quest rewards off. The reply has a build_id: pass that to export_pob, validate_build_constraints, reconcile_defensive_stats, analyze_passive_tree, pob_load_build and pob_attribute_damage instead of repeating the build.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "pob_file_path": {
                                "type": "string",
                                "description": "Path to a local file containing the PoB build — either raw XML or a base64 share code (auto-detected). Preferred over pob_code: long codes corrupt easily when passed inline.",
                            },
                            "pob_xml": {
                                "type": "string",
                                "description": "Raw uncompressed Path of Building XML",
                            },
                            "pob_code": {
                                "type": "string",
                                "description": "Path of Building share code (base64 + zlib). Whitespace/newlines and URL-safe base64 are tolerated.",
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="export_pob",
                    description="Export a build to a Path of Building share code. Accepts import_pob output (round-trips tree and ascendancy nodes, jewel sockets, weapon-set nodes, attribute choices, items and their slots, skill groups and gems, main skill and config) or poe.ninja-style character data.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "character_data": {
                                "type": "object",
                                "description": 'With build_id: only the top-level parts to change, e.g. {"level": 95}; each replaces that whole part. Without it: the whole import_pob output, or character data with class/ascendancy/level/passives/equipment/skills',
                            }
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="get_pob_code",
                    description=(
                        POE_NINJA_REMOVED_TOOL_NOTE + " Formerly: fetch a character's "
                        "Path of Building code from poe.ninja."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "account": {"type": "string", "description": "Account name"},
                            "character": {"type": "string", "description": "Character name"},
                        },
                        "required": ["account", "character"],
                    },
                ),
                # Live Path of Building Bridge (TCP to a running PoB instance)
                types.Tool(
                    name="pob_status",
                    description="Check the live Path of Building bridge: whether PoB (PoE2) is installed, whether the MCP Bridge addon is deployed and Launch.lua is patched, and whether a running PoB is reachable on 127.0.0.1:49085 right now. If a PoB update removed the line that loads the addon, puts it back. Also says when the installed addon is outdated. Use this first before other pob_* tools.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "port": {
                                "type": "integer",
                                "description": "Only when several PoBs are open: make all pob_* tools use the one on this port",
                            }
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_install_addon",
                    description="Install the MCP Bridge addon into the local Path of Building (PoE2) so the live bridge works. Auto-detects the PoB install (or pass pob_path), copies the addon, and patches Launch.lua (with a backup). The user must restart PoB afterward. Idempotent.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "pob_path": {
                                "type": "string",
                                "description": "Path to the PoB install root (folder containing Launch.lua, either directly or under src/); the path of its .exe works too. Auto-detected if omitted.",
                            }
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_get_passive_tree",
                    description="Pull the allocated passive tree from the build currently open in a running Path of Building: class, ascendancy, every allocated node (id, name, stats; keystones, ascendancy and notables first) and total points. Requires PoB running with the bridge addon and a build loaded.",
                    inputSchema={"type": "object", "properties": {}, "required": []},
                ),
                types.Tool(
                    name="pob_get_build",
                    description="Pull the build currently open in a running Path of Building as a PoB share code (default) or raw XML. Use 'code' to get a copy-pasteable share code.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "format": {
                                "type": "string",
                                "enum": ["code", "xml"],
                                "description": "'code' for a PoB share code, 'xml' for raw build XML (about 4 times as long)",
                                "default": "code",
                            }
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_load_build",
                    description="Load a build into a running Path of Building so the user can see it. Accepts a PoB share code (preferred — what players paste) or raw XML. Replaces the build that is open; that one is saved to a file first and the reply names it. Waits until PoB shows the build and reports its level, main skill and DPS. PoB must be running with the bridge addon.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "PoB share code (base64+zlib) to load",
                            },
                            "xml": {
                                "type": "string",
                                "description": "Raw PoB build XML (alternative to code)",
                            },
                            "pob_file_path": {
                                "type": "string",
                                "description": "Path of a build .xml file, such as a copy that a PoB tool saved",
                            },
                            "name": {
                                "type": "string",
                                "description": "Display name for the loaded build",
                                "default": "MCP Build",
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_get_calcs",
                    description="Pull computed stats (DPS, Life/ES, resistances, evasion/deflection/block, unreserved life/mana/spirit, attributes and their requirements, max hit taken) from PoB's own calculation engine for the build currently open in a running Path of Building.",
                    inputSchema={"type": "object", "properties": {}, "required": []},
                ),
                types.Tool(
                    name="pob_attribute_damage",
                    description=(
                        "Measure what each part of a build is worth in a running Path of Building: "
                        "removes one part at a time (each main-skill gem, each other skill such as auras "
                        "and curses with its supports, each item with copies "
                        "removed together, each jewel, keystones, ascendancy notables, skill-granting "
                        "passives, and favourable config), reloads, and reports the CombinedDPS, "
                        "TotalDPS, ailment/DoT DPS, AverageHit and EHP loss of each. Uses the build "
                        "open in PoB, or a given PoB code/XML/file. Shows neutral-config DPS next to "
                        "the imported number, and what each PoB setting (banner planted, charges, enemy "
                        "chilled...) is worth. Takes about 0.5 s per part (15-30 s per build) and "
                        "reloads the original build at the end."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "PoB share code to measure (default: the build open in PoB)",
                            },
                            "xml": {
                                "type": "string",
                                "description": "Raw PoB build XML to measure",
                            },
                            "pob_file_path": {
                                "type": "string",
                                "description": "Local file holding a PoB code or XML",
                            },
                            "include_notables": {
                                "type": "boolean",
                                "description": "Also measure every allocated non-ascendancy notable (slower)",
                                "default": False,
                            },
                            "max_variants": {
                                "type": "integer",
                                "description": "Cap on parts measured (default 80)",
                                "default": 80,
                            },
                            "restore": {
                                "type": "boolean",
                                "description": "Reload the build that was open before the run (default true)",
                                "default": True,
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_find_gear_upgrade",
                    description=(
                        "Find the best item upgrade for ONE gear slot (or the tree jewels) of the "
                        "build open in a running Path of Building: swaps candidate items in, "
                        "reloads, and ranks them by PoB's own DPS for the main skill. Modes: "
                        "'unique' (every unique PoB knows for the slot's item class, each variant, max rolls, "
                        "the slot's runes kept), 'rare_ceiling' (best-case rare on the slot's base: "
                        "greedy 3 prefixes + 3 suffixes, then single swaps, best tier <= ilvl 86, max rolls), "
                        "'reroll_keep_specials' (re-roll only the plain affixes of the slot's rare, "
                        "keep fractured/desecrated/crafted lines, 3 prefixes + 3 suffixes at most with them; "
                        "not for corrupted items), 'jewel_ceiling' (every rare "
                        "jewel in the passive tree re-rolled to 2 prefixes + 2 suffixes, one at a "
                        "time, kept only if it beats the old jewel; slot not needed), 'runes' "
                        "(best rune/soul core/idol per socket of the slot's item, one socket at a "
                        "time; runes that change the item's crafted-mod/affix allowance are "
                        "locked), 'corruption' (every corruption implicit the slot's uncorrupted "
                        "base can roll, added as an extra implicit). 'runes' and 'corruption' "
                        "also take slot 'all': every gear slot holding an item is searched on its "
                        "own (empty, already-corrupted or socketless items are skipped with the "
                        "reason), then every subset of the improving slots (top 6 by gain) is "
                        "measured together and the best valid one reloaded to confirm. "
                        "A candidate is valid only if, "
                        "against the build as it was before the search, EHP stays >= 90%, no new "
                        "attribute or Spirit shortfall appears, and skill costs stay sustained. Slow: about "
                        "1 s per PoB load; 'unique'/'corruption' 10-130 loads, 'runes' 20-150, the "
                        "rare modes 100-300, 'jewel_ceiling' about 100 per jewel, slot 'all' the "
                        "per-slot cost times the slots plus up to 63 combination loads. Reloads the "
                        "original build at the end."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "slot": {
                                "type": "string",
                                "enum": list(GEAR_UPGRADE_SLOTS) + ["all"],
                                "description": "PoB gear slot to upgrade (required except for mode 'jewel_ceiling'); 'all' sweeps every slot and combines them (modes 'runes' and 'corruption' only)",
                            },
                            "mode": {
                                "type": "string",
                                "enum": list(GEAR_UPGRADE_MODES),
                                "default": "unique",
                                "description": "What kind of item to search for",
                            },
                            "top_n": {
                                "type": "integer",
                                "default": 10,
                                "description": "Candidates listed (unique/corruption modes) or best single affixes listed (rare modes)",
                            },
                            "port": {
                                "type": "integer",
                                "description": "Bridge port (default: auto-detect the GUI bridge on 49085-49088; pass a headless PoB's port to use that)",
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="pob_find_best_supports",
                    description=(
                        "Find the best support gems for the main skill of the build open in a "
                        "running Path of Building, measured with PoB's own DPS. Run it after the "
                        "gear is settled: supports picked before gear changes are often no longer "
                        "best. Every support whose game skill types fit the skill is measured "
                        "added to the current set; the 'pool_size' that add most, plus the current ones, are searched by "
                        "coordinate descent over the support slots, from the current set and from "
                        "an empty group, and the winner is confirmed after a reload. DPS is per second "
                        "even for skills PoB shows per hit. Supports that limit how often the skill "
                        "can be used (Glory, Combo, a long cooldown), lineage supports already used "
                        "by another skill and supports without a tier are never added; the report "
                        "names them. Supports that "
                        "grant a skill stay in place. A set is valid only if, against the build "
                        "before the search, EHP stays >= 90%, no new attribute or Spirit shortfall appears, "
                        "and skill costs stay sustained. Supports are swapped in place (no reload "
                        "per try): about 300-1500 measurements, 1-5 minutes. Reloads the original "
                        "build at the end."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "pool_size": {
                                "type": "integer",
                                "default": 20,
                                "description": "Supports kept after the single-support screen (5-40)",
                            },
                            "max_supports": {
                                "type": "integer",
                                "default": 5,
                                "description": "Support sockets of the skill gem (1-5)",
                            },
                            "port": {
                                "type": "integer",
                                "description": "Bridge port (default: auto-detect the GUI bridge on 49085-49088; pass a headless PoB's port to use that)",
                            },
                        },
                        "required": [],
                    },
                ),
                # System Tools
                types.Tool(
                    name="health_check",
                    description="Run diagnostic checks on the MCP server (game data, calculators, storage).",
                    inputSchema={
                        "type": "object",
                        "properties": {"verbose": {"type": "boolean", "default": False}},
                    },
                ),
                types.Tool(
                    name="clear_cache",
                    description="Clear saved replies from online services (memory and disk). Does not touch game data.",
                    inputSchema={"type": "object", "properties": {}},
                ),
                types.Tool(
                    name="report_error",
                    description=(
                        "Package recent MCP tool errors into a redacted report to help "
                        "improve the server. Offer this to the user when they hit tool "
                        "errors and might want to report them. Captures ONLY error "
                        "messages, tool names, and argument key names — never argument "
                        "values (no character names, URLs, or pasted codes). Sends "
                        "nothing itself: it saves a local report file and returns a "
                        "prefilled email link and a prefilled GitHub-issue link so the "
                        "user chooses whether and where to submit. Always ask for the "
                        "user's consent before presenting the report; a GitHub account "
                        "is NOT required (email and the local file work without one)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "note": {
                                "type": "string",
                                "description": "Optional user description of what they were doing / what went wrong.",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Max number of most-recent errors to include (default: all buffered).",
                            },
                            "clear_after": {
                                "type": "boolean",
                                "default": False,
                                "description": "Clear the captured-error buffer after building the report.",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="check_tree_freshness",
                    description="Self-diagnostic: compare local game-data version (data/game/version.json) against poe.ninja's current PassiveTree tag (snapshot-versions for the current build league). Reports whether your local data/game/ datasets are up to date with the live patch, or behind. Strict change-detection only — does not download or modify any data.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "verbose": {
                                "type": "boolean",
                                "default": False,
                                "description": "Include poe.ninja's build-league list",
                            }
                        },
                    },
                ),
                types.Tool(
                    name="check_for_updates",
                    description=(
                        "Check whether newer game data or server code is available, and "
                        "optionally apply it WITH THE USER'S PERMISSION. Also finds damaged data "
                        "files and repairs them with apply=true. Reports both layers: "
                        "game-data bundle (GitHub Releases) and code (git fast-forward for "
                        "source installs, or reinstall guidance for packaged/.mcpb installs). "
                        "By default it only reports (no changes). Pass apply=true to grant "
                        "explicit consent and apply pending updates now. Standing policy can "
                        "also be set via POE2_MCP_AUTO_UPDATE=1 (auto) or "
                        "POE2_MCP_NO_DATA_FETCH=1 / POE2_MCP_NO_CODE_CHECK=1 (off)."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "apply": {
                                "type": "boolean",
                                "default": False,
                                "description": "Apply pending updates now (explicit consent). Default false = report only.",
                            },
                            "layer": {
                                "type": "string",
                                "enum": ["all", "data", "code"],
                                "default": "all",
                                "description": "Which layer to check/apply. Default 'all'.",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="setup_trade_auth",
                    description="Optional: save a trade site login (POESESSID) by logging in through a browser. search_trade_items works without it; with it the site allows more filters per search.",
                    inputSchema={
                        "type": "object",
                        "properties": {"headless": {"type": "boolean", "default": False}},
                    },
                ),
                # ============================================
                # KNOWLEDGE TOOLS (4 tools)
                # ============================================
                # Formulas - Claude does the math
                types.Tool(
                    name="get_formula",
                    description="Get PoE2 calculation formulas for Claude to use. Covers DPS, EHP and maximum hit, armour, resistance, energy shield recharge, deflection, leech, spirit, stun, freeze and electrocute buildup, crit, penetration, area, conversion, ailments, DoT, block, charges, accuracy. Claude performs calculations using these formulas.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "formula_type": {
                                "type": "string",
                                "description": "Formula type: dps, ehp, armor, resistance, recharge, deflection, leech, spirit, stun, buildup, crit, penetration, area, conversion, ailment, dot, block, charges, accuracy. Other words work too (armour, max hit, energy shield, ignite, freeze, evasion). Leave empty to list all.",
                            }
                        },
                    },
                ),
                # Mechanic Explanations
                types.Tool(
                    name="explain_mechanic",
                    description=(
                        "Explain PoE2 game mechanics or look up a stat_id. Shows the game's own "
                        "definition and stat texts first, then hand-written summaries, labelled "
                        "as such. Call without mechanic_name to see what's available."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "mechanic_name": {
                                "type": "string",
                                "description": (
                                    "Mechanic name (e.g. 'freeze', 'ignite proliferation'), "
                                    "or a stat_id (e.g. 'support_ignite_proliferation_radius'), "
                                    "or a substring to search (e.g. 'proliferation'), "
                                    "or a question (e.g. 'how does armour work'). "
                                    "Omit entirely to see overview + sample suggestions."
                                ),
                            },
                            "cluster": {
                                "type": "boolean",
                                "description": (
                                    "Cluster-dump mode: return ALL related stat_ids "
                                    "(root + per-skill canonical) AND the skills/"
                                    "passives/mods that grant each, in one call — "
                                    "instead of chaining substring searches. "
                                    "Default false."
                                ),
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="find_stat_sources",
                    description=(
                        "Where a player can get a stat: item mods with the item types they "
                        "roll on, base item implicits, uniques, passive and ascendancy nodes, "
                        "support gems and skills. Accepts words in any form ('cold "
                        "penetration', 'maximum life', 'crit chance with bows') or a stat_id "
                        "('base_maximum_life'). Best matches first. Runes are not covered."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "The stat in words, or a stat_id or part of one",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Max results per source category (default 15, at most 500)",
                            },
                        },
                        "required": ["query"],
                    },
                ),
                # 1.0 build optimizers (support beam search, weapon crafting, ascendancy)
                types.Tool(
                    name="find_best_supports",
                    description=(
                        "Pick the five support gems that give one skill the most single-"
                        "target hit DPS, using the 1.0 support gem data (more/less, "
                        "increased, gain-as, conversion, crit, speed). Works for spells "
                        "and attacks; attacks are scored on a crafted level 80 weapon, "
                        "or one for character_level. "
                        "Lineage, spirit, cooldown and life-cost supports are left out. "
                        "Returns the supports, weapon, DPS and a damage breakdown."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "skill_name": {
                                "type": "string",
                                "description": "Active skill name, e.g. 'Spark' or 'Sunder'",
                            },
                            "gem_level": {
                                "type": "integer",
                                "description": (
                                    "Base gem level before weapon levels (default 18, or the "
                                    "highest that character_level can use)"
                                ),
                            },
                            "character_level": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 100,
                                "description": (
                                    "Give it for a levelling character: the weapon and gem "
                                    "level are then ones it can use (default 80)"
                                ),
                            },
                            "enemy_resistance": {
                                "type": "object",
                                "description": (
                                    "Enemy resistance per damage type in percent, e.g. "
                                    '{"fire": 30, "cold": 30, "lightning": 30}. Default 0.'
                                ),
                            },
                        },
                        "required": ["skill_name"],
                    },
                ),
                types.Tool(
                    name="rank_damage_builds",
                    description=(
                        "Rank level 80 builds by sustained single-target hit DPS with the "
                        "1.0 game data: for each spell and attack, choose the best five "
                        "supports, craft the best weapon (3 prefixes, 3 suffixes, item "
                        "level 82) and spend 8 ascendancy points across every class. "
                        "Returns the top builds with class, ascendancy nodes, supports, "
                        "weapon affixes, DPS breakdown and the model's assumptions. Skills that "
                        "cannot keep hitting one healthy boss (they need a corpse, a Cullable "
                        "or a frozen enemy) are left out, and named with the reason. A full "
                        "run over all ~100 skills takes about 30 seconds; pass skills to "
                        "optimise only the ones you name."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "top_n": {
                                "type": "integer",
                                "description": "How many builds to return (default 5, max 20)",
                            },
                            "kinds": {
                                "type": "array",
                                "items": {"type": "string", "enum": ["spell", "attack"]},
                                "description": "Skill kinds to rank (default both)",
                            },
                            "skills": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Only rank these skills (names)",
                            },
                            "gem_level": {
                                "type": "integer",
                                "description": (
                                    "Base gem level before weapon levels (default 18, or the "
                                    "highest that character_level can use)"
                                ),
                            },
                            "character_level": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 100,
                                "description": (
                                    "Give it for a levelling character: the weapon and gem "
                                    "level are then ones it can use (default 80)"
                                ),
                            },
                            "enemy_resistance": {
                                "type": "object",
                                "description": "Enemy resistance per damage type in percent",
                            },
                        },
                    },
                ),
                # Server-side DPS calculation (P5)
                types.Tool(
                    name="calculate_character_dps",
                    description=(
                        "Compute spell DPS server-side using PoE2 formulas. "
                        "Accepts an aggregated set of modifiers (sum of increased %, "
                        "list of more multipliers, added flat damage, crit, cast speed, "
                        "optional enemy resistances) and returns a structured DPS "
                        "breakdown — base damage, increased/more multipliers, crit "
                        "expected hit, post-resistance final, casts/sec, DPS. The math "
                        "lives in src/calculator/spell_dps_calculator.py and is the "
                        "single source of truth. Use this instead of asking the AI to "
                        "do the math in its head."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "spell_name": {
                                "type": "string",
                                "description": (
                                    "Spell name (e.g. 'Ice Nova', 'Fireball', 'Spark'). "
                                    "Its damage, crit and cast time come from the game files. "
                                    "For anything else, supply spell_stats."
                                ),
                            },
                            "gem_level": {
                                "type": "integer",
                                "description": (
                                    "Gem level of spell_name (1 to 40). Default 20. "
                                    "Not used with spell_stats."
                                ),
                            },
                            "spell_stats": {
                                "type": "object",
                                "description": (
                                    "Override spell base stats. Shape: "
                                    "{base_damage_min, base_damage_max, "
                                    "damage_effectiveness, base_crit_chance, "
                                    "base_cast_time, damage_types (list), cooldown (seconds)}."
                                ),
                            },
                            "increased_spell_damage": {
                                "type": "number",
                                "description": "Sum of all %increased spell damage (additive). Default 0.",
                            },
                            "more_multipliers": {
                                "type": "array",
                                "items": {"type": "number"},
                                "description": (
                                    "List of %more damage multipliers (each applied "
                                    "multiplicatively). E.g. [25, 30, 20] for three "
                                    "support gems giving +25/+30/+20%."
                                ),
                            },
                            "added_damage": {
                                "type": "object",
                                "description": (
                                    "Flat added damage by type. Shape: "
                                    "{fire, cold, lightning, chaos, physical}. "
                                    "All default to 0."
                                ),
                            },
                            "increased_cast_speed": {
                                "type": "number",
                                "description": "Sum of all %increased cast speed. Default 0.",
                            },
                            "increased_cooldown_recovery": {
                                "type": "number",
                                "description": (
                                    "Sum of all %increased cooldown recovery rate, for spells "
                                    "with a cooldown (e.g. Frost Wall). Default 0."
                                ),
                            },
                            "increased_crit_chance": {
                                "type": "number",
                                "description": "Sum of all %increased crit chance. Default 0.",
                            },
                            "added_crit_bonus": {
                                "type": "number",
                                "description": (
                                    "Crit damage bonus. PoE2 base is 100 (= 2x on crit). "
                                    "Default 100."
                                ),
                            },
                            "increased_crit_damage": {
                                "type": "number",
                                "description": "Sum of all %increased crit damage. Default 0.",
                            },
                            "max_mana": {
                                "type": "number",
                                "description": "Maximum mana (for Archmage: +4% lightning per full 100). Default 0.",
                            },
                            "has_archmage": {
                                "type": "boolean",
                                "description": (
                                    "Whether Archmage is active. No effect on channelled "
                                    "spells. Default false."
                                ),
                            },
                            "enemy": {
                                "type": "object",
                                "description": (
                                    "Enemy defensive stats. Shape: "
                                    "{fire_resistance, cold_resistance, "
                                    "lightning_resistance, chaos_resistance, "
                                    "physical_resistance, fire_exposure, "
                                    "cold_exposure, lightning_exposure, "
                                    "fire_penetration, cold_penetration, "
                                    "lightning_penetration, is_shocked}. "
                                    "Defaults to a target dummy (all zeros)."
                                ),
                            },
                            "dot": {
                                "type": "object",
                                "description": (
                                    "Optional damage-over-time layer (#159). When present, "
                                    "the response adds ailment/skill-DoT breakdowns and "
                                    "total_sustained_dps (hit + DoT). Shape: "
                                    "{ailments: [{type: 'ignite'|'poison'|'bleed', "
                                    "chance (0-100, default 100), increased_magnitude, "
                                    "more_multipliers (list), increased_duration, "
                                    "stack_limit (poison; default 1), enemy_moving (bleed), "
                                    "aggravated (bleed)}], "
                                    "skill_dot: {base_dps (REQUIRED — e.g. Essence Drain's "
                                    "base chaos DPS at gem level, shown by inspect_spell_gem as "
                                    "'over time'), "
                                    "damage_type (default 'chaos'), increased, "
                                    "more_multipliers, uptime (0-1, default 1)}, "
                                    "hit_damage_by_type: optional {fire, cold, lightning, "
                                    "chaos, physical} override of the expected hit's type "
                                    "split — otherwise derived from spell base type + added "
                                    "damage}. PoE2 ailment math: ignite 20%/s of fire hit "
                                    "for 5s; poison 20%/s of phys+chaos for 4s (stack limit "
                                    "applies); bleed 30%/s of phys for 8s, x2 while moving/"
                                    "aggravated. Non-stacking ailments cap at 1 active."
                                ),
                            },
                        },
                        "required": [],
                    },
                ),
                # Validation
                types.Tool(
                    name="validate_support_combination",
                    description=(
                        "Check a support gem group against game data. Invalid when a gem "
                        "name is unknown, two supports share a gem family "
                        "(support_gems.json gem_family, e.g. Magnified Area I + II), or, "
                        "with active_skill given, a support cannot apply to that skill "
                        "(its require_skill_types / exclude_skill_types against the "
                        "skill's game skill types, including types other supports add). "
                        "Every verdict names the data field it comes from."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "support_gems": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Support gem names to validate (e.g. ['Rage I', 'Brutality I'])",
                            },
                            "support_gem_names": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Alias for support_gems",
                            },
                            "names": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Alias for support_gems",
                            },
                            "active_skill": {
                                "type": "string",
                                "description": (
                                    "Optional active skill the supports are linked to "
                                    "(e.g. 'Arc', 'Guillotine')."
                                ),
                            },
                            "active_skills": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": (
                                    "Use instead of active_skill when the group holds "
                                    "several skills (a curse plus a support-granted skill, "
                                    "a meta gem plus its skill); a support is then valid "
                                    "if it applies to at least one of them."
                                ),
                            },
                            "spell_name": {
                                "type": "string",
                                "description": "Legacy alias for active_skill",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="validate_build_constraints",
                    description=(
                        "Validate a build against game constraints (resistance caps "
                        "and floors, Spirit reservation). Pass import_pob output "
                        "directly to check Path of Building's own saved stats. PoB "
                        "builds whose config leaves quest rewards off are not marked "
                        "CRITICAL for Spirit that the missing quest Spirit would cover. "
                        "If a PoB build still reserves too much Spirit, the skills that "
                        "reserve it are listed: PoB counts socketed buffs as active even "
                        "when the character has them switched off. "
                        "Life/ES, max hit and EHP are reported without a pass/fail "
                        "threshold. Fields not provided are SKIPPED and reported as "
                        "such — never validated as zero; if nothing could be checked "
                        "the result says 'Nothing validated'."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "character_data": {
                                "type": "object",
                                "description": (
                                    "Either import_pob output (its stats.player values "
                                    "are used), or stats: resistances as flat "
                                    "{fire_resistance, cold_resistance, "
                                    "lightning_resistance, chaos_resistance}, legacy "
                                    "{fire_res, ...}, or nested {resistances: {fire, "
                                    "cold, lightning, chaos}}; {spirit, spirit_reserved, "
                                    "level}; optional {life, energy_shield} or "
                                    "{life_plus_es} (reported only). All numeric; "
                                    "null = not provided."
                                ),
                            },
                            "quests_completed": {
                                "type": "boolean",
                                "description": (
                                    "For import_pob output whose PoB config has quest "
                                    "rewards switched off: true adds the missing quest "
                                    "Spirit and resistances before checking; false "
                                    "checks PoB's numbers as they are. Omit to warn "
                                    "instead of failing where the quest rewards would "
                                    "close the gap."
                                ),
                            },
                        },
                        "required": [],
                    },
                ),
                types.Tool(
                    name="reconcile_defensive_stats",
                    description=(
                        "Run the local max-hit calculator on a build and diff it "
                        "against Path of Building's own maximum hit taken per damage "
                        "type (fire, cold, lightning, chaos, physical), with tolerance "
                        "flags. Pass `pob_build` = import_pob output (preferred) or a "
                        "legacy poe.ninja `char_model`. Max hit is computed the way "
                        "PoB does: pools (unreserved life, energy shield, ward, mana "
                        "taken before life) through resistances, the enemy penetration "
                        "in the PoB config, and armour (including armour that also "
                        "applies to other damage types), with no evasion or block. PoB's TotalEHP is a composite of all "
                        "damage types with avoidance and is shown, not compared."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "pob_build": {
                                "type": "object",
                                "description": (
                                    "import_pob output (uses stats.player, config, tree and items)."
                                ),
                            },
                            "char_model": {
                                "type": "object",
                                "description": (
                                    "Legacy: a poe.ninja charModel dict or its "
                                    "defensiveStats sub-dict."
                                ),
                            },
                            "mind_over_matter_percent": {
                                "type": "number",
                                "description": (
                                    "Override the share of damage taken from mana "
                                    "before life. Default: 100 when the build has the "
                                    "Mind Over Matter keystone (1.0 text: 'All Damage "
                                    "is taken from Mana before Life'), else the sum of "
                                    "the build's unconditional '% of Damage is taken "
                                    "from Mana before Life' modifiers."
                                ),
                            },
                            "tolerance_pct": {
                                "type": "object",
                                "description": (
                                    "Optional per-stat tolerance overrides in percent, "
                                    'e.g. {"fire_max_hit": 10}. Default 15% per stat.'
                                ),
                            },
                        },
                    },
                ),
                types.Tool(
                    name="analyze_passive_tree",
                    description="Analyze a build's passive tree, or with `start_class` look from a class's starting point: find the shortest path to a notable or keystone this build can actually allocate, and list the nearest unallocated notables. Resolves poe.ninja node IDs to full passive data including names, stats, and connections.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "filter_stat": {
                                "type": "string",
                                "description": (
                                    "Only list the nearest notables that give this, e.g. 'poison' "
                                    "or 'maximum energy shield', with the points each costs. One "
                                    "call instead of a target_notable call per candidate."
                                ),
                            },
                            "start_class": {
                                "type": "string",
                                "description": (
                                    "Without a build: the class to start from (e.g. 'Witch'), "
                                    "for 'what is near the Witch start' or 'how many points to X'."
                                ),
                            },
                            "node_ids": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": (
                                    "All allocated passive node IDs. From import_pob output, "
                                    "pass tree.allocated_nodes AND tree.ascendancy_nodes: they "
                                    "are separate lists, and ascendancy nodes left out are "
                                    "suggested as if they were not allocated."
                                ),
                            },
                            "target_notable": {
                                "type": "string",
                                "description": "Optional: name of a notable or keystone to find the shortest allocatable path to",
                            },
                            "find_recommendations": {
                                "type": "boolean",
                                "description": "Whether to find nearest unallocated notables",
                                "default": True,
                            },
                            "ascendancy": {
                                "type": "string",
                                "description": (
                                    "Optional, recommended: the character's ascendancy. Needed "
                                    "to path into it when node_ids has none of its nodes. An Abyssal Lich "
                                    "allocates Lich graph ids; with this set, the nodes it "
                                    "swaps resolve to the Abyssal Lich versions."
                                ),
                            },
                        },
                        "required": [],
                    },
                ),
                # URL Import Tool
                types.Tool(
                    name="import_poe_ninja_url",
                    description=(
                        POE_NINJA_REMOVED_TOOL_NOTE + " Formerly: import and analyze a "
                        "character from a poe.ninja profile URL. Still parses the URL and "
                        "reports the account, character and league it names."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "url": {
                                "type": "string",
                                "description": "poe.ninja profile URL (e.g., https://poe.ninja/poe2/profile/AccountName/character/CharacterName)",
                            }
                        },
                        "required": ["url"],
                    },
                ),
                # ============================================
                # PASSIVE TREE DATA TOOLS (4 new tools)
                # ============================================
                types.Tool(
                    name="list_all_keystones",
                    description="List all keystone passive nodes with their full stats. Keystones are powerful build-defining passives with major tradeoffs.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "filter_stat": {
                                "type": "string",
                                "description": "Filter keystones by stat text (e.g., 'life', 'crit', 'leech')",
                            },
                            "sort_by": {
                                "type": "string",
                                "enum": ["name", "stat_count"],
                                "default": "name",
                            },
                            "limit": {"type": "integer", "default": 20},
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                types.Tool(
                    name="inspect_keystone",
                    description="Get complete details for a specific keystone by name, including all stats and effects.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "keystone_name": {
                                "type": "string",
                                "description": "Name of the keystone (e.g., 'Chaos Inoculation', 'Vaal Pact', 'Resolute Technique')",
                            },
                            "name": {"type": "string", "description": "Alias for keystone_name"},
                        },
                    },
                ),
                types.Tool(
                    name="list_all_notables",
                    description="List all notable passive nodes. Notables are medium-power passives that define build paths.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "filter_stat": {
                                "type": "string",
                                "description": "Filter notables by stat text (e.g., 'projectile', 'fire', 'attack')",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum number to return",
                                "default": 100,
                            },
                            "offset": {"type": "integer", "default": 0},
                            "sort_by": {
                                "type": "string",
                                "enum": ["name", "stat_count"],
                                "default": "name",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="inspect_passive_node",
                    description="Get complete details for any passive node by name or ID. Works for keystones, notables, and small nodes.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "node_name": {
                                "type": "string",
                                "description": "Name of the passive node",
                            },
                            "node_id": {
                                "type": "integer",
                                "description": "Numeric ID of the passive node (alternative to name)",
                            },
                        },
                    },
                ),
                # ============================================
                # UNIQUE ITEM TOOLS
                # ============================================
                types.Tool(
                    name="list_all_uniques",
                    description=(
                        "List PoE2 unique items with optional filters. Each entry carries base "
                        "type, equipment slot, granted skill, the league that added it, and its "
                        "drop_tier (boss/general/unknown/unobtainable). "
                        "Names and mod texts come from the game files; which mods a unique has "
                        "comes from Path of Building, and some newer uniques have no mods listed yet."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "slot": {
                                "type": "string",
                                "description": "Filter by equipment slot (e.g. 'helmet', 'wand', 'ring', 'body', 'amulet')",
                            },
                            "base": {
                                "type": "string",
                                "description": "Filter by base item type substring (e.g. 'Greathelm', 'Sapphire Ring')",
                            },
                            "name": {
                                "type": "string",
                                "description": "Filter by unique name substring",
                            },
                            "league": {
                                "type": "string",
                                "description": "Filter by the league that added the unique (e.g. 'Runes of Aldur'). It can drop in later leagues too.",
                            },
                            "drop_tier": {
                                "type": "string",
                                "enum": list(SOURCE_TIERS),
                                "description": "Filter by source: "
                                + "; ".join(f"'{k}' = {v}" for k, v in SOURCE_TIERS.items()),
                            },
                            "sort_by": {
                                "type": "string",
                                "enum": ["name", "base", "slot", "rarity"],
                                "default": "name",
                                "description": "Sort order. 'rarity' groups by drop_tier, boss drops first.",
                            },
                            "limit": {"type": "integer", "default": 100},
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                types.Tool(
                    name="inspect_unique",
                    description=(
                        "Get complete details for a specific unique item by name: base type, "
                        "slot, granted skill, implicits, sockets, all explicit mods (with variant "
                        "tags), drop source, and the league that added it. Mod text is from "
                        "the game files; which mods the unique has comes from Path of Building."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "unique_name": {
                                "type": "string",
                                "description": "Name of the unique (e.g. \"Runeseeker's Call\", 'Abyssus'). Punctuation-insensitive.",
                            },
                            "name": {"type": "string", "description": "Alias for unique_name"},
                        },
                    },
                ),
                # ============================================
                # BASE ITEM DATA TOOLS (2 new tools)
                # ============================================
                types.Tool(
                    name="list_all_base_items",
                    description="List base item types (weapons, armour, accessories, flasks, jewels) with the level they need and their main numbers (DPS, defences). With a filter it searches every kind of item, including currency, gems and maps.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "filter_type": {
                                "type": "string",
                                "description": "Filter by item type (e.g., 'Sword', 'Helmet', 'Ring')",
                            },
                            "filter_name": {
                                "type": "string",
                                "description": "Filter by name substring",
                            },
                            "max_level": {
                                "type": "integer",
                                "description": "Only bases a character of this level can equip, highest level first",
                            },
                            "limit": {"type": "integer", "default": 100},
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                types.Tool(
                    name="inspect_base_item",
                    description="Get a base item as its in-game tooltip shows it: requirements, damage per type, attack speed, defences, Spirit, flask or charm effect, implicits and granted skills. A partial name lists the matches.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "item_name": {
                                "type": "string",
                                "description": "Name or internal ID of the base item",
                            }
                        },
                        "required": ["item_name"],
                    },
                ),
                # MOD DATA TOOLS (4 new tools)
                types.Tool(
                    name="inspect_mod",
                    description="Get complete details for a specific mod by ID, including generation type, level requirement, and stat values.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "mod_id": {
                                "type": "string",
                                "description": "Mod ID (e.g., 'IncreasedLife5', 'FireResist3')",
                            }
                        },
                        "required": ["mod_id"],
                    },
                ),
                types.Tool(
                    name="list_all_mods",
                    description="List all mods with optional filtering by generation type (PREFIX, SUFFIX, IMPLICIT, CORRUPTED) and stat keywords.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "generation_type": {
                                "type": "string",
                                "description": "Filter by generation type: PREFIX, SUFFIX, IMPLICIT, or CORRUPTED",
                                "enum": ["PREFIX", "SUFFIX", "IMPLICIT", "CORRUPTED"],
                            },
                            "filter_stat": {
                                "type": "string",
                                "description": "Filter by stat keyword (e.g., 'life', 'fire', 'resistance')",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum number of mods to return",
                                "default": 20,
                            },
                            "offset": {"type": "integer", "default": 0},
                        },
                    },
                ),
                types.Tool(
                    name="search_mods_by_stat",
                    description="Search for mods by the words on the item or by stat. Paste a line such as '+38% to Cold Resistance' to find the mod and the tier it rolled; add item_class to keep only mods that roll on that item.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "stat_keyword": {
                                "type": "string",
                                "description": "Line from an item ('+38% to Cold Resistance') or keywords ('fire resistance', 'physical damage')",
                            },
                            "item_class": {
                                "type": "string",
                                "description": "Optional: only mods that roll on this base or class (e.g. 'Vile Robe', 'Boots')",
                            },
                            "generation_type": {
                                "type": "string",
                                "description": "Optional: Filter by generation type (PREFIX, SUFFIX, IMPLICIT, CORRUPTED)",
                                "enum": ["PREFIX", "SUFFIX", "IMPLICIT", "CORRUPTED"],
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum number of results (at most 500)",
                                "default": 50,
                            },
                            "offset": {
                                "type": "integer",
                                "description": "Results to skip, for the next page",
                                "default": 0,
                            },
                        },
                        "required": ["stat_keyword"],
                    },
                ),
                types.Tool(
                    name="get_mod_tiers",
                    description=(
                        "Show the tiers of a rolled item mod, best first (Tier 1 is the best, "
                        "numbered per PoB), with item level, roll and which item types can roll it. "
                        "Tiers depend on the item, so pass item_type when it is known."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "mod_base": {
                                "type": "string",
                                "description": "Words from the item text ('maximum life'), a line copied from an item ('+38% to Fire Resistance', its tier is marked) or a mod ID, with or without its number ('IncreasedLife', 'FireResist8')",
                            },
                            "item_type": {
                                "type": "string",
                                "description": "Optional item class or base name, such as 'Boots', 'Two Hand Sword' or 'Vile Robe'",
                            },
                        },
                        "required": ["mod_base"],
                    },
                ),
                # TIER 2 MOD VALIDATION TOOLS
                types.Tool(
                    name="validate_item_mods",
                    description="Validate if a set of mods can legally exist on an item. Checks that each mod can roll on the base (pass base_type), mod family conflicts (mods of one family exclude each other), and prefix/suffix limits for the item's rarity (magic 1/1, rare 3/3, normal none; from rarity.datc64).",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "mod_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of mod IDs to validate (e.g., ['Strength1', 'FireResist3', 'AddedLightningDamage5'])",
                            },
                            "base_type": {
                                "type": "string",
                                "description": (
                                    "The item: a base ('Vile Robe') or a class ('Boots', "
                                    "'Two Hand Sword'). Without it the tool cannot tell "
                                    "whether the mods roll on the item at all."
                                ),
                            },
                            "item_level": {
                                "type": "integer",
                                "description": "Item level to check mod requirements against",
                                "default": 83,
                            },
                            "rarity": {
                                "type": "string",
                                "description": (
                                    "Item rarity, which sets the prefix/suffix budget: "
                                    "magic 1 prefix + 1 suffix, rare 3 + 3, normal none. "
                                    "Uniques have fixed mods and are not validated here."
                                ),
                                "enum": ["normal", "magic", "rare"],
                                "default": "rare",
                            },
                        },
                        "required": ["mod_ids"],
                    },
                ),
                types.Tool(
                    name="get_available_mods",
                    description="Get all mods that could roll on an item. Filter by generation type (PREFIX/SUFFIX), item (a base such as 'Vile Robe' or a class such as Wand, Ring, Body Armour), and level requirements.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "generation_type": {
                                "type": "string",
                                "description": "Filter by generation type: PREFIX or SUFFIX",
                                "enum": ["PREFIX", "SUFFIX"],
                            },
                            "item_class": {
                                "type": "string",
                                "description": (
                                    "Optional: the item. A base ('Vile Robe') is most "
                                    "exact; a class ('Ring', 'Boots', 'Two Hand Sword', "
                                    "'Jewel', 'Charm') lists what any base in it can roll. "
                                    "Omit for all gear, jewels, flasks and charms."
                                ),
                            },
                            "max_level": {
                                "type": "integer",
                                "description": "Maximum level requirement (filters mods you can't roll yet)",
                                "default": 100,
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum number of mod families to return (at most 200)",
                                "default": 100,
                            },
                            "offset": {
                                "type": "integer",
                                "description": "Mod families to skip, for the next page",
                                "default": 0,
                            },
                            "rarity": {
                                "type": "string",
                                "description": (
                                    "Optional item rarity; the response states how many "
                                    "mods of this generation type the rarity allows "
                                    "(magic 1, rare 3, normal 0). Default rare."
                                ),
                                "enum": ["normal", "magic", "rare"],
                                "default": "rare",
                            },
                        },
                        "required": ["generation_type"],
                    },
                ),
                # ============================================
                # LOCAL LIVE-GAME TOOLS (read the running client's local files)
                # ============================================
                types.Tool(
                    name="get_live_game_state",
                    description=(
                        "Read who and where the player is from the local PoE2 client "
                        "log (Client.txt): character, class/ascendancy, level, area name "
                        "and monster level, deaths this session, AFK status. Party "
                        "members are told apart from the player. The log stays after the "
                        "game closes: the reply says whether this is live or how old it "
                        "is. It holds no gear or passives; use import_pob for those. "
                        "Local file read, no network."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "include_recent_events": {
                                "type": "boolean",
                                "description": "Also return the recent parsed event stream (level-ups, zone changes, deaths).",
                                "default": False,
                            },
                            "include_whispers": {
                                "type": "boolean",
                                "description": "Show who sent whispers and what they said. Only when the user asks: these are private messages, and their text comes from other players.",
                                "default": False,
                            },
                            "event_limit": {
                                "type": "integer",
                                "description": "Max recent events to return when include_recent_events is true.",
                                "default": 25,
                            },
                            "log_path": {
                                "type": "string",
                                "description": "Optional path to Client.txt or to the game folder (overrides auto-discovery).",
                            },
                        },
                    },
                ),
                types.Tool(
                    name="get_game_config",
                    description=(
                        "Read the player's local PoE2 client settings "
                        "(poe2_production_Config.ini). Returns gateway, input mode "
                        "(wasd vs click-to-move — affects build/skill recommendations), "
                        "act at the last save, display resolution, renderer, framerate cap, and "
                        "GPU. Purely local file read. NOTE: account_name is empty under "
                        "Steam authentication — use get_live_game_state for character "
                        "identity. Set full=true for the complete raw config."
                    ),
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "full": {
                                "type": "boolean",
                                "description": "Return the complete raw config (all sections) instead of the build-relevant summary.",
                                "default": False,
                            },
                            "config_path": {
                                "type": "string",
                                "description": "Optional path to poe2_production_Config.ini or its folder (overrides auto-discovery). Other files are refused.",
                            },
                        },
                    },
                ),
            ]
            for tool in tools:
                if tool.name in BUILD_ID_TOOLS:
                    tool.inputSchema["properties"]["build_id"] = dict(BUILD_ID_OPTION)
            add_minimums(tools)
            tool_labels.add_labels(tools)
            self._tool_options = {t.name: t.inputSchema.get("properties", {}) for t in tools}
            return tools

        @self.server.call_tool()
        async def handle_call_tool(name: str, arguments: dict) -> List[types.TextContent]:
            """Handle tool calls (MCP SDK callback - delegates to class method)"""
            return await with_progress(self.server, self.handle_call_tool(name, arguments))

    def _register_resources(self):
        """Register MCP resources (content in src/mcp_content.py)"""

        @self.server.list_resources()
        async def handle_list_resources() -> List[types.Resource]:
            """List available resources"""
            return mcp_content.RESOURCES

        @self.server.read_resource()
        async def handle_read_resource(uri: Any) -> List[ReadResourceContents]:
            """Read resource data. The SDK passes a URL object, not a string."""
            text = await asyncio.to_thread(
                mcp_content.read_resource, str(uri), self.passive_tree_resolver
            )
            return [ReadResourceContents(content=text, mime_type=mcp_content.MARKDOWN)]

    def _register_prompts(self):
        """Register MCP prompts (text in src/mcp_content.py)"""

        @self.server.list_prompts()
        async def handle_list_prompts() -> List[types.Prompt]:
            """List available prompts"""
            return mcp_content.PROMPTS

        @self.server.get_prompt()
        async def handle_get_prompt(
            name: str, arguments: Optional[Dict[str, str]]
        ) -> types.GetPromptResult:
            """Fill in a prompt"""
            return mcp_content.get_prompt(name, arguments)

    # Tool Implementation Methods

    def _poe_ninja_removed(self) -> bool:
        """True when the last character lookup hit the removed poe.ninja stub
        (poe.ninja no longer allows character lookups)."""
        return getattr(self.char_fetcher, "poe_ninja_removed", False) is True

    def _character_fetch_failed_message(self, account: str, character: str, league: str) -> str:
        """Player-facing 'character fetch failed' report.

        Leads with the fetcher's concrete reason (e.g. poe.ninja's 1.0
        protected character-model endpoint) instead of a generic guess."""
        if self._poe_ninja_removed():
            return poe_ninja_removed_markdown(
                f"**Character:** {character}\n**Account:** {account}\n**League:** {league}"
            )
        reason = (getattr(self.char_fetcher, "last_error_message", "") or "").strip()
        profile_url = f"https://poe.ninja/poe2/profile/{account}"
        msg = f"""# Character Fetch Failed

**Character:** {character}
**Account:** {account}
**League:** {league}

## Reason

{reason or "No source returned data for this character."}

## What you can do

- **Use a PoB code instead** — copy the Path of Building export for this character and run `import_pob`; every analysis tool works from that.
- **Check the profile is public** — <{profile_url}> should list the character.
- **Exact names** — account (with `#1234`/`-1234` discriminator) and character names must match.
- **Indexing delay** — brand-new characters can take 1-2 hours to appear on poe.ninja.
"""
        return msg

    async def _handle_analyze_character(self, args: dict) -> List[types.TextContent]:
        """Handle character analysis"""
        account = args["account"]
        character = args["character"]
        include_recommendations = args.get("include_recommendations", True)

        try:
            # Fetch character data using the new API-based fetcher
            character_data = await self.char_fetcher.get_character(
                account_name=account,
                character_name=character,
                league=args.get("league", "Standard"),
            )

            if not character_data:
                league_arg = args.get("league", "Standard")
                error_msg = self._character_fetch_failed_message(account, character, league_arg)
                return [types.TextContent(type="text", text=error_msg)]

            # Calculate actual stats instead of using stub build_scorer
            analysis = {
                "overall_score": 0.0,
                "tier": "Unknown",
                "strengths": [],
                "weaknesses": [],
                "dps": character_data.get("dps", 0),
                "ehp": 0,
                "defense_rating": 0.0,
            }

            # Calculate EHP if calculator is available
            if self.ehp_calculator:
                try:
                    # Import with fallback for both direct and module execution
                    try:
                        from .calculator.ehp_calculator import (
                            DamageType,
                            DefensiveStats,
                            ThreatProfile,
                        )
                    except ImportError:
                        from src.calculator.ehp_calculator import (
                            DamageType,
                            DefensiveStats,
                            ThreatProfile,
                        )

                    # Get stats from the nested stats object (poe.ninja format uses camelCase)
                    stats = character_data.get("stats", {})
                    life = stats.get("life", 0) or 0
                    energy_shield = stats.get("energyShield", 0) or 0
                    armor = stats.get("armour", 0) or 0
                    evasion = stats.get("evasionRating", 0) or 0
                    block_chance = stats.get("blockChance", 0) or 0
                    fire_res = stats.get("fireResistance", 0) or 0
                    cold_res = stats.get("coldResistance", 0) or 0
                    lightning_res = stats.get("lightningResistance", 0) or 0
                    chaos_res = stats.get("chaosResistance", 0) or 0

                    logger.info(
                        f"[ANALYZE_CHAR] Calculating EHP with Life: {life}, ES: {energy_shield}"
                    )

                    defensive_stats = DefensiveStats(
                        life=life,
                        energy_shield=energy_shield,
                        runic_ward=stats.get("runicWard", stats.get("runic_ward", 0)) or 0,
                        armor=armor,
                        evasion=evasion,
                        block_chance=block_chance,
                        deflection_rating=stats.get(
                            "deflectionRating", stats.get("deflection_rating", 0)
                        )
                        or 0,
                        fire_res=fire_res,
                        cold_res=cold_res,
                        lightning_res=lightning_res,
                        chaos_res=chaos_res,
                    )

                    # Calculate average EHP across damage types
                    threat = ThreatProfile(expected_hit_size=1000.0)
                    phys_result = self.ehp_calculator.calculate_ehp(
                        defensive_stats, DamageType.PHYSICAL, threat
                    )
                    fire_result = self.ehp_calculator.calculate_ehp(
                        defensive_stats, DamageType.FIRE, threat
                    )
                    cold_result = self.ehp_calculator.calculate_ehp(
                        defensive_stats, DamageType.COLD, threat
                    )
                    lightning_result = self.ehp_calculator.calculate_ehp(
                        defensive_stats, DamageType.LIGHTNING, threat
                    )

                    # Use average EHP from results
                    avg_ehp = (
                        phys_result.effective_hp
                        + fire_result.effective_hp
                        + cold_result.effective_hp
                        + lightning_result.effective_hp
                    ) / 4
                    analysis["ehp"] = int(avg_ehp)
                    logger.info(f"[ANALYZE_CHAR] Calculated EHP: {analysis['ehp']}")

                    # Simple defense rating based on life+ES pool
                    total_pool = life + energy_shield
                    if total_pool > 0:
                        analysis["defense_rating"] = min(1.0, total_pool / 8000)
                        logger.info(f"[ANALYZE_CHAR] Defense rating: {analysis['defense_rating']}")

                except Exception as e:
                    logger.error(f"[ANALYZE_CHAR] EHP calculation failed: {e}", exc_info=True)
                    # Set a fallback EHP based on raw pool
                    stats = character_data.get("stats", {})
                    total_pool = (stats.get("life", 0) or 0) + (stats.get("energyShield", 0) or 0)
                    analysis["ehp"] = total_pool
                    logger.info(f"[ANALYZE_CHAR] Using fallback EHP: {total_pool}")
            else:
                logger.warning("[ANALYZE_CHAR] ehp_calculator not available!")

            # Identify strengths/weaknesses based on actual stats (from nested stats object)
            stats = character_data.get("stats", {})
            life = stats.get("life", 0) or 0
            es = stats.get("energyShield", 0) or 0
            total_pool = life + es

            if total_pool > 6000:
                analysis["strengths"].append(
                    f"Good defensive pool ({total_pool:,.0f} combined life+ES)"
                )
            elif total_pool < 4000:
                analysis["weaknesses"].append(
                    f"Low defensive pool ({total_pool:,.0f} combined life+ES)"
                )

            # Check resistances (poe.ninja format uses camelCase)
            fire_res = stats.get("fireResistance", 0) or 0
            cold_res = stats.get("coldResistance", 0) or 0
            lightning_res = stats.get("lightningResistance", 0) or 0
            chaos_res = stats.get("chaosResistance", 0) or 0

            # Store resistances in analysis for display
            analysis["resistances"] = {
                "fire": fire_res,
                "cold": cold_res,
                "lightning": lightning_res,
                "chaos": chaos_res,
            }

            if fire_res >= 75 and cold_res >= 75 and lightning_res >= 75:
                analysis["strengths"].append("All elemental resistances capped")
            else:
                uncapped = []
                if fire_res < 75:
                    uncapped.append(f"Fire: {fire_res}")
                if cold_res < 75:
                    uncapped.append(f"Cold: {cold_res}")
                if lightning_res < 75:
                    uncapped.append(f"Lightning: {lightning_res}")
                analysis["weaknesses"].append(f"Uncapped resistances ({', '.join(uncapped)})")

            # Warn about dangerously low chaos resistance
            if chaos_res < 0:
                analysis["weaknesses"].append(f"Negative chaos resistance ({chaos_res}%)")
            elif chaos_res < 30:
                analysis["weaknesses"].append(f"Low chaos resistance ({chaos_res}%)")

            # Simple tier calculation
            score = 0.0
            if total_pool > 6000:
                score += 0.3
            if fire_res >= 75 and cold_res >= 75 and lightning_res >= 75:
                score += 0.3
            if character_data.get("dps", 0) > 100000:
                score += 0.4

            analysis["overall_score"] = score

            if score >= 0.8:
                analysis["tier"] = "S"
            elif score >= 0.6:
                analysis["tier"] = "A"
            elif score >= 0.4:
                analysis["tier"] = "B"
            elif score >= 0.2:
                analysis["tier"] = "C"
            else:
                analysis["tier"] = "D"

            # Generate recommendations if requested
            recommendations = ""
            if include_recommendations and self.recommendation_engine:
                recommendations = await self.recommendation_engine.generate_recommendations(
                    character_data, analysis
                )

            # Resolve passive tree node IDs to full data
            passive_analysis = None
            if self.passive_tree_resolver:
                try:
                    passive_ids = character_data.get("passive_tree", [])
                    if passive_ids:
                        passive_analysis = self.passive_tree_resolver.analyze_build(
                            passive_ids,
                            ascendancy=character_data.get("ascendancy")
                            or character_data.get("class"),
                        )
                        logger.info(
                            f"[ANALYZE_CHAR] Resolved {passive_analysis.total_nodes} passive nodes"
                        )
                except Exception as e:
                    logger.warning(f"[ANALYZE_CHAR] Passive tree resolution failed: {e}")

            # Format response
            response = self._format_character_analysis(
                character_data, analysis, recommendations, passive_analysis
            )

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Character analysis failed: {e}")
            return [types.TextContent(type="text", text=f"Analysis failed: {str(e)}")]

    async def _handle_nl_query(self, args: dict) -> List[types.TextContent]:
        """Handle natural language query"""
        query = args["query"]
        character_context = args.get("character_context")

        if not self.query_handler:
            return [
                types.TextContent(
                    type="text",
                    text="AI insights are not enabled. Please set ENABLE_AI_INSIGHTS=true and provide an API key.",
                )
            ]

        try:
            response = await self.query_handler.handle_query(query, character_context)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"NL query failed: {e}")
            return [types.TextContent(type="text", text=f"Query failed: {str(e)}")]

    async def _handle_optimize_gear(self, args: dict) -> List[types.TextContent]:
        """Handle gear optimization"""
        character_data = args["character_data"]
        budget = args.get("budget", "medium")
        goal = args.get("goal", "balanced")

        try:
            recommendations = await self.gear_optimizer.optimize(
                character_data, budget=budget, goal=goal
            )

            response = self._format_gear_recommendations(recommendations)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            return [types.TextContent(type="text", text=f"Gear optimization failed: {str(e)}")]

    async def _handle_optimize_passives(self, args: dict) -> List[types.TextContent]:
        """Handle passive tree optimization"""
        character_data = args["character_data"]
        available_points = args.get("available_points", 0)
        allow_respec = args.get("allow_respec", False)
        goal = args.get("goal", "balanced")

        try:
            recommendations = await self.passive_optimizer.optimize(
                character_data,
                available_points=available_points,
                allow_respec=allow_respec,
                goal=goal,
            )

            response = self._format_passive_recommendations(recommendations)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            return [types.TextContent(type="text", text=f"Passive optimization failed: {str(e)}")]

    async def _handle_optimize_skills(self, args: dict) -> List[types.TextContent]:
        """Handle skill optimization"""
        character_data = args["character_data"]
        goal = args.get("goal", "balanced")

        try:
            recommendations = await self.skill_optimizer.optimize(character_data, goal=goal)

            response = self._format_skill_recommendations(recommendations)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            return [types.TextContent(type="text", text=f"Skill optimization failed: {str(e)}")]

    async def _handle_compare_builds(self, args: dict) -> List[types.TextContent]:
        """Handle build comparison"""
        builds = args["builds"]
        metrics = args.get("comparison_metrics", ["overall_score", "dps", "defense"])

        try:
            comparison = await self.build_scorer.compare_builds(builds, metrics)
            response = self._format_build_comparison(comparison)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            return [types.TextContent(type="text", text=f"Build comparison failed: {str(e)}")]

    async def _handle_import_pob(self, args: dict) -> List[types.TextContent]:
        """Handle PoB import — from a local file, raw XML, or an inline share code"""
        pob_file_path = args.get("pob_file_path")
        pob_xml = args.get("pob_xml")
        pob_code = args.get("pob_code")

        if not self.pob_importer:
            return [types.TextContent(type="text", text="Path of Building import is not enabled.")]

        if not (pob_file_path or pob_xml or pob_code):
            return [
                types.TextContent(
                    type="text",
                    text=(
                        "No build input provided. Pass one of:\n"
                        "- `pob_file_path` — path to a local file with the build "
                        "(raw XML or share code; most reliable)\n"
                        "- `pob_xml` — raw uncompressed PoB XML\n"
                        "- `pob_code` — inline base64 share code"
                    ),
                )
            ]

        try:
            if pob_file_path:
                path = Path(pob_file_path).expanduser()
                if not path.is_file():
                    return [
                        types.TextContent(
                            type="text", text=f"PoB import failed: file not found: {path}"
                        )
                    ]
                build_data = await self.pob_importer.import_from_file(str(path))
                source = f"file `{path}`"
            elif pob_xml:
                build_data = await self.pob_importer.import_xml(pob_xml)
                source = "raw XML"
            else:
                build_data = await self.pob_importer.import_build(pob_code)
                source = "share code"

            build_id = await asyncio.to_thread(self._remember_import, args, build_data)
            build_data = {"build_id": build_id, **build_data}
            header = f"Successfully imported build from {source}\n\n{id_note(build_id)}"
            warnings = build_data.get("warnings") or []
            if warnings:
                header += "\n\nWarnings:\n" + "\n".join(f"- {w}" for w in warnings)
            return [
                types.TextContent(
                    type="text",
                    text=(
                        f"{header}\n\n{VIEW_NOTE}\n\n{AUTHOR_TEXT_NOTICE}\n\n"
                        f"{format_build_json(compact(build_data))}"
                    ),
                )
            ]

        except Exception as e:
            return [types.TextContent(type="text", text=f"PoB import failed: {str(e)}")]

    def _remember_import(self, args: dict, build_data: Dict[str, Any]) -> str:
        """Keep an imported build under an id, as the text it came from."""
        text = args.get("pob_xml") or args.get("pob_code")
        if args.get("pob_file_path"):
            text = Path(args["pob_file_path"]).expanduser().read_text(encoding="utf-8-sig")
        return self._remember_text(text, build_data)

    def _remember_text(self, text: str, build_data: Optional[Dict[str, Any]] = None) -> str:
        """Keep a share code or build XML under an id."""
        if not text.lstrip("\ufeff \r\n\t").startswith("<"):
            text = PoBImporter()._decode_pob_code(text)
        return self.known_builds.remember(text, build_data)

    async def _handle_export_pob(self, args: dict) -> List[types.TextContent]:
        """Handle PoB export"""
        character_data = args.get("character_data")
        if not character_data:
            return [
                types.TextContent(
                    type="text",
                    text="Error: pass `build_id` (from import_pob) or `character_data`.",
                )
            ]

        if not self.pob_exporter:
            return [types.TextContent(type="text", text="Path of Building export is not enabled.")]

        try:
            pob_code = await self.pob_exporter.export_build(character_data)
            return [
                types.TextContent(
                    type="text",
                    text=(
                        f"Path of Building Code:\n{pob_code}\n\nCopy this code and import it in "
                        f"Path of Building.\n\n{id_note(self._remember_text(pob_code))}"
                    ),
                )
            ]

        except Exception as e:
            return [types.TextContent(type="text", text=f"PoB export failed: {str(e)}")]

    async def _handle_get_pob_code(self, args: dict) -> List[types.TextContent]:
        """Get PoB code from poe.ninja — now a removed stub (poe.ninja no
        longer allows this function); returns the notice without a request."""
        account = args["account"]
        character = args["character"]

        try:
            pob_code = await self.char_fetcher.ninja_api.get_pob_import(account, character)

            if pob_code:
                # If it's a dict (full API response), try to extract the code
                if isinstance(pob_code, dict):
                    actual_code = (
                        pob_code.get("pob") or pob_code.get("code") or pob_code.get("build")
                    )
                    if actual_code:
                        pob_code = actual_code
                    else:
                        # Return the structure so user can see what was returned
                        return [
                            types.TextContent(
                                type="text",
                                text=f"PoB API returned unexpected format:\n{json.dumps(pob_code, indent=2)}",
                            )
                        ]

                return [
                    types.TextContent(
                        type="text",
                        text=f"Path of Building Code for {character}:\n\n{pob_code}\n\nCopy this code and import it in Path of Building.",
                    )
                ]
            else:
                if getattr(self.char_fetcher.ninja_api, "model_status", "") == STATUS_REMOVED:
                    text = poe_ninja_removed_markdown(
                        f"**Character:** {character}\n**Account:** {account}"
                    )
                else:
                    text = (
                        f"Could not fetch PoB code for {character}. Character may not "
                        f"exist on poe.ninja or its profile may be private."
                    )
                return [types.TextContent(type="text", text=text)]

        except Exception as e:
            logger.error(f"Error fetching PoB code: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Failed to fetch PoB code: {str(e)}")]

    # =========================================================================
    # Live Path of Building Bridge handlers (TCP to a running PoB instance)
    # =========================================================================

    def _get_pob_client(self, port: int = 49085):
        """
        Lazily build/cache the live PoB bridge client, discovering the bound
        port. The addon falls back from 49085 to 49086-49088 when 49085 is busy,
        so a hardwired port can miss a running bridge.

        This is the only place that picks a PoB, so every tool and pob_status mean
        the same one. The caller is told when it is not the one used before, or when
        more than one is open.
        """
        try:
            from .pob.client import PoBClient
        except ImportError:
            from src.pob.client import PoBClient
        current = self.pob_client
        if current is not None:
            if current.is_connected():
                self.pob_port_used = current.port
                return current
            # Busy or frozen, not closed: another window holds another build.
            if "is running but" in (current.get_last_error() or ""):
                return current
        # Fall back to a default-port object so callers still get a clean
        # "not reachable" error when PoB isn't running.
        found = PoBClient.find_bridges()
        if not found:
            self.pob_client = PoBClient(port=port)
            return self.pob_client
        self.pob_client, *others = found
        chosen = self.pob_client.port
        if self.pob_port_used not in (None, chosen):
            self.pob_notes.append(
                f"Note: the Path of Building used before (port {self.pob_port_used}) is closed. "
                f"This call used another one: {self._name_pob(self.pob_client)}. Its build may "
                "be a different one."
            )
        if others:
            listed = ", ".join(self._name_pob(client) for client in others)
            self.pob_notes.append(
                f"Note: more than one Path of Building is open. This call used "
                f"{self._name_pob(self.pob_client)}. Also open: {listed}. To use another one, "
                "call pob_status with its `port`."
            )
        self.pob_port_used = chosen
        return self.pob_client

    @staticmethod
    def _name_pob(client: Any) -> str:
        """`port 49086 ('Build name')`: enough for a player to tell two windows apart."""
        try:
            name = client.ping().get("build_name")
        except Exception:  # it closed in between; the port still names it
            name = None
        return f"port {client.port}" + (f" ('{one_line(name)}')" if name else "")

    def _choose_pob(self, port: int) -> str:
        """Make the tools use the PoB on ``port``; says so, or why not."""
        try:
            from .pob.client import PoBClient
        except ImportError:
            from src.pob.client import PoBClient
        client = PoBClient(port=port, timeout=1.5)
        if not client.is_connected():
            return f"  No Path of Building answers on port {port}, so nothing was switched."
        self.pob_client, self.pob_port_used = client, port
        return f"  All pob_* tools now use the Path of Building on port {port}."

    async def _handle_pob_status(self, args: dict) -> List[types.TextContent]:
        """Report PoB install / addon / live-bridge reachability."""
        try:
            asked = args.get("port")
            try:
                from .pob import installer
                from .pob.client import PoBClient
            except ImportError:
                from src.pob import installer
                from src.pob.client import PoBClient
            chosen = await asyncio.to_thread(self._choose_pob, int(asked)) if asked else ""
            port = (await asyncio.to_thread(self._get_pob_client)).port
            self.pob_notes.clear()  # the lines below say it
            status = await asyncio.to_thread(
                installer.get_bridge_status, "127.0.0.1", port, only_port=True
            )

            lines = ["Path of Building bridge status:"]
            if chosen:
                lines.append(chosen)
            lines.append(
                f"  PoB installed: {status['pob_installed']}"
                + (f" ({status['pob_path']})" if status.get("pob_path") else "")
            )
            lines.append(f"  Addon files present: {status['files_present']}")
            lines.append(f"  Launch.lua loads the addon: {status['launch_patched']}")
            _bport = status.get("bridge_port") or port
            lines.append(f"  Bridge reachable (port {_bport}): {status['bridge_reachable']}")
            if not status["bridge_reachable"]:
                bridge = PoBClient(port=_bport, timeout=1.0)
                if not await asyncio.to_thread(bridge.is_connected):
                    if "is running but" in (bridge.get_last_error() or ""):
                        lines.append(f"  -> {bridge.get_last_error()}.")
            if status.get("ping"):
                ping = status["ping"]
                lines.append(
                    f"  PoB version: {ping.get('pob_version')}, "
                    f"build loaded: {ping.get('build_loaded')}"
                    + (f" ('{ping.get('build_name')}')" if ping.get("build_name") else "")
                )
            others = [
                client
                for client in await asyncio.to_thread(PoBClient.find_bridges)
                if client.port != _bport
            ]
            if others:
                listed = ", ".join([self._name_pob(client) for client in others])
                lines.append(
                    f"  Also open: {listed}. The pob_* tools use port {_bport}; to use another "
                    "one, call pob_status with its `port`."
                )
            lines += await asyncio.to_thread(self._pob_addon_advice, installer, status)
            if busy := self.pob_turns.describe():
                lines.append(f"  {busy}")
            else:  # while a search runs, its copy is there for a good reason
                lines += self._left_over_build_lines()
            # Opt-in headless mode (no window, keeps answering while a game has focus).
            try:
                from .pob import headless
            except ImportError:
                from src.pob import headless
            running = headless.running_headless()
            if running:
                ports = ", ".join(f"{p} (pid {pid})" for p, pid in sorted(running.items()))
                lines.append(f"  Headless bridges started by this server: {ports}")
            if status["pob_installed"]:
                lines.append(
                    "  Headless option: `python -m src.pob.headless --port 49100` runs PoB "
                    "with no window; the pob_* tools find it there (see pob_addon/README.md)."
                )
            return [types.TextContent(type="text", text="\n".join(lines))]
        except Exception as e:
            logger.error(f"pob_status error: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    @staticmethod
    def _not_reachable(client: Any) -> str:
        """Why no search can start: PoB is closed, or it runs but does not answer."""
        reason = getattr(client, "get_last_error", lambda: None)() or ""
        if "is running but" in reason:
            return f"{reason}. Then try again."
        return (
            "Path of Building is not reachable. Start PoB with the MCP Bridge "
            "addon (see pob_status) and try again."
        )

    @staticmethod
    def _left_over_build_lines() -> List[str]:
        """Name the newest build that a search changed in PoB and did not put back."""
        try:
            from .pob.open_build import left_over_copies
        except ImportError:
            from src.pob.open_build import left_over_copies
        copies = left_over_copies()
        if not copies:
            return []
        return [
            f"  A search was cut off before it put this build back: {copies[0]}. "
            "Load that file with pob_load_build."
        ]

    @staticmethod
    def _pob_addon_advice(installer: Any, status: Dict[str, Any]) -> List[str]:
        """What to do next about the addon. Repairs a loader line that a PoB update removed."""
        running = status["bridge_reachable"]
        if not status["pob_installed"]:
            if running:
                return []
            return [
                "  -> PoB (PoE2) was not found. Use pob_install_addon with pob_path set to "
                "its folder, then restart PoB."
            ]
        if not status["files_present"]:
            return ["  -> Addon not installed. Use pob_install_addon, then restart PoB."]
        lines = []
        restart = not running
        if not status["launch_patched"]:
            # The addon files survive a PoB update, the line in Launch.lua does not.
            repair = installer.ensure_installed(Path(status["pob_path"]))
            if repair.get("action") not in ("repatched", "installed"):
                return [f"  -> Auto-repair failed: {repair.get('message')}"]
            lines.append(
                "  -> A PoB update had removed the line that loads the addon. It is back now."
                + (" The PoB that is open still works." if running else " Restart PoB.")
            )
            restart = False
        version = installer.bundled_addon_version()
        live = (status.get("ping") or {}).get("version")
        if status["outdated_files"]:
            lines.append(
                f"  -> The installed addon is not the version this server ships ({version}): "
                f"{', '.join(status['outdated_files'])}. Use pob_install_addon, then restart PoB."
            )
        elif running and version and live and live != version:
            lines.append(f"  -> PoB still runs addon {live}; {version} is installed. Restart PoB.")
        elif restart:
            lines.append(
                "  -> The addon is installed, but PoB does not answer. Start PoB, or restart it "
                "if it was already open."
            )
        return lines

    async def _handle_pob_install_addon(self, args: dict) -> List[types.TextContent]:
        """Install the bridge addon into the local PoB."""
        try:
            try:
                from .pob import installer
            except ImportError:
                from src.pob import installer
            pob_path = args.get("pob_path")
            result = await asyncio.to_thread(
                installer.install_addon,
                pob_path or None,
            )
            prefix = "Installed" if result.get("success") else "Install failed"
            text = f"{prefix}: {result.get('message')}"
            if result.get("pob_path"):
                text += f"\n  PoB: {result['pob_path']}"
            if result.get("launch_patch"):
                text += f"\n  Launch.lua: {result['launch_patch']}"
            return [types.TextContent(type="text", text=text)]
        except Exception as e:
            logger.error(f"pob_install_addon error: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_pob_get_passive_tree(self, args: dict) -> List[types.TextContent]:
        """Pull allocated passive tree from a running PoB."""
        try:
            client = await asyncio.to_thread(self._get_pob_client)
            tree = await asyncio.to_thread(client.get_passive_tree)
            try:
                from .pob import live_build
            except ImportError:
                from src.pob import live_build
            return [types.TextContent(type="text", text=live_build.format_tree(tree))]
        except Exception as e:
            logger.error(f"pob_get_passive_tree error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error pulling passive tree (is PoB running with a build loaded? "
                    f"Try pob_status): {str(e)}",
                )
            ]

    async def _handle_pob_get_build(self, args: dict) -> List[types.TextContent]:
        """Pull the current build from a running PoB as code or xml."""
        try:
            fmt = args.get("format", "code")
            client = await asyncio.to_thread(self._get_pob_client)
            result = await asyncio.to_thread(client.get_build, fmt)
            whole = result.get("code") or result.get("xml")
            note = f"\n\n{id_note(self._remember_text(whole))}" if whole else ""
            if fmt == "code":
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            f"PoB share code for '{result.get('name', 'build')}':\n\n"
                            f"{result.get('code', '')}{note}"
                        ),
                    )
                ]
            return [
                types.TextContent(
                    type="text",
                    text=(
                        f"PoB build XML for '{one_line(result.get('name', 'build'))}':{note}\n\n"
                        f"{AUTHOR_TEXT_NOTICE}\n\n{strip_invisible(result.get('xml', ''))[0]}"
                    ),
                )
            ]
        except Exception as e:
            logger.error(f"pob_get_build error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error pulling build (is PoB running? Try pob_status): {str(e)}",
                )
            ]

    async def _handle_pob_load_build(self, args: dict) -> List[types.TextContent]:
        """Load a build (code or xml) into a running PoB."""
        try:
            code = args.get("code")
            xml = args.get("xml")
            name = args.get("name", "MCP Build")
            file = args.get("pob_file_path")
            if not code and not xml and not file:
                return [
                    types.TextContent(
                        type="text",
                        text="Provide a PoB 'code' (share code), 'xml' or 'pob_file_path' to load.",
                    )
                ]
            try:
                from .pob import live_build
            except ImportError:
                from src.pob import live_build
            try:
                build_xml = live_build.checked_xml(xml or code or live_build.read_file(file))
            except ValueError as e:
                return [types.TextContent(type="text", text=f"Not loaded, PoB is unchanged. {e}")]
            client = await asyncio.to_thread(self._get_pob_client)
            text = await asyncio.to_thread(live_build.load_and_check, client, build_xml, name)
            return [types.TextContent(type="text", text=text)]
        except Exception as e:
            logger.error(f"pob_load_build error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error loading build (is PoB running? Try pob_status): {str(e)}",
                )
            ]

    async def _handle_pob_get_calcs(self, args: dict) -> List[types.TextContent]:
        """Pull computed stats from PoB's calc engine."""
        try:
            client = await asyncio.to_thread(self._get_pob_client)
            try:
                from .pob.client import settle_numbers
            except ImportError:
                from src.pob.client import settle_numbers
            await asyncio.to_thread(settle_numbers, client)
            calcs = await asyncio.to_thread(client.get_calcs)
            try:
                from .pob.attribution import describe_dps
            except ImportError:
                from src.pob.attribution import describe_dps
            meaning = describe_dps(calcs, calcs.get("ShowAverage"))
            try:
                from .pob import assumed_ailments, attribution, live_build
            except ImportError:
                from src.pob import assumed_ailments, attribution, live_build
            extra = await asyncio.to_thread(client.get_output, list(live_build.EXTRA_STATS))
            calcs = live_build.tidy_stats(calcs, extra or {})
            header = "PoB calculation output"
            if calcs.get("MainSkill"):
                header += (
                    f" (main skill: {calcs['MainSkill']}, "
                    f"PoB socket group {calcs.get('MainSocketGroup')})"
                )
            header += f":\nCombinedDPS meaning: {meaning['meaning']}"
            try:
                from .calculator.v2_spell_db import trigger_note
            except ImportError:
                from src.calculator.v2_spell_db import trigger_note
            build = await asyncio.to_thread(client.get_build, "xml")
            for note in (
                trigger_note(calcs.get("MainSkill")),
                assumed_ailments.note((build or {}).get("xml") or ""),
                attribution.upkeep_note((build or {}).get("xml") or ""),
            ):
                header += f"\nNote: {note}" if note else ""
            return [
                types.TextContent(type="text", text=header + "\n" + json.dumps(calcs, indent=2))
            ]
        except Exception as e:
            logger.error(f"pob_get_calcs error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error pulling calcs (is PoB running with a build loaded? "
                    f"Try pob_status): {str(e)}",
                )
            ]

    @staticmethod
    def _support_gem_tags(name: str) -> set:
        """Support gem tags from the canonical game data (for attribution labels)."""
        gem = get_fresh_data_provider().get_support_gem_by_name(name, exact_only=True)
        if not gem:
            return set()
        return set(gem.get("gem_tags") or []) | set(gem.get("tags") or [])

    async def _handle_pob_attribute_damage(self, args: dict) -> List[types.TextContent]:
        """Per-part DPS/EHP value of a build, measured by removal on the live PoB bridge.

        Data flow: code/xml/file (or the build open in PoB) -> src/pob/attribution
        (plan removals, load each into PoB, read outputs) -> markdown report.
        """
        try:
            try:
                from .pob import attribution
                from .pob.client import SEARCH_TIMEOUT, PoBClient
            except ImportError:
                from src.pob import attribution
                from src.pob.client import SEARCH_TIMEOUT, PoBClient

            xml_text = args.get("xml")
            if not xml_text and args.get("pob_file_path"):
                path = Path(args["pob_file_path"]).expanduser()
                if not path.is_file():
                    return [types.TextContent(type="text", text=f"File not found: {path}")]
                xml_text = path.read_text(encoding="utf-8").strip()
            elif not xml_text and args.get("code"):
                xml_text = args["code"]
            if xml_text and not xml_text.lstrip().startswith("<"):
                xml_text = attribution.decode_pob_code(xml_text)

            found = await asyncio.to_thread(self._get_pob_client)
            if not found.is_connected():
                return [types.TextContent(type="text", text=self._not_reachable(found))]
            # Loads and big get_build replies need a longer timeout than discovery.
            client = PoBClient(host=found.host, port=found.port, timeout=SEARCH_TIMEOUT)
            max_variants = max(1, min(int(args.get("max_variants", 80)), 200))
            report = await asyncio.to_thread(
                attribution.run_attribution,
                client,
                xml_text or None,
                tags_for=self._support_gem_tags,
                include_notables=bool(args.get("include_notables", False)),
                max_variants=max_variants,
                restore=bool(args.get("restore", True)),
            )
            return [types.TextContent(type="text", text=attribution.format_report(report))]
        except ValueError as e:
            return [types.TextContent(type="text", text=f"Invalid build: {e}")]
        except Exception as e:
            logger.error(f"pob_attribute_damage error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error measuring the build (is PoB running? Try pob_status): {str(e)}",
                )
            ]

    async def _handle_pob_find_gear_upgrade(self, args: dict) -> List[types.TextContent]:
        """Best item for one gear slot, measured on the live PoB bridge.

        Data flow: build open in PoB -> src/optimizer/gear_upgrade (candidate items
        from the PoB install's Data/ files, swapped into the slot, each reloaded and
        measured, checked against the validity rules) -> markdown report.
        """
        try:
            try:
                from .optimizer import gear_upgrade
                from .pob.client import SEARCH_TIMEOUT, PoBClient
            except ImportError:
                from src.optimizer import gear_upgrade
                from src.pob.client import SEARCH_TIMEOUT, PoBClient

            slot = args.get("slot") or ""
            mode = args.get("mode") or "unique"
            top_n = max(1, min(int(args.get("top_n", 10)), 100))
            if args.get("port") is not None:
                found = PoBClient(port=int(args["port"]), timeout=2.0)
            else:
                found = await asyncio.to_thread(self._get_pob_client)
            if not found.is_connected():
                return [types.TextContent(type="text", text=self._not_reachable(found))]
            # Loads and big get_build replies need a longer timeout than discovery.
            client = PoBClient(host=found.host, port=found.port, timeout=SEARCH_TIMEOUT)
            report = await asyncio.to_thread(
                gear_upgrade.find_gear_upgrade, client, slot, mode, top_n
            )
            return [types.TextContent(type="text", text=gear_upgrade.format_gear_report(report))]
        except (ValueError, RuntimeError) as e:
            # GearSearchError (bad slot/mode, empty slot, no PoB data) is a RuntimeError.
            return [types.TextContent(type="text", text=f"Gear upgrade search failed: {e}")]
        except Exception as e:
            logger.error(f"pob_find_gear_upgrade error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error searching gear upgrades (is PoB running? Try pob_status): {e}",
                )
            ]

    async def _handle_pob_find_best_supports(self, args: dict) -> List[types.TextContent]:
        """Best support set for the main skill, measured on the live PoB bridge.

        Data flow: build open in PoB -> src/optimizer/support_search (supports that fit
        the skill's game types, swapped into the main group in place, measured, checked
        against the gear search's validity rules, best set reloaded) -> markdown report.
        """
        try:
            try:
                from .optimizer import support_search
                from .pob.client import SEARCH_TIMEOUT, PoBClient
            except ImportError:
                from src.optimizer import support_search
                from src.pob.client import SEARCH_TIMEOUT, PoBClient

            pool_size = max(5, min(int(args.get("pool_size", 20)), 40))
            max_supports = max(1, min(int(args.get("max_supports", 5)), 5))
            if args.get("port") is not None:
                found = PoBClient(port=int(args["port"]), timeout=2.0)
            else:
                found = await asyncio.to_thread(self._get_pob_client)
            if not found.is_connected():
                return [types.TextContent(type="text", text=self._not_reachable(found))]
            client = PoBClient(host=found.host, port=found.port, timeout=SEARCH_TIMEOUT)
            report = await asyncio.to_thread(
                lambda: support_search.find_best_supports(
                    client, pool_size=pool_size, max_supports=max_supports
                )
            )
            return [
                types.TextContent(type="text", text=support_search.format_support_report(report))
            ]
        except (ValueError, RuntimeError) as e:
            # GearSearchError (no build, no DPS, group missing) is a RuntimeError.
            return [types.TextContent(type="text", text=f"Support search failed: {e}")]
        except Exception as e:
            logger.error(f"pob_find_best_supports error: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text",
                    text=f"Error searching supports (is PoB running? Try pob_status): {e}",
                )
            ]

    async def _handle_search_items(self, args: dict) -> List[types.TextContent]:
        """Search base items + uniques in canonical data/game/ (FreshDataProvider).

        Data flow: data/game/base_items + data/game/uniques -> FreshDataProvider
        -> src/data/item_search.search_items (ranked) -> markdown. Replaces the
        stale pre-0.5 data/poe2_datc64.db mirror.
        """
        try:
            query = args.get("query", "")
            filters = args.get("filters") or {}
            provider = get_fresh_data_provider()
            base_items = provider.get_all_base_items()
            uniques = provider.get_all_uniques()
            if not base_items and not uniques:
                return [
                    types.TextContent(
                        type="text",
                        text="Item search unavailable: canonical data/game/base_items and "
                        "data/game/uniques are missing. Run `health_check` or reinstall the "
                        "game-data release.",
                    )
                ]
            try:
                items = search_canonical_items(query, filters, base_items, uniques)
            except ValueError as e:
                return [types.TextContent(type="text", text=f"Invalid search: {e}")]
            return [types.TextContent(type="text", text=format_search_results(query, items))]

        except Exception as e:
            logger.error(f"search_items error: {e}")
            return [types.TextContent(type="text", text=f"Item search failed: {str(e)}")]

    async def _handle_calculate_dps(self, args: dict) -> List[types.TextContent]:
        """Handle DPS calculation"""
        character_data = args["character_data"]
        include_buffs = args.get("include_buffs", True)

        try:
            from calculator.damage_calc import DamageCalculator

            calc = DamageCalculator(self.db_manager)

            dps_breakdown = await calc.calculate_dps(character_data, include_buffs=include_buffs)

            response = self._format_dps_breakdown(dps_breakdown)

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            return [types.TextContent(type="text", text=f"DPS calculation failed: {str(e)}")]

    async def _ladder_overview_markdown(self, league: str) -> str:
        """Degraded ladder view from poe.ninja's unprotected build-index-state:
        total builds + top-class share. '' when unavailable (never raises)."""
        try:
            try:
                from .api.poe_ninja_ladder import LadderClient
            except ImportError:
                from src.api.poe_ninja_ladder import LadderClient

            league_slug = self.char_fetcher._to_poe_ninja_league_slug(league)
            ladder = LadderClient(rate_limiter=self.char_fetcher.rate_limiter)
            try:
                overview = await ladder.get_league_overview(league_slug)
            finally:
                await ladder.close()
        except Exception as e:
            logger.warning(f"ladder overview unavailable: {e}")
            return ""
        if not overview:
            return (
                f"\n*No class overview: poe.ninja lists no builds for a league called "
                f"'{league}', or could not be reached. The current one is "
                "'Conquerors of Wraeclast' (add HC, SSF or HC SSF).*\n"
            )
        out = f"\n## {overview.get('league') or league} — class overview (poe.ninja)\n\n"
        total = overview.get("total")
        if isinstance(total, int):
            out += f"**Builds indexed:** {total:,}\n\n"
        out += "| Class | Share |\n|---|---|\n"
        for row in overview.get("classes", []):
            pct = row.get("percentage")
            pct_s = f"{pct:.1f}%" if isinstance(pct, (int, float)) else "?"
            out += f"| {row.get('class')} | {pct_s} |\n"
        return out

    async def _handle_compare_to_top_players(self, args: dict) -> List[types.TextContent]:
        """Handle comparison to top players"""
        account_name = args["account_name"]
        character_name = args["character_name"]
        league = args.get("league", "Conquerors of Wraeclast")
        min_level = args.get("min_level")
        top_player_limit = args.get("top_player_limit", 10)

        try:
            # Fetch user's character
            logger.info(f"Fetching character {character_name} for comparison...")
            user_character = await self.char_fetcher.get_character(
                account_name, character_name, league
            )

            if not user_character:
                error_msg = self._character_fetch_failed_message(
                    account_name, character_name, league
                )
                # Still useful without the character: who's playing what.
                error_msg += await self._ladder_overview_markdown(league)
                return [types.TextContent(type="text", text=error_msg)]

            # Ladder rows came from poe.ninja's protobuf builds search (#61),
            # which is now a removed stub (poe.ninja no longer allows it). The
            # code below still renders a comparison when given rows.
            try:
                from .api.poe_ninja_ladder import LadderClient
            except ImportError:
                from src.api.poe_ninja_ladder import LadderClient

            logger.info("Comparing to top players via ladder search (#61 revival)...")
            league_slug = self.char_fetcher._to_poe_ninja_league_slug(league)
            # Ladder 'class' filter takes the ascendancy name when ascended
            ladder_class = user_character.get("ascendancy") or user_character.get("class")

            ladder = LadderClient(rate_limiter=self.char_fetcher.rate_limiter)
            try:
                rows = await ladder.top_builds(league_slug, class_name=ladder_class, sort="level")
                if not rows:
                    # Class filter may not match (e.g. unascended) — fall back to global page
                    rows = await ladder.top_builds(league_slug, sort="level")
            finally:
                await ladder.close()

            if not rows:
                if ladder.last_status == STATUS_REMOVED:
                    text = poe_ninja_removed_markdown(
                        "The ladder search this comparison needs is one of those endpoints."
                    )
                else:
                    reason = ladder.status_message() or (
                        f"The ladder search returned no rows for league '{league}' "
                        f"(slug '{league_slug}')."
                    )
                    text = f"# Comparison Unavailable\n\n{reason}\n"
                text += await self._ladder_overview_markdown(league)
                return [types.TextContent(type="text", text=text)]

            if min_level:
                rows = [
                    r
                    for r in rows
                    if isinstance(r.get("level"), int) and r["level"] >= int(min_level)
                ]
            top = rows[: int(top_player_limit) if top_player_limit else 10]

            def _median(key):
                vals = sorted(r[key] for r in rows if isinstance(r.get(key), (int, float)))
                return vals[len(vals) // 2] if vals else None

            stats = user_character.get("stats") or {}
            mine = {
                "level": user_character.get("level"),
                "life": stats.get("life"),
                "energyshield": stats.get("energyShield"),
            }
            med = {k: _median(k) for k in ("level", "life", "energyshield")}

            response = f"# Top-Player Comparison: {character_name}\n\n"
            response += f"**Cohort**: top {len(rows)} `{ladder_class}` builds in {league} "
            response += f"(of the full ladder page, sorted by level)\n\n"
            response += "## You vs the cohort median\n"
            response += f"| Stat | You | Median | Delta |\n|---|---|---|---|\n"
            for key, label in (
                ("level", "Level"),
                ("life", "Life"),
                ("energyshield", "Energy Shield"),
            ):
                m, c = mine.get(key), med.get(key)
                delta = (
                    (m - c) if isinstance(m, (int, float)) and isinstance(c, (int, float)) else None
                )
                delta_s = f"{delta:+}" if delta is not None else "—"
                response += f"| {label} | {m if m is not None else '—'} | {c if c is not None else '—'} | {delta_s} |\n"

            response += f"\n## Top {len(top)} {ladder_class} builds\n"
            for i, r in enumerate(top, 1):
                response += (
                    f"{i}. **{r.get('name', '?')}** (lvl {r.get('level', '?')}) — "
                    f"life {r.get('life', '—')}, ES {r.get('energyshield', '—')}, "
                    f"EHP {r.get('ehp', '—')}, DPS {r.get('dps', '—')}\n"
                )
            response += (
                "\n*Use `analyze_character` on any name above for the full build. "
                "Data: poe.ninja builds search (protobuf API recovered in #61).*"
            )

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Comparison failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Comparison failed: {str(e)}")]

    async def _handle_search_trade_items(self, args: dict) -> List[types.TextContent]:
        """Items for sale per slot, or the listings of one unique."""

        def reply(text: str) -> List[types.TextContent]:
            return [types.TextContent(type="text", text=text)]

        if not settings.ENABLE_TRADE_INTEGRATION:
            return reply(
                "Error: trade search is turned off. Set ENABLE_TRADE_INTEGRATION=true to use it."
            )
        if self.trade_api is None:
            self.trade_api = TradeAPI()

        slots = args.get("slots") or []
        slots = [slots] if isinstance(slots, str) else list(slots)
        mods = args.get("mods") or {}
        item_name = (args.get("item_name") or "").strip() or None
        currency = args.get("currency") or CURRENCIES[0]
        if not (slots or mods or item_name):
            return reply("Error: give slots, mods or item_name to search for.")
        if not isinstance(mods, dict) or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in mods.values()
        ):
            return reply("Error: mods needs a lowest value for each mod: {'maximum life': 80}.")
        if currency not in CURRENCIES:
            return reply(f"Error: unknown currency. Use one of: {', '.join(CURRENCIES)}.")
        if len(slots) > 4 or not all(isinstance(slot, str) and slot.strip() for slot in slots):
            return reply("Error: slots needs 1 to 4 names, e.g. ['helmet', 'ring'].")
        max_price = args.get("max_price")
        if max_price is not None and max_price <= 0:
            return reply("Error: max_price must be above 0.")
        limit = max(1, min(int(args.get("limit") or 5), 10))

        try:
            league = await self.trade_api.find_league(args.get("league"))
        except TradeError as error:
            return reply(f"Error: {error}")

        lines = [f"# For sale in {league}", "_Instant buyout, cheapest first._"]
        for slot in slots or [None]:
            lines.append(f"\n## {(slot or item_name or 'Any item').strip().title()}")
            try:
                found = await self.trade_api.search(
                    league,
                    slot=slot,
                    mods=mods,
                    item_name=item_name,
                    max_price=max_price,
                    currency=currency,
                    limit=limit,
                )
            except TradeError as error:
                lines.append(f"Error: {error}")
                continue
            lines.append(self._format_trade_listings(found))
        return reply("\n".join(lines))

    async def _handle_detect_weaknesses(self, args: dict) -> List[types.TextContent]:
        """Handle character weakness detection"""
        try:
            if not self.weakness_detector:
                return [types.TextContent(type="text", text="Weakness detector not initialized")]

            # Support two modes: fetch from API or use provided data
            if "account" in args and "character" in args:
                # Mode 1: Fetch character from API
                account = args["account"]
                character = args["character"]

                character_data = await self.char_fetcher.get_character(
                    account_name=account,
                    character_name=character,
                    league=args.get("league", "Standard"),
                )

                # DEBUG: Log immediately after fetch
                if character_data:
                    logger.info(
                        f"[WEAKNESS] Got character_data with keys: {list(character_data.keys())}"
                    )
                    logger.info(
                        f"[WEAKNESS] life: {character_data.get('life')}, ES: {character_data.get('energy_shield')}"
                    )
                else:
                    logger.warning(f"[WEAKNESS] character_data is None/empty!")

                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Could not fetch character '{character}' for account '{account}'. Check if profile is public.",
                        )
                    ]
            else:
                # Mode 2: Use provided character_data (for testing)
                character_data = args.get("character_data", {})
                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text="Either provide 'account' and 'character' to fetch from API, or provide 'character_data' for testing.",
                        )
                    ]

            # Convert character data to CharacterData format
            try:
                from .analyzer.weakness_detector import CharacterData
            except ImportError:
                from src.analyzer.weakness_detector import CharacterData

            # DEBUG: Log what we're getting
            logger.info(f"[WEAKNESS_DETECTOR] character_data keys: {list(character_data.keys())}")
            logger.info(
                f"[WEAKNESS_DETECTOR] life value: {character_data.get('life', 'KEY_MISSING')}"
            )
            logger.info(
                f"[WEAKNESS_DETECTOR] energy_shield value: {character_data.get('energy_shield', 'KEY_MISSING')}"
            )
            logger.info(
                f"[WEAKNESS_DETECTOR] fire_res value: {character_data.get('fire_res', 'KEY_MISSING')}"
            )
            logger.info(
                f"[WEAKNESS_DETECTOR] source value: {character_data.get('source', 'KEY_MISSING')}"
            )

            char = CharacterData(
                level=character_data.get("level", 1),
                character_class=character_data.get("class", "Unknown"),
                life=character_data.get("life", 0),
                energy_shield=character_data.get("energy_shield", 0),
                mana=character_data.get("mana", 0),
                spirit_max=character_data.get("spirit", 0),
                spirit_reserved=character_data.get("spirit_reserved", 0),
                strength=character_data.get("strength", 0),
                dexterity=character_data.get("dexterity", 0),
                intelligence=character_data.get("intelligence", 0),
                armor=character_data.get("armor", 0),
                evasion=character_data.get("evasion", 0),
                block_chance=character_data.get("block_chance", 0),
                fire_res=character_data.get("fire_res", 0),
                cold_res=character_data.get("cold_res", 0),
                lightning_res=character_data.get("lightning_res", 0),
                chaos_res=character_data.get("chaos_res", 0),
                total_dps=character_data.get("dps"),
                equipped_items={},
            )

            # Detect weaknesses
            weaknesses = self.weakness_detector.detect_all_weaknesses(char)

            # Format response
            if not weaknesses:
                response = "# Character Weakness Analysis\n\n✓ No critical weaknesses detected!"
            else:
                response = (
                    f"# Character Weakness Analysis\n\n🔍 Found {len(weaknesses)} weaknesses:\n\n"
                )

                for i, weakness in enumerate(weaknesses, 1):
                    priority_icon = (
                        "🔴"
                        if weakness.priority >= 90
                        else "🟡" if weakness.priority >= 70 else "🟢"
                    )
                    response += f"## {i}. {priority_icon} {weakness.title}\n\n"
                    response += f"**Category:** {weakness.category.value}\n"
                    response += f"**Priority:** {weakness.priority}/100\n"
                    response += f"**Current Value:** {weakness.current_value}\n"
                    response += f"**Recommended:** {weakness.recommended_value}\n\n"
                    response += f"**Impact:** {weakness.description}\n\n"
                    response += f"**How to Fix:**\n"
                    for rec in weakness.recommendations:
                        response += f"- {rec}\n"
                    response += "\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Weakness detection failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Weakness detection failed: {str(e)}")]

    async def _handle_evaluate_upgrade(self, args: dict) -> List[types.TextContent]:
        """Handle gear upgrade evaluation"""
        try:
            current_gear = args.get("current_gear", {})
            upgrade_gear = args.get("upgrade_gear", {})
            base_stats = args.get("base_character_stats", {})
            price_chaos = args.get("price_chaos")

            if not self.gear_evaluator:
                return [types.TextContent(type="text", text="Gear evaluator not initialized")]

            # Note: GearEvaluator would need proper implementation of evaluate_upgrade
            # For now, provide a placeholder response
            response = f"""# Gear Upgrade Evaluation

## Current Gear
{self._format_gear_stats(current_gear)}

## Proposed Upgrade
{self._format_gear_stats(upgrade_gear)}

## Analysis
This feature requires full implementation of stat comparison logic.
Consider:
- EHP changes (physical, fire, cold, lightning, chaos)
- DPS impact
- Resistance changes
- Special mod effects

**Price:** {price_chaos} chaos (if specified)
"""

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Gear evaluation failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Gear evaluation failed: {str(e)}")]

    async def _handle_calculate_ehp(self, args: dict) -> List[types.TextContent]:
        """Handle EHP calculation"""
        try:
            if not self.ehp_calculator:
                return [types.TextContent(type="text", text="EHP calculator not initialized")]

            # Support two modes: fetch from API or use provided data
            if "account" in args and "character" in args:
                # Mode 1: Fetch character from API
                account = args["account"]
                character = args["character"]

                character_data = await self.char_fetcher.get_character(
                    account_name=account,
                    character_name=character,
                    league=args.get("league", "Standard"),
                )

                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Could not fetch character '{character}' for account '{account}'. Check if profile is public.",
                        )
                    ]
            else:
                # Mode 2: Use provided character_data (for testing)
                character_data = args.get("character_data", {})
                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text="Either provide 'account' and 'character' to fetch from API, or provide 'character_data' for testing.",
                        )
                    ]

            # Convert to DefensiveStats format
            try:
                from .calculator.ehp_calculator import DamageType, DefensiveStats, ThreatProfile
            except ImportError:
                from src.calculator.ehp_calculator import DamageType, DefensiveStats, ThreatProfile

            stats = DefensiveStats(
                life=character_data.get("life", 0),
                energy_shield=character_data.get("energy_shield", 0),
                runic_ward=character_data.get("runic_ward", 0),
                fire_res=character_data.get("fire_res", 0),
                cold_res=character_data.get("cold_res", 0),
                lightning_res=character_data.get("lightning_res", 0),
                chaos_res=character_data.get("chaos_res", 0),
                armor=character_data.get("armor", 0),
                evasion=character_data.get("evasion", 0),
                block_chance=character_data.get("block_chance", 0),
                deflection_rating=character_data.get(
                    "deflection_rating", character_data.get("deflectionRating", 0)
                )
                or 0,
                deflect_is_lucky=bool(character_data.get("deflect_is_lucky", False)),
                phys_taken_as_elemental=character_data.get("phys_taken_as_elemental", 0),
            )

            # Calculate EHP for all damage types
            damage_types = [
                (DamageType.PHYSICAL, "Physical"),
                (DamageType.FIRE, "Fire"),
                (DamageType.COLD, "Cold"),
                (DamageType.LIGHTNING, "Lightning"),
                (DamageType.CHAOS, "Chaos"),
            ]

            # Create default threat profile
            threat = ThreatProfile(expected_hit_size=1000.0, attacker_accuracy=2000.0)

            response = "# Effective Health Pool Analysis\n\n"
            response += f"**Raw Pool:** {stats.life:,.0f} Life + {stats.energy_shield:,.0f} ES = {stats.life + stats.energy_shield:,.0f} total\n\n"
            response += "## EHP by Damage Type\n\n"

            raw_pool = stats.life + stats.energy_shield

            for damage_type, name in damage_types:
                ehp_result = self.ehp_calculator.calculate_ehp(stats, damage_type, threat)
                ehp = ehp_result.effective_hp
                multiplier = ehp / raw_pool if raw_pool > 0 else 0

                status = "🔴" if ehp < 5000 else "🟡" if ehp < 8000 else "🟢"
                response += f"{status} **{name}:** {ehp:,.0f} EHP ({multiplier:.2f}x raw pool)\n"

            response += "\n## Legend\n"
            response += "- 🟢 Good (8,000+ EHP)\n"
            response += "- 🟡 Moderate (5,000-8,000 EHP)\n"
            response += "- 🔴 Low (<5,000 EHP)\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"EHP calculation failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"EHP calculation failed: {str(e)}")]

    async def _handle_analyze_spirit(self, args: dict) -> List[types.TextContent]:
        """Handle Spirit usage analysis"""
        try:
            if not self.spirit_calculator:
                return [types.TextContent(type="text", text="Spirit calculator not initialized")]

            # Support two modes: fetch from API or use provided data
            if "account" in args and "character" in args:
                # Mode 1: Fetch character from API
                account = args["account"]
                character = args["character"]

                character_data = await self.char_fetcher.get_character(
                    account_name=account,
                    character_name=character,
                    league=args.get("league", "Standard"),
                )

                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Could not fetch character '{character}' for account '{account}'. Check if profile is public.",
                        )
                    ]
            else:
                # Mode 2: Use provided character_data (for testing)
                character_data = args.get("character_data", {})
                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text="Either provide 'account' and 'character' to fetch from API, or provide 'character_data' for testing.",
                        )
                    ]

            spirit_max = character_data.get("spirit", 100)
            spirit_reserved = character_data.get("spirit_reserved", 0)
            spirit_free = spirit_max - spirit_reserved

            response = f"""# Spirit Usage Analysis

## Current Spirit Status
- **Maximum Spirit:** {spirit_max}
- **Reserved:** {spirit_reserved}
- **Free:** {spirit_free}
- **Usage:** {(spirit_reserved / spirit_max * 100):.1f}% allocated

## Recommendations

"""

            if spirit_free > 50:
                response += "✓ You have plenty of free Spirit available\n"
                response += "  → Consider adding more auras or persistent buffs\n"
                response += "  → Summon additional minions\n"
                response += "  → Enable utility reservations\n"
            elif spirit_free > 20:
                response += "⚠ Moderate Spirit remaining\n"
                response += "  → Room for one more small aura/buff\n"
                response += "  → Be careful not to overflow\n"
            elif spirit_free > 0:
                response += "⚠ Low Spirit remaining\n"
                response += "  → At capacity, avoid additional reservations\n"
            else:
                response += "🔴 Spirit overflow! You're over capacity\n"
                response += "  → Disable some auras/buffs immediately\n"
                response += "  → Unsummon some minions\n"
                response += "  → Consider passive nodes that increase Spirit\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Spirit analysis failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Spirit analysis failed: {str(e)}")]

    async def _handle_analyze_stun(self, args: dict) -> List[types.TextContent]:
        """Handle stun vulnerability analysis"""
        try:
            # Support two modes: fetch from API or use provided data
            if "account" in args and "character" in args:
                # Mode 1: Fetch character from API
                account = args["account"]
                character = args["character"]

                character_data = await self.char_fetcher.get_character(
                    account_name=account,
                    character_name=character,
                    league=args.get("league", "Standard"),
                )

                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Could not fetch character '{character}' for account '{account}'. Check if profile is public.",
                        )
                    ]
            else:
                # Mode 2: Use provided character_data (for testing)
                character_data = args.get("character_data", {})
                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text="Either provide 'account' and 'character' to fetch from API, or provide 'character_data' for testing.",
                        )
                    ]

            # Calculate stun thresholds
            life = character_data.get("life", 0)
            es = character_data.get("energy_shield", 0)
            total_pool = life + es

            # PoE2 stun mechanics
            light_stun_threshold = total_pool * 0.15  # 15% of pool
            heavy_stun_meter = 100  # Fills to 100%
            primed_threshold = 50  # 50% meter = primed

            response = f"""# Stun Vulnerability Analysis

## Your Defense Pool
- Life: {life:,.0f}
- Energy Shield: {es:,.0f}
- **Total Pool:** {total_pool:,.0f}

## Stun Thresholds (PoE2)

### Light Stun (Chance-based)
- **Threshold:** {light_stun_threshold:,.0f} damage (15% of pool)
- Causes brief interrupt and 15% action speed reduction

### Heavy Stun (Buildup)
- **Meter fills to:** {heavy_stun_meter}%
- At {primed_threshold}%-99%: **PRIMED** state (vulnerable to Crushing Blow)
- At 100%: **STUNNED** for 3 seconds

### Crushing Blow
- Occurs when: Primed + Light Stun would trigger
- Effect: Instant stun regardless of threshold

## Assessment
"""

            if total_pool < 3000:
                response += "🔴 **Very Vulnerable** - Low health pool makes you easy to stun\n"
                response += "  → Increase Life and/or Energy Shield\n"
                response += "  → Consider stun avoidance/recovery gear\n"
            elif total_pool < 6000:
                response += "🟡 **Moderate Risk** - Average stun resistance\n"
                response += "  → Watch for hard-hitting enemies\n"
                response += "  → Stun recovery speed helps\n"
            else:
                response += (
                    "🟢 **Good Resistance** - Large health pool provides natural stun defense\n"
                )
                response += "  → Harder to fill Heavy Stun meter\n"
                response += "  → Light Stun threshold is high\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Stun analysis failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Stun analysis failed: {str(e)}")]

    async def _handle_optimize_metrics(self, args: dict) -> List[types.TextContent]:
        """Handle comprehensive build metrics optimization"""
        try:
            focus = args.get("focus", "balanced")  # "offense", "defense", "balanced"

            # Support two modes: fetch from API or use provided data
            if "account" in args and "character" in args:
                # Mode 1: Fetch character from API
                account = args["account"]
                character = args["character"]

                character_data = await self.char_fetcher.get_character(
                    account_name=account,
                    character_name=character,
                    league=args.get("league", "Standard"),
                )

                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Could not fetch character '{character}' for account '{account}'. Check if profile is public.",
                        )
                    ]
            else:
                # Mode 2: Use provided character_data (for testing)
                character_data = args.get("character_data", {})
                if not character_data:
                    return [
                        types.TextContent(
                            type="text",
                            text="Either provide 'account' and 'character' to fetch from API, or provide 'character_data' for testing.",
                        )
                    ]

            # Run all analysis systems
            response = "# Comprehensive Build Optimization\n\n"
            response += f"**Focus:** {focus.title()}\n\n"

            # 1. Weakness Detection
            if self.weakness_detector:
                response += "## ⚠️ Critical Weaknesses\n\n"
                weakness_result = await self._handle_detect_weaknesses(
                    {"character_data": character_data}
                )
                if weakness_result and weakness_result[0].text:
                    # Extract just the weaknesses section
                    weakness_text = weakness_result[0].text
                    if "# Character Weaknesses" in weakness_text:
                        weakness_text = weakness_text.split("# Character Weaknesses", 1)[1]
                    response += weakness_text + "\n\n"

            # 2. EHP Analysis
            if self.ehp_calculator:
                response += "## 🛡️ Defensive Analysis\n\n"
                ehp_result = await self._handle_calculate_ehp({"character_data": character_data})
                if ehp_result and ehp_result[0].text:
                    ehp_text = ehp_result[0].text
                    if "# Effective Health Pool Analysis" in ehp_text:
                        ehp_text = ehp_text.split("# Effective Health Pool Analysis", 1)[1]
                    response += ehp_text + "\n\n"

            # 3. Spirit Optimization
            if self.spirit_calculator and "spirit" in character_data:
                response += "## ✨ Spirit Optimization\n\n"
                spirit_result = await self._handle_analyze_spirit(
                    {"character_data": character_data}
                )
                if spirit_result and spirit_result[0].text:
                    spirit_text = spirit_result[0].text
                    if "# Spirit Usage Analysis" in spirit_text:
                        spirit_text = spirit_text.split("# Spirit Usage Analysis", 1)[1]
                    response += spirit_text + "\n\n"

            # 4. Stun Vulnerability
            if "life" in character_data and "energy_shield" in character_data:
                response += "## 💫 Stun Vulnerability\n\n"
                stun_result = await self._handle_analyze_stun({"character_data": character_data})
                if stun_result and stun_result[0].text:
                    stun_text = stun_result[0].text
                    if "# Stun Vulnerability Analysis" in stun_text:
                        stun_text = stun_text.split("# Stun Vulnerability Analysis", 1)[1]
                    response += stun_text + "\n\n"

            # 5. Focus-Specific Recommendations
            response += f"## 🎯 {focus.title()} Recommendations\n\n"

            if focus == "offense":
                response += "**Priority:** Maximize damage output\n\n"
                response += "1. **Weapon Upgrade** - Highest priority for DPS\n"
                response += "2. **Increase Critical Strike** - Both chance and multiplier\n"
                response += "3. **Add Penetration** - Elemental or physical based on build\n"
                response += "4. **Damage Auras** - Use free Spirit for Hatred/Wrath/Anger\n"
                response += "5. **More Multipliers** - Support gems and passive nodes\n"
            elif focus == "defense":
                response += "**Priority:** Maximize survivability\n\n"
                response += "1. **Cap Resistances** - CRITICAL: Get to 75% fire/cold/lightning\n"
                response += "2. **Increase Life/ES Pool** - Aim for 6,000+ combined\n"
                response += "3. **Add Defense Layers** - Armor, Evasion, or Block\n"
                response += "4. **Defensive Auras** - Grace, Determination, or Discipline\n"
                response += "5. **Stun Immunity** - Unwavering Stance or high stun threshold\n"
            else:  # balanced
                response += "**Priority:** Balance offense and defense\n\n"
                response += "1. **Fix Critical Weaknesses** - Negative resistances first!\n"
                response += "2. **Baseline Defense** - 5k+ EHP, capped res\n"
                response += "3. **Damage Scaling** - Focus on biggest multipliers\n"
                response += "4. **Spirit Efficiency** - Balanced aura setup\n"
                response += "5. **Incremental Upgrades** - Prioritize cost-effective improvements\n"

            response += "\n---\n\n"
            response += "*This is a comprehensive analysis combining all calculator systems.*\n"
            response += "*For detailed breakdowns, use the individual analysis tools.*\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Optimization analysis failed: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Optimization analysis failed: {str(e)}")]

    async def _handle_health_check(self, args: dict) -> List[types.TextContent]:
        """Handle MCP server health check"""
        try:
            verbose = args.get("verbose", False)
            issues = []
            warnings = []
            successes = []

            response = "# MCP Server Health Check\n\n"

            # Check 1: Calculator Initialization
            response += "## Calculator Systems\n\n"
            calculators = {
                "Weakness Detector": self.weakness_detector,
                "Gear Evaluator": self.gear_evaluator,
                "EHP Calculator": self.ehp_calculator,
                "Spirit Calculator": self.spirit_calculator,
                "Damage Calculator": self.damage_calculator,
            }

            for name, calc in calculators.items():
                if calc is not None:
                    response += f"✓ {name}: Initialized\n"
                    successes.append(f"{name} operational")
                else:
                    response += f"✗ {name}: NOT initialized\n"
                    issues.append(f"{name} not initialized")

            for library in outdated():
                response += (
                    f"⚠ Library too old: {library}. Update it with: "
                    f'"{sys.executable}" -m pip install -r "{REQUIREMENTS}"\n'
                )
                warnings.append(f"Library too old: {library}")

            # Check 2: the game data every lookup tool reads
            response += "\n## Game Data\n\n"
            try:
                from src.data.game_data import check_datasets
            except ImportError:
                from data.game_data import check_datasets  # direct-exec fallback

            datasets = await asyncio.to_thread(check_datasets)
            for name, (count, problem) in datasets.items():
                if problem:
                    response += f"✗ {name}: {problem}\n"
                    issues.append(f"Game data: {name} {problem}")
                else:
                    response += f"✓ {name}: {count:,}\n"
                    successes.append(f"{name} loaded")

            newer = await asyncio.to_thread(self._game_is_newer_note)
            if newer:
                response += f"⚠ {newer}.\n"
                warnings.append(f"{newer}. Run `check_for_updates` to see if newer data is out")

            # Check 3: database and cache (both only store results; no game data)
            response += "\n## Storage\n\n"
            if self.db_manager:
                try:
                    from sqlalchemy import text

                    async with self.db_manager.async_session() as session:
                        await session.execute(text("SELECT 1"))
                    response += "✓ Database connected\n"
                    successes.append("Database connected")
                except Exception as e:
                    response += f"✗ Database error: {str(e)}\n"
                    issues.append(f"Database error: {e}")
            else:
                response += "✗ Database manager NOT initialized\n"
                issues.append("Database manager not initialized")

            cache_stats = await self.cache_manager.get_statistics() if self.cache_manager else {}
            if "l3_sqlite_items" in cache_stats:
                response += f"✓ Cache: {cache_stats['l3_sqlite_items']} saved item(s)\n"
                successes.append("Cache open")
            else:
                response += "⚠ Cache on disk is not open (online lookups will be slower)\n"
                warnings.append("Cache on disk is not open")

            if CACHE_DIR.parent != DATA_DIR.parent:
                response += f"ℹ The install folder is write-protected; using {CACHE_DIR.parent}\n"

            for name, problem in SETTING_PROBLEMS.items():
                response += f"⚠ Setting {name} is ignored, using the default: {problem}\n"
                warnings.append(f"Setting {name} ignored; correct it in .env or the environment")

            # Check 4: Character Fetcher
            response += "\n## Character Fetcher Status\n\n"
            if self.char_fetcher:
                response += "✓ Character fetcher initialized\n"
                successes.append("Character fetcher operational")

                if self._poe_ninja_removed():
                    response += (
                        "ℹ Looking up characters by name is off: poe.ninja no longer allows "
                        "it. Use `import_pob` with a PoB code.\n"
                    )
            else:
                response += "✗ Character fetcher NOT initialized\n"
                issues.append("Character fetcher not initialized")

            # Summary
            response += "\n## Summary\n\n"
            response += f"- **Successes:** {len(successes)}\n"
            response += f"- **Warnings:** {len(warnings)}\n"
            response += f"- **Critical Issues:** {len(issues)}\n\n"

            if len(issues) == 0 and len(warnings) == 0:
                response += "🟢 **STATUS: ALL SYSTEMS OPERATIONAL**\n"
            elif len(issues) == 0:
                response += "🟡 **STATUS: OPERATIONAL WITH WARNINGS**\n"
                response += "\nWarnings:\n"
                for warning in warnings:
                    response += f"- {warning}\n"
            else:
                response += "🔴 **STATUS: CRITICAL ISSUES DETECTED**\n"
                response += "\nCritical Issues:\n"
                for issue in issues:
                    response += f"- {issue}\n"

                response += "\n### Recommended Actions:\n"
                if "Game data" in str(issues):
                    response += (
                        "- Run `check_for_updates` with `apply=true` to download the game data, "
                        "or `git pull` in a git checkout\n"
                    )
                if "Database" in str(issues):
                    response += "- Check that the `data/` folder can be written to\n"
                if "not initialized" in str(issues):
                    response += "- Restart the MCP server; the log shows what failed to start\n"

            # Verbose diagnostics
            if verbose:
                response += "\n## Detailed Diagnostics\n\n"
                response += f"- Python version: {sys.version.split()[0]}\n"
                response += f"- MCP server class: {self.__class__.__name__}\n"
                response += f"- Settings module loaded: {bool(settings)}\n"
                response += f"- Debug logging: {settings.DEBUG if hasattr(settings, 'DEBUG') else 'Unknown'}\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Health check failed: {e}", exc_info=True)
            import traceback

            return [
                types.TextContent(
                    type="text",
                    text=f"Health check failed with error: {str(e)}\n\nTraceback:\n{traceback.format_exc()}",
                )
            ]

    @staticmethod
    def _game_is_newer_note() -> Optional[str]:
        """Sentence saying the installed game is newer than our data, else None."""
        try:
            from .data.installed_game import note_if_game_is_newer
        except ImportError:
            from src.data.installed_game import note_if_game_is_newer
        return note_if_game_is_newer()

    async def _handle_check_tree_freshness(self, args: dict) -> List[types.TextContent]:
        """Self-diagnostic: compare local data/game/version.json against poe.ninja's current PassiveTree tag.

        Strict change-detection only — fetches /poe2/api/data/index-state for the
        PassiveTree version tag, compares to our local patch_version, reports
        current/behind/ahead/unable. Does NOT download or modify any data; pure
        diagnostic so users know whether they need to `git pull` for fresher
        data/game/ datasets.

        Per the project data policy in CLAUDE.md, poe.ninja is allowed for
        character/change-detection ONLY, not game-data sourcing. This tool is
        the canonical change-detection use case.
        """
        try:
            verbose = args.get("verbose", False)
            response = "# Game Data Freshness Check\n\n"

            # 1. Read local data/game/version.json (canonical) — falls back to
            #    legacy data/version.json (from data_distributor) if newer file
            #    isn't present
            game_version_file = DATA_DIR / "game" / "version.json"
            legacy_version_file = DATA_DIR / "version.json"
            local_version = None
            local_source = None
            if game_version_file.exists():
                try:
                    local_version = json.loads(game_version_file.read_text(encoding="utf-8"))
                    local_source = str(game_version_file.relative_to(DATA_DIR.parent))
                except Exception as e:
                    response += f":warning: Failed to parse {game_version_file}: {e}\n\n"
            elif legacy_version_file.exists():
                try:
                    local_version = json.loads(legacy_version_file.read_text(encoding="utf-8"))
                    local_source = str(legacy_version_file.relative_to(DATA_DIR.parent))
                except Exception as e:
                    response += f":warning: Failed to parse {legacy_version_file}: {e}\n\n"

            local_patch = (local_version or {}).get("patch_version", "(unknown)")
            local_rev = (local_version or {}).get("released_as") or (local_version or {}).get(
                "data_revision", "(unknown)"
            )

            response += f"## Local\n\n"
            response += f"- **Source:** `{local_source or '(no version manifest found)'}`\n"
            response += f"- **Patch:** `{local_patch}`\n"
            response += f"- **Revision:** `{local_rev}`\n"
            if local_version:
                ds = local_version.get("datasets") or {}
                if ds:
                    response += f"- **Datasets:** {', '.join(ds.keys())}\n"
            response += "\n"

            # 2. Probe poe.ninja for the live PassiveTree tag. 1.0: the tag lives
            #    in /data/snapshot-versions?league=<current build league>
            #    (index-state lost snapshotVersions); LadderClient also tries
            #    the legacy index-state shape.
            response += "## Live (poe.ninja snapshot-versions)\n\n"
            live_passive_tree = None
            live_league_name = None
            live_league_slug = None
            idx = None
            try:
                try:
                    from .api.poe_ninja_ladder import LadderClient
                except ImportError:
                    from src.api.poe_ninja_ladder import LadderClient

                ladder = LadderClient()
                try:
                    live = await ladder.get_passive_tree_tag()
                    idx = ladder._index_state
                finally:
                    await ladder.close()
                if live:
                    live_passive_tree = live["tag"]
                    live_league_name = live.get("league")
                    live_league_slug = live.get("slug")
                else:
                    # Fall back to the local tree's own version so the report
                    # still says what we have, and why it can't be compared.
                    tree_meta_file = DATA_DIR / "game" / "passive_tree" / "metadata.json"
                    local_tree = None
                    if tree_meta_file.exists():
                        try:
                            local_tree = json.loads(tree_meta_file.read_text(encoding="utf-8")).get(
                                "patch_version"
                            )
                        except Exception:
                            local_tree = None
                    response += (
                        ":warning: poe.ninja currently exposes no PassiveTree tag (no builds "
                        "snapshot for the current league yet).\n"
                    )
                    if local_tree:
                        response += (
                            f"- **Local passive tree:** `{local_tree}` "
                            f"(`data/game/passive_tree/metadata.json`)\n"
                        )
                    response += "\n"
            except Exception as e:
                response += f":warning: Could not reach poe.ninja: {type(e).__name__}: {e}\n\n"
                response += "(Are you offline? Is poe.ninja down? Check connectivity.)\n\n"

            if live_passive_tree:
                response += (
                    f"- **Current league:** {live_league_name} (slug: `{live_league_slug}`)\n"
                )
                response += f"- **PassiveTree tag:** `{live_passive_tree}`\n\n"

            # 3. Verdict. The installed game comes first: the tree tag stays the
            #    same over small patches (1.0.1 kept "PassiveTree-1.0").
            response += "## Verdict\n\n"
            newer = await asyncio.to_thread(self._game_is_newer_note)
            if not local_version:
                response += ":x: **Cannot verify** — no local version manifest found at `data/game/version.json` or `data/version.json`.\n\n"
                response += "Fix: pull the latest from main (`git pull`) or run `python -m src.data.data_distributor` to fetch the data bundle from GitHub Releases.\n"
            elif newer:
                response += f":warning: **Behind your game.** {newer}.\n\n"
                response += "Fix: run `check_for_updates`; it says whether newer data has been published and how to get it.\n"
            elif not live_passive_tree:
                response += ":grey_question: **Cannot fully verify** — local patch `{local_patch}` is loaded, but the live PassiveTree tag from poe.ninja couldn't be fetched. Local data may or may not be current; try again later.\n".format(
                    local_patch=local_patch
                )
            else:
                # Normalize: live is "PassiveTree-<patch>" → "<patch>"; local is "<patch>" (e.g. "1.0")
                live_normalized = live_passive_tree.replace("PassiveTree-", "")
                if str(local_patch) == live_normalized:
                    response += f":white_check_mark: **Current.** Your local data ({local_source}) matches the live patch (`{live_passive_tree}`).\n"
                else:
                    # Determine if behind or ahead based on simple float compare
                    try:
                        # Compare number by number: 1.10 comes after 1.9.
                        local_f = [int(n) for n in str(local_patch).split(".")]
                        live_f = [int(n) for n in live_normalized.split(".")]
                        if local_f < live_f:
                            response += f":warning: **Behind by patch.** Local is `{local_patch}`, live is `{live_normalized}`.\n\n"
                            response += "Fix: run `check_for_updates`; it says whether newer data has been published and how to get it.\n"
                        else:
                            response += f":grey_question: **Ahead of live?** Local is `{local_patch}`, live is `{live_normalized}`. This is unusual — possibly local extraction of an unreleased patch.\n"
                    except ValueError:
                        response += f":grey_question: **Version mismatch (non-numeric).** Local: `{local_patch}`. Live: `{live_normalized}`. Manual inspection needed.\n"

            # 4. Verbose mode: dump poe.ninja's build-league list
            if verbose and idx:
                try:
                    leagues = (idx or {}).get("buildLeagues", [])
                    response += "\n## Verbose: poe.ninja build leagues\n\n"
                    response += "| Name | Slug | Indexed |\n|---|---|---|\n"
                    for lg in leagues[:20]:
                        response += f"| {lg.get('name', '?')} | `{lg.get('url', '?')}` | {lg.get('indexed', '-')} |\n"
                    if len(leagues) > 20:
                        response += f"\n*(+{len(leagues) - 20} more leagues)*\n"
                except Exception:
                    pass

            return [types.TextContent(type="text", text=response)]
        except Exception as e:
            logger.error(f"check_tree_freshness failed: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text", text=f"check_tree_freshness encountered an error: {str(e)}"
                )
            ]

    async def _handle_check_for_updates(self, args: dict) -> List[types.TextContent]:
        """Report (and optionally apply, with consent) pending data/code updates.

        Default is report-only. ``apply=true`` is the user's explicit consent to
        apply updates right now. See src/data/update_manager.py for the model.
        """
        try:
            apply = bool(args.get("apply", False))
            layer = args.get("layer", "all")
            try:
                from src.data import update_manager as um
            except ImportError:
                from data import update_manager as um  # direct-exec fallback

            # Network + git calls are blocking; keep the event loop responsive.
            status = await asyncio.to_thread(um.get_update_status, True)

            damaged = await asyncio.to_thread(self.data_health.problems)

            response = "# Update Check\n\n"
            if damaged:
                response += "**Damaged game data:**\n"
                response += "".join(f"- `data/{n}` {why}\n" for n, why in damaged.items())
                if apply and layer in ("all", "data"):
                    fix = await asyncio.to_thread(um.repair_damaged_data, list(damaged))
                    response += f"\nRepair: {'OK' if fix['ok'] else 'FAILED'} — {fix['message']}\n"
                    if fix["ok"]:
                        response += "*Restart the MCP server to load the repaired files.*\n"
                elif status["code"]["install_kind"] == "git":
                    response += "\nRe-run with `apply=true` to repair them.\n"
                else:
                    response += "\nReinstall the server to repair them.\n"
                response += "\n"
            available = "yes" if status["update_available"] else "no"
            if not status["update_available"] and not status["checked"]:
                available = "unknown"
            response += f"**Update available:** {available}\n"
            response += f"**Recommended:** {status['recommended_action']}\n\n"

            d = status["data"]
            response += "## Game Data\n\n"
            response += f"- Local bundle: `{d['local_tag'] or '(none — bootstrap)'}`\n"
            response += f"- Latest release: `{d['latest_tag'] or '(unknown)'}`\n"
            response += f"- Consent policy: `{d['consent_mode']}`\n"
            response += f"- Status: {d['reason']}\n\n"

            c = status["code"]
            response += "## Server Code\n\n"
            response += f"- Install kind: `{c['install_kind']}`\n"
            response += f"- Current: `{c['current'] or '(unknown)'}`\n"
            response += f"- Latest: `{c['latest'] or '(unknown)'}`\n"
            response += f"- Self-applicable: {'yes' if c['can_self_apply'] else 'no'}\n"
            response += f"- Status: {c['reason']}\n\n"

            do_data = layer in ("all", "data")
            do_code = layer in ("all", "code")
            pending = (do_data and d["update_available"]) or (do_code and c["update_available"])
            if apply and pending:
                response += "## Applying (consent granted via apply=true)\n\n"
                results = await asyncio.to_thread(um.apply_updates, True, do_data, do_code)
                if results.get("data") is not None:
                    r = results["data"]
                    response += f"- Data: {'OK' if r['ok'] else 'FAILED'} — {r['message']}\n"
                if results.get("code") is not None:
                    r = results["code"]
                    response += f"- Code: {'OK' if r['ok'] else 'FAILED'} — {r['message']}\n"
                if c["install_kind"] == "packaged" and c["update_available"]:
                    response += (
                        "\n> Note: a running packaged (.mcpb) install can't replace its own "
                        "code. Reinstall the newer `.mcpb` in Claude Desktop to update code.\n"
                    )
                applied = [
                    r["message"] for r in (results["data"], results["code"]) if r and r["ok"]
                ]
                if any(m.startswith(("updated to", "fast-forwarded")) for m in applied):
                    response += "\n*Restart the MCP server to load the update.*\n"
            elif apply:
                response += f"_Nothing to apply for `{layer}`._\n"
            elif status["update_available"]:
                response += "_Report only. Re-run with `apply=true` to apply with your consent._\n"

            return [types.TextContent(type="text", text=response)]
        except Exception as e:
            logger.error(f"check_for_updates failed: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text", text=f"check_for_updates encountered an error: {str(e)}"
                )
            ]

    async def _handle_clear_cache(self, args: dict) -> List[types.TextContent]:
        """Clear all caches (in-memory, SQLite, Redis)"""
        try:
            response = "# Cache Clear Operation\n\n"
            # Every part of the server shares this one cache manager.
            if not self.cache_manager:
                response += "✗ The cache is not running, so there was nothing to clear.\n"
                return [types.TextContent(type="text", text=response)]

            before = await self.cache_manager.get_statistics()
            problems = await self.cache_manager.clear()
            after = await self.cache_manager.get_statistics()

            response += f"✓ Memory: {before['l1_memory_items']} item(s) removed\n"
            if "l3_sqlite_items" in before and not after.get("l3_sqlite_items"):
                response += f"✓ Disk: {before['l3_sqlite_items']} item(s) removed\n"
            for problem in problems:
                response += f"✗ Not cleared — {problem}\n"

            response += (
                "\nThis removes saved replies from online services; they are fetched again when "
                "needed. Game data is not affected: use `check_for_updates` for that.\n"
            )
            logger.info(f"Cache cleared, {len(problems)} problem(s)")

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Cache clear failed: {e}", exc_info=True)
            import traceback

            return [
                types.TextContent(
                    type="text",
                    text=f"Cache clear failed with error: {str(e)}\n\nTraceback:\n{traceback.format_exc()}",
                )
            ]

    async def _handle_report_error(self, args: dict) -> List[types.TextContent]:
        """Package recent handler errors into a redacted, user-submittable report.

        Sends nothing. Writes a local report file and returns prefilled email +
        GitHub-issue links so the user chooses whether and where to submit. A
        GitHub account is not required — email and the local file work without one.
        """
        try:
            import os
            from datetime import datetime

            note = (args.get("note") or "").strip()
            limit = args.get("limit")
            clear_after = bool(args.get("clear_after", False))

            errors = self._error_recorder.recent(limit if isinstance(limit, int) else None)

            if not errors and not note:
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            "No tool errors have been captured this session, and no "
                            "note was provided — nothing to report. If you want to "
                            "describe a problem anyway, call `report_error` again with "
                            "a `note`."
                        ),
                    )
                ]

            # Best-effort data version for context (never fatal).
            data_version = None
            try:
                version_file = DATA_DIR / "game" / "version.json"
                if not version_file.exists():
                    version_file = DATA_DIR / "version.json"
                if version_file.exists():
                    manifest = json.loads(version_file.read_text(encoding="utf-8"))
                    data_version = manifest.get("released_as") or manifest.get("release_tag")
            except Exception:
                data_version = None

            report = build_report(
                errors,
                note=note,
                extra_env={"data_version": data_version} if data_version else None,
            )

            # Local-file floor: works with no account, no network, no client mail app.
            # Destination is overridable (POE2_MCP_REPORT_DIR) for users who want
            # reports elsewhere; defaults to the repo's logs/ dir.
            saved_path = None
            try:
                reports_dir = Path(
                    os.environ.get(
                        "POE2_MCP_REPORT_DIR",
                        str(LOGS_DIR),
                    )
                )
                reports_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                saved = reports_dir / f"error_report_{stamp}.json"
                saved.write_text(json.dumps(report, indent=2), encoding="utf-8")
                saved_path = str(saved)
            except Exception as e:
                logger.warning(f"Could not write error report file: {e}")

            email_link = mailto_link(report)
            github_link = github_issue_link(report)

            lines = [
                "# Error Report Ready",
                "",
                f"Captured **{report['error_count']}** recent tool error(s). "
                "Nothing has been sent — you choose whether and where to submit. "
                "The report contains only error messages, tool names, and argument "
                "**key names** (never argument values).",
                "",
                "**Ways to submit (pick one — a GitHub account is NOT required):**",
                "",
            ]
            if saved_path:
                lines.append(f"1. **Saved locally:** `{saved_path}` — attach or paste it anywhere.")
            else:
                lines.append("1. **Local save failed** — copy the report block below instead.")
            lines.append(f"2. **Email:** [send to {REPORT_EMAIL}]({email_link})")
            lines.append(
                f"3. **GitHub issue** (needs an account): [open prefilled issue]({github_link})"
            )
            lines.append("")
            lines.append("---")
            lines.append("Report contents (redacted):")
            lines.append("")
            lines.append("```")
            lines.append(report_to_text(report, markdown=False))
            lines.append("```")

            if clear_after:
                self._error_recorder.clear()
                lines.append("")
                lines.append("_Captured-error buffer cleared._")

            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"report_error failed: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # NEW ENHANCEMENT FEATURE HANDLERS

    async def _handle_find_best_supports(self, args: dict) -> List[types.TextContent]:
        """Best five supports for one skill, from the 1.0 support gem data."""
        try:
            from .calculator.v2_skill_db import DEFAULT_GEM_LEVEL, resolve_skill, why_no_hit
            from .optimizer.build_ranker import assumptions, optimize_skill
        except ImportError:
            from src.calculator.v2_skill_db import DEFAULT_GEM_LEVEL, resolve_skill, why_no_hit
            from src.optimizer.build_ranker import assumptions, optimize_skill

        name = args.get("skill_name") or args.get("spell_name")
        if not name:
            return [types.TextContent(type="text", text="Error: skill_name is required")]
        level, gem_level = _levels_for(args, DEFAULT_GEM_LEVEL)
        resist = _parse_resistances(args.get("enemy_resistance"))
        spec = resolve_skill(name, gem_level)
        if spec is None:
            return [
                types.TextContent(
                    type="text",
                    text=why_no_hit(name)
                    or (
                        f"Could not resolve '{name}' as a 1.0 hit skill (spell or attack "
                        "with a modelled weapon). Check the name with list_all_spells."
                    ),
                )
            ]
        result = await asyncio.to_thread(optimize_skill, spec, resist=resist, character_level=level)
        if result is None:
            return [
                types.TextContent(type="text", text=f"No modelled weapon or hit found for {name}.")
            ]
        payload = result.to_dict()
        payload["assumptions"] = assumptions(gem_level, level)[:5]
        return [types.TextContent(type="text", text=json.dumps(payload, indent=2))]

    async def _handle_rank_damage_builds(self, args: dict) -> List[types.TextContent]:
        """Top level 80 builds across spells and attacks (supports, weapon, ascendancy)."""
        try:
            from .calculator.v2_skill_db import DEFAULT_GEM_LEVEL
            from .optimizer.build_ranker import rank_builds
        except ImportError:
            from src.calculator.v2_skill_db import DEFAULT_GEM_LEVEL
            from src.optimizer.build_ranker import rank_builds

        top_n = max(1, min(int(args.get("top_n") or 5), 20))
        kinds = tuple(
            k for k in (args.get("kinds") or ["spell", "attack"]) if k in ("spell", "attack")
        )
        skills = args.get("skills") or None
        if isinstance(skills, str):  # one name instead of a list
            skills = [skills]
        level, gem_level = _levels_for(args, DEFAULT_GEM_LEVEL)
        resist = _parse_resistances(args.get("enemy_resistance"))
        result = await asyncio.to_thread(
            rank_builds,
            top_n=top_n,
            kinds=kinds or ("spell", "attack"),
            enemy_resistance=resist,
            gem_level=gem_level,
            skills=skills,
            character_level=level,
        )
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    async def _handle_explain_mechanic(self, args: dict) -> List[types.TextContent]:
        """Explain a PoE2 game mechanic — canonical game text first, fallback to legacy.

        Tier 1 (PRIMARY): data/game/stat_descriptions/ — game-shipped .csd text,
        16,533 entries, source-tagged for provenance. find_stat_description() for
        exact stat_id match, search_stat_descriptions() for substring recovery.

        Tier 2 (FALLBACK): src/knowledge/poe2_mechanics.py — hand-authored
        summaries (community interpretation of wiki sources). Useful for
        high-level concepts like "ignite" / "rage" that aren't single stat_ids.
        Responses from this tier are clearly labeled as such so the caller knows
        the provenance.

        Closes HivemindOverlord's 2026-05-31 feedback re: explain_mechanic
        returning hand-authored interpretation dressed up as authoritative data.
        """
        # Local import to avoid circulars during module load + to keep the
        # handler's dependency on data helpers explicit
        from src.data.game_data import (
            find_per_skill_stat_description,
            find_stat_description,
            search_per_skill_stat_descriptions,
            search_stat_descriptions,
        )

        try:
            raw_query = (args.get("mechanic_name") or "").strip()
            mechanic_name = raw_query.lower()

            # ---- No query: overview + sample suggestions from both tiers ----
            if not mechanic_name:
                response = "# PoE2 Mechanic / Stat Description Lookup\n\n"
                response += (
                    "Call this tool with `mechanic_name` set to either:\n"
                    "- A mechanic name: `freeze`, `ignite`, `stun`, `critical strike`\n"
                    "- A stat_id: `support_ignite_proliferation_radius`, "
                    "`base_chance_to_ignite_%`\n"
                    "- A substring to search: `proliferation`, `spread`, `regeneration`\n\n"
                )
                response += "## Tier 1 — canonical game text\n"
                response += (
                    "16,533 root-level + 1,240 per-skill stat descriptions "
                    "extracted from .csd files. Lookup is exact-match on stat_id "
                    "(consulted across both sources), with substring fuzzy match "
                    "as fallback (returns 'did you mean' suggestions).\n\n"
                )
                response += "## Tier 2 — hand-authored summaries\n"
                response += (
                    "High-level mechanic explanations (ignite/freeze/rage/etc.) "
                    "with formulas and common-questions. Returned when no exact "
                    "stat_id matches.\n\n"
                )
                response += "**Data source**: data/game/stat_descriptions/ + src/knowledge/poe2_mechanics.py\n"
                return [types.TextContent(type="text", text=response)]

            debug_log(f"Explaining mechanic: {mechanic_name}")

            # ---- Cluster-dump mode (#159 field feedback): everything related
            #      to the query in ONE call — stat_ids + granting sources ----
            if args.get("cluster"):
                return await self._handle_mechanic_cluster_dump(raw_query)

            # ---- Tier 1a: exact stat_id match in the canonical dataset ----
            exact = find_stat_description(raw_query)
            if exact:
                response = self._format_stat_description_response(exact, raw_query)
                logger.info(f"Explained via Tier 1 exact: {raw_query}")
                return [types.TextContent(type="text", text=response)]

            # ---- Tier 1a-bis: exact match in per-skill stat descriptions ----
            # Some stat_ids only exist in the specific_skill_stat_descriptions/
            # subtree (e.g. skill-specific damage tags). Consult the per-skill
            # bundle before falling through to the hand-authored Tier 2 so we
            # preserve "canonical game text" provenance whenever possible.
            per_skill_exact = find_per_skill_stat_description(raw_query)
            if per_skill_exact:
                # Same formatter as Tier 1a — the record shape is identical
                # except `source_skill` replaces `source_file`. The formatter
                # picks up source_csd which is set on both paths, and we tag
                # the skill key for added provenance.
                response = self._format_stat_description_response(per_skill_exact, raw_query)
                if per_skill_exact.get("source_skill"):
                    response = response.replace(
                        "Canonical game-shipped text",
                        f"Canonical game-shipped text (per-skill bundle, "
                        f"skill: `{per_skill_exact['source_skill']}`)",
                    )
                logger.info(f"Explained via Tier 1a-bis (per-skill): {raw_query}")
                return [types.TextContent(type="text", text=response)]

            # ---- Tier 2: legacy hand-authored mechanics (high-level concepts) ----
            # Try this BEFORE Tier 1b (substring search) because for queries like
            # "ignite" or "freeze" the legacy entry gives a fuller answer than
            # the dozens of stat_id substring matches would.
            # Defensive: mechanics_kb may not be initialized (lazy / failed
            # init / smoke-test path) — treat as "no Tier 2 available" and
            # fall through to Tier 1b substring search.
            # ---- Tier 0: the in-game keyword definition (keywordpopups.datc64).
            #      GGG's own text for a term ("Runic Ward", "Dual Wielding").
            #      Shown first; the hand-authored entry, if any, follows it. ----
            keyword_block = ""
            try:
                keywords = get_keyword_definitions()
                keyword = keywords.find(raw_query)
                if keyword:
                    keyword_block = keywords.format(keyword) + "\n"
            except Exception as e:  # never let Tier 0 break the lookup
                logger.debug(f"Keyword definition lookup failed: {e}")

            mechanic = None
            qa_answer = None
            mentioned_in: List[str] = []
            if self.mechanics_kb is not None:
                # Name / one-line-summary hits only. Body-text hits used to be
                # returned as the answer ("pin" -> Projectiles, "totem" ->
                # Taunt); they now fall through to the canonical tiers below
                # and are listed as "mentioned in" pointers instead.
                mechanic = self.mechanics_kb.find_mechanic(mechanic_name)
                if not mechanic:
                    qa_answer = self.mechanics_kb.answer_question(mechanic_name)
                if not mechanic and not qa_answer:
                    mentioned_in = self.mechanics_kb.mentioned_in(mechanic_name)
            if qa_answer:
                # Wrap with provenance disclaimer
                response = keyword_block + (
                    "> **Source**: hand-authored summary in "
                    "`src/knowledge/poe2_mechanics.py` — community "
                    "interpretation of wiki sources, not extracted game text. "
                    "Cross-reference against the in-game tooltip for "
                    "balance-sensitive numbers.\n\n"
                )
                response += qa_answer
                return [types.TextContent(type="text", text=response)]

            if mechanic:
                response = keyword_block
                if keyword_block:
                    response += "## Hand-authored summary\n\n"
                response += (
                    "> **Source**: hand-authored summary in "
                    "`src/knowledge/poe2_mechanics.py` — community "
                    "interpretation of wiki sources, not extracted game text. "
                    "Cross-reference against the in-game tooltip for "
                    "balance-sensitive numbers.\n\n"
                )
                response += self.mechanics_kb.format_mechanic_explanation(mechanic)

                try:
                    official_strings = await self.mechanics_kb.get_official_terminology(
                        mechanic.name
                    )
                    if official_strings:
                        official_text = self.mechanics_kb.enhance_explanation_with_official_text(
                            mechanic, official_strings
                        )
                        response += official_text
                except Exception as e:
                    logger.debug(f"Could not fetch official terminology: {e}")

                # If the query also matches stat_ids in Tier 1, surface them as
                # cross-refs so users can see the canonical entries
                t1_hits = search_stat_descriptions(raw_query, limit=5)
                if t1_hits:
                    response += "\n\n## Related canonical stat descriptions (Tier 1)\n"
                    for h in t1_hits:
                        response += f"- `{h['primary_stat_id']}` ({h['source_csd']})\n"
                    response += (
                        "\nQuery any of these stat_ids directly for the exact "
                        "game-shipped text.\n"
                    )

                logger.info(f"Explained via Tier 2: {mechanic_name}")
                return [types.TextContent(type="text", text=response)]

            # ---- Tier 0 alone: a game term with no hand-authored entry ("totem",
            #      "quality", "pinned"). The definition beats a stat_id dump. ----
            if keyword_block:
                response = keyword_block
                t1_hits = search_stat_descriptions(raw_query, limit=5)
                if t1_hits:
                    response += "## Related canonical stat descriptions\n"
                    for h in t1_hits:
                        response += f"- `{h['primary_stat_id']}` ({h['source_csd']})\n"
                    response += (
                        "\nQuery any of these stat_ids directly for the exact "
                        "game-shipped text.\n"
                    )
                response += self._mentioned_in_note(raw_query, mentioned_in)
                logger.info(f"Explained via Tier 0 keyword definition: {raw_query}")
                return [types.TextContent(type="text", text=response)]

            # ---- Full question ("how does armour work"): answer the game
            #      terms in it. No term matches a whole sentence, so without
            #      this it fell through to a ranking of unrelated stats. ----
            answer = await self._answer_mechanic_question(raw_query)
            if answer:
                return [types.TextContent(type="text", text=answer)]

            # ---- "life regen" is "life regeneration" to the game. ----
            spelled = spell_out(raw_query)
            if spelled.lower() != mechanic_name and self._is_game_term(spelled):
                return await self._handle_explain_mechanic({**args, "mechanic_name": spelled})

            # ---- "cold penetration" has no entry, "penetration" has: explain the
            #      terms it is made of above the list of stats. ----
            terms = self._explain_terms_in(spelled)

            # ---- Tier 1b: substring search across the canonical dataset ----
            # Augmented to also search the per-skill bundle (#129) — that's
            # +1,240 descriptions vs the root-level 16,533. Both sources tagged
            # with source_csd, so the response shows where each hit came from.
            t1_hits = search_stat_descriptions(raw_query, limit=10)
            per_skill_hits = search_per_skill_stat_descriptions(raw_query, limit=10)
            combined_hits = (t1_hits or []) + (per_skill_hits or [])
            if combined_hits:
                # Trim to top 12 across both sources to keep the response tight
                combined_hits = combined_hits[:12]
                response = f"{terms}# Suggestions for `{raw_query}`\n\n"
                response += (
                    f"No exact match in either tier. Found "
                    f"{len(combined_hits)} stat_id"
                    f"{'s' if len(combined_hits) != 1 else ''} matching that "
                    f"substring across the canonical dataset (root + per-skill). "
                    f"Query any of these directly for its full description:\n\n"
                )
                for h in combined_hits:
                    template = (h.get("primary_template") or "").replace("\n", " ")
                    if len(template) > 120:
                        template = template[:117] + "..."
                    source_marker = h.get("source_csd", "?")
                    response += (
                        f"- **`{h['primary_stat_id']}`** "
                        f"({source_marker}, matched on {h['match_field']})\n"
                    )
                    if template:
                        response += f"  > {template}\n"
                response += (
                    f"\n**Data source**: data/game/stat_descriptions/ — "
                    f"16,533 root-level + 1,240 per-skill canonical descriptions.\n"
                )
                response += self._mentioned_in_note(raw_query, mentioned_in)
                return [types.TextContent(type="text", text=response)]

            # ---- Tier 1c: BM25 lexical ranking (#177). Substring match found
            #      nothing, but the query may be a morphological variant
            #      (wither/withered) or multi-word phrase that substring can't
            #      bridge. Stemmed BM25 over the canonical corpus catches those
            #      with zero new deps and no model. ----
            try:
                from .data.lexical_search import search_stat_descriptions_ranked
            except ImportError:
                from src.data.lexical_search import search_stat_descriptions_ranked
            ranked = search_stat_descriptions_ranked(raw_query, k=10)
            if ranked:
                response = f"{terms}# Lexical matches for `{raw_query}`\n\n"
                response += (
                    f"No exact or substring match, but BM25 ranking over the "
                    f"canonical stat descriptions (stemmed — handles "
                    f"wither/withered, slow/slows) found {len(ranked)} relevant "
                    f"stat_id{'s' if len(ranked) != 1 else ''}. Query any directly "
                    f"for its full description:\n\n"
                )
                for h in ranked:
                    template = (h.get("template") or "").replace("\n", " ")
                    if len(template) > 120:
                        template = template[:117] + "..."
                    response += f"- **`{h['stat_id']}`** (score {h['score']})\n"
                    if template:
                        response += f"  > {template}\n"
                response += (
                    "\n**Tier**: BM25 lexical (Tier 1c, #177) over "
                    "data/game/stat_descriptions/. For true paraphrase beyond "
                    "word-stem matching, refine the query toward in-game terms.\n"
                )
                response += self._mentioned_in_note(raw_query, mentioned_in)
                return [types.TextContent(type="text", text=response)]

            # ---- Total miss: helpful failure with all-tier exhaustion noted ----
            return [
                types.TextContent(
                    type="text",
                    text=(
                        f"{terms}No match for `{raw_query}` in any tier:\n"
                        f"- Tier 1a (root canonical stat_descriptions, 16,533 entries): "
                        f"no exact stat_id match\n"
                        f"- Tier 1a-bis (per-skill canonical descriptions, 1,240 entries "
                        f"from specific_skill_stat_descriptions/): no exact match\n"
                        f"- Tier 1b (substring search across both canonical sources): "
                        f"no matches\n"
                        f"- Tier 1c (BM25 lexical ranking): no relevant matches\n"
                        f"- Tier 2 (hand-authored mechanics): no match by name, search, or Q&A\n\n"
                        f"Try a broader substring (`proliferation` instead of "
                        f"`fire_proliferation_radius_multiplier`), or call this tool "
                        f"without arguments to see what categories are available."
                        + self._mentioned_in_note(raw_query, mentioned_in)
                    ),
                )
            ]

        except Exception as e:
            logger.error(f"Error explaining mechanic: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error explaining mechanic: {str(e)}")]

    def _is_game_term(self, term: str) -> bool:
        """Whether explain_mechanic has an entry with this name."""
        if get_keyword_definitions().find(term):
            return True
        return bool(self.mechanics_kb is not None and self.mechanics_kb.get_mechanic(term))

    def _summarize_term(self, term: str) -> str:
        """The in-game definition of a known term, or else the one-line summary."""
        keywords = get_keyword_definitions()
        keyword = keywords.find(term)
        if keyword:
            text = keywords.format(keyword)
        else:
            entry = self.mechanics_kb.get_mechanic(term)
            text = f"## {entry.name}\n\n{entry.short_description}\n"
        return f"{text}\nFull entry: call `explain_mechanic` with `{term}`.\n"

    def _explain_terms_in(self, search: str) -> str:
        """Definitions of the game terms inside a search such as "cold penetration"."""
        if "_" in search:  # a stat_id
            return ""
        terms = find_topics(search, self._is_game_term, limit=2, any_text=True)
        return "".join(f"{self._summarize_term(term)}\n" for term in terms)

    async def _answer_mechanic_question(self, question: str) -> str:
        """Answer the game terms named in a full question; "" if there are none.

        The first term gets its full entry. Further terms ("the difference
        between freeze and chill") get their in-game definition or summary.
        """
        topics = find_topics(question, self._is_game_term)
        if not topics:
            return ""
        response = f"*Game terms found in your question: {', '.join(topics)}.*\n\n"
        main = await self._handle_explain_mechanic({"mechanic_name": topics[0]})
        response += main[0].text
        for topic in topics[1:]:
            response += "\n\n" + self._summarize_term(topic)
        return response

    @staticmethod
    def _mentioned_in_note(query: str, mentioned_in: List[str]) -> str:
        """Point at hand-authored entries that mention the query in passing."""
        if not mentioned_in:
            return ""
        return (
            f"\nNo mechanic entry is about `{query}`, but these entries mention "
            f"it: {', '.join(mentioned_in)}. Call ``explain_mechanic`` with one "
            f"of those names to read it in context.\n"
        )

    @staticmethod
    def _describe_name_match(
        query: str,
        chosen: dict,
        is_exact: bool,
        others: List[dict],
        name_key: str = "name",
    ) -> str:
        """Explain which record a name lookup picked, for the response body.

        - Near match: say so and list the other candidates, so a query for a
          gem that doesn't exist is never answered as if it did.
        - Exact match shared by several variants (e.g. the four "Parry"
          gems): list the variant ids so the caller can pick the right one.
        Returns "" for a unique exact match.
        """

        def label(rec: dict) -> str:
            return str(rec.get(name_key) or rec.get("name") or rec.get("display_name") or "?")

        chosen_name = label(chosen)
        if not is_exact:
            note = (
                f"> **Near match**: no gem is named exactly '{query}'. "
                f"Showing the closest match, **{chosen_name}**."
            )
            alts = []
            for rec in others:
                n = label(rec)
                if n != chosen_name and n not in alts:
                    alts.append(n)
                if len(alts) >= 5:
                    break
            if alts:
                note += " Other matches: " + ", ".join(alts) + "."
            return note + "\n\n"

        if query.strip().lower() != chosen_name.lower():
            # Asked by id / variant id: the caller got exactly what they named.
            return ""
        same_name = [rec for rec in others if label(rec).lower() == chosen_name.lower()]
        if same_name:
            ids = [
                str(rec.get("variant_id") or rec.get("gem_id") or "?")
                for rec in [chosen] + same_name
            ]
            return (
                f"> **{len(ids)} gems share the name '{chosen_name}'** "
                f"(variant ids: {', '.join(ids)}). Showing `{ids[0]}`; query a "
                f"variant id for the others.\n\n"
            )
        return ""

    def _format_stat_description_response(self, record: dict, query: str) -> str:
        """Format a Tier 1 stat_description record as the explain_mechanic response.

        Includes the canonical game-shipped template, variant range conditions,
        handler chain, multi-stat cross-refs, and a provenance line. This is the
        opposite-of-hand-authored: every field is sourced.
        """
        primary_stat = record.get("primary_stat_id")
        all_stats = record.get("stat_ids") or []
        primary_template = record.get("primary_template") or ""
        variants = record.get("variants") or []
        source_csd = record.get("source_csd", "?")
        source_file = record.get("source_file", "?")
        source_line = record.get("source_line")

        response = f"# `{primary_stat}`\n\n"

        if primary_template:
            response += "## Game text (canonical)\n"
            # Render newlines as-is so the markdown shows the multi-line tooltip shape
            response += primary_template.replace("\\n", "\n") + "\n\n"

        if len(all_stats) > 1:
            response += "## Shared description with\n"
            for sid in all_stats[1:]:
                response += f"- `{sid}`\n"
            response += "\n"

        if len(variants) > 1:
            response += f"## Variants ({len(variants)})\n"
            response += (
                "Different display text by stat value range. `#` = default/any, "
                "`1`/`10` = exact value, `1|#` = >=1, `#|0` = <=0.\n\n"
            )
            for i, v in enumerate(variants):
                rng = v.get("range", "?")
                tmpl = (v.get("template") or "").replace("\\n", " ")
                if len(tmpl) > 200:
                    tmpl = tmpl[:197] + "..."
                handlers = v.get("handlers") or []
                response += f"**Range `{rng}`**: {tmpl}\n"
                if handlers:
                    response += f"  - Handlers: `{' '.join(handlers)}`\n"
                response += "\n"

        response += (
            f"---\n"
            f"**Data source**: `data/game/stat_descriptions/{source_file}` "
            f"line {source_line} (extracted from `data/extracted/Data/statdescriptions/{source_csd}`)\n"
            f"**Provenance**: Canonical game-shipped text (UTF-16 .csd, "
            f"game files). Not hand-authored interpretation.\n"
        )
        return response

    async def _handle_calculate_character_dps(self, args: dict) -> List[types.TextContent]:
        """Server-side spell DPS calculation. P5 / Issue #114.

        The MCP-as-math-engine principle: the AI passes pre-aggregated modifiers
        (sum of %increased, list of %more, flat added damage, crit fields,
        cast speed, optional enemy resistances), the server runs the canonical
        PoE2 formula in src/calculator/spell_dps_calculator.py, and returns
        the structured breakdown. No mental math, no AI rounding errors, no
        forgotten multipliers.
        """
        try:
            try:
                from .calculator.spell_dps_calculator import (
                    CharacterModifiers,
                    EnemyStats,
                    SpellDPSCalculator,
                    SpellStats,
                )
                from .calculator.v2_skill_db import resolve_skill, why_no_hit
                from .calculator.v2_spell_db import resolve_spell_from_v2
                from .data.game_data import get_version
            except ImportError:
                from src.calculator.spell_dps_calculator import (
                    CharacterModifiers,
                    EnemyStats,
                    SpellDPSCalculator,
                    SpellStats,
                )
                from src.calculator.v2_skill_db import resolve_skill, why_no_hit
                from src.calculator.v2_spell_db import resolve_spell_from_v2
                from src.data.game_data import get_version

            calc = SpellDPSCalculator()

            problem = wrong_dps_value(args)
            if problem:
                return [types.TextContent(type="text", text=f"Error: {problem}")]

            # ---- Resolve spell ----
            spell_name = (args.get("spell_name") or "").strip()
            spell_stats_override = args.get("spell_stats") or {}
            other_hits: list = []
            v2_meta: dict = {}
            gem_level = int(args.get("gem_level") or 20)

            if spell_stats_override:
                spell = SpellStats(
                    name=spell_stats_override.get("name") or spell_name or "custom",
                    base_damage_min=float(spell_stats_override.get("base_damage_min", 0)),
                    base_damage_max=float(spell_stats_override.get("base_damage_max", 0)),
                    damage_effectiveness=float(
                        spell_stats_override.get("damage_effectiveness", 1.0)
                    ),
                    base_crit_chance=float(spell_stats_override.get("base_crit_chance", 0)),
                    base_cast_time=float(spell_stats_override.get("base_cast_time", 1.0)),
                    damage_types=list(spell_stats_override.get("damage_types") or []),
                    cooldown=float(spell_stats_override.get("cooldown", 0)),
                )
                spell_source = "caller-supplied spell_stats"
            elif spell_name:
                key = spell_name.lower()
                # Canonical patch data first: skill_gems_v2 (#119, ~1,842 skill
                # records) carries per-level damage for the current patch. The
                # built-in SPELL_DATABASE holds hand-entered placeholder stats
                # (e.g. Fireball 20-120 / 0.9s) and is only a fallback when the
                # v2 file is absent or can't resolve the name.
                v2 = resolve_spell_from_v2(spell_name, gem_level=gem_level)
                if v2 is None and key in calc.SPELL_DATABASE:
                    spell = calc.SPELL_DATABASE[key]
                    spell_source = f"built-in SPELL_DATABASE[{key!r}]"
                else:
                    dot_only = self._dot_only_damage(spell_name, gem_level) if v2 is None else None
                    if dot_only:
                        return [types.TextContent(type="text", text=dot_only)]
                    known = resolve_skill(spell_name) if v2 is None else None
                    if known and known.kind == "attack":
                        reason = (
                            f"'{spell_name}' is an attack: its damage comes from the weapon, and "
                            "this tool only calculates spells. Use find_best_supports or "
                            "rank_damage_builds, which craft a weapon for it."
                        )
                        return [types.TextContent(type="text", text=reason)]
                    if v2 is None and why_no_hit(spell_name):
                        return [types.TextContent(type="text", text=why_no_hit(spell_name))]
                    if v2 is None:
                        available = ", ".join(sorted(calc.SPELL_DATABASE.keys()))
                        return [
                            types.TextContent(
                                type="text",
                                text=(
                                    f"Spell '{spell_name}' not in the built-in "
                                    f"database ({available}) and not resolvable "
                                    f"from data/game/skill_gems/skill_gems_v2.json "
                                    f"either (or the v2 file isn't shipped in "
                                    f"this checkout). For exotic spells or "
                                    f"unsupported scaling layouts, pass "
                                    f"`spell_stats` with base_damage_min/max, "
                                    f"base_crit_chance, base_cast_time, "
                                    f"damage_types."
                                ),
                            )
                        ]
                    v2_meta = v2.pop("_v2_meta", {})
                    other_hits = v2_meta.get("other_hits") or []
                    spell = SpellStats(
                        name=v2["name"],
                        base_damage_min=v2["base_damage_min"],
                        base_damage_max=v2["base_damage_max"],
                        damage_effectiveness=v2["damage_effectiveness"],
                        base_crit_chance=v2["base_crit_chance"],
                        base_cast_time=v2["base_cast_time"],
                        damage_types=v2["damage_types"],
                        base_damage_by_type=v2["base_damage_by_type"],
                        cooldown=v2["cooldown"],
                    )
                    spell_source = (
                        f"data/game/skill_gems/skill_gems_v2.json -> "
                        f"{v2_meta.get('skill_id')} statset "
                        f"'{v2_meta.get('statset_label')}' @ gem_level={gem_level}"
                    )
            else:
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            "Error: provide spell_name (lookup) or spell_stats (custom). "
                            "Built-in spells: "
                            + ", ".join(sorted(calc.SPELL_DATABASE.keys()))
                            + ". Or any of ~1,842 skill records from data/game/skill_gems/skill_gems_v2.json."
                        ),
                    )
                ]

            # ---- Build character modifiers ----
            added = args.get("added_damage") or {}
            char_mods = CharacterModifiers(
                increased_spell_damage=float(args.get("increased_spell_damage", 0)),
                increased_cast_speed=float(args.get("increased_cast_speed", 0)),
                increased_cooldown_recovery=float(args.get("increased_cooldown_recovery", 0)),
                increased_crit_damage=float(args.get("increased_crit_damage", 0)),
                more_multipliers=[float(m) for m in (args.get("more_multipliers") or [])],
                added_fire=float(added.get("fire", 0)),
                added_cold=float(added.get("cold", 0)),
                added_lightning=float(added.get("lightning", 0)),
                added_chaos=float(added.get("chaos", 0)),
                added_physical=float(added.get("physical", 0)),
                added_crit_bonus=float(args.get("added_crit_bonus", 100)),
                increased_crit_chance=float(args.get("increased_crit_chance", 0)),
                maximum_mana=float(args.get("max_mana", 0)),
                has_archmage=bool(args.get("has_archmage", False))
                and not v2_meta.get("is_channelled"),
            )

            # ---- Build enemy stats ----
            enemy_in = args.get("enemy") or {}
            enemy = EnemyStats(
                fire_resistance=float(enemy_in.get("fire_resistance", 0)),
                cold_resistance=float(enemy_in.get("cold_resistance", 0)),
                lightning_resistance=float(enemy_in.get("lightning_resistance", 0)),
                chaos_resistance=float(enemy_in.get("chaos_resistance", 0)),
                physical_resistance=float(enemy_in.get("physical_resistance", 0)),
                fire_exposure=float(enemy_in.get("fire_exposure", 0)),
                cold_exposure=float(enemy_in.get("cold_exposure", 0)),
                lightning_exposure=float(enemy_in.get("lightning_exposure", 0)),
                fire_penetration=float(enemy_in.get("fire_penetration", 0)),
                cold_penetration=float(enemy_in.get("cold_penetration", 0)),
                lightning_penetration=float(enemy_in.get("lightning_penetration", 0)),
                is_shocked=bool(enemy_in.get("is_shocked", False)),
            )

            # ---- Run the math ----
            result = calc.calculate_dps(spell, char_mods, enemy)

            # ---- DoT layer (#159) — optional `dot` block ----
            dot_in = args.get("dot") or {}
            dot_section: list = []
            dot_totals = None
            if dot_in:
                try:
                    from .calculator.dot_calculator import (
                        AilmentInput,
                        DoTCalculator,
                        SkillDoTInput,
                    )
                except ImportError:
                    from src.calculator.dot_calculator import (
                        AilmentInput,
                        DoTCalculator,
                        SkillDoTInput,
                    )

                dot_calc = DoTCalculator()
                breakdown = result.get("breakdown") or {}

                # Hit damage by type: explicit override, else attribute the
                # crit-weighted expected hit (pre-resistance — ailment
                # magnitude is based on unmitigated damage dealt).
                hit_by_type = {
                    k.lower(): float(v_)
                    for k, v_ in (dot_in.get("hit_damage_by_type") or {}).items()
                }
                if not hit_by_type:
                    hit_by_type = dict(breakdown.get("expected_hit_by_type") or {})

                hits_per_second = float(result.get("casts_per_second", 0.0))

                ailment_results = []
                for a in dot_in.get("ailments") or []:
                    ailment_results.append(
                        dot_calc.calculate_ailment_dot(
                            AilmentInput(
                                ailment=str(a.get("type", "")),
                                chance_pct=float(a.get("chance", 100)),
                                increased_magnitude=float(a.get("increased_magnitude", 0)),
                                more_multipliers=[
                                    float(m) for m in (a.get("more_multipliers") or [])
                                ],
                                increased_duration=float(a.get("increased_duration", 0)),
                                stack_limit=int(a.get("stack_limit", 1)),
                                enemy_moving=bool(a.get("enemy_moving", False)),
                                aggravated=bool(a.get("aggravated", False)),
                            ),
                            hit_damage_by_type=hit_by_type,
                            hits_per_second=hits_per_second,
                            enemy=enemy,
                        )
                    )

                skill_dot_result = None
                sd = dot_in.get("skill_dot") or {}
                if sd:
                    skill_dot_result = dot_calc.calculate_skill_dot(
                        SkillDoTInput(
                            base_dps=float(sd.get("base_dps", 0)),
                            damage_type=str(sd.get("damage_type", "chaos")),
                            increased=float(sd.get("increased", 0)),
                            more_multipliers=[float(m) for m in (sd.get("more_multipliers") or [])],
                            uptime=float(sd.get("uptime", 1.0)),
                        ),
                        enemy=enemy,
                    )

                dot_totals = dot_calc.combine(
                    hit_dps=float(result.get("total_dps", 0.0)),
                    ailment_results=ailment_results,
                    skill_dot_result=skill_dot_result,
                )

                # Render the DoT section
                dot_section.append("## Damage over Time")
                for r in ailment_results:
                    if "error" in r:
                        dot_section.append(f"- ⚠️ {r['error']}")
                        continue
                    dot_section.append(
                        f"- **{r['ailment']}** ({r['damage_type']}): "
                        f"{r['sustained_dps']} sustained DPS "
                        f"({r['dps_per_stack']}/stack × {r['expected_active_stacks']} "
                        f"avg stacks, {r['duration_seconds']}s duration, "
                        f"{r['applications_per_second']} applications/s)"
                    )
                if skill_dot_result:
                    dot_section.append(
                        f"- **Skill DoT** ({skill_dot_result['damage_type']}): "
                        f"{skill_dot_result['sustained_dps']} sustained DPS "
                        f"({skill_dot_result['dps_at_full_uptime']} at full uptime "
                        f"× {skill_dot_result['uptime']} uptime)"
                    )
                dot_section.append("")
                dot_section.append(
                    f"**Sustained totals**: hit {dot_totals['hit_dps']} + "
                    f"DoT {dot_totals['dot_dps']} = "
                    f"**{dot_totals['total_sustained_dps']} total sustained DPS**"
                )
                dot_section.append("")

            # ---- Format response ----
            v = get_version() or {}
            lines = []
            lines.append(f"# {spell.name} DPS")
            lines.append("")
            typed_name = str(args.get("spell_name") or "").strip()
            if typed_name and not args.get("spell_stats"):
                if name_key(typed_name) != name_key(spell.name):
                    lines.append(
                        f"> **Near match**: no spell is named exactly '{typed_name}'. "
                        f"This is **{spell.name}**; check that it is the one you mean."
                    )
                    lines.append("")
            lines.append(f"- **Total DPS**: {result.get('total_dps', 0)}")
            lines.append(f"- **Average hit**: {result.get('average_hit', 0)}")
            lines.append(f"- **Casts/sec**: {result.get('casts_per_second', 0)}")
            lines.append(f"- **Crit chance**: {result.get('crit_chance', 0)}%")
            lines.append("")

            breakdown = result.get("breakdown") or {}
            if breakdown:
                lines.append("## Breakdown")
                lines.append(f"- Base damage: {breakdown.get('base_damage', 0)}")
                lines.append(f"- Added damage: {breakdown.get('added_damage', 0)}")
                lines.append(f"- After increased: {breakdown.get('after_increased', 0)}")
                lines.append(f"- After more: {breakdown.get('after_more', 0)}")
                lines.append(f"- Expected hit (crit-weighted): {breakdown.get('expected_hit', 0)}")
                lines.append(f"- After resistance: {breakdown.get('after_resistance', 0)}")
                mults = breakdown.get("multipliers") or {}
                if mults:
                    lines.append("")
                    lines.append("**Multipliers applied:**")
                    lines.append(f"- Increased: ×{mults.get('increased', 1.0)}")
                    lines.append(f"- More (multiplicative): ×{mults.get('more', 1.0)}")
                    lines.append(f"- Damage of a critical hit: ×{mults.get('crit', 1.0)}")
                lines.append("")

            notes = []
            if result.get("cooldown_limited"):
                notes.append(f"Limited by its {spell.cooldown:g}s cooldown, not by cast speed.")
            if v2_meta.get("is_triggered"):
                notes.append(
                    "This skill is triggered, not cast. The rate above is the most it could "
                    "do; the real rate depends on its trigger."
                )
            if v2_meta.get("uses_corpse_life"):
                notes.append(
                    "It also deals damage based on the corpse's life, which is NOT included "
                    "and is usually most of its damage. Use pob_get_calcs for the real number."
                )
            if v2_meta.get("is_channelled") and args.get("has_archmage"):
                notes.append("Archmage was ignored: it does not affect channelled spells.")
            if spell_name and not spell_stats_override:
                notes.append(
                    "Counts one hit per cast: extra projectiles, repeated hits and stages "
                    "are not included."
                )
            if notes:
                lines.append("## Notes")
                lines.extend(f"- {note}" for note in notes)
                lines.append("")

            if other_hits:
                lines.append(
                    "**Other hits of this skill, not included above** (base damage): "
                    + ", ".join(f"{h['label']} {h['min']:,}-{h['max']:,}" for h in other_hits)
                )
                lines.append("")

            if dot_section:
                lines.extend(dot_section)

            if result.get("error"):
                lines.append(f"⚠️  **Calculator error**: {result['error']}")
                lines.append("")

            lines.append("---")
            lines.append(
                f"**Source**: {spell_source} → "
                f"`src/calculator/spell_dps_calculator.py::SpellDPSCalculator.calculate_dps`. "
                f"PoE2 damage formula on that data."
            )
            if v:
                lines.append(
                    f"**Data version**: {v.get('released_as', '?')} "
                    f"(extracted {v.get('extracted_at', '?')})"
                )
            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"calculate_character_dps error: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error in calculate_character_dps: {e}")]

    @staticmethod
    def _dot_only_damage(spell_name: str, gem_level: int) -> Optional[str]:
        """What to do with a spell that never hits (Contagion), or None if it does."""
        try:
            from .calculator.v2_spell_db import get_v2_skill_record
        except ImportError:
            from src.calculator.v2_spell_db import get_v2_skill_record

        record = get_v2_skill_record(spell_name)
        damage = record and get_base_damage(record["_v2_skill_id"], gem_level)
        if not damage or damage.hit:
            return None
        dtype, dps = max(damage.dot_per_second.items(), key=lambda kv: kv[1])
        return (
            f"# {record.get('name') or spell_name}: damage over time only\n\n"
            f"It has no hit, so there is no hit DPS. Base damage at gem level {damage.level}: "
            + ", ".join(f"{t} {v:,.1f}/s" for t, v in damage.dot_per_second.items())
            + ", before modifiers.\n\nTo apply modifiers, call this tool again with "
            f'spell_stats={{"name": "{record.get("name") or spell_name}"}} and '
            f'dot={{"skill_dot": {{"base_dps": {dps:.1f}, "damage_type": "{dtype}", '
            '"increased": 0, "more_multipliers": []}}.'
        )

    async def _handle_mechanic_cluster_dump(self, raw_query: str) -> List[types.TextContent]:
        """Cluster-dump mode for explain_mechanic (field-feedback wish).

        One call returns: every canonical stat_id matching the query
        (root + per-skill), each with its template AND the skills that
        grant it, plus passive/ascendancy/mod sources matching the query
        text — replacing the chain of substring searches the reporter had
        to run to rebuild a mechanic's system by hand.
        """
        from src.data.game_data import (
            search_per_skill_stat_descriptions,
            search_stat_descriptions,
        )

        try:
            from .data.stat_source_index import get_stat_source_index
        except ImportError:
            from src.data.stat_source_index import get_stat_source_index

        try:
            index = get_stat_source_index()

            t1_hits = search_stat_descriptions(raw_query, limit=20) or []
            per_skill_hits = search_per_skill_stat_descriptions(raw_query, limit=20) or []
            sources = index.find_sources(raw_query, limit_per_source=15)

            lines = [f"# Cluster dump: `{raw_query}`", ""]

            # --- Stat ids with templates and granting skills ---
            combined = (t1_hits + per_skill_hits)[:25]
            if combined:
                lines.append(f"## Canonical stat_ids ({len(combined)} shown)")
                for h in combined:
                    template = (h.get("primary_template") or "").replace("\n", " ")
                    if len(template) > 110:
                        template = template[:107] + "..."
                    stat_id = h["primary_stat_id"]
                    lines.append(f"- **`{stat_id}`** ({h.get('source_csd', '?')})")
                    if template:
                        lines.append(f"  > {template}")
                    granting = index.skills_granting_stat(stat_id)
                    if granting:
                        shown = ", ".join(granting[:8])
                        more = f" (+{len(granting) - 8} more)" if len(granting) > 8 else ""
                        lines.append(f"  Granted by skills: {shown}{more}")
                lines.append("")
            else:
                lines.append("## Canonical stat_ids")
                lines.append("No stat_ids match that substring.")
                lines.append("")

            # --- Source matches on the query text itself ---
            if sources["skills"]:
                lines.append("## Skills carrying matching stat_ids")
                for stat_id, skills in sources["skills"].items():
                    lines.append(f"- `{stat_id}`: {', '.join(skills[:8])}")
                lines.append("")
            if sources["passive_nodes"]:
                lines.append("## Passive tree nodes")
                for n in sources["passive_nodes"]:
                    lines.append(f"- **{n['name']}** ({n['kind']}): {'; '.join(n['stats'][:3])}")
                lines.append("")
            if sources["ascendancy_nodes"]:
                lines.append("## Ascendancy nodes")
                for n in sources["ascendancy_nodes"]:
                    owner = n["ascendancy"]
                    if n.get("base_class"):
                        owner += f"/{n['base_class']}"
                    kind = f", {n['kind']}" if n.get("kind") else ""
                    lines.append(
                        f"- **{n['name']}** ({owner}{kind}): " f"{'; '.join(n['stats'][:3])}"
                    )
                lines.append("")
            elif not sources["ascendancy_data_available"]:
                lines.append(
                    "*Ascendancy node data not available in this checkout "
                    "(data/game/ascendancies/nodes.json is missing).*"
                )
                lines.append("")
            if sources["mods"]:
                lines.append("## Item mods")
                for stat_id, mods in sources["mods"].items():
                    names = ", ".join(
                        f"{m['display_name']} ({m['generation_type']})"
                        for m in mods[:6]
                        if m.get("display_name")
                    )
                    lines.append(f"- `{stat_id}`: {names}")
                lines.append("")

            lines.append("---")
            lines.append(
                "**Sources**: data/game/stat_descriptions/ (canonical text), "
                "data/game/skill_gems/skill_gems_v2.json (skill statSets), "
                "data/psg_passive_nodes.json (passive tree), "
                "data/game/mods/mods.json (item mods). "
                "Use `find_stat_sources` for a focused reverse lookup on one stat."
            )
            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"Cluster dump error: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error in cluster dump: {str(e)}")]

    async def _handle_find_stat_sources(self, args: dict) -> List[types.TextContent]:
        """Reverse lookup: which items, uniques, passives and gems grant stat X."""
        try:
            from .stat_sources import format_sources, get_stat_sources
        except ImportError:
            from src.stat_sources import format_sources, get_stat_sources

        try:
            query = (args.get("query") or "").strip()
            if not query:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: provide `query`, e.g. `cold penetration` or a stat_id.",
                    )
                ]
            limit = int(args.get("limit") or 15)

            # In a worker thread under a hard timeout: one query must never hang the
            # whole MCP session (field bug #4, 2026-06-16).
            loop = asyncio.get_event_loop()
            try:
                found = await asyncio.wait_for(
                    loop.run_in_executor(None, get_stat_sources().find, query), timeout=15.0
                )
            except asyncio.TimeoutError:
                logger.error(f"find_stat_sources timed out for query={query!r}")
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            f"Error: stat-source lookup for `{query}` exceeded 15s "
                            "and was aborted. Try a more specific query."
                        ),
                    )
                ]
            return [types.TextContent(type="text", text=format_sources(query, found, limit))]

        except Exception as e:
            logger.error(f"find_stat_sources error: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error in find_stat_sources: {str(e)}")]

    async def _handle_get_formula(self, args: dict) -> List[types.TextContent]:
        """Get a PoE2 calculation formula for Claude to use"""
        try:
            try:
                from .knowledge.formulas import FORMULAS, get_all_formula_names, get_formula
            except ImportError:
                from src.knowledge.formulas import FORMULAS, get_all_formula_names, get_formula

            formula_type = str(args.get("formula_type") or "").lower().strip()

            if not formula_type:
                # Return list of all available formulas
                response = "# Available PoE2 Calculation Formulas\n\n"
                response += "Use these formulas to perform calculations. MCP provides the formulas, you do the math.\n\n"

                for name, data in FORMULAS.items():
                    response += f"## {name}\n"
                    response += f"**{data['name']}**\n"
                    response += f"```\n{data['formula']}\n```\n\n"

                response += "\n**Usage:** Call `get_formula` with a formula_type (e.g., 'dps', 'ehp', 'armor')"
                return [types.TextContent(type="text", text=response)]

            # Get specific formula
            formula_data = get_formula(formula_type)

            if "error" in formula_data:
                return [
                    types.TextContent(
                        type="text",
                        text=f"Unknown formula: {formula_type}\n\nAvailable formulas: {', '.join(get_all_formula_names())}",
                    )
                ]

            # Format comprehensive formula response
            response = f"# {formula_data['name']}\n\n"
            response += f"## Formula\n```\n{formula_data['formula']}\n```\n\n"

            if "expanded" in formula_data:
                response += f"## Expanded Form\n```\n{formula_data['expanded']}\n```\n\n"

            response += "## Variables\n"
            for var_name, var_desc in formula_data.get("variables", {}).items():
                response += f"- **{var_name}**: {var_desc}\n"

            if "calculation_order" in formula_data:
                response += "\n## Calculation Order\n"
                for step in formula_data["calculation_order"]:
                    response += f"{step}\n"

            if "key_rules" in formula_data:
                response += "\n## Key Rules\n"
                for rule in formula_data["key_rules"]:
                    response += f"- {rule}\n"

            if "reference_table" in formula_data:
                response += f"\n## Reference Table\n```\n{formula_data['reference_table']}\n```\n"

            if "example" in formula_data:
                example = formula_data["example"]
                response += f"\n## Example\n"
                response += f"**Scenario:** {example.get('scenario', 'N/A')}\n\n"
                if "calculation" in example:
                    response += f"**Calculation:**\n```\n{example['calculation']}\n```\n"
                if "result" in example:
                    response += f"**Result:** {example['result']}\n"

            if formula_data.get("sources"):
                response += "\n## Sources\n"
                for src_line in formula_data["sources"]:
                    response += f"- {src_line}\n"

            logger.info(f"Returned formula: {formula_type}")
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error getting formula: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error getting formula: {str(e)}")]

    async def _handle_compare_items(self, args: dict) -> List[types.TextContent]:
        """Compare two items"""
        try:
            item_a = args.get("item_a")
            item_b = args.get("item_b")
            character_data = args.get("character_data")
            build_goal = args.get("build_goal", "balanced")

            if not item_a or not item_b:
                return [
                    types.TextContent(
                        type="text", text="Error: Both item_a and item_b are required"
                    )
                ]

            debug_log(f"Comparing items (goal: {build_goal})")

            # Compare items
            report = self.gear_comparator.compare_items(
                item_a=item_a, item_b=item_b, character_data=character_data, build_goal=build_goal
            )

            # Format response
            response = self.gear_comparator.format_full_report(report)

            logger.info(
                f"Compared items: {item_a.get('name', 'Item A')} vs {item_b.get('name', 'Item B')}"
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error comparing items: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error comparing items: {str(e)}")]

    async def _handle_analyze_damage_scaling(self, args: dict) -> List[types.TextContent]:
        """Analyze damage scaling bottlenecks"""
        try:
            character_data = args.get("character_data")
            skill_type = args.get("skill_type", "spell")

            if not character_data:
                return [types.TextContent(type="text", text="Error: character_data is required")]

            debug_log(f"Analyzing damage scaling (skill_type: {skill_type})")

            # Analyze scaling
            recommendations = self.damage_scaling_analyzer.analyze_scaling(
                character_data=character_data, skill_type=skill_type
            )

            # Format response
            response = self.damage_scaling_analyzer.format_recommendations(recommendations)

            logger.info(f"Analyzed damage scaling for {skill_type}")
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error analyzing damage scaling: {e}", exc_info=True)
            return [
                types.TextContent(type="text", text=f"Error analyzing damage scaling: {str(e)}")
            ]

    async def _handle_check_content_readiness(self, args: dict) -> List[types.TextContent]:
        """Check if character is ready for specific content"""
        try:
            character_data = args.get("character_data")
            content = args.get("content")

            if not character_data or not content:
                return [
                    types.TextContent(
                        type="text", text="Error: Both character_data and content are required"
                    )
                ]

            debug_log(f"Checking content readiness for: {content}")

            # Check readiness
            report = self.content_readiness_checker.check_readiness(
                character_data=character_data, content=content
            )

            # Format response
            response = self.content_readiness_checker.format_report(report)

            logger.info(f"Content readiness check: {content} - {report.readiness.value}")
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error checking content readiness: {e}", exc_info=True)
            return [
                types.TextContent(type="text", text=f"Error checking content readiness: {str(e)}")
            ]

    async def _handle_setup_trade_auth(self, args: dict) -> List[types.TextContent]:
        """Set up trade API authentication using browser automation"""
        try:
            headless = args.get("headless", False)

            # Check if playwright is installed
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                return [
                    types.TextContent(
                        type="text",
                        text="❌ Playwright not installed!\n\n"
                        "**Installation Required:**\n"
                        "```bash\n"
                        "pip install playwright\n"
                        "playwright install chromium\n"
                        "```\n\n"
                        "After installing, use this tool again to set up authentication.\n\n"
                        "**Note:** Playwright downloads ~100MB Chromium browser (one-time)",
                    )
                ]

            logger.info("Starting trade authentication setup...")

            # Import necessary modules
            from datetime import datetime
            from pathlib import Path

            base_dir = Path(__file__).parent.parent
            env_file = base_dir / ".env"

            response = "# Trade API Authentication Setup\n\n"
            response += "**Starting browser automation...**\n\n"

            async with async_playwright() as p:
                # Launch browser
                response += "✓ Browser launched\n"
                browser = await p.chromium.launch(
                    headless=headless, args=["--start-maximized"] if not headless else []
                )

                # Create context
                context = await browser.new_context(
                    viewport={"width": 1920, "height": 1080} if not headless else None
                )
                page = await context.new_page()

                try:
                    # Navigate to trade site
                    logger.info("Opening browser to pathofexile.com/trade...")
                    await page.goto("https://www.pathofexile.com/trade2/search/poe2/Standard")
                    response += "✓ Browser opened to pathofexile.com/trade\n\n"
                    logger.info("Waiting for user to log in...")

                    # Wait for user to log in
                    max_wait = 300  # 5 minutes
                    check_interval = 2  # Check every 2 seconds
                    session_cookie = None

                    for i in range(0, max_wait, check_interval):
                        await asyncio.sleep(check_interval)

                        # Get cookies
                        cookies = await context.cookies()

                        # Look for POESESSID
                        for cookie in cookies:
                            if cookie["name"] == "POESESSID":
                                session_cookie = cookie["value"]
                                break

                        if session_cookie:
                            response += f"✅ **SUCCESS! Session cookie detected!**\n"
                            response += f"- Cookie length: {len(session_cookie)} characters\n"
                            response += f"- First 20 chars: {session_cookie[:20]}...\n\n"
                            break

                        # Progress indicator (log only)
                        if i % 10 == 0 and i > 0:
                            logger.info(f"Still waiting for login... ({i}s elapsed)")

                    if not session_cookie:
                        await browser.close()
                        return [
                            types.TextContent(
                                type="text",
                                text=response
                                + "\n\n❌ **Timeout:** Login took longer than 5 minutes.\n\n"
                                "Please use this tool again and complete login faster.",
                            )
                        ]

                    # Close browser
                    await browser.close()
                    response += "✓ Browser closed\n\n"

                    # Save to .env
                    response += "**Saving to .env file...**\n"

                    env_lines = []
                    poesessid_found = False

                    if env_file.exists():
                        with open(env_file, "r", encoding="utf-8") as f:
                            env_lines = f.readlines()

                        # Update existing POESESSID
                        for i, line in enumerate(env_lines):
                            if line.strip().startswith("POESESSID="):
                                env_lines[i] = f"POESESSID={session_cookie}\n"
                                poesessid_found = True
                                break

                    # Add new POESESSID if not found
                    if not poesessid_found:
                        if env_lines and not env_lines[-1].endswith("\n"):
                            env_lines.append("\n")
                        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        env_lines.append(f"\n# Path of Exile Trade Site Session Cookie\n")
                        env_lines.append(f"# Obtained: {timestamp}\n")
                        env_lines.append(f"POESESSID={session_cookie}\n")

                    # Write back
                    with open(env_file, "w", encoding="utf-8") as f:
                        f.writelines(env_lines)

                    response += f"✓ Saved to: {env_file}\n"
                    response += "✓ Variable: POESESSID\n\n"

                    response += "## ✅ Authentication Complete!\n\n"
                    response += "**Next Steps:**\n"
                    response += "1. Restart the MCP server for changes to take effect\n"
                    response += "2. Use `search_trade_items` tool to find gear upgrades\n\n"
                    response += "**Important Notes:**\n"
                    response += "- Cookie expires when you log out or after ~30 days\n"
                    response += "- If trade searches stop working, use this tool again\n"
                    response += "- Keep your .env file private (don't commit to git)\n"

                    logger.info("Trade authentication setup completed successfully")
                    return [types.TextContent(type="text", text=response)]

                except Exception as e:
                    await browser.close()
                    raise e

        except Exception as e:
            logger.error(f"Trade auth setup failed: {e}", exc_info=True)
            import traceback

            return [
                types.TextContent(
                    type="text",
                    text=f"❌ **Setup Failed**\n\n"
                    f"Error: {str(e)}\n\n"
                    f"**Troubleshooting:**\n"
                    f"- Make sure Playwright is installed: `pip install playwright`\n"
                    f"- Install Chromium: `playwright install chromium`\n"
                    f"- Check the full error above for details\n\n"
                    f"**Manual Fallback:**\n"
                    f"1. Visit https://www.pathofexile.com/trade in your browser\n"
                    f"2. Log in to your account\n"
                    f"3. Press F12 → Application → Cookies\n"
                    f"4. Find POESESSID and copy its value\n"
                    f"5. Add to .env: POESESSID=your_cookie_value\n\n"
                    f"Traceback:\n```\n{traceback.format_exc()}\n```",
                )
            ]

    # ============================================================================
    # TIER 1 VALIDATION TOOL HANDLERS
    # ============================================================================

    async def _handle_validate_support_combination(self, args: dict) -> List[types.TextContent]:
        """Validate a support gem group against game data.

        Accepts support_gems (aliases support_gem_names, names) and an optional
        active_skill (string or list; legacy alias spell_name). Every verdict
        cites the data field it comes from (gem_family, require/exclude/add
        skill types).
        """
        try:
            support_gems = (
                args.get("support_gems") or args.get("support_gem_names") or args.get("names") or []
            )
            if isinstance(support_gems, str):
                support_gems = [support_gems]
            active_skills: List[str] = []
            for key in ("active_skill", "active_skills", "spell_name"):
                value = args.get(key)
                for skill in [value] if isinstance(value, str) else value or []:
                    if isinstance(skill, str) and skill.strip() and skill not in active_skills:
                        active_skills.append(skill.strip())

            if not support_gems:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: support_gems (or alias: support_gem_names, names) list is required",
                    )
                ]

            support_gems, first_tiers = with_first_tier(support_gems)
            result = validate_support_rules(list(support_gems), active_skills or None)

            if result["valid"]:
                response = f"Valid combination: {', '.join(support_gems)}\n\n"
                response += f"Reason: {result['reason']}\n"
            else:
                unknown = any(
                    e.startswith("Unknown ") for e in result.get("errors") or [result["reason"]]
                )
                # A name we can't find says nothing about whether the gems work.
                response = (
                    "Not checked: a gem or skill name was not found\n\n"
                    if unknown
                    else "Invalid combination\n\n"
                )
                response += "Problems:\n"
                for err in result.get("errors") or [result["reason"]]:
                    response += f"  - {err}\n"

            for asked, used in first_tiers.items():
                response += f"\n'{asked}' has several tiers; checked as {used}.\n"

            for skill in result.get("active_skills") or []:
                response += (
                    f"\nActive skill {skill['name']} ({skill['effect_id']}, {skill['source']})\n"
                    + (f"  Granted by: {skill['granted_by']}\n" if skill["granted_by"] else "")
                    + f"  Skill types: {', '.join(skill['skill_types'])}\n"
                )
                if skill["minion_types"]:
                    response += f"  Its minions' skill types: {', '.join(skill['minion_types'])}\n"
                added = sorted(set(skill["skill_types_with_supports"]) - set(skill["skill_types"]))
                if added:
                    response += f"  Types added by supports: {', '.join(added)}\n"
                supported = skill.get("supported_by") or []
                response += f"  Supported by: {', '.join(supported) if supported else 'none'}\n"

            warnings = result.get("warnings") or []
            if warnings:
                response += "\n**Warnings (unverified):**\n"
                for w in warnings:
                    response += f"- {w['message']}\n"

            response += "\n" + format_provenance(
                COMPUTED,
                source=(
                    "src/optimizer/support_validation.py::validate_support_rules — "
                    "data/game/support_gems/support_gems.json (gem_family, "
                    "require_skill_types, exclude_skill_types, add_skill_types), "
                    "skill_gems.json / skill_gems_v2.json skill types and "
                    "support_rules.json (minion types, further skills); type expressions "
                    "evaluated per PoB CalcTools.lua doesTypeExpressionMatch (76a451c47)"
                ),
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error validating support combination: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_inspect_support_gem(self, args: dict) -> List[types.TextContent]:
        """Inspect complete details of a support gem (uses FreshDataProvider SSoT)"""
        try:
            support_name = args.get("support_name")

            if not support_name:
                return [types.TextContent(type="text", text="Error: support_name is required")]

            # Use FreshDataProvider as Single Source of Truth
            fresh_provider = get_fresh_data_provider()

            # Exact display-name match first, then direct ID match.
            support_data = fresh_provider.get_support_gem_by_name(support_name, exact_only=True)
            if not support_data:
                support_data = fresh_provider.get_support_gem(support_name)

            # Then the best-ranked partial match, labelled as such so a near
            # match ("Splash" -> "Minion Splash I") is never passed off as exact.
            match_note = ""
            if not support_data:
                results = fresh_provider.search_support_gems(support_name)
                ranked = rank_name_matches(
                    support_name,
                    results,
                    name_of=lambda g: (g.get("display_name") or g.get("name") or "")
                    .replace(" Support", "")
                    .strip(),
                )
                if ranked:
                    support_data, is_exact = ranked[0]
                    match_note = self._describe_name_match(
                        support_name,
                        support_data,
                        is_exact,
                        [r[0] for r in ranked[1:]],
                        name_key="display_name",
                    )

            # --- Tier 2 fallback: skill_gems.json (gem_type='Support') ---
            # PR #94 wired inspect_spell_gem similarly. Some support gems (e.g.
            # Wildfire) only exist in the PoB2-sourced skill_gems dataset and
            # not in the .datc64-extracted support_gems table. Translate the
            # skill_gems schema into the legacy shape this handler's formatter
            # already understands.
            tier2_source_note = None
            if not support_data:
                new_dataset_file = (
                    Path(__file__).parent.parent
                    / "data"
                    / "game"
                    / "skill_gems"
                    / "skill_gems.json"
                )
                if new_dataset_file.exists():
                    with open(new_dataset_file, "r", encoding="utf-8") as f:
                        new_data = json.load(f)
                    supports = [
                        g for g in new_data.get("skill_gems", []) if g.get("gem_type") == "Support"
                    ]
                    ranked_t2 = rank_name_matches(
                        support_name,
                        supports,
                        name_of=lambda g: g.get("name") or "",
                        ids_of=lambda g: (g.get("variant_id") or "", g.get("gem_id") or ""),
                    )
                    if ranked_t2:
                        gem, is_exact = ranked_t2[0]
                        match_note = self._describe_name_match(
                            support_name, gem, is_exact, [r[0] for r in ranked_t2[1:]]
                        )
                        r = gem.get("requirements") or {}
                        support_data = {
                            "name": gem.get("name"),
                            "tags": gem.get("tags") or [],
                            "tier": gem.get("tier"),
                            "requirements": {
                                "str": r.get("str", 0),
                                "dex": r.get("dex", 0),
                                "int": r.get("int", 0),
                            },
                            # spirit_cost / cost_multiplier / effects /
                            # compatible_with / restrictions /
                            # incompatible_with are NOT in the v1
                            # skill_gems schema — leave unset so the
                            # formatter just skips them.
                            "notes": (
                                f"Tier-2 fallback record from "
                                f"data/game/skill_gems/ (gem_type='Support'). "
                                f"Some support-gem fields (spirit_cost, "
                                f"effects, compatibility) are NOT extracted "
                                f"in skill_gems v1 — query the .datc64 "
                                f"support_gems dataset directly for those "
                                f"if the gem is also present there."
                            ),
                        }
                        tier2_source_note = (
                            "**Data Source**: data/game/skill_gems/skill_gems.json "
                            "(Tier-2 fallback — gem not in data/game/support_gems/; "
                            "see notes field for v1 schema gaps).\n"
                        )

            if not support_data:
                # Did-you-mean suggestions (P2 / #115). Search both canonical
                # support_gems and skill_gems (Tier-2) name pools.
                pool = []
                try:
                    for gem in fresh_provider.get_all_support_gems().values():
                        n = gem.get("display_name") or gem.get("name")
                        if n:
                            pool.append(n)
                except Exception:
                    pass
                # Also pull Support-typed names from skill_gems
                new_dataset_file = (
                    Path(__file__).parent.parent
                    / "data"
                    / "game"
                    / "skill_gems"
                    / "skill_gems.json"
                )
                if new_dataset_file.exists():
                    try:
                        with open(new_dataset_file, "r", encoding="utf-8") as f:
                            sg_data = json.load(f)
                        for gem in sg_data.get("skill_gems", []):
                            if gem.get("gem_type") == "Support":
                                n = gem.get("name")
                                if n:
                                    pool.append(n)
                    except Exception:
                        pass
                short = abbreviated(
                    support_name, {**{n: [n] for n in pool}, **self._older_gem_names()}
                )
                suggestions = short[:5] or did_you_mean(support_name, pool, k=5)
                if suggestions:
                    response = (
                        f"# Support Gem Not Found\n\n"
                        f"No exact match for '{support_name}'. Did you mean:\n\n"
                    )
                    for name in suggestions:
                        response += f"- {name}\n"
                    response += (
                        f"\nCall ``inspect_support_gem`` with one of these "
                        f"names for full stats.\n"
                    )
                else:
                    response = (
                        f"Support gem '{support_name}' not found in "
                        f"data/game/support_gems/ (.datc64 extract) or "
                        f"data/game/skill_gems/ (PoB2 gem_type='Support'), "
                        f"and no close name candidates. ``list_all_supports`` "
                        f"will enumerate every support.\n"
                    )
                return [types.TextContent(type="text", text=response)]

            # Format response
            response = f"# {support_data.get('name', support_name)}\n\n"
            response += match_note
            if load_rule_data().has_no_gem(support_data):
                response += f"**Not in the game**: {NO_GEM_NOTE}.\n\n"

            # Basic info
            if support_data.get("tags"):
                response += f"**Tags**: {', '.join(support_data['tags'])}\n"

            if support_data.get("tier"):
                response += f"**Tier**: {support_data['tier']}\n"

            if support_data.get("acquisition"):
                response += f"**Acquisition**: {support_data['acquisition']}\n\n"

            # Requirements
            reqs = support_data.get("requirements", {})
            if reqs:
                req_parts = []
                if reqs.get("level"):
                    req_parts.append(f"Level {reqs['level']}")
                attrs = {k: reqs.get(k) or 0 for k in ("str", "dex", "int")}
                # 1.0 datc64 supports carry skillgems Str/Dex/Int as an
                # attribute WEIGHTING that sums to 100 (e.g. 100 Dex = pure
                # Dex gem), not flat requirements; label it so players don't
                # read "100 Dex" as a flat stat requirement.
                if sum(attrs.values()) == 100:
                    weights = [f"{v}% {k.capitalize()}" for k, v in attrs.items() if v]
                    if weights:
                        response += f"**Attribute**: {' / '.join(weights)} "
                        response += "(a support has no attribute requirement of its own)\n"
                else:
                    req_parts.extend(f"{v} {k.capitalize()}" for k, v in attrs.items() if v)
                if req_parts:
                    response += f"**Requirements**: {', '.join(req_parts)}\n\n"

            # Costs
            spirit_cost = support_data.get("spirit_cost", 0)
            if spirit_cost:
                response += f"**Spirit Cost**: {spirit_cost}\n"

            cost_multi = support_data.get("cost_multiplier")
            if cost_multi:
                response += f"**Cost Multiplier**: {cost_multi}%\n\n"
            reservation_multi = support_data.get("reservation_multiplier")
            if reservation_multi:
                response += f"**Reservation Multiplier**: {reservation_multi}%\n\n"

            # Effects (the meat of the support)
            in_words, effects = support_effect_lines(support_data)
            if in_words or effects:
                response += "**Effects**:\n"
                response += "".join(f"- {line}\n" for line in in_words)
                if in_words and effects:
                    response += "\n**Also in the game files, without tooltip text**:\n"
                for effect_name, effect_value in effects.items():
                    # Format effect names nicely
                    formatted_name = effect_name.replace("_", " ").title()
                    if isinstance(effect_value, bool):
                        response += f"- {formatted_name}\n"
                    else:
                        response += f"- {formatted_name}: {effect_value}\n"
                response += "\n"

            # Skills this support grants (gemeffects.AdditionalGrantedEffects)
            grants = support_data.get("grants_skills") or []
            if grants:
                response += "**Grants Skill**:\n"
                for g in grants:
                    response += f"- {g.get('name')} (`{g.get('effect_id')}`)\n"
                response += (
                    "  _Look these up with `inspect_spell_gem` for base damage per level._\n\n"
                )

            # Compatibility
            req_tags = support_data.get("compatible_with", [])
            required = support_data.get("require_skill_types") or []
            excluded = support_data.get("exclude_skill_types") or []
            if required:
                response += f"**Compatible With**: skills with {describe_type_expression(required)}"
                rule = load_rule_data().find_support(support_data.get("id") or support_name) or {}
                response += (
                    "\n" if rule.get("ignore_minion_types") else ", or whose minions have them\n"
                )
            elif req_tags:
                response += f"**Compatible With**: {', '.join(req_tags)}\n"
            elif "require_skill_types" in support_data:
                response += "**Compatible With**: any skill\n"
            if excluded:
                response += f"**Never Works With**: {describe_type_expression(excluded)}\n"
            family = support_data.get("gem_family") or []
            if family:
                response += (
                    f"**Gem Family**: {', '.join(family)} "
                    "(a skill can hold only one support of a family)\n"
                )

            # Restrictions
            restrictions = support_data.get("restrictions", [])
            if restrictions:
                response += f"**Restrictions**: {', '.join(restrictions)}\n"

            # Incompatibilities
            incomp = support_data.get("incompatible_with", [])
            if incomp:
                response += f"**Incompatible With**: {', '.join(incomp)}\n"

            # Notes
            notes = support_data.get("notes")
            if notes:
                response += f"\n**Notes**: {notes}\n"

            # Tier 2 provenance line (only set when we fell back to skill_gems)
            if tier2_source_note:
                response += f"\n{tier2_source_note}"

            source = (
                "data/game/skill_gems/skill_gems.json (Tier-2 fallback)"
                if tier2_source_note
                else "data/game/support_gems/support_gems.json"
            )
            response += "\n" + format_provenance(CANONICAL, source=source)
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting support gem: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_inspect_spell_gem(self, args: dict) -> List[types.TextContent]:
        """Inspect complete details of a spell gem. Accepts spell_name, name, or gem_name (aliases).

        Prefers the fresh data/game/skill_gems/skill_gems.json (Patch 0.5, from PoB2 dev).
        Falls back to legacy data/pob_complete_skills.json (Dec 2025) for fields the v1
        dataset doesn't yet extract (e.g. baseMultiplier, constantStats, statMap).
        """
        try:
            spell_name = args.get("spell_name") or args.get("name") or args.get("gem_name")

            if not spell_name:
                return [
                    types.TextContent(
                        type="text", text="Error: spell_name (or alias: name, gem_name) is required"
                    )
                ]
            requested_level = args.get("level")
            if requested_level is not None:
                try:
                    requested_level = int(requested_level)
                except (TypeError, ValueError):
                    return [
                        types.TextContent(
                            type="text", text="Error: level must be an integer from 1 to 40"
                        )
                    ]
                if not 1 <= requested_level <= 40:
                    return [
                        types.TextContent(
                            type="text", text="Error: level must be an integer from 1 to 40"
                        )
                    ]

            # --- Tier 1: try the fresh 0.5 dataset ---
            new_dataset_file = (
                Path(__file__).parent.parent / "data" / "game" / "skill_gems" / "skill_gems.json"
            )
            new_dataset_meta = (
                Path(__file__).parent.parent / "data" / "game" / "skill_gems" / "metadata.json"
            )

            spell_data = None
            spell_id = None
            data_source_note = ""
            match_note = ""

            if new_dataset_file.exists():
                with open(new_dataset_file, "r", encoding="utf-8") as f:
                    new_data = json.load(f)
                # Gem records plus gemless granted skills (support-, item- and
                # ascendancy-granted: Dark Consequences, Doom Blast, ...).
                gems = new_data.get("skill_gems", []) + [
                    {**g, "variant_id": g.get("effect_id")} for g in load_granted_skills()
                ]
                # "Companion: Plague Harvester" -> the "Companion: {0}" record
                ranked = rank_name_matches(
                    template_gem_name(spell_name),
                    gems,
                    name_of=lambda g: g.get("name") or "",
                    ids_of=lambda g: (
                        g.get("variant_id") or "",
                        g.get("gem_id") or "",
                        (g.get("granted_effect") or {}).get("effect_id") or "",
                    ),
                )
                # Prefer non-support records: inspect_spell_gem is for active
                # skills, and support gems share words with them.
                non_support = [r for r in ranked if r[0].get("gem_type") != "Support"]
                ranked = non_support or ranked
                if ranked:
                    gem, is_exact = ranked[0]
                    match_note = self._describe_name_match(
                        spell_name, gem, is_exact, [r[0] for r in ranked[1:]]
                    )
                    # Translate the new schema into the legacy-shaped dict the
                    # rest of this handler already understands. Saves a rewrite.
                    ge = gem.get("granted_effect") or {}
                    # Normalize levels: keys are strings in JSON already
                    normalized_levels = {}
                    for lvl_key, lvl in (ge.get("levels") or {}).items():
                        entry = {}
                        if "level_requirement" in lvl:
                            entry["levelRequirement"] = lvl["level_requirement"]
                        if "crit_chance" in lvl:
                            entry["critChance"] = lvl["crit_chance"]
                        if "cooldown" in lvl:
                            entry["cooldown"] = lvl["cooldown"]
                        if "cost" in lvl and isinstance(lvl["cost"], dict):
                            c = lvl["cost"]
                            entry["cost"] = {c.get("type", "Mana"): c.get("value", 0)}
                        # Spirit reservation (campaign C1b): present since
                        # the 0.5-current refresh (data-v0.5.0-r11)
                        if "spirit_reservation_flat" in lvl:
                            entry["spiritReservationFlat"] = lvl["spirit_reservation_flat"]
                        if "reservation_flat" in lvl:
                            entry["reservationFlat"] = lvl["reservation_flat"]
                        # Game-file values (extract_gems_datc64_v3.py overlay)
                        for src_key, dst_key in (
                            ("base_damage", "baseDamage"),
                            ("stat_set_damage", "statSetDamage"),
                            ("base_multiplier", "baseMultiplier"),
                            ("stat_set_base_multiplier", "statSetBaseMultiplier"),
                            ("attack_speed_multiplier", "attackSpeedMultiplier"),
                            ("attack_time_ms", "attackTimeMs"),
                        ):
                            if src_key in lvl:
                                entry[dst_key] = lvl[src_key]
                        if "costs" in lvl and isinstance(lvl["costs"], dict):
                            entry["cost"] = dict(lvl["costs"])
                        normalized_levels[lvl_key] = entry
                    normalized_stat_sets = []
                    for ss in ge.get("stat_sets") or []:
                        nss = {
                            "label": ss.get("label"),
                            "baseEffectiveness": ss.get("base_effectiveness"),
                            "incrementalEffectiveness": ss.get("incremental_effectiveness"),
                        }
                        if ss.get("constant_stats"):
                            nss["constantStats"] = [[k, v] for k, v in ss["constant_stats"].items()]
                        normalized_stat_sets.append(nss)
                    is_granted = gem.get("gem_type") == "Granted"
                    spell_data = {
                        "name": gem.get("name"),
                        "description": gem.get("description"),
                        "skillTypes": ge.get("skill_types") or [],
                        "castTime": ge.get("cast_time"),
                        "levels": normalized_levels,
                        "statSets": normalized_stat_sets,
                        "qualityStats": [],  # not in v1 schema
                        "_new_dataset_extras": {
                            "gem_id": gem.get("gem_id"),
                            "variant_id": gem.get("variant_id"),
                            "gem_type": gem.get("gem_type"),
                            "tier": gem.get("tier"),
                            "natural_max_level": gem.get("natural_max_level"),
                            "requirements": gem.get("requirements"),
                            "weapon_requirements": gem.get("weapon_requirements"),
                            "tags": gem.get("tags") or [],
                            "tag_string": gem.get("tag_string"),
                            "additional_stat_sets": gem.get("additional_stat_sets") or [],
                            "effect_id": ge.get("effect_id"),
                            "granted_by": gem.get("granted_by") or [],
                            "granted_skill_kind": gem.get("granted_skill_kind"),
                            "is_granted": is_granted,
                        },
                    }
                    spell_id = gem.get("gem_id") or gem.get("variant_id")
                    # Build the data-source note from metadata.json if available
                    commit_ref = "PoB2 dev"
                    extracted_at = "?"
                    if new_dataset_meta.exists():
                        try:
                            with open(new_dataset_meta, "r", encoding="utf-8") as mf:
                                meta = json.load(mf)
                            commit_ref = (meta.get("source_commit") or commit_ref)[:12]
                            extracted_at = meta.get("extracted_at", extracted_at)
                        except Exception:
                            pass
                    data_source_note = (
                        f"**Data Source**: data/game/skill_gems/skill_gems.json "
                        f"(PoB2 origin/dev @ {commit_ref}, extracted {extracted_at}; "
                        f"per-level costs, damage, crit, attack multipliers and stat sets "
                        f"from the game's .datc64 files)\n"
                    )
                    if is_granted:
                        data_source_note = (
                            "**Data Source**: data/game/skill_gems/granted_skills.json "
                            "(game .datc64 files: grantedeffects, activeskills, "
                            "grantedeffectstatsetsperlevel)\n"
                        )

            # --- Tier 2: fall back to legacy pob_complete_skills.json ---
            if spell_data is None:
                pob_skills_file = Path(__file__).parent.parent / "data" / "pob_complete_skills.json"

                if not pob_skills_file.exists():
                    return [
                        types.TextContent(
                            type="text",
                            text=(
                                f"# Skill Not Found\n\nNo skill is named '{spell_name}'. "
                                "`list_all_spells` lists them; support gems are in "
                                "`inspect_support_gem`."
                            ),
                        )
                    ]

                with open(pob_skills_file, "r", encoding="utf-8") as f:
                    data = json.load(f)

                # Search for spell by name (case-insensitive) or ID
                skills = data.get("skills", {})

                legacy_ranked = rank_name_matches(
                    spell_name,
                    [(sid, sk) for sid, sk in skills.items() if isinstance(sk, dict)],
                    name_of=lambda pair: pair[1].get("name", ""),
                    ids_of=lambda pair: (pair[0],),
                )
                if legacy_ranked:
                    (spell_id, spell_data), is_exact = legacy_ranked[0]
                    match_note = self._describe_name_match(
                        spell_name,
                        spell_data,
                        is_exact,
                        [pair[1] for pair, _exact in legacy_ranked[1:]],
                    )

                if not spell_data:
                    # Did-you-mean suggestions (P2 / #115). Pool names from
                    # both skill_gems and the legacy file.
                    pool = []
                    if new_dataset_file.exists():
                        try:
                            with open(new_dataset_file, "r", encoding="utf-8") as f:
                                sg = json.load(f)
                            for gem in sg.get("skill_gems", []):
                                # Skip supports — inspect_support_gem handles those.
                                if gem.get("gem_type") == "Support":
                                    continue
                                n = gem.get("name")
                                if n:
                                    pool.append(n)
                        except Exception:
                            pass
                    for skill in skills.values():
                        if isinstance(skill, dict):
                            n = skill.get("name")
                            if n:
                                pool.append(n)
                    suggestions = did_you_mean(spell_name, pool, k=5)
                    if suggestions:
                        response = (
                            f"# Spell Gem Not Found\n\n"
                            f"No exact match for '{spell_name}'. Did you mean:\n\n"
                        )
                        for name in suggestions:
                            response += f"- {name}\n"
                        response += (
                            f"\nCall ``inspect_spell_gem`` with one of these "
                            f"names for full stats.\n"
                        )
                    else:
                        response = (
                            f"Spell gem '{spell_name}' not found in either "
                            f"data/game/skill_gems/ or data/pob_complete_skills.json, "
                            f"and no close name candidates. ``list_all_spells`` "
                            f"will enumerate every spell.\n"
                        )
                    return [types.TextContent(type="text", text=response)]

                data_source_note = (
                    f"**Data Source**: data/pob_complete_skills.json "
                    f"(Path of Building legacy data, "
                    f"{data.get('metadata', {}).get('extraction_date', 'Unknown date')} "
                    f"— pre-0.5; not yet in data/game/skill_gems/)\n"
                )

            # --- Tier 1c: v2 enrichment ---
            # When skill_gems_v2.json carries a record for this spell, merge in
            # the rich numeric data the v1 join view doesn't have: per-statSet
            # constantStats, per-level damage arrays, and qualityStats. This is
            # purely additive — if v2 lookup misses we keep the v1 view.
            v2_skill: Optional[Dict[str, Any]] = None
            try:
                try:
                    from .calculator.v2_spell_db import get_v2_skill_record
                except ImportError:
                    from src.calculator.v2_spell_db import get_v2_skill_record
                # Look up v2 by the RESOLVED name so the stats always belong to
                # the same gem as the header (a raw-query lookup let v2 pick
                # "Sunder" while v1 had picked "Elemental Sundering").
                extras = spell_data.get("_new_dataset_extras") or {}
                v2_skill = None
                if extras.get("effect_id"):
                    v2_skill = get_v2_skill_record(extras["effect_id"])
                if v2_skill is None:
                    v2_skill = get_v2_skill_record(spell_data.get("name") or spell_name)
            except Exception:
                v2_skill = None

            if v2_skill:
                add_use_details(spell_data.get("levels") or {}, v2_skill.get("levels"))
                # qualityStats: the v1 join view leaves these empty; v2 carries
                # them as a list of [stat_id, per_quality_value] pairs.
                if v2_skill.get("qualityStats"):
                    spell_data["qualityStats"] = v2_skill["qualityStats"]

                # statSets enrichment: v1 ships {label, baseEffectiveness,
                # incrementalEffectiveness}. v2 adds {constantStats, stats,
                # levels (per-level damage arrays)}. Align by index — both
                # extractions order statSets the same way (PoB source order).
                v2_statsets = v2_skill.get("statSets") or []
                v1_statsets = spell_data.get("statSets") or []
                for i, ss in enumerate(v1_statsets):
                    if i < len(v2_statsets):
                        v2_ss = v2_statsets[i]
                        if isinstance(v2_ss, dict):
                            for k in (
                                "constantStats",
                                "stats",
                                "levels",
                                "damageIncrementalEffectiveness",
                            ):
                                if v2_ss.get(k) is not None and ss.get(k) is None:
                                    ss[k] = v2_ss[k]
                # If v1 had no statSets at all, fall back to v2's directly
                if not v1_statsets and v2_statsets:
                    spell_data["statSets"] = v2_statsets

                # Stamp the enrichment source so the response note reflects it.
                if data_source_note:
                    data_source_note = data_source_note.rstrip() + (
                        " + data/game/skill_gems/skill_gems_v2.json "
                        "(constantStats / per-level damage / qualityStats enrichment)\n"
                    )

            # Format response
            response = f"# {spell_data.get('name', spell_name)}\n\n"
            response += match_note
            response += f"**ID**: {spell_id}\n"

            # Description
            if spell_data.get("description"):
                response += f"**Description**: {spell_data['description']}\n\n"

            # Gem metadata block — only from new dataset (Gems.lua-sourced)
            extras = spell_data.get("_new_dataset_extras")
            if extras and extras.get("granted_by"):
                response += self._format_granted_by(extras["granted_by"], extras.get("is_granted"))
            if extras and extras.get("is_granted"):
                response += "**Granted Skill** (no gem of its own; game .datc64 data):\n"
                if extras.get("granted_skill_kind"):
                    response += f"  - Kind: {extras['granted_skill_kind']}\n"
                if extras.get("effect_id"):
                    response += f"  - Granted Effect: {extras['effect_id']}\n"
                response += (
                    "  - Level: follows the granting gem/item; no level requirement of its own\n\n"
                )
            elif extras:
                response += "**Gem Metadata** (PoB2 Gems.lua):\n"
                if extras.get("gem_type"):
                    response += f"  - Gem Type: {extras['gem_type']}\n"
                if extras.get("tier") is not None:
                    response += f"  - Tier: {extras['tier']}\n"
                if extras.get("natural_max_level") is not None:
                    response += f"  - Natural Max Level: {extras['natural_max_level']}\n"
                if extras.get("requirements"):
                    weights = extras["requirements"]
                    named = [a.capitalize() for a in ATTRIBUTES if weights.get(a)]
                    if named:
                        response += f"  - Attributes: {', '.join(named)}\n"
                if extras.get("weapon_requirements"):
                    response += f"  - Weapon Requirements: {extras['weapon_requirements']}\n"
                if extras.get("tag_string"):
                    response += f"  - Tag String: {extras['tag_string']}\n"
                if extras.get("tags"):
                    response += f"  - Tags: {', '.join(extras['tags'])}\n"
                if extras.get("additional_stat_sets"):
                    response += (
                        f"  - Additional Stat Sets: {', '.join(extras['additional_stat_sets'])}\n"
                    )
                response += "\n"

            # Skill types (tags)
            if spell_data.get("skillTypes"):
                response += f"**Skill Types**: {', '.join(spell_data['skillTypes'])}\n"

            # Weapon types
            if spell_data.get("weaponTypes"):
                response += f"**Weapon Types**: {', '.join(spell_data['weaponTypes'])}\n"

            # Cast time
            if spell_data.get("castTime"):
                if uses_weapon_time(spell_data.get("skillTypes") or [], spell_data["castTime"]):
                    response += "**Attack Time**: that of your weapon\n\n"
                else:
                    response += f"**Cast Time**: {spell_data['castTime']}s\n\n"

            # Per-level stats (requested level, else L1, L10, L20)
            levels = spell_data.get("levels", {})
            shown_levels: List[str] = []
            if levels:
                wanted = [requested_level] if requested_level else [1, 10, 20]
                for lvl in wanted:
                    k = level_key(levels, lvl)
                    if k is not None and k not in shown_levels:
                        shown_levels.append(k)
                if requested_level and str(requested_level) not in levels:
                    response += (
                        f"> Level {requested_level} is not in the data; "
                        f"showing level {shown_levels[0] if shown_levels else 'none'}.\n\n"
                    )
            if levels and shown_levels:
                response += "**Per-Level Stats**:\n"
                for level_key_str in shown_levels:
                    if level_key_str in levels:
                        level_data = levels[level_key_str]
                        response += f"\nLevel {level_key_str}:\n"

                        # Level requirement
                        if "levelRequirement" in level_data:
                            needed = requirement_text(
                                level_data["levelRequirement"], (extras or {}).get("requirements")
                            )
                            response += f"  - Requires: {needed}\n"

                        # Attack damage effectiveness (game file; PoB baseMultiplier)
                        if "baseMultiplier" in level_data:
                            bm = float(level_data["baseMultiplier"])
                            response += (
                                f"  - Attack Damage: {bm * 100:.0f}% of base "
                                f"(base multiplier {bm:.2f})\n"
                            )
                        if "attackSpeedMultiplier" in level_data:
                            asm = level_data["attackSpeedMultiplier"]
                            response += (
                                f"  - Attack Speed: {abs(asm)}% "
                                f"{'more' if asm > 0 else 'less'} "
                                f"(attack speed multiplier {asm:+d}%)\n"
                            )
                        if "attackTimeMs" in level_data:
                            response += (
                                f"  - Attack Time: {level_data['attackTimeMs'] / 1000:.2f}s\n"
                            )
                        if level_data.get("additionalAttackTime"):
                            response += (
                                f"  - Added Attack Time: +{level_data['additionalAttackTime']:g}s\n"
                            )
                        response += self._format_level_damage(level_data, spell_data)

                        # Mana/resource cost
                        if "cost" in level_data:
                            costs = level_data["cost"]
                            cost_parts = [cost_text(k, v) for k, v in costs.items()]
                            response += f"  - Cost: {', '.join(cost_parts)}\n"

                        # Spirit reservation (persistent skills / meta gems —
                        # campaign C1b; the answer to "what does this reserve")
                        if "spiritReservationFlat" in level_data:
                            response += (
                                f"  - Spirit Reservation: {level_data['spiritReservationFlat']}\n"
                            )
                        if "reservationFlat" in level_data:
                            response += f"  - Reservation: {level_data['reservationFlat']}\n"

                        # Crit chance
                        if "critChance" in level_data:
                            response += f"  - Crit Chance: {level_data['critChance']}%\n"

                        # Cooldown
                        if "cooldown" in level_data:
                            uses = level_data.get("storedUses") or 1
                            stored = f" ({uses} uses)" if uses > 1 else ""
                            response += f"  - Cooldown: {level_data['cooldown']}s{stored}\n"

                response += "\n"

            # StatSets (damage effectiveness, constantStats)
            stat_sets = spell_data.get("statSets", [])
            # Drop entries where both label and baseEffectiveness are unset — these are
            # placeholder slots in the v1 skill_gems schema; surfacing them as "None: None%"
            # is noise. The legacy pob_complete_skills.json doesn't have this problem.
            stat_sets = [
                s
                for s in stat_sets
                if s.get("label") is not None or s.get("baseEffectiveness") is not None
            ]
            if stat_sets:
                response += "**Stat Sets**:\n"
                for i, stat_set in enumerate(stat_sets):
                    label = stat_set.get("label") or f"Set {i+1}"
                    response += f"\n{label}:\n"

                    # Damage effectiveness
                    base_eff = stat_set.get("baseEffectiveness")
                    if base_eff is not None:
                        # Round noisy floats from the v1 extractor (e.g. 1.5199999809265)
                        try:
                            base_eff_disp = round(float(base_eff), 4)
                        except (TypeError, ValueError):
                            base_eff_disp = base_eff
                        response += f"  - Base Effectiveness: {base_eff_disp}\n"
                        incr_eff = stat_set.get("incrementalEffectiveness")
                        if incr_eff:
                            try:
                                incr_eff_disp = round(float(incr_eff), 4)
                            except (TypeError, ValueError):
                                incr_eff_disp = incr_eff
                            response += (
                                f"  - Incremental Effectiveness: {incr_eff_disp} per level\n"
                            )

                    # Constant stats (built-in modifiers) — from v2 enrichment
                    # or legacy pob_complete_skills.json.
                    const_stats = stat_set.get("constantStats", [])
                    pairs = [s for s in const_stats if isinstance(s, list) and len(s) >= 2]
                    in_words, unworded = skill_lines(
                        {**switches(stat_set), **{s[0]: s[1] for s in pairs}}
                    )
                    in_words = [line for line in in_words if "DNT" not in line]
                    if const_stats or in_words:
                        response += f"  - Built-in Modifiers:\n"
                        response += "".join(f"    - {line}\n" for line in in_words)
                        const_stats = [s for s in pairs if s[0] in unworded]
                        for stat in const_stats[:10]:  # Limit to first 10
                            if isinstance(stat, list) and len(stat) >= 2:
                                stat_id, value = stat[0], stat[1]
                                response += f"    - {stat_id}: {value}\n"
                        if len(const_stats) > 10:
                            response += f"    - ... and {len(const_stats) - 10} more\n"

                    # Per-level scaling stats — list of names from the v2 stats
                    # field, paired with sampled damage values at L1 / L10 / L20
                    # from the v2 levels[] array. Skipped silently when v2
                    # enrichment didn't fire.
                    v2_stats_list = stat_set.get("stats") or []
                    v2_levels = stat_set.get("levels") or []
                    if v2_stats_list and v2_levels:
                        response += f"  - Per-Level Scaling Stats:\n"
                        sample_levels = [requested_level] if requested_level else [1, 10, 20]

                        def _level_entry(game_level: int):
                            # v2 keeps levels as a list (index = level - 1); the
                            # legacy file keeps a dict with string keys. Indexing
                            # the dict with an int raised KeyError ("Error: 0"
                            # for Doom Blast / Plague Burst).
                            if isinstance(v2_levels, dict):
                                return v2_levels.get(str(game_level))
                            if 0 < game_level <= len(v2_levels):
                                return v2_levels[game_level - 1]
                            return None

                        for stat_idx, stat_name in enumerate(v2_stats_list[:6]):
                            samples: List[str] = []
                            # Each level entry is a dict {"1": val, "2": val, ...}
                            # where the string-keyed positional index maps to the
                            # stats[] list position (1-indexed).
                            stat_key = str(stat_idx + 1)
                            for game_level in sample_levels:
                                entry = _level_entry(game_level)
                                if isinstance(entry, dict) and stat_key in entry:
                                    samples.append(f"L{game_level}={entry[stat_key]}")
                            if samples:
                                response += f"    - {stat_name}: " + ", ".join(samples) + "\n"
                            else:
                                response += f"    - {stat_name}\n"
                        if len(v2_stats_list) > 6:
                            response += f"    - ... and {len(v2_stats_list) - 6} more\n"

                response += "\n"

            # Quality stats
            quality_stats = spell_data.get("qualityStats", [])
            if quality_stats:
                response += "**Quality Stats**:\n"
                for stat in quality_stats:
                    if isinstance(stat, list) and len(stat) >= 2:
                        stat_id, value = stat[0], stat[1]
                        response += f"  - {stat_id}: {value} per 1% quality\n"
                response += "\n"

            response += data_source_note

            # Provenance banner: source already in data_source_note above,
            # but make the tier explicit + add the data-version stamp.
            is_granted_record = bool(
                (spell_data.get("_new_dataset_extras") or {}).get("is_granted")
            )
            response += "\n" + format_provenance(
                CANONICAL,
                source=(
                    "data/game/skill_gems/granted_skills.json"
                    if is_granted_record
                    else "data/game/skill_gems/skill_gems.json"
                ),
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting spell gem: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_list_all_supports(self, args: dict) -> List[types.TextContent]:
        """List all support gems with filtering, sorting, pagination, and output format options."""
        try:
            from src.utils.response_formatter import (
                SUPPORT_GEM_FIELDS,
                PaginationMeta,
                compact_json,
                filter_fields,
                format_list_response,
            )

            filter_tags = args.get("filter_tags", [])
            min_spirit = args.get("min_spirit")
            max_spirit = args.get("max_spirit")
            sort_by = args.get("sort_by", "name")
            limit = args.get("limit", 20)
            offset = args.get("offset", 0)
            detail = args.get("detail", "standard")
            output_format = args.get("format", "markdown")

            # Use FreshDataProvider as Single Source of Truth
            fresh_provider = get_fresh_data_provider()
            support_gems = fresh_provider.get_all_support_gems()

            # Extract and filter supports
            support_rules = load_rule_data()
            all_supports = []
            for support_id, support_data in support_gems.items():
                if not isinstance(support_data, dict) or "display_name" not in support_data:
                    continue
                if support_rules.has_no_gem(support_data):
                    continue

                spirit_cost = support_data.get("spirit_cost", 0) or 0

                # Apply filters
                if filter_tags:
                    if not has_any_tag(support_data.get("tags") or [], filter_tags):
                        continue

                if min_spirit is not None and spirit_cost < min_spirit:
                    continue
                if max_spirit is not None and spirit_cost > max_spirit:
                    continue

                # Get key effects for display
                effects = support_data.get("effects", {})
                in_words = support_effect_lines(support_data)[0]
                effect_summary = "; ".join(in_words[:3])
                if effects and not in_words:
                    key_effects = []
                    for k, v in list(effects.items())[:2]:
                        if isinstance(v, bool):
                            key_effects.append(k.replace("_", " ").title())
                        else:
                            key_effects.append(f"{k.replace('_', ' ').title()}: {v}")
                    effect_summary = ", ".join(key_effects)

                damage_multiplier, damage_stats = support_damage_multiplier(effects)
                all_supports.append(
                    {
                        "name": support_data["display_name"],
                        "damage_multiplier": round(damage_multiplier, 4),
                        "damage_stats": damage_stats,
                        "tags": support_data.get("tags") or [],
                        "tier": support_data.get("tier", "?"),
                        "spirit_cost": spirit_cost,
                        "effect_summary": effect_summary,
                        "effects": effects,
                        "compatible_with": support_data.get("compatible_with", []),
                        "requirements": support_data.get("requirements", {}),
                        "acquisition": support_data.get("acquisition", ""),
                    }
                )

            # Sort
            if sort_by == "spirit_cost":
                all_supports.sort(key=lambda x: x["spirit_cost"])
            elif sort_by == "damage_multiplier":
                # Highest listed final-damage multiplier first (effects stats
                # containing "damage_+%_final"); ties by name.
                all_supports.sort(key=lambda x: (-x["damage_multiplier"], x["name"]))
            elif sort_by == "tier":
                all_supports.sort(
                    key=lambda x: (
                        (x["tier"] if isinstance(x["tier"], int) else 0) or 99,
                        x["name"],
                    )
                )
            else:
                all_supports.sort(key=lambda x: x["name"])

            # Pagination
            total = len(all_supports)
            paginated = all_supports[offset : offset + limit]
            meta = PaginationMeta(total=total, limit=limit, offset=offset, showing=len(paginated))

            # Filter by detail level
            filtered = [filter_fields(s, detail, SUPPORT_GEM_FIELDS) for s in paginated]

            # Format response
            if output_format == "compact":
                response = compact_json({"results": filtered, "meta": meta.to_dict()})
            else:
                response = format_list_response(
                    filtered,
                    meta,
                    "Support Gems",
                    item_formatter=lambda s: self._format_support_item(s, detail),
                )
                known_tags = (t for s in support_gems.values() for t in s.get("tags") or [])
                response = unknown_tags_note(filter_tags or [], known_tags) + response

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing supports: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _format_support_item(self, sup: dict, detail: str) -> str:
        """Format a single support gem for markdown output."""
        if detail == "summary":
            return f"- {sup.get('name', 'Unknown')} (T{sup.get('tier', '?')})\n"

        # Tier 0 in the data means the game files give none.
        result = f"**{sup.get('name', 'Unknown')}** (Tier {sup.get('tier') or 'unknown'})\n"
        if detail in ("standard", "full"):
            result += (
                f"  Spirit: {sup.get('spirit_cost', 0)}, Tags: {', '.join(sup.get('tags') or [])}\n"
            )
            multiplier = sup.get("damage_multiplier")
            if multiplier is not None and abs(multiplier - 1.0) > 1e-9:
                result += f"  Listed damage multiplier: x{multiplier:.3f} (damage_+%_final stats)\n"
            if sup.get("effect_summary"):
                result += f"  Effects: {sup['effect_summary']}\n"
        if detail == "full" and sup.get("effects"):
            result += f"  Full Effects: {sup['effects']}\n"
        result += "\n"
        return result

    async def _handle_list_all_spells(self, args: dict) -> List[types.TextContent]:
        """List all spell/active skill gems with filtering, sorting, pagination, and output format options.

        Prefers the fresh data/game/skill_gems/skill_gems.json (Patch 0.5). Falls back
        to legacy data/pob_complete_skills.json (Dec 2025) if the new dataset is missing.
        """
        try:
            try:
                from .calculator.v2_spell_db import resolve_spell_from_v2
            except ImportError:
                from src.calculator.v2_spell_db import resolve_spell_from_v2
            from src.utils.response_formatter import (
                SPELL_GEM_FIELDS,
                PaginationMeta,
                compact_json,
                filter_fields,
                format_list_response,
            )

            filter_element = args.get("filter_element")
            filter_tags = args.get("filter_tags", [])
            min_damage = args.get("min_damage")
            sort_by = args.get("sort_by", "name")
            limit = args.get("limit", 20)
            offset = args.get("offset", 0)
            detail = args.get("detail", "standard")
            output_format = args.get("format", "markdown")
            include_granted = bool(args.get("include_granted", False))
            gem_types = {
                str(t).lower() for t in (args.get("gem_types") or ["Spell"]) if str(t).strip()
            } or {"spell"}

            all_spells = []
            known_tags: set = set()
            canonical_records = 0

            # --- Tier 1: prefer the fresh 0.5 dataset ---
            new_dataset_file = (
                Path(__file__).parent.parent / "data" / "game" / "skill_gems" / "skill_gems.json"
            )

            if new_dataset_file.exists():
                with open(new_dataset_file, "r", encoding="utf-8") as f:
                    new_data = json.load(f)
                # Active-spell selection: gem_type == 'Spell' (PoB2's own categorization).
                # This is intentionally narrower than the old "any gem with cast_time" —
                # it matches the dataset's authoritative Gems.lua classification.
                candidates = list(new_data.get("skill_gems", []))
                canonical_records = len(candidates)
                if include_granted:
                    candidates += load_granted_skills()
                known_kinds = {
                    (
                        g.get("granted_skill_kind")
                        if g.get("gem_type") == "Granted"
                        else g.get("gem_type")
                    )
                    or ""
                    for g in candidates
                } - {""}
                unknown = gem_types - {k.lower() for k in known_kinds}
                if unknown:
                    return [
                        types.TextContent(
                            type="text",
                            text=(
                                f"Error: unknown gem_types {sorted(unknown)}. "
                                f"Known: {', '.join(sorted(known_kinds))}"
                            ),
                        )
                    ]
                for gem in candidates:
                    is_granted = gem.get("gem_type") == "Granted"
                    kind = gem.get("granted_skill_kind") if is_granted else gem.get("gem_type")
                    if (kind or "").lower() not in gem_types:
                        continue
                    ge = gem.get("granted_effect") or {}
                    skill_types = ge.get("skill_types") or []
                    known_tags.update(skill_types)

                    if filter_tags:
                        if not has_any_tag(skill_types, filter_tags):
                            continue

                    levels = ge.get("levels") or {}
                    # Level 20, else the highest level below it (granted skills
                    # can have fewer levels).
                    k20 = level_key(levels, 20)
                    lvl20 = (levels.get(k20) if k20 else None) or levels.get("1") or {}
                    cost = lvl20.get("cost") or {}
                    # v1 schema: cost is {type: 'Mana', value: N}
                    mana_cost = cost.get("value", 0) if cost.get("type") == "Mana" else 0
                    cost_type = cost.get("type") or "Mana"

                    # Base damage at gem level 20 from the game files
                    # (src/data/skill_damage.py); None for skills without it.
                    dmg = get_base_damage(ge.get("effect_id") or "", 20)
                    cast_time = ge.get("cast_time") or 0
                    if dmg is None:
                        # Blazing Glare's level data is not in the extracted table;
                        # use what calculate_character_dps falls back to.
                        v2 = resolve_spell_from_v2(ge.get("effect_id") or "", gem_level=20)
                        if v2 and v2["damage_types"]:
                            hit = (v2["base_damage_min"], v2["base_damage_max"])
                            dmg = SkillBaseDamage(v2["name"], 20, hit={v2["damage_types"][0]: hit})
                    avg_hit = dmg.average_hit if dmg else 0.0
                    dot_dps = dmg.total_dot_per_second if dmg else 0.0
                    base_dps = (avg_hit / cast_time if cast_time else 0.0) + dot_dps

                    elements = damage_elements(skill_types, dmg.damage_types if dmg else [])
                    if filter_element and filter_element.title() not in elements:
                        continue
                    element = "/".join(elements) or "no damage type"

                    if min_damage is not None and avg_hit < min_damage:
                        continue

                    granted_by = [
                        self._describe_granted_source(src) for src in gem.get("granted_by") or []
                    ]
                    all_spells.append(
                        {
                            "name": gem.get("name"),
                            "id": gem.get("gem_id")
                            or gem.get("variant_id")
                            or gem.get("effect_id"),
                            "gem_type": "Granted" if is_granted else gem.get("gem_type"),
                            "granted_by": granted_by,
                            "element": element,
                            "tags": skill_types,
                            # Attack damage effectiveness at level 20 (game file)
                            "base_multiplier": lvl20.get("base_multiplier", 0) or 0,
                            "attack_speed_multiplier": lvl20.get("attack_speed_multiplier", 0),
                            "base_hit_min": sum(lo for lo, _ in dmg.hit.values()) if dmg else 0,
                            "base_hit_max": sum(hi for _, hi in dmg.hit.values()) if dmg else 0,
                            "average_hit": round(avg_hit, 1),
                            "dot_per_second": round(dot_dps, 1),
                            "base_dps": round(base_dps, 1),
                            "damage_types": dmg.damage_types if dmg else [],
                            "cast_time": cast_time,
                            "mana_cost": mana_cost,
                            "cost_type": cost_type,
                            "cost": cost.get("value"),
                            "description": "",  # not in v1 schema
                            "skill_types": skill_types,
                            "levels": levels,
                        }
                    )

            # --- Tier 2: legacy fallback if the new dataset is missing or empty.
            # Not when its filters simply matched nothing: the legacy file
            # ignores gem_types / include_granted and would return the wrong set.
            if not canonical_records:
                pob_skills_file = Path(__file__).parent.parent / "data" / "pob_complete_skills.json"

                if not pob_skills_file.exists():
                    return [
                        types.TextContent(
                            type="text",
                            text=(
                                "Error: neither data/game/skill_gems/skill_gems.json "
                                "nor data/pob_complete_skills.json available"
                            ),
                        )
                    ]

                with open(pob_skills_file, "r", encoding="utf-8") as f:
                    data = json.load(f)

                skills = data.get("skills", {})

                for skill_id, skill_data in skills.items():
                    if not isinstance(skill_data, dict):
                        continue
                    if skill_data.get("hidden"):
                        continue

                    name = skill_data.get("name", skill_id)
                    skill_types = skill_data.get("skillTypes", [])
                    known_tags.update(skill_types)

                    if filter_tags:
                        if not has_any_tag(skill_types, filter_tags):
                            continue

                    levels = skill_data.get("levels", {})
                    level_20_data = levels.get("20", levels.get("1", {}))
                    cast_time = skill_data.get("castTime", 0)
                    base_mult = level_20_data.get("baseMultiplier", 0)
                    cost = level_20_data.get("cost", {})
                    mana_cost = cost.get("Mana", 0)

                    element = "Physical"
                    for st in skill_types:
                        if st in ["Fire", "Cold", "Lightning", "Chaos"]:
                            element = st
                            break

                    if filter_element and element.lower() != filter_element.lower():
                        continue

                    all_spells.append(
                        {
                            "name": name,
                            "id": skill_id,
                            "element": element,
                            "tags": skill_types,
                            "base_multiplier": base_mult,
                            "cast_time": cast_time,
                            "mana_cost": mana_cost,
                            "description": skill_data.get("description", ""),
                            "skill_types": skill_types,
                            "levels": levels,
                        }
                    )

            # Sort. base_damage / dps use level-20 game-file base damage when the
            # canonical dataset is loaded; the legacy fallback only has base_multiplier.
            if sort_by == "dps":
                all_spells.sort(key=lambda x: x.get("base_dps", 0), reverse=True)
            elif sort_by == "base_damage":
                all_spells.sort(
                    key=lambda x: (x.get("average_hit", 0) or 0, x.get("dot_per_second", 0) or 0),
                    reverse=True,
                )
            elif sort_by == "base_multiplier":
                all_spells.sort(key=lambda x: x["base_multiplier"], reverse=True)
            elif sort_by == "cast_time":
                all_spells.sort(key=lambda x: x["cast_time"] if x["cast_time"] > 0 else 999)
            elif sort_by == "mana_cost":
                all_spells.sort(key=lambda x: x["mana_cost"], reverse=True)
            else:
                all_spells.sort(key=lambda x: x["name"])

            # Pagination
            total = len(all_spells)
            paginated = all_spells[offset : offset + limit]
            meta = PaginationMeta(total=total, limit=limit, offset=offset, showing=len(paginated))

            # Filter by detail level
            filtered = [filter_fields(s, detail, SPELL_GEM_FIELDS) for s in paginated]

            # Format response
            if output_format == "compact":
                response = compact_json({"results": filtered, "meta": meta.to_dict()})
            else:
                response = format_list_response(
                    filtered,
                    meta,
                    "Spell Gems" if gem_types == {"spell"} and not include_granted else "Skills",
                    item_formatter=lambda s: self._format_spell_item(s, detail),
                )
                response = unknown_tags_note(filter_tags or [], known_tags) + response
                if sort_by in ("dps", "base_damage"):
                    response += (
                        "\n_Base DPS = average base hit / cast time + base damage over time, "
                        "gem level 20, from the game files. It ignores supports, gear, passives, "
                        "chains, projectile count, stages, cooldowns and enemy mitigation, so "
                        "it ranks raw gem damage, not real DPS. Spells without base damage "
                        "(curses, buffs, meta gems) sort last. For real DPS use the live PoB "
                        "bridge (pob_get_calcs)._\n"
                    )
                    if "attack" in gem_types:
                        response += (
                            "_Attacks hit with the weapon's damage, which is not counted here: only "
                            "their own damage over time is. Rank attacks with rank_damage_builds._\n"
                        )

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing spells: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    @staticmethod
    def _describe_granted_source(src: dict) -> str:
        """One granted_by entry as text, e.g. "Doedre's Undoing (support gem)"."""
        kind = src.get("type")
        if kind == "support":
            return f"{src.get('name')} (support gem)"
        if kind == "gem":
            return f"{src.get('name')} (skill gem)"
        if kind == "passive":
            return f"{src.get('name')} (passive / ascendancy node {src.get('node_id')})"
        if kind == "item_mod":
            uniques = src.get("uniques") or []
            if uniques:
                return f"{', '.join(uniques)} (unique item mod {src.get('mod_id')})"
            return f"item mod {src.get('mod_id')}"
        if kind == "base_item":
            return f"{src.get('name')} (base item)"
        return str(src.get("name") or src)

    def _format_granted_by(self, sources: List[dict], is_granted: bool) -> str:
        """The "Granted By" lines of inspect_spell_gem."""
        lines = [f"  - {self._describe_granted_source(s)}" for s in sources]
        text = "**Granted By**:\n" + "\n".join(lines) + "\n"
        if any(s.get("uniques_source") for s in sources):
            text += (
                "  _Unique names come from PoB Export mod membership (the game client "
                "does not ship the unique-to-mod link)._\n"
            )
        if is_granted:
            text += (
                "  _This skill has no gem of its own: socket or equip the source above "
                "to get it._\n"
            )
        return text + "\n"

    @staticmethod
    def _format_level_damage(level_data: dict, spell_data: dict) -> str:
        """Base damage of one level: stat set 1 hits/DoT, then later stat sets.

        Game-file values (grantedeffectstatsetsperlevel.datc64). DoT is shown
        per second (the file stores damage per minute).
        """
        labels = [
            (ss.get("label") or f"Set {i + 1}")
            for i, ss in enumerate(spell_data.get("statSets") or [])
            if isinstance(ss, dict)
        ]

        def describe(base_damage: dict) -> str:
            dmg = parse_base_damage("", 0, base_damage or {})
            parts = [
                f"{dtype.title()} {lo:,}-{hi:,}" for dtype, (lo, hi) in sorted(dmg.hit.items())
            ]
            parts += [
                f"{dtype.title()} {dps:,.1f}/s over time"
                for dtype, dps in sorted(dmg.dot_per_second.items())
            ]
            return ", ".join(parts)

        out = ""
        primary = describe(level_data.get("baseDamage") or {})
        if primary:
            label = labels[0] if labels else "Set 1"
            out += f"  - Base Damage ({label}): {primary}\n"
        for idx, dmg in sorted(
            (level_data.get("statSetDamage") or {}).items(), key=lambda kv: int(kv[0])
        ):
            text = describe(dmg)
            if text:
                n = int(idx)
                label = labels[n - 1] if 0 < n <= len(labels) else f"Set {n}"
                out += f"  - Base Damage ({label}): {text}\n"
        for idx, bm in sorted(
            (level_data.get("statSetBaseMultiplier") or {}).items(), key=lambda kv: int(kv[0])
        ):
            n = int(idx)
            label = labels[n - 1] if 0 < n <= len(labels) else f"Set {n}"
            out += f"  - Attack Damage ({label}): {float(bm) * 100:.0f}% of base\n"
        return out

    def _format_spell_item(self, spell: dict, detail: str) -> str:
        """Format a single spell gem for markdown output."""
        if detail == "summary":
            return f"- {spell.get('name', 'Unknown')} ({spell.get('element', 'Physical')})\n"

        if spell.get("average_hit") or spell.get("dot_per_second"):
            parts = []
            if spell.get("average_hit"):
                parts.append(
                    f"hit {spell['base_hit_min']:,}-{spell['base_hit_max']:,} "
                    f"(avg {spell['average_hit']:,.0f})"
                )
            if spell.get("dot_per_second"):
                parts.append(f"DoT {spell['dot_per_second']:,.0f}/s")
            parts.append(f"base DPS {spell['base_dps']:,.0f}")
            mult_str = None
            damage_line = "  Damage @20: " + ", ".join(parts) + "\n"
        else:
            damage_line = ""
            mult_str = (
                f"{spell.get('base_multiplier', 0):.1f}x"
                if spell.get("base_multiplier", 0) > 0
                else "N/A"
            )
        cast_str = f"{spell['cast_time']:g}s" if spell.get("cast_time", 0) > 0 else "N/A"
        if uses_weapon_time(spell.get("tags") or [], spell.get("cast_time")):
            cast_str = "weapon's attack time"
        cost = spell.get("cost", spell.get("mana_cost"))  # Bitter Dead costs Ward, not Mana
        cost_str = cost_text(spell.get("cost_type") or "Mana", "N/A" if cost is None else cost)

        result = f"**{spell.get('name', 'Unknown')}** ({spell.get('element', 'Physical')})\n"
        if spell.get("gem_type") == "Granted":
            result += f"  Granted skill (no gem) - from: {'; '.join(spell.get('granted_by') or []) or '?'}\n"
        elif spell.get("granted_by"):
            result += f"  Also granted by: {'; '.join(spell['granted_by'])}\n"
        if mult_str is None:
            result += f"  Cast: {cast_str}, {cost_str}\n" + damage_line
        else:
            asm = spell.get("attack_speed_multiplier") or 0
            asm_str = f", Attack Speed: {asm:+d}%" if asm else ""
            result += f"  Base Mult: {mult_str}{asm_str}, Cast: {cast_str}, {cost_str}\n"
        if spell.get("tags"):
            result += f"  Tags: {', '.join(spell['tags'][:4])}\n"
        result += "\n"
        return result

    # ============================================================================
    # TIER 2 DEBUGGING TOOL HANDLERS
    # ============================================================================

    async def _handle_trace_support_selection(self, args: dict) -> List[types.TextContent]:
        """Trace how support gems were selected"""
        try:
            spell_name = args.get("spell_name")
            max_spirit = args.get("max_spirit", 100)
            num_supports = args.get("num_supports", 5)
            goal = args.get("goal", "dps")

            if not spell_name:
                return [types.TextContent(type="text", text="Error: spell_name is required")]

            # Call with trace enabled
            result = self.gem_synergy_calculator.find_best_combinations(
                spell_name=spell_name,
                max_spirit=max_spirit,
                num_supports=num_supports,
                optimization_goal=goal,
                return_trace=True,
            )

            if isinstance(result, dict) and "trace" in result:
                trace = result["trace"]
                results = result["results"]

                response = f"# Support Selection Trace: {spell_name}\n\n"

                if not trace["spell_found"]:
                    response += f"X Spell '{spell_name}' not found in database\n"
                    return [types.TextContent(type="text", text=response)]

                response += f"**Optimization Goal**: {trace['optimization_goal']}\n\n"

                response += "## Step 1: Compatible Support Filtering\n"
                response += f"- Found {trace['compatible_supports_count']} compatible supports\n"
                if trace["compatible_supports"]:
                    response += f"- Examples: {', '.join(trace['compatible_supports'][:10])}\n"
                response += "\n"

                response += "## Step 2: Combination Generation\n"
                response += f"- Total combinations tested: {trace['total_combinations']:,}\n"
                response += f"- Valid combinations: {trace['valid_combinations']:,}\n"
                response += f"- Invalid combinations (incompatible gems): {trace['invalid_combinations']:,}\n"
                response += f"- Filtered by spirit budget: {trace['spirit_filtered']:,}\n"
                response += "\n"

                response += "## Step 3: Top Result\n"
                if results:
                    top = results[0]
                    response += f"- Best DPS: {trace.get('top_result_dps', top.total_dps):.1f}\n"
                    response += f"- Support combination: {', '.join(top.support_names)}\n"
                    response += f"- Spirit cost: {top.total_spirit}\n"
                else:
                    response += "- No valid combinations found\n"

                return [types.TextContent(type="text", text=response)]
            else:
                return [types.TextContent(type="text", text="Error: Trace data not available")]

        except Exception as e:
            logger.error(f"Error tracing support selection: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_trace_dps_calculation(self, args: dict) -> List[types.TextContent]:
        """Trace step-by-step DPS calculation"""
        try:
            spell_name = args.get("spell_name")
            support_gems = args.get("support_gems", [])
            character_mods = args.get("character_mods", {})
            max_spirit = args.get("max_spirit", 100)

            if not spell_name:
                return [types.TextContent(type="text", text="Error: spell_name is required")]

            if not support_gems:
                return [types.TextContent(type="text", text="Error: support_gems list is required")]

            # Get trace
            trace = self.gem_synergy_calculator.trace_dps_calculation(
                spell_name=spell_name,
                support_names=support_gems,
                character_mods=character_mods,
                max_spirit=max_spirit,
            )

            response = f"# DPS Calculation Trace: {spell_name}\n\n"

            if not trace["valid"]:
                response += "## Errors\n"
                for error in trace["errors"]:
                    response += f"- X {error}\n"
                return [types.TextContent(type="text", text=response)]

            # Spell info
            spell = trace["spell"]
            response += f"## Spell: {spell['name']}\n"
            response += f"- Base damage: {spell['base_damage_min']}-{spell['base_damage_max']}\n"
            response += f"- Cast time: {spell['cast_time']}s\n\n"

            # Supports
            response += "## Supports\n"
            for sup in trace["supports"]:
                response += f"- {sup['name']}: "
                if sup["more_damage"] != 0:
                    response += f"+{sup['more_damage']}% more damage "
                if sup["less_damage"] != 0:
                    response += f"{sup['less_damage']}% less damage "
                if sup["increased_damage"] != 0:
                    response += f"+{sup['increased_damage']}% increased damage "
                response += f"(Spirit: {sup['spirit_cost']})\n"
            response += "\n"

            # Spirit
            spirit = trace["spirit"]
            response += f"## Spirit Budget\n"
            response += f"- Total: {spirit['total']} / {spirit['available']}\n"
            if spirit["overflow"] > 0:
                response += f"- Warning: Overflow: {spirit['overflow']}\n"
            response += "\n"

            # Calculations
            calc = trace["calculations"]
            response += "## DPS Calculation Steps\n\n"

            response += f"**Step 1: Base Damage**\n"
            response += f"- Average: {calc['base_damage_avg']:.1f}\n\n"

            response += f"**Step 2: More Multipliers (multiplicative)**\n"
            for step in calc["more_multipliers"]:
                response += f"- {step['support_name']}: x{step['net_multiplier']:.3f} -> cumulative: x{step['cumulative']:.3f}\n"
            response += f"- Total more multiplier: x{calc['more_total']:.3f}\n\n"

            response += f"**Step 3: Increased Modifiers (additive)**\n"
            response += f"- Character increased: +{calc['increased_char']:.1f}%\n"
            response += f"- Support increased: +{calc['increased_supports']:.1f}%\n"
            response += f"- Total increased multiplier: x{calc['increased_total']:.3f}\n\n"

            response += f"**Step 4: Final Damage Per Cast**\n"
            response += f"- {calc['base_damage_avg']:.1f} x {calc['more_total']:.3f} x {calc['increased_total']:.3f} = {calc['final_damage_per_cast']:.1f}\n\n"

            response += f"**Step 5: DPS**\n"
            response += f"- {calc['final_damage_per_cast']:.1f} / {calc['cast_time']:.2f}s = **{calc['final_dps']:.1f} DPS**\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error tracing DPS calculation: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    @staticmethod
    def _coerce_optional_number(value) -> Optional[float]:
        """Null-tolerant numeric read (#153): explicit null, booleans, and
        non-numeric garbage all coerce to None instead of raising later."""
        if value is None or isinstance(value, bool):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _resolve_resistance(self, data: dict, element: str) -> Optional[float]:
        """Resolve a resistance under any of the three common shapes (#152):
        flat ``fire_resistance``, legacy ``fire_res``, nested
        ``resistances.fire``. Returns None when genuinely absent."""
        nested = data.get("resistances")
        candidates = (
            data.get(f"{element}_resistance"),
            data.get(f"{element}_res"),
            nested.get(element) if isinstance(nested, dict) else None,
        )
        for candidate in candidates:
            num = self._coerce_optional_number(candidate)
            if num is not None:
                return num
        return None

    @staticmethod
    def _pob_player_stats(data: dict) -> Optional[Dict[str, Any]]:
        """PoB's saved <PlayerStat> values from import_pob output ("stats":
        {"player": ...}) or a character normalised from a PoB export
        ("pob_stats"). None when the data carries no PoB stats."""
        for key in ("stats", "pob_stats"):
            block = data.get(key)
            if isinstance(block, dict) and isinstance(block.get("player"), dict):
                if block["player"]:
                    return block["player"]
        return None

    def _constraints_from_pob_import(self, data: dict) -> Optional[Dict[str, Any]]:
        """Flatten import_pob output into the fields validate_build_constraints
        reads. Values are PoB's own (as last calculated at export)."""
        player = self._pob_player_stats(data)
        if player is None:
            return None
        num = self._coerce_optional_number
        flat: Dict[str, Any] = {
            "fire_resistance": num(player.get("FireResist")),
            "cold_resistance": num(player.get("ColdResist")),
            "lightning_resistance": num(player.get("LightningResist")),
            "chaos_resistance": num(player.get("ChaosResist")),
            "life": num(player.get("Life")),
            "energy_shield": num(player.get("EnergyShield")),
            "spirit": num(player.get("Spirit")),
            "level": num(data.get("level")),
            "total_ehp": num(player.get("TotalEHP")),
        }
        spirit_unreserved = num(player.get("SpiritUnreserved"))
        if flat["spirit"] is not None and spirit_unreserved is not None:
            flat["spirit_reserved"] = flat["spirit"] - spirit_unreserved
        for element in ("Fire", "Cold", "Lightning", "Chaos"):
            flat[f"{element.lower()}_overcap"] = num(player.get(f"{element}ResistOverCap"))
        flat["max_hits"] = {
            dmg: num(player.get(f"{dmg}MaximumHitTaken"))
            for dmg in ("Physical", "Fire", "Cold", "Lightning", "Chaos")
            if player.get(f"{dmg}MaximumHitTaken") is not None
        }
        quests = data.get("quest_rewards")
        if not isinstance(quests, dict) and isinstance(data.get("config"), dict):
            try:
                from .pob.importer import PoBImporter as _Importer
            except ImportError:
                from src.pob.importer import PoBImporter as _Importer
            quests = _Importer._quest_reward_status(data["config"])
        flat["quest_missing_bonus"] = (quests or {}).get("missing_bonus") or {}
        return flat

    async def _handle_validate_build_constraints(self, args: dict) -> List[types.TextContent]:
        """Comprehensive build validation.

        #152: resistances accepted under flat/legacy/nested key shapes;
        fields that are absent are reported as SKIPPED, never validated
        as silent zeros. #153: explicit nulls are treated as absent —
        no TypeError on comparisons. import_pob output is read through
        PoB's own saved stats, with quest rewards PoB left out accounted for.
        """
        try:
            character_data = args.get("character_data", {})

            if not character_data:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: pass `build_id` (from import_pob) or `character_data`",
                    )
                ]

            quests_completed = args.get("quests_completed")
            if quests_completed is None:
                quests_completed = character_data.get("quests_completed")
            pob_flat = self._constraints_from_pob_import(character_data)
            data = pob_flat if pob_flat is not None else character_data
            quest_bonus = (pob_flat or {}).get("quest_missing_bonus") or {}
            if quests_completed is False:
                quest_bonus = {}

            violations = []
            skipped = []
            notes = []
            checked = 0

            # ---- Resistances (#152: three accepted shapes; absent = skipped) ----
            for element in ("fire", "cold", "lightning"):
                res_value = self._resolve_resistance(data, element)
                label = f"{element.title()} Res"
                if res_value is None:
                    skipped.append(f"{label} (not provided)")
                    continue
                checked += 1
                bonus = quest_bonus.get(f"{element}_res", 0)
                overcap = self._coerce_optional_number(data.get(f"{element}_overcap")) or 0
                if bonus and quests_completed and overcap <= 0 and res_value < 75:
                    notes.append(
                        f"{label}: {res_value:g}% + {bonus:g}% quest reward PoB left out "
                        f"(quests_completed=true) = {min(res_value + bonus, 75):g}%"
                    )
                    res_value = min(res_value + bonus, 75)
                if res_value < -60:
                    violations.append(
                        {
                            "severity": "CRITICAL",
                            "category": "Resistances",
                            "message": f"{label} is below minimum (-60%): {res_value:g}%",
                        }
                    )
                elif res_value < 75 and overcap > 0:
                    notes.append(
                        f"{label}: {res_value:g}% is this build's own maximum (lowered below "
                        f"75%), with {overcap:g}% to spare; more resistance would not help"
                    )
                elif res_value < 75:
                    if bonus and quests_completed is None and res_value + bonus >= 75:
                        violations.append(
                            {
                                "severity": "MEDIUM",
                                "category": "Resistances",
                                "message": (
                                    f"{label} is {res_value:g}% in PoB, below cap (75%), but "
                                    f"the +{bonus:g}% quest reward this build's config leaves "
                                    "out would cap it"
                                ),
                            }
                        )
                    else:
                        violations.append(
                            {
                                "severity": "HIGH",
                                "category": "Resistances",
                                "message": f"{label} is below cap (75%): {res_value:g}%",
                            }
                        )
                elif res_value > 90:
                    violations.append(
                        {
                            "severity": "MEDIUM",
                            "category": "Resistances",
                            "message": f"{label} exceeds hard cap (90%): {res_value:g}%",
                        }
                    )

            if any(
                self._resolve_resistance(data, e) is not None for e in ("fire", "cold", "lightning")
            ):
                try:
                    notes.append(
                        "Elemental resistances are checked as given, i.e. already including "
                        f"the area-level penalty ({get_resistance_penalty()}% from area level "
                        f"{endgame_area_level()}, maps; resistancepenaltyperarealevel.datc64). "
                        "PoB applies it by default"
                    )
                except (OSError, ValueError, KeyError) as e:
                    logger.warning(f"Resistance penalty table unavailable: {e}")

            # Chaos res: floor check only — PoE2 builds commonly run low/negative
            # chaos res by choice; only the -60% floor is a hard violation.
            chaos_res = self._resolve_resistance(data, "chaos")
            if chaos_res is None:
                skipped.append("Chaos Res (not provided)")
            else:
                checked += 1
                if chaos_res < -60:
                    violations.append(
                        {
                            "severity": "CRITICAL",
                            "category": "Resistances",
                            "message": f"Chaos Res is below minimum (-60%): {chaos_res:g}%",
                        }
                    )

            # ---- Spirit (#153: null-tolerant) ----
            spirit = self._coerce_optional_number(data.get("spirit"))
            spirit_reserved = self._coerce_optional_number(data.get("spirit_reserved"))
            quest_spirit = quest_bonus.get("spirit", 0)
            if spirit is None or spirit_reserved is None:
                skipped.append("Spirit allocation (spirit/spirit_reserved not provided)")
            else:
                checked += 1
                if quests_completed and quest_spirit:
                    notes.append(
                        f"Spirit: {spirit:g} + {quest_spirit:g} quest Spirit PoB left out "
                        f"(quests_completed=true) = {spirit + quest_spirit:g}"
                    )
                    spirit += quest_spirit
                if spirit_reserved > spirit:
                    overflow = spirit_reserved - spirit
                    if quest_spirit and quests_completed is None and overflow <= quest_spirit:
                        violations.append(
                            {
                                "severity": "MEDIUM",
                                "category": "Spirit",
                                "message": (
                                    f"Spirit overflow of {overflow:g} in PoB ({spirit_reserved:g} "
                                    f"reserved > {spirit:g}), but this build's config leaves out "
                                    f"{quest_spirit:g} quest Spirit, which covers it. Pass "
                                    "quests_completed=true if the character has done them."
                                ),
                            }
                        )
                    elif pob_flat is not None:
                        violations.append(
                            {
                                "severity": "HIGH",
                                "category": "Spirit",
                                "message": self._pob_spirit_message(
                                    character_data,
                                    spirit_reserved,
                                    spirit,
                                    quest_spirit if quests_completed is None else 0,
                                ),
                            }
                        )
                    else:
                        violations.append(
                            {
                                "severity": "CRITICAL",
                                "category": "Spirit",
                                "message": (
                                    f"Spirit overflow: {spirit_reserved:g} reserved > "
                                    f"{spirit:g} available"
                                ),
                            }
                        )

            # NOTE: PoE2 uses Spirit system, not mana reservation
            # Mana reservation validation removed - it's a PoE1 mechanic

            # ---- Survivability: reported, not graded ----
            # The old "300 + 50 x level" Life+ES rule had no game source and
            # flagged 32/37 measured endgame builds, so no threshold is applied.
            info = self._survivability_info(data)

            response = "# Build Constraint Validation\n\n"
            if pob_flat is not None:
                response += (
                    "Source: Path of Building's own stats, as last calculated by PoB "
                    "at export (import_pob output).\n\n"
                )

            if checked == 0:
                response += (
                    "**Nothing validated**: none of the checked fields (resistances, "
                    "spirit + spirit_reserved) were provided.\n\n"
                )
            elif not violations:
                response += f"✓ **All {checked} checks that ran passed**\n\n"
            else:
                response += self._format_violations(violations)

            if notes:
                response += "## Assumptions applied\n" + "".join(f"- {n}\n" for n in notes)
                response += "\n"
            if info:
                response += "## Survivability (reported, no threshold applied)\n"
                response += "".join(f"- {line}\n" for line in info) + "\n"

            # #152: never silently ignore fields — say exactly what was skipped
            if skipped:
                response += "## Skipped (not provided — NOT validated as zero)\n"
                for s in skipped:
                    response += f"- {s}\n"
                response += (
                    "\nAccepted field shapes: import_pob output (uses PoB's saved "
                    "stats); flat (`fire_resistance`), legacy (`fire_res`), or nested "
                    "(`resistances.fire`); `spirit` + `spirit_reserved`; `life` + "
                    "`energy_shield` or `life_plus_es` (reported only); `level`. "
                    "Explicit `null` = not provided.\n"
                )

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error validating build constraints: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _survivability_info(self, data: dict) -> List[str]:
        """Life/ES and (from PoB) max hit / EHP lines, without a pass/fail grade."""
        num = self._coerce_optional_number
        lines = []
        life, es = num(data.get("life")), num(data.get("energy_shield"))
        combined = num(data.get("life_plus_es"))
        if combined is None and (life is not None or es is not None):
            combined = (life or 0.0) + (es or 0.0)
        if combined is not None:
            lines.append(f"Life + Energy Shield: {combined:,.0f}")
        max_hits = {k: v for k, v in (data.get("max_hits") or {}).items() if v is not None}
        if max_hits:
            parts = ", ".join(f"{k} {v:,.0f}" for k, v in max_hits.items())
            weakest = min(max_hits, key=max_hits.get)
            lines.append(f"PoB maximum hit taken: {parts} (lowest: {weakest})")
        if num(data.get("total_ehp")) is not None:
            lines.append(f"PoB TotalEHP: {num(data.get('total_ehp')):,.0f}")
        return lines

    @staticmethod
    def _pob_spirit_message(
        build: Dict[str, Any], reserved: float, available: float, quest_spirit: float
    ) -> str:
        """Why a PoB build reserves more Spirit than it has. 19 of 80 real 1.0
        characters did: they keep more buff gems socketed than they switch on,
        and PoB counts every socketed one as active."""
        try:
            from .pob.spirit_usage import spirit_skills
        except ImportError:
            from src.pob.spirit_usage import spirit_skills

        quest = f" (+{quest_spirit:g} quest Spirit PoB left out)" if quest_spirit else ""
        text = (
            f"Spirit overflow in PoB: {reserved:g} reserved > {available:g} available{quest}. "
            "These skills cannot all be on at once. That does not make the character illegal: "
            "gems can stay socketed while switched off in game, but PoB counts each enabled "
            "one as active, so its DPS and defences may be too high. Disable the unused ones "
            "in PoB and export again."
        )
        uses = spirit_skills(build)
        if uses:
            text += (
                " Skills reserving Spirit (with their supports, before cost multipliers and efficiency): "
                + ", ".join(map(str, uses))
                + "."
            )
        return text

    @staticmethod
    def _format_violations(violations: List[Dict[str, str]]) -> str:
        text = f"**Found {len(violations)} constraint violations**\n\n"
        for severity, heading in (
            ("CRITICAL", "## X CRITICAL Issues"),
            ("HIGH", "## Warning HIGH Priority Issues"),
            ("MEDIUM", "## Info MEDIUM Priority Issues"),
        ):
            group = [v for v in violations if v["severity"] == severity]
            if group:
                text += heading + "\n"
                text += "".join(f"- [{v['category']}] {v['message']}\n" for v in group)
                text += "\n"
        return text

    def _pob_build_stat_lines(self, pob_build: Dict[str, Any]) -> List[str]:
        """Stat lines of a PoB build's allocated passives (active weapon set
        only) and equipped items."""
        tree = pob_build.get("tree") or {}
        active_set = str(pob_build.get("active_weapon_set") or 1)
        set_nodes = tree.get("weapon_set_nodes") or {}
        other_set: set = set()
        for set_id, nodes in set_nodes.items():
            if str(set_id) != active_set:
                other_set.update(nodes)
        other_set -= set(set_nodes.get(active_set) or [])

        lines: List[str] = []
        if self.passive_tree_resolver:
            # import_pob lists ascendancy nodes separately
            allocated = [
                *(tree.get("allocated_nodes") or []),
                *(tree.get("ascendancy_nodes") or []),
            ]
            node_ids = [n for n in dict.fromkeys(allocated) if n not in other_set]
            for node in self.passive_tree_resolver.resolve_many(
                node_ids, ascendancy=pob_build.get("ascendancy")
            ):
                lines.extend(node.stats or [])
        for item in pob_build.get("items") or []:
            if not isinstance(item, dict) or not item.get("equipped"):
                continue
            if item.get("weapon_set") not in (None, "") and str(item["weapon_set"]) != active_set:
                continue
            lines.extend(mod for mod in item.get("mods") or [] if isinstance(mod, str))
        return lines

    async def _handle_reconcile_defensive_stats(self, args: dict) -> List[types.TextContent]:
        """Reconcile the local max-hit model against Path of Building's own
        saved max hits (import_pob output), or a legacy poe.ninja charModel."""
        try:
            try:
                from .calculator.reconcile_poe_ninja import (
                    defence_modifiers,
                    format_report,
                    reconcile_defensive_stats,
                    reconcile_pob_stats,
                )
            except ImportError:
                from src.calculator.reconcile_poe_ninja import (
                    defence_modifiers,
                    format_report,
                    reconcile_defensive_stats,
                    reconcile_pob_stats,
                )

            tolerance_pct = args.get("tolerance_pct") or None
            problem = wrong_tolerance(tolerance_pct)
            if problem:
                return [types.TextContent(type="text", text=f"Error: {problem}")]
            pob_build = args.get("pob_build")
            char_model = args.get("char_model")
            # import_pob output passed under the legacy argument still works
            if not pob_build and isinstance(char_model, dict):
                if self._pob_player_stats(char_model) is not None:
                    pob_build, char_model = char_model, None

            if isinstance(pob_build, dict):
                player = self._pob_player_stats(pob_build)
                if player is None:
                    return [
                        types.TextContent(
                            type="text",
                            text=(
                                "Error: pob_build has no PoB stats (stats.player is "
                                "empty). Re-export the build from Path of Building "
                                "and pass the import_pob output."
                            ),
                        )
                    ]
                mom = self._coerce_optional_number(args.get("mind_over_matter_percent"))
                items = [
                    item
                    for item in pob_build.get("items") or []
                    if isinstance(item, dict) and item.get("equipped")
                ]
                modifiers = defence_modifiers(
                    self._pob_build_stat_lines(pob_build),
                    pob_build.get("config"),
                    has_body_armour=any(item.get("slot") == "Body Armour" for item in items),
                )
                if mom is None:
                    keystones = (pob_build.get("keystones") or {}).get("all") or []
                    mom = (
                        100.0 if "Mind Over Matter" in keystones else modifiers.mana_before_life_pct
                    )
                report = reconcile_pob_stats(
                    player,
                    mom_percent=mom,
                    tolerance_pct=tolerance_pct,
                    modifiers=modifiers,
                )
                source = (
                    "Oracle: Path of Building's own <Type>MaximumHitTaken, as last "
                    "calculated by PoB at export (import_pob stats.player)."
                )
            elif isinstance(char_model, dict) and char_model:
                report = reconcile_defensive_stats(char_model, tolerance_pct=tolerance_pct)
                source = "Oracle: poe.ninja defensiveStats (legacy charModel input)."
            else:
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            "Error: pass `build_id` (from import_pob), `pob_build` (its whole output), or a "
                            "legacy poe.ninja char_model dict."
                        ),
                    )
                ]

            lines = ["# Defensive Stats Reconciliation", "", "```"]
            lines.append(format_report(report))
            lines.append("```")
            lines.append("")
            if not report.deltas:
                verdict = "Nothing compared — the oracle has no finite max-hit values"
            elif report.all_within_tolerance:
                verdict = "✓ All compared max hits within tolerance"
            else:
                verdict = (
                    "✗ One or more max hits OUTSIDE tolerance — an unmodelled mechanic "
                    "(damage-taken modifiers, guard, loss prevention) or calculator drift"
                )
            lines.append(f"**Verdict**: {verdict}")
            if report.skipped:
                lines.append(f"**Skipped**: {', '.join(report.skipped)}")
            lines.append("")
            lines.append(
                f"**Source**: {source} Local model: src/calculator/reconcile_poe_ninja.py "
                "(max hit per PoB CalcDefence.lua, no evasion or block)."
            )
            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"reconcile_defensive_stats error: {e}", exc_info=True)
            return [
                types.TextContent(type="text", text=f"Error in reconcile_defensive_stats: {str(e)}")
            ]

    def _passive_path_text(self, node_ids: List[int], name: str, ascendancy: Optional[str]) -> str:
        """Shortest legal path from a build to a named notable or keystone, or
        the reason there is none."""
        resolver = self.passive_tree_resolver
        targets = resolver.find_by_name(name)
        if not targets:
            known = [
                n.name for n in resolver.get_all_keystones() + resolver.get_all_notables() if n
            ]
            close = difflib.get_close_matches(name.title(), known, n=3)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return f"*No notable or keystone called '{name}' on the tree.*{hint}\n"

        # A few names are shared by two nodes: take the nearest one
        paths = [
            path
            for path in (
                resolver.find_path_from_build(node_ids, target.node_id, ascendancy=ascendancy)
                for target in targets
            )
            if path
        ]
        if not paths:
            return "".join(
                f"*{target.name} cannot be reached from this build:* "
                f"{self._unreachable_reason(target, node_ids)}\n"
                for target in targets
            )

        best = min(paths, key=lambda path: path.distance)
        target = best.nodes[-1]
        if best.distance == 0:
            text = f"**Already allocated** ({target.name}).\n"
        else:
            text = f"**Distance:** {best.distance} nodes from your current build\n\n**Path:**\n"
            for i, node in enumerate(best.nodes):
                step = f"{i}." if i else "- from"
                is_start = node.node_id in resolver.CLASS_STARTS  # named SIX, WITCH, MARAUDER...
                label = "the class starting point" if is_start else node.name
                text += f"{step} {label} ({node.node_type}{'' if i else ', already yours'})\n"
        text += f"\n**{target.name} Stats:**\n"
        return text + "".join(f"- {stat}\n" for stat in target.stats)

    def _unreachable_reason(self, target: ResolvedNode, node_ids: List[int]) -> str:
        """Why a build cannot path to a node, for ``_passive_path_text``."""
        missing = self.passive_tree_resolver.missing_requirements(target.node_id, set(node_ids))
        if missing:
            return f"it needs {', '.join(n['name'] for n in missing)} allocated first."
        if target.ascendancy:
            return (
                f"it belongs to the {target.ascendancy} ascendancy. If that is this "
                "character's ascendancy, pass it as `ascendancy`."
            )
        if not self.passive_tree_resolver.on_main_tree(node_ids):
            return (
                "none of these node ids is on the main tree. Pass `start_class` to count from a "
                "class's starting point."
            )
        return "no line of allocatable nodes leads to it."

    @staticmethod
    def _allocated_text(analysis: Any) -> str:
        """Every allocated node of a build, by kind."""
        response = f"""## Keystones ({len(analysis.keystones)})
"""
        if analysis.keystones:
            for node in analysis.keystones:
                response += f"### {node.name}\n"
                for stat in node.stats:
                    response += f"- {stat}\n"
                response += "\n"
        else:
            response += "*None allocated*\n"

        response += f"\n## Notables ({len(analysis.notables)})\n"
        if analysis.notables:
            for node in analysis.notables:
                response += f"### {node.name}\n"
                for stat in node.stats[:3]:  # Limit to first 3 stats
                    response += f"- {stat}\n"
                response += "\n"
        else:
            response += "*None allocated*\n"

        response += f"\n## Small Nodes ({len(analysis.small_nodes)})\n"
        # Group small nodes by name
        small_by_name = {}
        for node in analysis.small_nodes:
            small_by_name.setdefault(node.name, []).append(node)

        for name, nodes in sorted(small_by_name.items(), key=lambda x: -len(x[1])):
            stat_preview = nodes[0].stats[0] if nodes[0].stats else "No stats"
            response += f"- {len(nodes)}x {name}: {stat_preview}\n"

        if analysis.jewel_sockets:
            response += f"\n## Jewel Sockets ({len(analysis.jewel_sockets)})\n"
            for node in analysis.jewel_sockets:
                response += f"- Socket at ({node.x:.0f}, {node.y:.0f})\n"
        return response

    async def _handle_analyze_passive_tree(self, args: dict) -> List[types.TextContent]:
        """Analyze passive tree allocation with pathfinding and recommendations"""
        try:
            if not self.passive_tree_resolver:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Passive tree resolver not initialized. PSG database may be missing.",
                    )
                ]

            node_ids = args.get("node_ids", [])
            target_notable = args.get("target_notable")
            find_recommendations = args.get("find_recommendations", True)
            ascendancy = (args.get("ascendancy") or "").strip() or None

            start_class = (args.get("start_class") or "").strip()
            start_node = self.passive_tree_resolver.start_node(start_class or ascendancy or "")
            if start_class and start_node is None:
                known = ", ".join(self.passive_tree_resolver.class_names())
                return [
                    types.TextContent(
                        type="text",
                        text=f"Error: '{start_class}' is not a class. Classes: {known}",
                    )
                ]
            from_start = not node_ids and start_node is not None
            if from_start:
                node_ids = [start_node]
            if not node_ids:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: pass `build_id` (from import_pob), `node_ids` (allocated "
                        "passive node IDs), or `start_class` to look from a class's start",
                    )
                ]
            if start_node is not None and not self.passive_tree_resolver.on_main_tree(node_ids):
                node_ids = [start_node, *node_ids]  # only ascendancy nodes were given

            # Analyze the build
            analysis = self.passive_tree_resolver.analyze_build(
                node_ids,
                find_recommendations=find_recommendations,
                ascendancy=ascendancy,
            )

            filter_stat = (args.get("filter_stat") or "").strip()
            nearest, nearest_title = analysis.nearest_notables[:5], "Nearest Unallocated Notables"
            filter_note = ""
            if filter_stat:
                everything = self.passive_tree_resolver.find_nearest_notables(
                    node_ids, limit=10_000, ascendancy=ascendancy
                )
                nearest, filter_note = pick_by_text(
                    filter_stat, everything, lambda pair: pair[0].search_stats, words_match
                )
                found = len(nearest)
                nearest = sorted(nearest, key=lambda pair: pair[1])[:NEAREST_WITH_STAT]
                nearest_title = f"Nearest notables with '{filter_stat}' ({len(nearest)} of {found})"

            allocated_nodes = [
                *analysis.keystones,
                *analysis.notables,
                *analysis.small_nodes,
                *analysis.jewel_sockets,
            ]
            ascendancy_note = ""
            if ascendancy and not any(node.ascendancy for node in allocated_nodes):
                ascendancy_note = (
                    f"\n- node_ids holds no {ascendancy} nodes. If the character has some "
                    "(import_pob lists them in tree.ascendancy_nodes), add them.\n"
                )

            # Build response
            if from_start:
                name = (start_class or ascendancy).title()
                response = (
                    f"# Passive tree from the {name} start\n\n"
                    f"No build given: distances count from the {name} starting point "
                    f"(node {start_node}), with nothing allocated.\n"
                )
                if target_notable:
                    response += f"\n## Path to '{target_notable}'\n"
                    path = self._passive_path_text(node_ids, target_notable, ascendancy)
                    response += path.replace("nodes from your current build", "points")
                if filter_stat or (find_recommendations and nearest):
                    response += f"\n## {nearest_title.replace('Unallocated ', '')}\n"
                    response += "" if nearest else "*None can be reached.*\n"
                    for node, dist in nearest:
                        kind = f", {node.ascendancy} ascendancy" if node.ascendancy else ""
                        response += f"\n### {node.name} ({dist} points{kind})\n"
                        response += "".join(f"- {stat}\n" for stat in node.stats)
                response += filter_note
                return [types.TextContent(type="text", text=response)]

            response = f"""# Passive Tree Analysis

## Summary
- **Total Nodes Allocated:** {analysis.total_nodes}
- **Starting Class:** {analysis.class_start or 'Unknown'}
- **Build Connected:** {'Yes' if analysis.is_connected else 'No'}
{f'- {analysis.connectivity_note}' if analysis.connectivity_note else ''}{ascendancy_note}
"""
            if target_notable or filter_stat:  # a question about where to go, not what is there
                response += (
                    f"- **Allocated:** {len(analysis.keystones)} keystones, "
                    f"{len(analysis.notables)} notables, {len(analysis.small_nodes)} small nodes "
                    "(listed when you leave out `target_notable` and `filter_stat`)\n"
                )
            else:
                response += self._allocated_text(analysis)

            # Pathfinding to target notable
            if target_notable:
                response += f"\n## Path to '{target_notable}'\n"
                response += self._passive_path_text(node_ids, target_notable, ascendancy)

            # Recommendations
            if filter_stat or (find_recommendations and nearest):
                response += f"\n## {nearest_title}\n"
                response += "" if nearest else "*None can be reached.*\n"
                for node, dist in nearest:
                    kind = f", {node.ascendancy} ascendancy" if node.ascendancy else ""
                    response += f"\n### {node.name} ({dist} nodes away{kind})\n"
                    for stat in node.stats if filter_stat else node.stats[:2]:
                        response += f"- {stat}\n"
                response += filter_note

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error analyzing passive tree: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_import_poe_ninja_url(self, args: dict) -> List[types.TextContent]:
        """Parse a poe.ninja URL, then hand off to analyze_character — which is
        a removed stub now (poe.ninja no longer allows character lookups), so
        the player gets the notice with the account/character/league the URL
        names."""
        try:
            from .api.poe_ninja_api import parse_poe_ninja_url
        except ImportError:
            from src.api.poe_ninja_api import parse_poe_ninja_url

        url = args.get("url", "")
        parsed = parse_poe_ninja_url(url)

        if not parsed:
            return [
                types.TextContent(
                    type="text",
                    text=f"""# URL Parse Error

Could not extract account and character from URL.

**URL provided:** `{url}`

**Expected formats:**
- `https://poe.ninja/poe2/profile/AccountName/LeagueSlug/character/CharacterName`
- `https://poe.ninja/poe2/profile/AccountName/character/CharacterName`
- `https://poe.ninja/poe2/builds/LeagueSlug/character/AccountName/CharacterName`
- `https://poe.ninja/poe2/builds/character/AccountName/CharacterName`

**Example:**
`https://poe.ninja/poe2/profile/Tomawar40-2671/runesofaldur/character/TomawarTheFourth`
""",
                )
            ]

        # Prefer the display name resolved from the URL's league slug; fall
        # back to the raw slug for leagues we don't know yet (the fetcher's
        # slug normalisation passes it through unchanged), then to the
        # current league.
        league = parsed["league"] or parsed["league_slug"] or "Conquerors of Wraeclast"

        return await self._handle_analyze_character(
            {"account": parsed["account"], "character": parsed["character"], "league": league}
        )

    # ============================================================================
    # PASSIVE TREE DATA HANDLERS (4 new handlers)
    # ============================================================================

    async def _handle_list_all_keystones(self, args: dict) -> List[types.TextContent]:
        """List all keystone passive nodes with pagination, detail levels, and format options."""
        try:
            from src.utils.response_formatter import (
                KEYSTONE_FIELDS,
                PaginationMeta,
                compact_json,
                filter_fields,
                format_list_response,
            )

            if not self.passive_tree_resolver:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Passive tree resolver not initialized. PSG database may be missing.",
                    )
                ]

            filter_stat = args.get("filter_stat", "").lower()
            sort_by = args.get("sort_by", "name")
            limit = args.get("limit", 20)
            offset = args.get("offset", 0)
            detail = args.get("detail", "standard")
            output_format = args.get("format", "markdown")

            match_note = ""

            # Get keystones from PassiveTreeResolver
            keystones = self.passive_tree_resolver.get_all_keystones()

            # Filter by stat text if provided
            if filter_stat:
                keystones, match_note = pick_by_text(
                    filter_stat, filter(None, keystones), lambda k: k.stats, words_match
                )

            # Sort
            if sort_by == "stat_count":
                keystones.sort(key=lambda k: -len(k.stats) if k else 0)
            else:
                keystones.sort(key=lambda k: k.name if k else "")

            # Convert to dicts for processing
            keystone_dicts = []
            for k in keystones:
                if not k:
                    continue
                keystone_dicts.append(
                    {
                        "name": k.name,
                        "node_id": getattr(k, "node_id", None),
                        "stats": list(k.stats) if k.stats else [],
                        "reminder_text": getattr(k, "reminder_text", ""),
                        "ascendancy_name": getattr(k, "ascendancy_name", ""),
                        "flavour_text": getattr(k, "flavour_text", ""),
                    }
                )

            # Pagination
            total = len(keystone_dicts)
            paginated = keystone_dicts[offset : offset + limit]
            meta = PaginationMeta(total=total, limit=limit, offset=offset, showing=len(paginated))

            # Filter by detail level
            filtered = [filter_fields(k, detail, KEYSTONE_FIELDS) for k in paginated]

            # Format response
            if output_format == "compact":
                response = compact_json({"results": filtered, "meta": meta.to_dict()})
            else:
                response = format_list_response(
                    filtered,
                    meta,
                    "Keystones",
                    item_formatter=lambda k: self._format_keystone_item(k, detail),
                )
                response += match_note

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing keystones: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _format_keystone_item(self, keystone: dict, detail: str) -> str:
        """Format a single keystone for markdown output."""
        if detail == "summary":
            return f"- {keystone.get('name', 'Unknown')}\n"

        result = f"## {keystone.get('name', 'Unknown')}\n"
        if keystone.get("stats"):
            for stat in keystone["stats"]:
                result += f"- {stat}\n"
        result += "\n"
        return result

    async def _handle_inspect_keystone(self, args: dict) -> List[types.TextContent]:
        """Get complete details for a specific keystone. Accepts keystone_name or name (alias)."""
        try:
            if not self.passive_tree_resolver:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Passive tree resolver not initialized. PSG database may be missing.",
                    )
                ]

            keystone_name = (args.get("keystone_name") or args.get("name") or "").strip()

            if not keystone_name:
                return [
                    types.TextContent(
                        type="text", text="Error: keystone_name (or alias: name) is required"
                    )
                ]

            # Search for keystone by name (case-insensitive)
            keystones = self.passive_tree_resolver.get_all_keystones()
            found = None
            for k in keystones:
                if k and k.name.lower() == keystone_name.lower():
                    found = k
                    break

            # Try partial match if exact match not found
            if not found:
                for k in keystones:
                    if k and keystone_name.lower() in k.name.lower():
                        found = k
                        break

            if not found:
                # Did-you-mean suggestions (P2 / #115). Substring + fuzzy match
                # over all keystone names instead of returning a random sample.
                all_names = [k.name for k in keystones if k]
                suggestions = did_you_mean(keystone_name, all_names, k=5)
                if suggestions:
                    response = (
                        f"# Keystone Not Found\n\n"
                        f"No exact match for '{keystone_name}'. Did you mean:\n\n"
                    )
                    for name in suggestions:
                        response += f"- {name}\n"
                    response += (
                        f"\nCall ``inspect_keystone`` with one of these names " f"for full stats.\n"
                    )
                else:
                    response = (
                        f"# Keystone Not Found\n\n"
                        f"No keystone matching '{keystone_name}' and no close "
                        f"name candidates. ``list_all_keystones`` will enumerate "
                        f"every keystone in the local passive tree.\n"
                    )
                return [types.TextContent(type="text", text=response)]

            # Format detailed response
            response = f"# {found.name}\n\n"
            response += f"**Type:** Keystone\n"
            response += f"**Node ID:** {found.node_id}\n\n"
            response += "## Stats\n"
            for stat in found.stats:
                response += f"- {stat}\n"

            if found.connections:
                response += f"\n**Connected to {len(found.connections)} nodes**\n"

            response += "\n" + format_provenance(
                CANONICAL, source="data/game/passive_tree/tree.json"
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting keystone: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # =========================================================================
    # UNIQUE ITEM HANDLERS
    # =========================================================================

    # Rarest-first ordering for the 'rarity' sort + boss/league emphasis.
    _UNIQUE_TIER_RANK = {tier: rank for rank, tier in enumerate(SOURCE_TIERS)}

    async def _handle_list_all_uniques(self, args: dict) -> List[types.TextContent]:
        """List unique items with slot/base/name/league/drop_tier filters."""
        try:
            from src.data.fresh_data_provider import get_fresh_data_provider
            from src.data.item_search import base_classes_by_name, resolve_unique_slot

            provider = get_fresh_data_provider()
            uniques = provider.get_all_uniques()
            if not uniques:
                return [
                    types.TextContent(
                        type="text",
                        text=(
                            "Error: unique item data not found. Reinstall the server "
                            "(`git pull` in a git checkout)."
                        ),
                    )
                ]

            slots, weapon_class = set(), ""
            if (args.get("slot") or "").strip():
                try:
                    slots, weapon_class = resolve_unique_slot(args["slot"], uniques)
                except ValueError as e:
                    return [types.TextContent(type="text", text=f"Error: {e}")]
            classes = base_classes_by_name(provider.get_all_base_items()) if weapon_class else {}
            base = (args.get("base") or "").strip().lower()
            name_f = (args.get("name") or "").strip().lower()
            league_f = (args.get("league") or "").strip().lower()
            drop_tier = (args.get("drop_tier") or "").strip().lower()
            if drop_tier and drop_tier not in SOURCE_TIERS:
                problem = OLD_TIERS.get(drop_tier, f"unknown drop_tier '{drop_tier}'.")
                text = f"Error: {problem} Drop tiers: {', '.join(SOURCE_TIERS)}."
                return [types.TextContent(type="text", text=text)]
            confirmed_only = bool(args.get("confirmed_only", False))
            sort_by = args.get("sort_by", "name")
            limit = int(args.get("limit", 100))
            offset = int(args.get("offset", 0))

            def keep(u: dict) -> bool:
                if slots and (u.get("slot") or "").lower() not in slots:
                    return False
                if weapon_class and classes.get((u.get("base") or "").lower()) != weapon_class:
                    return False
                if base and base not in (u.get("base") or "").lower():
                    return False
                if name_f and name_f not in u.get("name", "").lower():
                    return False
                if league_f and league_f not in (u.get("league") or "").lower():
                    return False
                if drop_tier and unique_drop_tier(u) != drop_tier:
                    return False
                if confirmed_only and not u.get("confirmed_in_game_data"):
                    return False
                return True

            filtered = [u for u in uniques if keep(u)]

            if sort_by == "base":
                filtered.sort(
                    key=lambda u: (
                        not u.get("base"),
                        (u.get("base") or "").lower(),
                        u["name"].lower(),
                    )
                )
            elif sort_by == "slot":
                filtered.sort(key=lambda u: ((u.get("slot") or "").lower(), u["name"].lower()))
            elif sort_by == "rarity":
                filtered.sort(
                    key=lambda u: (
                        self._UNIQUE_TIER_RANK[unique_drop_tier(u)],
                        u["name"].lower(),
                    )
                )
            else:
                filtered.sort(key=lambda u: u["name"].lower())

            total = len(filtered)
            page = filtered[offset : offset + limit]

            lines = [f"# Unique Items ({total} match{'es' if total != 1 else ''})"]
            if offset or total > len(page):
                lines.append(f"_Showing {len(page)} (offset {offset}, limit {limit})._")
            if page and offset + len(page) < total:
                lines.append(f"_Use offset={offset + len(page)} for more results._")
            if league_f and not total:
                leagues = sorted({u["league"] for u in uniques if u.get("league")})
                lines.append(f"_Leagues in the data: {', '.join(leagues)}._")
            lines.append("")
            for u in page:
                tier = unique_drop_tier(u)
                bits = [f"**{u['name']}**"]
                if u.get("base"):
                    bits.append(u["base"])
                if u.get("slot"):
                    bits.append(f"_{u['slot']}_")
                tags = [tier]
                if u.get("league"):
                    tags.append(f"added in {u['league']}")
                if not u.get("confirmed_in_game_data"):
                    tags.append("unconfirmed-in-game-data")
                lines.append(f"- {' — '.join(bits)}  ({', '.join(tags)})")

            lines.append(
                "\n"
                + format_provenance(
                    CANONICAL,
                    source="data/game/uniques/uniques.json (game files; mod membership "
                    "per record: mod_membership_source)",
                )
            )
            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"Error listing uniques: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_inspect_unique(self, args: dict) -> List[types.TextContent]:
        """Full detail for one unique. Accepts unique_name or name (alias)."""
        try:
            from src.data.fresh_data_provider import get_fresh_data_provider

            unique_name = (args.get("unique_name") or args.get("name") or "").strip()
            if not unique_name:
                return [
                    types.TextContent(
                        type="text", text="Error: unique_name (or alias: name) is required"
                    )
                ]

            provider = get_fresh_data_provider()
            found = provider.get_unique_by_name(unique_name)

            if not found:
                all_names = [u["name"] for u in provider.get_all_uniques()]
                suggestions = did_you_mean(unique_name, all_names, k=5)
                if suggestions:
                    body = f"# Unique Not Found\n\nNo match for '{unique_name}'. Did you mean:\n\n"
                    body += "".join(f"- {n}\n" for n in suggestions)
                    body += "\nCall `inspect_unique` with one of these names for full detail.\n"
                else:
                    body = (
                        f"# Unique Not Found\n\nNo unique matching '{unique_name}'. "
                        f"`list_all_uniques` enumerates every unique in the local dataset.\n"
                    )
                return [types.TextContent(type="text", text=body)]

            rarity = found.get("rarity", {})
            lines = [f"# {found['name']}"]
            if found.get("alternate_names"):
                lines.append(f"**Also known as:** {', '.join(found['alternate_names'])}")
            live = found.get("live_check") or {}
            if found.get("possibly_stale"):
                lines.append(
                    f"\n> **Possibly stale:** this record's mod list disagrees with "
                    f"{live.get('observations', 'some')} live 1.0 item(s). Trust the live "
                    "lines below over the mod list where they conflict.\n"
                )
            if found.get("base"):
                base_note = ""
                if found.get("base_source") == "live_item_observation":
                    base_note = " (seen on live items; no game-file link)"
                lines.append(f"**Base:** {found['base']}{base_note}")
            else:
                lines.append("**Base:** unknown (not in the game files)")
            if found.get("observed_base_prefixes"):
                lines.append(
                    "**Upgraded bases seen live:** "
                    + ", ".join(
                        f"{p} {found.get('base') or ''}".strip()
                        for p in found["observed_base_prefixes"]
                    )
                )
            if found.get("slot"):
                lines.append(f"**Slot:** {found['slot']}")
            if found.get("grants_skill"):
                lines.append(f"**Grants Skill:** {found['grants_skill']}")
            if found.get("sockets"):
                lines.append(f"**Sockets:** {found['sockets']}")
            if found.get("implicits"):
                lines.append(f"**Implicits:** {found['implicits']}")

            tier = unique_drop_tier(found)
            drop_bits = [f"`{tier}`, {SOURCE_TIERS[tier]}"]
            if rarity.get("base_competition"):
                drop_bits.append(f"{rarity['base_competition']} uniques share this base")
            lines.append(f"**Drop tier:** {'; '.join(drop_bits)}")
            if found.get("source"):
                lines.append(f"**Drop Source:** {source_text(found)}")
            if found.get("league"):
                lines.append(f"**Added in:** {found['league']}")
            lines.append(
                f"**In extracted game data:** {'yes' if found.get('confirmed_in_game_data') else 'no (not in the unique stash layout)'}"
            )
            if found.get("origin"):
                lines.append(f"**Origin:** {found['origin']}")

            variant_mods = found.get("variant_mods") or []
            if found.get("variants") and not variant_mods:
                lines.append("\n**Variants:** " + " | ".join(found["variants"]))

            mods = found.get("mods", [])
            lines.append("\n## Mods")
            if mods:
                for m in mods:
                    lines.append(f"- {m}")
                if found.get("mod_membership_complete") is False:
                    # game_unique_mod_rows: only rows the game data pins on this unique
                    lines.append(
                        "_Partial list: only mods a single game mod row explains are shown._"
                    )
                    for p in found.get("mod_membership_unresolved") or []:
                        lines.append(f"- Also on live items, mod row not pinned: {p['text']}")
            elif not variant_mods:
                lines.append(
                    "_No mod text: the game client does not ship which mods this unique "
                    "rolls (server-side), and no membership list exists for it yet._"
                )
            if variant_mods:
                rule = found.get("variant_rule") or "rolls one of these variants"
                lines.append(f"\n## Variants ({rule})")
                for v in variant_mods:
                    group = f" [{v['group']}]" if v.get("group") else ""
                    lines.append(f"\n**{v['label']}**{group}")
                    lines.extend(f"- {m}" for m in v.get("mods", []))
            if live.get("live_only_lines") or live.get("not_seen_on_live_items"):
                lines.append(f"\n## Live 1.0 items ({live.get('observations', '?')} seen)")
                for o in live.get("live_only_lines", []):
                    lines.append(f"- On live items, not in the mod list: {o['text']}")
                for t in live.get("not_seen_on_live_items", []):
                    lines.append(f"- In the mod list, not seen on any live item: {t}")
                if live.get("observed_base"):
                    lines.append(f"- Live items use base: {live['observed_base']}")
            pool = found.get("observed_mod_pool") or []
            if pool:
                lines.append(
                    f"\n## Mods seen on live items ({live.get('observations', '?')} items; "
                    "not a complete pool)"
                )
                for g in pool[:25]:
                    label = "game mod" if g.get("range_matches", True) else "closest game mod"
                    ids = f" ({label}: {g['mod_ids'][0]})" if g.get("mod_ids") else ""
                    example = g["observed_examples"][0] if g.get("observed_examples") else ""
                    shown = g["text"] if g.get("mod_ids") else example
                    extra = f"; e.g. {example}" if g.get("mod_ids") and example != shown else ""
                    lines.append(f"- {shown}{ids}{extra} (seen {g.get('seen', 1)}x)")
                if len(pool) > 25:
                    lines.append(f"- ... {len(pool) - 25} more distinct lines")
            if found.get("flavour_text"):
                lines.append("\n> " + found["flavour_text"].replace("\n", "\n> "))

            # Mod text/values are rendered from 1.0 game files (mods.datc64 +
            # stat_descriptions.csd); only the unique->mod-id membership comes
            # from the PoB2 Export lists (the client has no such link).
            src = "data/game/uniques/uniques.json (game files: mods.datc64 + .csd"
            if found.get("mod_membership_source"):
                src += f"; mod membership: {found['mod_membership_source']}"
            if live:
                src += "; live check: data/game/uniques/live_item_observations.json"
            lines.append("\n" + format_provenance(CANONICAL, source=src + ")"))
            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"Error inspecting unique: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_list_all_notables(self, args: dict) -> List[types.TextContent]:
        """List all notable passive nodes"""
        try:
            if not self.passive_tree_resolver:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Passive tree resolver not initialized. PSG database may be missing.",
                    )
                ]

            filter_stat = args.get("filter_stat", "").lower()
            limit = args.get("limit", 100)
            offset = args.get("offset", 0)
            sort_by = args.get("sort_by", "name")

            # Get notables from PassiveTreeResolver
            notables = [
                n
                for n in self.passive_tree_resolver.get_all_notables()
                if n and "UNUSED" not in " ".join([n.name, *n.stats])  # placeholders
            ]

            # Filter by stat text if provided
            match_note = ""
            if filter_stat:
                # Choice nodes (Implanted Gems...) match on their options' text too.
                notables, match_note = pick_by_text(
                    filter_stat, notables, lambda n: n.search_stats, words_match
                )

            # Sort
            if sort_by == "stat_count":
                notables.sort(key=lambda n: -len(n.stats) if n else 0)
            else:  # name
                notables.sort(key=lambda n: n.name if n else "")

            # Limit results
            total_count = len(notables)
            notables = notables[offset : offset + limit]

            # Format response
            response = f"# Notable Passives ({len(notables)} shown, {total_count} total)\n"
            if offset + len(notables) < total_count:
                response += f"*Use offset={offset + limit} for more results*\n"
            response += "\n"

            for notable in notables:
                if not notable:
                    continue
                heading = f"### {notable.name}"
                if notable.ascendancy:
                    heading += f" ({notable.ascendancy})"
                response += heading + "\n"
                for stat in notable.stats[:3]:  # Limit stats shown
                    response += f"- {stat}\n"
                if len(notable.stats) > 3:
                    response += f"- *(+{len(notable.stats) - 3} more stats)*\n"
                if notable.options:
                    names = ", ".join(o.get("name", "?") for o in notable.options)
                    response += f"- *Choose one: {names}*\n"
                response += "\n"

            if not notables:
                response += "*No notables found matching filter.*\n"
            response += match_note

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing notables: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    @staticmethod
    def _format_node_stat_sections(node: Any) -> str:
        """Stats / choice options / swap-in override sections for inspect_passive_node.

        ``node`` is a ResolvedNode or AscendancyNode (both carry stats,
        stats_source, options, ascendancy_overrides, shared_with_ascendancies).
        """
        stats = list(getattr(node, "stats", []) or [])
        options = list(getattr(node, "options", []) or [])
        source = getattr(node, "stats_source", "") or ""
        text = "\n## Stats\n"
        if stats:
            text += "".join(f"- {stat}\n" for stat in stats)
        elif options:
            text += "*No fixed stats: allocating this node lets you choose one option below.*\n"
        elif source == "data_gap":
            text += (
                "*Stats not extracted (data gap): the game row has stats, but none has a "
                "description we can render.*\n"
            )
        else:
            text += "*No stats*\n"
        if options:
            text += f"\n## Choose one ({len(options)} options)\n"
            for opt in options:
                text += f"\n### {opt.get('name', '?')} (node {opt.get('node_id', '?')})\n"
                text += "".join(f"- {stat}\n" for stat in opt.get("stats", [])) or (
                    "- *Stats not extracted (data gap): the game row does not carry "
                    "this option's effect.*\n"
                )
        overrides = getattr(node, "ascendancy_overrides", {}) or {}
        for asc_name, ovr in sorted(overrides.items()):
            text += (
                f"\n## As {asc_name}: {ovr.get('name', '?')} (node {ovr.get('node_id', '?')})\n"
                f"{asc_name} allocates this position but gets this node instead:\n"
            )
            text += "".join(f"- {stat}\n" for stat in ovr.get("stats", [])) or "- *No stats*\n"
        shared = [
            a for a in (getattr(node, "shared_with_ascendancies", []) or []) if a not in overrides
        ]
        if shared:
            text += f"\n*Also allocated unchanged by: {', '.join(shared)}.*\n"
        return text

    def _format_ascendancy_node_fallback(self, query: Any) -> Optional[str]:
        """inspect_passive_node text for an ascendancy row the PSG resolver lacks.

        Returns None when the ascendancy data doesn't know the node either.
        """
        try:
            from .parsers.ascendancy_resolver import get_ascendancy_resolver
        except ImportError:
            from src.parsers.ascendancy_resolver import get_ascendancy_resolver

        if query is None or str(query).strip() == "":
            return None
        node = get_ascendancy_resolver().get_node(query, include_off_graph=True)
        if node is None:
            return None
        kind = "Keystone" if node.is_keystone else "Notable" if node.is_notable else "Small"
        text = f"# {node.name}\n\n"
        text += f"**Type:** Ascendancy {kind.lower()} ({node.ascendancy}, {node.base_class})\n"
        text += f"**Node ID:** {node.id}\n"
        if node.replaces:
            text += (
                f"**Replaces:** {node.replaces_name or 'node'} ({node.replaces}) — "
                f"{node.ascendancy} takes over that tree position from the base ascendancy\n"
            )
        if node.cut_content:
            text += "**Status:** Cut content — present in the game files but not obtainable\n"
        elif node.off_graph and not node.replaces:
            text += "**Placement:** Choice option granted by another node, not a tree position\n"
            if node.choice_of:
                parent = get_ascendancy_resolver().get_node(node.choice_of)
                parent_name = parent.name if parent else "node"
                text += f"**Chosen on:** {parent_name} ({node.choice_of})\n"
        text += self._format_node_stat_sections(node)
        text += "\n" + format_provenance(CANONICAL, source="data/game/ascendancies/nodes.json")
        return text

    @staticmethod
    def _split_ascendancy(name: str) -> Tuple[str, str]:
        """Split "Altered Flesh (Infernalist)", as list_all_notables prints it.

        Returns (name, ascendancy); ascendancy is "" when there is no suffix.
        """
        match = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", name.strip())
        return (match[1], match[2]) if match else (name.strip(), "")

    def _find_passive_by_name(self, query: str) -> Tuple[Optional[Any], List[Any]]:
        """Find a keystone or notable: exact name first, then a partial match.

        Returns (node, other nodes with exactly the same name). A few names are
        shared by two notables, and only the first was ever shown.
        """
        resolver = self.passive_tree_resolver
        nodes = [n for n in resolver.get_all_keystones() + resolver.get_all_notables() if n]
        name, ascendancy = self._split_ascendancy(query)
        if ascendancy:
            nodes = [n for n in nodes if (n.ascendancy or "").lower() == ascendancy.lower()]
        exact = {n.node_id: n for n in nodes if n.name.lower() == name.lower()}
        if exact:
            first, *others = exact.values()
            return first, others
        return next((n for n in nodes if name.lower() in n.name.lower()), None), []

    async def _handle_inspect_passive_node(self, args: dict) -> List[types.TextContent]:
        """Get complete details for any passive node"""
        try:
            if not self.passive_tree_resolver:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Passive tree resolver not initialized. PSG database may be missing.",
                    )
                ]

            node_name = args.get("node_name", "").strip()
            node_id = args.get("node_id")
            # Clients often send numeric ids as strings ("7040"); the resolver keys on int.
            if isinstance(node_id, str) and node_id.strip().isdigit():
                node_id = int(node_id.strip())

            if not node_name and node_id is None:
                return [
                    types.TextContent(
                        type="text", text="Error: Either node_name or node_id is required"
                    )
                ]

            found = None
            same_name: List[Any] = []

            start_node = self.passive_tree_resolver.start_node(node_name)
            if node_id is None and start_node is not None:
                return [
                    types.TextContent(
                        type="text",
                        text=f"# {node_name.title()} starting point\n\n**Node ID:** {start_node}\n\n"
                        "The start itself has no stats. `analyze_passive_tree` with "
                        f'`start_class: "{node_name.title()}"` lists the nearest notables, and '
                        "the points to any one with `target_notable`.",
                    )
                ]

            # Search by ID first if provided
            if node_id is not None:
                found = self.passive_tree_resolver.resolve(node_id)

            # Search by name if not found by ID
            if not found and node_name:
                found, same_name = self._find_passive_by_name(node_name)

            if not found:
                # Ascendancy rows with no graph slot of their own: swap-in nodes
                # (Abyssal Lich), choice options (Infernalist covenants, weapon
                # masteries) and cut content. The PSG resolver can't see them.
                asc_text = self._format_ascendancy_node_fallback(
                    node_id if node_id is not None else node_name
                )
                if asc_text is None and node_name:
                    asc_text = self._format_ascendancy_node_fallback(
                        self._split_ascendancy(node_name)[0]
                    )
                if asc_text:
                    return [types.TextContent(type="text", text=asc_text)]
                return [
                    types.TextContent(
                        type="text",
                        text=f"# Node Not Found\n\nNo passive node matching '{node_name or node_id}'.\n\nTry using `list_all_keystones` or `list_all_notables` to find available nodes.",
                    )
                ]

            # Format detailed response
            response = f"# {found.name}\n\n"
            asked_name = self._split_ascendancy(node_name)[0]
            if node_name and node_id is None and asked_name.lower() != found.name.strip().lower():
                response += (
                    f"> **Near match**: no keystone or notable is named exactly '{node_name}'. "
                    f"Showing the closest, **{found.name}**.\n\n"
                )
            if found.ascendancy:
                try:
                    from .parsers.ascendancy_resolver import AscendancyResolver
                except ImportError:
                    from src.parsers.ascendancy_resolver import AscendancyResolver
                base_class = AscendancyResolver.ASCENDANCY_TO_CLASS.get(found.ascendancy)
                where = f"{found.ascendancy}, {base_class}" if base_class else found.ascendancy
                response += f"**Type:** Ascendancy {found.node_type.replace('_', ' ')} ({where})\n"
            else:
                response += f"**Type:** {found.node_type.title()}\n"
            response += f"**Node ID:** {found.node_id}\n"

            if found.x != 0 or found.y != 0:
                response += f"**Position:** ({found.x:.0f}, {found.y:.0f})\n"

            response += self._format_node_stat_sections(found)

            if same_name:
                response += "\n## Other nodes with this name\n"
                for other in same_name:
                    where = f" ({other.ascendancy})" if other.ascendancy else ""
                    response += f"- node_id {other.node_id}{where}: {'; '.join(other.stats)}\n"

            if found.connections:
                response += f"\n## Connections\n"
                response += f"Connected to {len(found.connections)} adjacent nodes.\n"

            response += "\n" + format_provenance(
                CANONICAL, source="data/game/passive_tree/tree.json"
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting passive node: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # ============================================================================
    # BASE ITEM DATA HANDLERS (2 new handlers)
    # ============================================================================

    async def _handle_list_all_base_items(self, args: dict) -> List[types.TextContent]:
        """List all base item types"""
        try:
            filter_type = args.get("filter_type", "").lower()
            filter_name = args.get("filter_name", "").lower()
            limit = args.get("limit", 100)
            offset = args.get("offset", 0)

            # Get base items from FreshDataProvider
            fresh_provider = get_fresh_data_provider()
            base_items = fresh_provider.get_all_base_items()

            items_list = []
            source_label = "data/game/ (FreshDataProvider)"

            if not base_items:
                # Canonical data/game/base_items/ is the only source (the old
                # items-DB fallback served stale pre-0.5 rows).
                return [
                    types.TextContent(
                        type="text",
                        text="Error: canonical base-item data (data/game/base_items/"
                        "base_items.json) is missing. Reinstall the game-data release.",
                    )
                ]
            if base_items:
                # If filter_type names an item class exactly (e.g. "targe",
                # "Tower Shields"), match on class only -- substring matching
                # would also pull in "Heist Targets" etc.
                class_keys = {
                    k.lower()
                    for d in base_items.values()
                    for k in (d.get("item_class") or "", d.get("item_class_name") or "")
                    if k
                }
                exact_class = filter_type and (
                    filter_type in class_keys or f"{filter_type}s" in class_keys
                )
                for item_id, item_data in base_items.items():
                    name = item_data.get("name", item_id)
                    # Canonical records (data/game/base_items/) carry the item
                    # class -- 1.0 split Shield into TowerShield/Targe/CrestShield.
                    itype = item_data.get("item_class_name") or ""
                    iclass = item_data.get("item_class") or ""

                    # Apply filters
                    if exact_class:
                        if filter_type not in (iclass.lower(), itype.lower()) and (
                            f"{filter_type}s" != itype.lower()
                        ):
                            continue
                    elif filter_type and not any(
                        filter_type in field.lower() for field in (item_id, name, itype, iclass)
                    ):
                        continue
                    if filter_name and filter_name not in name.lower():
                        continue

                    # Unfiltered, show what the tool is for. The full table is
                    # mostly currency, gems, quest items and placeholders.
                    if not (filter_type or filter_name) and iclass not in EQUIPMENT_CLASSES:
                        continue

                    items_list.append(
                        {
                            "id": item_id,
                            "name": name,
                            "type": itype,
                            "level": base_level(item_id, item_data),
                            "summary": base_summary(item_id, item_data),
                        }
                    )

            max_level = args.get("max_level")
            if max_level is not None:
                items_list = [i for i in items_list if i["level"] <= max_level]
            # By name, or with a level limit the most advanced bases first
            items_list.sort(key=lambda x: (-x["level"] if max_level is not None else 0, x["name"]))

            # Limit
            total_count = len(items_list)
            items_list = items_list[offset : offset + limit]

            # Format response
            response = f"# Base Item Types ({len(items_list)} shown, {total_count} total)\n"
            if not (filter_type or filter_name):
                response += (
                    "*Equipment only. Use filter_type or filter_name to search every "
                    f"kind of item ({len(base_items)} in all).*\n"
                )
            if offset + len(items_list) < total_count:
                response += f"*Use offset={offset + limit} for more results*\n"
            response += "\n"

            for item in items_list:
                type_suffix = f" — *{item['type']}*" if item.get("type") else ""
                summary = f": {item['summary']}" if item["summary"] else ""
                response += f"- **{item['name']}**{type_suffix}{summary} (`{item['id']}`)\n"

            if not items_list:
                response += "*No base items found matching filters.*\n"
            else:
                response += f"\n*Source: {source_label}*\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing base items: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_inspect_base_item(self, args: dict) -> List[types.TextContent]:
        """Get complete details for a specific base item"""
        try:
            item_name = args.get("item_name", "").strip()

            if not item_name:
                return [types.TextContent(type="text", text="Error: item_name is required")]

            # Get base items from FreshDataProvider
            fresh_provider = get_fresh_data_provider()
            base_items = fresh_provider.get_all_base_items()

            matches, exact = find_base_items(item_name, base_items)
            if not matches:
                return [
                    types.TextContent(
                        type="text",
                        text=f"# Base Item Not Found\n\nNo base item matching '{item_name}'.\n\nTry using `list_all_base_items` to see available items.",
                    )
                ]

            response = describe_base_items(item_name, matches, exact)
            response += "\n" + format_provenance(
                CANONICAL, source="data/game/base_items/ (via FreshDataProvider)"
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting base item: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # ============================================================================
    # MOD DATA TOOLS HANDLERS
    # ============================================================================

    async def _handle_inspect_mod(self, args: dict) -> List[types.TextContent]:
        """Get complete details for a specific mod.

        Reads inline-resolved stat_id from data/game/mods/mods.json (#118).
        Stats list uses {stat_id, min_value, max_value, is_empty} per-entry;
        the older slot/stat_index/stat_value shape no longer exists.
        """
        try:
            mod_id = args.get("mod_id", "").strip()

            if not mod_id:
                return [types.TextContent(type="text", text="Error: mod_id is required")]

            # Prefer canonical data/game/mods/, fall back to legacy path.
            mods_file = _canonical_mods_path(DATA_DIR)
            if not mods_file.exists():
                mods_file = _legacy_mods_path(DATA_DIR)
            if not mods_file.exists():
                return [
                    types.TextContent(
                        type="text",
                        text="Error: mod data not found. Reinstall the server (`git pull` in a git checkout).",
                    )
                ]

            mods_data = _load_mods(mods_file)

            # Search for mod by ID (case-insensitive)
            found = None
            mod_id_lower = mod_id.lower()

            for mod in mods_data.get("mods", []):
                if mod.get("mod_id", "").lower() == mod_id_lower:
                    found = mod
                    break

            # Try partial match if exact not found
            if not found:
                for mod in mods_data.get("mods", []):
                    if mod_id_lower in mod.get("mod_id", "").lower():
                        found = mod
                        break

            if not found:
                return [
                    types.TextContent(
                        type="text",
                        text=f"# Mod Not Found\n\nNo mod matching '{mod_id}'.\n\nTry using `list_all_mods` or `search_mods_by_stat` to find mods.",
                    )
                ]

            # Format detailed response
            response = f"# {found['mod_id']}\n\n"
            if found.get("display_name"):
                response += f"**Display Name:** *{found['display_name']}*\n"
            response += f"**Generation Type:** {found.get('generation_type_name', 'Unknown')}\n"
            response += f"**Level Requirement:** {found.get('level_requirement', 0)}\n"
            if "domain" in found:
                domain = found.get("domain", 0)
                domain_name = _DOMAIN_NAMES.get(domain)
                response += f"**Domain:** {domain}{f' ({domain_name})' if domain_name else ''}\n"
            rules = _get_item_mod_rules(DATA_DIR)
            if rules.describe(found["mod_id"]):
                response += f"**Text:** {rules.describe(found['mod_id'])}\n"
            if found["mod_id"] in rules.families:
                families = ", ".join(rules.families[found["mod_id"]])
                response += f"**Family:** {families} (one mod per family on an item)\n"
            spawn_weights = rules.spawn_weights.get(found["mod_id"], [])
            if found.get("generation_type_name") in ("PREFIX", "SUFFIX", "CORRUPTED"):
                if rules.is_random_roll(found["mod_id"]):
                    tags = ", ".join(tag for tag, weight in spawn_weights if weight)
                    response += f"**Rolls on item tags:** {tags}\n"
                elif spawn_weights:
                    response += "**Rolls on:** nothing at random; only crafting adds it\n"
            response += "\n"

            # Show stats — inline-stat_id-aware (#118). Falls back to
            # stat_lookup only when an older record lacks inline stat_id.
            stat_lookup = _load_stat_lookup(DATA_DIR)
            resolved = _iter_resolved_stats(found, stat_lookup=stat_lookup)
            if resolved:
                response += "## Stats\n"
                for r in resolved:
                    src_marker = "" if r["from_inline"] else " *(via stat_lookup fallback)*"
                    if r["min_value"] == r["max_value"]:
                        response += f"- `{r['stat_id']}`: {r['min_value']}{src_marker}\n"
                    else:
                        response += f"- `{r['stat_id']}`: {r['min_value']} to {r['max_value']}{src_marker}\n"
                response += "\n"
            elif found.get("stats"):
                # All stats were is_empty — record is a structural/sentinel mod
                response += "## Stats\n*(no resolvable stats — all entries marked empty)*\n\n"

            response += "\n" + format_provenance(
                CANONICAL, source=f"{mods_file.relative_to(DATA_DIR.parent).as_posix()}"
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error inspecting mod: {e}", exc_info=True)
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_list_all_mods(self, args: dict) -> List[types.TextContent]:
        """List all mods with filtering, pagination, detail levels, and format options."""
        try:
            from src.utils.response_formatter import (
                MOD_FIELDS,
                PaginationMeta,
                compact_json,
                filter_fields,
                format_list_response,
            )

            generation_type = args.get("generation_type")
            filter_stat = args.get("filter_stat", "").strip().lower()
            limit = args.get("limit", 20)
            offset = args.get("offset", 0)
            detail = args.get("detail", "standard")
            output_format = args.get("format", "markdown")

            # Prefer canonical data/game/mods/, fall back to legacy path (#118).
            mods_file = _canonical_mods_path(DATA_DIR)
            if not mods_file.exists():
                mods_file = _legacy_mods_path(DATA_DIR)
            if not mods_file.exists():
                return [
                    types.TextContent(
                        type="text",
                        text="Error: mod data not found. Reinstall the server (`git pull` in a git checkout).",
                    )
                ]

            mods_data = _load_mods(mods_file)

            # Stat lookup is a no-op fallback for modern inline-stat_id dumps,
            # but keeps filter_stat working against older extractions too.
            stat_lookup = _load_stat_lookup(DATA_DIR) if filter_stat else None

            describe = _get_item_mod_rules(DATA_DIR).describe

            # Filter mods. filter_stat matches the mod_id, the item text OR any
            # resolved stat_id — previously it only checked mod_id, so a stat-id query
            # like "convert_to_fire" returned 0 results even though the mods
            # exist (field bug, 2026-06-16). Now it agrees with
            # find_stat_sources, which keys on stat_id.
            filtered_mods = []
            for mod in mods_data.get("mods", []):
                if generation_type and mod.get("generation_type_name") != generation_type:
                    continue
                filtered_mods.append(mod)

            def lines_of(mod: dict) -> List[str]:
                stats = _iter_resolved_stats(mod, stat_lookup=stat_lookup)
                text = describe(mod.get("mod_id", "")) or ""
                ids = (r["stat_id"] for r in stats)
                return [mod.get("mod_id", ""), text, *text.split(" / "), *ids]

            match_note = ""
            if filter_stat:
                filtered_mods, match_note = pick_by_text(
                    filter_stat, filtered_mods, lines_of, words_match
                )

            # Sort by level requirement
            filtered_mods.sort(key=lambda m: m.get("level_requirement", 0))

            # Pagination
            total = len(filtered_mods)
            paginated = filtered_mods[offset : offset + limit]
            meta = PaginationMeta(total=total, limit=limit, offset=offset, showing=len(paginated))

            # Filter by detail level
            filtered = [filter_fields(m, detail, MOD_FIELDS) for m in paginated]

            # Format response
            if output_format == "compact":
                response = compact_json({"results": filtered, "meta": meta.to_dict()})
            else:
                response = format_list_response(
                    filtered,
                    meta,
                    "Mods",
                    item_formatter=lambda m: self._format_mod_item(m, detail),
                )
                response += match_note

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error listing mods: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _format_mod_item(self, mod: dict, detail: str) -> str:
        """Format a single mod for markdown output.

        Value range is now read from the first non-empty entry in stats[]
        (the canonical schema), not top-level min_value/max_value (which
        don't exist in current extractions — #118).
        """
        if detail == "summary":
            return f"- {mod.get('mod_id', 'Unknown')} ({mod.get('generation_type_name', '?')})\n"

        result = f"### {mod.get('mod_id', 'Unknown')}"
        if mod.get("display_name"):
            result += f" — *{mod['display_name']}*"
        result += "\n"
        text = _get_item_mod_rules(DATA_DIR).describe(mod.get("mod_id", ""))
        if text:
            result += f"- Text: {text}\n"
        result += f"- Type: {mod.get('generation_type_name', 'Unknown')}\n"
        if detail in ("standard", "full"):
            result += f"- Level: {mod.get('level_requirement', 0)}\n"
            rng = _mod_value_range(mod)
            if rng is not None:
                if rng["min"] == rng["max"]:
                    result += f"- Value: {rng['min']}\n"
                else:
                    result += f"- Value: {rng['min']} to {rng['max']}\n"
            if detail == "full":
                # Surface stat_ids in full-detail mode (#118 inline-aware)
                resolved = _iter_resolved_stats(mod)
                if resolved:
                    stat_ids = [r["stat_id"] for r in resolved]
                    result += f"- Stats: {', '.join(stat_ids)}\n"
        result += "\n"
        return result

    async def _handle_search_mods_by_stat(self, args: dict) -> List[types.TextContent]:
        """Search for mods by stat keyword.

        Searches across THREE surfaces (any match qualifies):
        1. mod_id (engine identifier, e.g. 'LifeRegeneration1')
        2. display_name (in-game suffix/prefix, e.g. 'of Recovery')
        3. resolved stat_id strings via cross-reference (e.g. 'base_life_regeneration_rate_per_second')

        The query is also tokenized — multi-word inputs like 'life regeneration'
        match across word boundaries AND against snake_case stat IDs.

        Reads from data/game/mods/ + data/game/stats/ canonical layout (PR #69/#70).
        Falls back to legacy data/poe2_mods_extracted.json if data/game/ isn't
        populated yet (eg fresh checkout before first git pull of game data).
        """
        try:
            stat_keyword = (
                args.get("stat_keyword") or args.get("query") or args.get("keyword") or ""
            )
            stat_keyword = stat_keyword.strip().lower()
            generation_type = args.get("generation_type")
            limit = args.get("limit", 50)
            offset = args.get("offset", 0)
            rules = _get_item_mod_rules(DATA_DIR)
            query = _split_numbers(stat_keyword)
            item = None
            if args.get("item_class"):
                item = rules.find_item(args["item_class"])
                if item is None:
                    return [self._unknown_item_error(args["item_class"], rules)]

            if not stat_keyword:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: stat_keyword (or alias: query, keyword) is required",
                    )
                ]

            # Tokenize the query — split on whitespace/underscore so 'life regeneration'
            # matches snake_case stat IDs like 'base_life_regeneration_rate_per_second'.
            tokens = [t for t in spell_out(stat_keyword).lower().replace("_", " ").split() if t]

            # Canonical data path first, legacy fallback
            game_mods_file = DATA_DIR / "game" / "mods" / "mods.json"
            legacy_mods_file = DATA_DIR / "poe2_mods_extracted.json"
            if game_mods_file.exists():
                mods_source = game_mods_file
            elif legacy_mods_file.exists():
                mods_source = legacy_mods_file
            else:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: mod data not found. Reinstall the server (`git pull` in a git checkout).",
                    )
                ]

            mods_data = _load_mods(mods_source)

            # Build stat_key -> stat_id lookup from data/game/stats/ when available.
            # This is what lets us search by stat description rather than just mod_id.
            stats_file = DATA_DIR / "game" / "stats" / "stats.json"
            stat_lookup: Dict[int, str] = {}
            if stats_file.exists():
                try:
                    with open(stats_file, "r", encoding="utf-8") as f:
                        stats_data = json.load(f)
                    for entry in stats_data.get("stats", []):
                        stat_lookup[entry["row_index"]] = entry["stat_id"]
                except Exception as e:
                    logger.warning(f"search_mods: failed to load stats lookup: {e}")

            def matches(text: str) -> bool:
                """True if every query token appears in the lowercased text."""
                if not text:
                    return False
                lc = text.lower()
                return all(t in lc for t in tokens)

            matching_mods = []
            candidates = []  # the mods the filters leave, for a second look by looser words
            text_ranks: Dict[str, int] = {}
            for mod in mods_data.get("mods", []):
                # Apply generation type filter first (cheap)
                if generation_type and mod.get("generation_type_name") != generation_type:
                    continue

                mod_id = mod.get("mod_id", "")
                display_name = mod.get("display_name", "")

                if item is not None and not rules.can_roll(mod, item):
                    continue
                candidates.append(mod)

                # Surface 0: the text an item shows
                rank = rules.text_rank(mod_id, query)
                if rank is not None:
                    text_ranks[mod_id] = rank
                    matching_mods.append(mod)
                    continue

                # Surface 1: mod_id
                if matches(mod_id):
                    matching_mods.append(mod)
                    continue
                # Surface 2: display_name
                if display_name and matches(display_name):
                    matching_mods.append(mod)
                    continue
                # Surface 3: inline stat_ids (#118), with stat_lookup as fallback
                resolved = _iter_resolved_stats(mod, stat_lookup=stat_lookup or None)
                if resolved:
                    stat_ids_text = " ".join(r["stat_id"] for r in resolved)
                    if matches(stat_ids_text):
                        matching_mods.append(mod)
                        continue

            match_note = ""
            if not matching_mods:
                matching_mods, match_note = pick_by_text(
                    stat_keyword, candidates, lambda m: rules.text.get(m["mod_id"], [])
                )
            else:
                also, match_note = same_stat(
                    stat_keyword,
                    candidates,
                    lambda m: rules.text.get(m["mod_id"], []),
                    matching_mods,
                )
                matching_mods += also
                text_ranks.update({mod["mod_id"]: 1 for mod in also})

            asked = StatQuery(stat_keyword)

            def closeness(mod: dict) -> int:
                """'+(10-19) to maximum Life' before 'Recover 1% of maximum Life on Kill'."""
                found = [asked.rank(line) for line in rules.text.get(mod["mod_id"], [])]
                return min((rank[0] for rank in found if rank), default=9)

            # Best text match first, mods a player can roll before the rest, then level
            matching_mods.sort(
                key=lambda m: (
                    text_ranks.get(m["mod_id"], 3),
                    not rules.is_random_roll(m["mod_id"]),
                    m.get("domain") not in _DOMAIN_NAMES,
                    closeness(m),
                    m.get("level_requirement", 0),
                )
            )

            total_found = len(matching_mods)
            matching_mods = matching_mods[offset : offset + limit]
            next_offset = offset + len(matching_mods)

            response = f"# Mods Search: '{stat_keyword}'\n\n"
            response += f"**Found:** {total_found} mods"
            if matching_mods and len(matching_mods) < total_found:
                response += f" (showing {offset + 1}-{next_offset})"
            response += "\n"
            if matching_mods and next_offset < total_found:
                response += f"*Use offset={next_offset} for more results*\n"
            response += f"**Source:** `{mods_source.relative_to(DATA_DIR.parent)}`"
            if stat_lookup:
                response += f" + stat cross-reference ({len(stat_lookup):,} stat IDs)"
            response += "\n"

            response += match_note
            if generation_type:
                response += f"**Filter:** {generation_type}\n"
            if item is not None:
                response += f"**Item:** {item.label} (only mods that roll on it)\n"

            response += f"\n## Results\n\n"

            if not matching_mods and total_found:
                response += f"*No more results: offset {offset} is past the last one.*\n"
            elif not matching_mods:
                response += "*No mods found matching your search.*\n\n"
                response += "Tips:\n"
                response += "- Multi-word queries are tokenized — 'life regeneration' matches mods where both words appear\n"
                response += "- Searches mod_id, display_name, AND resolved stat IDs (when stats data is available)\n"
                response += "- Try shorter keywords: 'life', 'fire', 'resist', 'damage'\n"
            else:
                for mod in matching_mods:
                    response += f"### {mod['mod_id']}"
                    if mod.get("display_name"):
                        response += f" — *{mod['display_name']}*"
                    response += "\n"
                    if rules.describe(mod["mod_id"]):
                        response += f"- Text: {rules.describe(mod['mod_id'])}\n"
                    if text_ranks.get(mod["mod_id"]) == 0 and query.numbers:
                        response += "- The rolled value fits this tier\n"
                    response += f"- Type: {mod.get('generation_type_name', 'Unknown')}\n"
                    response += f"- Level: {mod.get('level_requirement', 0)}\n"
                    # Surface stat IDs — inline first, stat_lookup fallback (#118)
                    resolved = _iter_resolved_stats(mod, stat_lookup=stat_lookup or None)
                    if resolved:
                        sids = [r["stat_id"] for r in resolved]
                        response += f"- Stats: {', '.join(sids)}\n"
                    response += "\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error searching mods by stat: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_get_mod_tiers(self, args: dict) -> List[types.TextContent]:
        """Show a mod's tiers on one item type, or on every type that rolls it."""
        try:
            mod_name = str(args.get("mod_base") or "").strip()
            item_type = str(args.get("item_type") or "").strip()
            if not mod_name:
                return [types.TextContent(type="text", text="Error: mod_base is required")]

            mods_file = _canonical_mods_path(DATA_DIR)
            rules = _get_item_mod_rules(DATA_DIR)
            if not mods_file.exists() or not rules.available:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: the mod data is missing or too old. Run `check_for_updates`.",
                    )
                ]

            response = _describe_mod_tiers(
                rules, _load_mods(mods_file)["mods"], mod_name, item_type
            )
            response += "\n" + format_provenance(
                CANONICAL,
                source=f"{mods_file.relative_to(DATA_DIR.parent).as_posix()}, {_MOD_RULES_SOURCE}",
            )
            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error getting mod tiers: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # ============================================================================
    # TIER 2 MOD VALIDATION TOOL HANDLERS
    # ============================================================================

    async def _handle_validate_item_mods(self, args: dict) -> List[types.TextContent]:
        """Validate if a set of mods can legally exist on an item"""
        try:
            mod_ids = args.get("mod_ids", [])
            item_level = args.get("item_level", 83)
            rules = _get_item_mod_rules(DATA_DIR)
            base_type = str(args.get("base_type") or args.get("item_class") or "").strip()
            item = rules.find_item(base_type) if base_type else None
            if base_type and rules.available and item is None:
                return [self._unknown_item_error(base_type, rules)]

            if not mod_ids:
                return [types.TextContent(type="text", text="Error: mod_ids list is required")]

            # Prefix/suffix budget depends on rarity (rarity.datc64); default rare.
            try:
                limits = _get_affix_limits(args.get("rarity"))
            except ValueError as e:
                return [types.TextContent(type="text", text=f"Error: {e}")]

            # Load mods from JSON file
            mods_file = _find_mods_file(DATA_DIR)
            if mods_file is None:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Mod database not found. File data/game/mods/mods.json is missing.",
                    )
                ]

            mods_data = _load_mods(mods_file)

            # Create a lookup dictionary
            mods_by_id = {m["mod_id"]: m for m in mods_data.get("mods", [])}

            # Validate mods and collect info
            errors = []
            warnings = []
            conflicts = []
            found_mods = []
            not_found = []

            for mod_id in mod_ids:
                if mod_id in mods_by_id:
                    found_mods.append(mods_by_id[mod_id])
                else:
                    not_found.append(mod_id)
                    errors.append(f"Mod not found: {mod_id}")

            if not_found:
                # Still continue validation with found mods
                pass

            # The game's own families: different ids can share one
            for conflict_mod, mod_id, family in rules.family_conflicts(
                m["mod_id"] for m in found_mods
            ):
                conflicts.append((conflict_mod, mod_id))
                errors.append(
                    f"Mod family conflict: {conflict_mod} and {mod_id} are both from '{family}' family"
                )

            if item is not None:
                errors.extend(rules.item_errors(found_mods, item))
            elif rules.available:
                warnings.append(
                    "No base_type given, so whether these mods roll on the item was not checked"
                )
            else:
                warnings.append("Item rules are missing from this data release; base not checked")
            for mod in found_mods:
                if (
                    mod.get("generation_type_name") in ("PREFIX", "SUFFIX")
                    and mod["mod_id"] in rules.spawn_weights
                    and not rules.is_random_roll(mod["mod_id"])
                ):
                    warnings.append(
                        f"{mod['mod_id']} never rolls at random; only crafting adds it, and the "
                        "items it can be crafted on are not checked"
                    )

            # Check prefix/suffix counts
            prefix_count = sum(1 for m in found_mods if m.get("generation_type_name") == "PREFIX")
            suffix_count = sum(1 for m in found_mods if m.get("generation_type_name") == "SUFFIX")
            implicit_count = sum(
                1 for m in found_mods if m.get("generation_type_name") == "IMPLICIT"
            )
            corrupted_count = sum(
                1 for m in found_mods if m.get("generation_type_name") == "CORRUPTED"
            )

            MAX_IMPLICITS = 2

            errors.extend(_check_affix_counts(prefix_count, suffix_count, limits))

            if implicit_count > MAX_IMPLICITS:
                warnings.append(
                    f"High implicit count: {implicit_count} (typical max {MAX_IMPLICITS})"
                )

            # Check level requirements
            for mod in found_mods:
                mod_level = mod.get("level_requirement", 0)
                if mod_level > item_level:
                    text = (
                        f"{mod.get('mod_id')} requires ilvl {mod_level}, item is ilvl {item_level}"
                    )
                    # Only an item level the caller gave can rule a mod out, and
                    # crafting-only mods (essences) are not random rolls.
                    given = args.get("item_level") is not None
                    if given and rules.is_random_roll(mod.get("mod_id", "")):
                        errors.append(text)
                    else:
                        warnings.append(text)

            # Determine overall validity
            is_valid = len(errors) == 0

            # Format response
            response = "# Mod Validation Result\n\n"
            response += f"**Valid:** {'YES' if is_valid else 'NO'}\n"
            response += f"**Item Level:** {item_level}\n"
            response += f"**Rarity:** {limits.rarity.capitalize()}\n"
            if item is not None:
                response += f"**Item:** {item.label} (rules: {_MOD_RULES_SOURCE})\n"
            response += "\n"

            response += "## Mod Counts\n"
            response += f"- Prefixes: {prefix_count}/{limits.max_prefixes}\n"
            response += f"- Suffixes: {suffix_count}/{limits.max_suffixes}\n"
            if implicit_count > 0:
                response += f"- Implicits: {implicit_count}\n"
            if corrupted_count > 0:
                response += f"- Corrupted: {corrupted_count}\n"
            response += f"- Limits source: {_AFFIX_LIMITS_SOURCE}\n"
            response += "\n"

            if errors:
                response += "## ERRORS\n"
                for error in errors:
                    response += f"- {error}\n"
                response += "\n"

            if warnings:
                response += "## Warnings\n"
                for warning in warnings:
                    response += f"- {warning}\n"
                response += "\n"

            if conflicts:
                response += "## Conflicts\n"
                for mod1, mod2 in conflicts:
                    response += f"- {mod1} conflicts with {mod2}\n"
                response += "\n"

            if found_mods:
                response += "## Validated Mods\n"
                for mod in found_mods:
                    text = rules.describe(mod["mod_id"])
                    response += f"- {mod.get('mod_id')}: {mod.get('generation_type_name')} (Level {mod.get('level_requirement', 0)}){f' {text}' if text else ''}\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error validating item mods: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    @staticmethod
    def _unknown_item_error(name: str, rules) -> types.TextContent:
        """The reply when an item name matches no base, class or tag."""
        return types.TextContent(
            type="text",
            text=(
                f"Error: unknown item_class '{name}'. Use a base item name (see "
                "list_all_base_items) or one of: " + ", ".join(rules.item_classes())
            ),
        )

    async def _handle_get_available_mods(self, args: dict) -> List[types.TextContent]:
        """Get all mods that could roll on an item by generation type.

        Optional `item_class` (a base such as "Vile Robe", or a class such as
        "Wand") keeps mods the item can roll, by its full tag set and the game's
        first-matching-tag rule (src/item_mod_rules.py).
        """
        try:
            generation_type = args.get("generation_type", "").upper()
            max_level = args.get("max_level", 100)
            limit = min(args.get("limit", 100), 200)  # Cap at 200
            offset = args.get("offset", 0)
            item_class_raw = (args.get("item_class") or "").strip()

            if generation_type not in ["PREFIX", "SUFFIX"]:
                return [
                    types.TextContent(
                        type="text", text="Error: generation_type must be 'PREFIX' or 'SUFFIX'"
                    )
                ]

            # Optional rarity: report how many of this affix type it allows.
            rarity_limits = None
            if args.get("rarity"):
                try:
                    rarity_limits = _get_affix_limits(args.get("rarity"))
                except ValueError as e:
                    return [types.TextContent(type="text", text=f"Error: {e}")]

            rules = _get_item_mod_rules(DATA_DIR)
            item = None
            if item_class_raw:
                if not rules.available:
                    return [
                        types.TextContent(
                            type="text",
                            text=(
                                "Error: item_class filtering needs data/game/mods/"
                                "mod_rules.json and spawn_tags.json. Update to a data "
                                "release that includes them."
                            ),
                        )
                    ]
                item = rules.find_item(item_class_raw)
                if item is None:
                    return [self._unknown_item_error(item_class_raw, rules)]

            # Load mods from JSON file
            mods_file = _find_mods_file(DATA_DIR)
            if mods_file is None:
                return [
                    types.TextContent(
                        type="text",
                        text="Error: Mod database not found. File data/game/mods/mods.json is missing.",
                    )
                ]

            mods_data = _load_mods(mods_file)

            # Filter mods
            available_mods = []
            for mod in mods_data.get("mods", []):
                if mod.get("generation_type_name") != generation_type:
                    continue
                if mod.get("level_requirement", 0) > max_level:
                    continue
                if item is not None and not rules.can_roll(mod, item):
                    continue
                if item is None and rules.available:  # leave out monster, map, essence-only mods
                    if mod.get("domain") not in DOMAIN_NAMES:
                        continue
                    if not rules.is_random_roll(mod.get("mod_id", "")):
                        continue
                available_mods.append(mod)

            # Sort by level requirement
            available_mods.sort(key=lambda m: m.get("level_requirement", 0))

            # Group by mod family for better presentation
            families = {}
            for mod in available_mods:
                mod_id = mod.get("mod_id", "")
                family = mod_id.rstrip("0123456789_") or mod_id

                if family not in families:
                    families[family] = []
                families[family].append(mod)

            # Apply limit to families
            limited_families = list(families.items())[offset : offset + limit]

            # Format response
            response = f"# Available {generation_type} Mods\n\n"
            if item is not None:
                response += f"**Item class filter:** {item.label} (rules: {_MOD_RULES_SOURCE})\n"
            response += f"**Total families:** {len(families)}\n"
            response += f"**Total mods:** {len(available_mods)}\n"
            response += f"**Max level filter:** {max_level}\n"
            if rarity_limits is not None:
                slots = (
                    rarity_limits.max_prefixes
                    if generation_type == "PREFIX"
                    else rarity_limits.max_suffixes
                )
                response += (
                    f"**{rarity_limits.rarity.capitalize()} items allow:** "
                    f"{slots} {generation_type.lower()}es\n"
                )
                if slots == 0:
                    response += (
                        f"*{rarity_limits.rarity.capitalize()} items take no explicit "
                        f"{generation_type.lower()} mods.*\n"
                    )
            response += "\n"
            if item is not None and not available_mods:
                response += f"*No {generation_type} mods roll on {item.label}.*\n"

            response += "## Mod Families\n\n"

            for family, mods in limited_families:
                highest_tier = mods[-1]  # Last one has highest level
                response += f"### {family}\n"
                response += f"- Tiers: {len(mods)}\n"
                response += f"- Level range: {mods[0].get('level_requirement', 0)} - {highest_tier.get('level_requirement', 0)}\n"
                response += f"- Best tier: {highest_tier.get('mod_id')}\n"
                text = rules.describe(highest_tier["mod_id"])
                if text:
                    response += f"- Text: {text}\n"
                if item is not None:
                    grown = [m["mod_id"] for m in mods if rules.needs_genesis_tree(m, item)]
                    if grown:
                        some = "" if len(grown) == len(mods) else f" ({', '.join(grown)})"
                        response += f"- Note: {GENESIS_TREE_ONLY}{some}\n"
                response += f"- Excludes: other {', '.join(rules.mod_families(highest_tier['mod_id']))} mods\n\n"

            next_offset = offset + len(limited_families)
            if families and not limited_families:
                response += f"*No more families: offset {offset} is past the last one.*\n"
            elif len(limited_families) < len(families):
                response += f"\n*Showing {offset + 1}-{next_offset} of {len(families)} families."
                if next_offset < len(families):
                    response += f" Use offset={next_offset} for more."
                    if item is None:
                        response += " Pass item_class to list only what one item can roll."
                response += "*\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error getting available mods: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_get_live_game_state(self, args: dict) -> List[types.TextContent]:
        """Read who and where the player is from the local client log (Client.txt)."""
        try:
            include_events = args.get("include_recent_events", False)
            event_limit = min(int(args.get("event_limit", 25)), 200)
            log_path = args.get("log_path")

            # Honor an explicit path override; otherwise use the shared reader
            # built at init (falls back to a fresh one if init was skipped).
            reader = self.client_log_reader
            if log_path or reader is None:
                reader = ClientLogReader(log_path=log_path)

            if not reader.is_available():
                response = (
                    "# Live Game State\n\n"
                    ":warning: **Client.txt not found.** The game log could not be "
                    "located at any known install path.\n\n"
                    "- The game may not be installed, or is in a custom location.\n"
                    "- Pass `log_path` pointing at `...\\Path of Exile 2\\logs\\Client.txt`.\n"
                )
                return [types.TextContent(type="text", text=response)]

            # A search far back can read up to 64 MB; keep the event loop free.
            state = await asyncio.to_thread(reader.get_current_state)

            live = state["is_live"]
            idle = state["idle_minutes"]
            if live:
                response = "# Live Game State\n\n"
            else:
                response = "# Last Known Game State\n\n"
                if idle is None:
                    response += ":warning: **The game log is empty.** Start the game once.\n\n"
                else:
                    age = f"{idle / 1440:.0f} days" if idle >= 2880 else f"{idle / 60:.1f} hours"
                    response += (
                        f":warning: **Not live:** the game last wrote to its log {age} ago, so "
                        "it is probably closed. The player may have changed since.\n\n"
                    )
            response += f"- **Character:** {state.get('character') or '(unknown)'}"
            seen, session = state["character_seen_at"], state["session_start"]
            if seen and session and seen < session:
                response += (
                    f" *(last seen {seen}, before the game was last started — "
                    "check with the player if they switched characters)*"
                )
            response += "\n"
            response += (
                f"- **Class / Ascendancy:** {state.get('ascendancy_or_class') or '(unknown)'}\n"
            )
            response += f"- **Level:** {state.get('level') if state.get('level') is not None else '(unknown)'}\n"

            area_code = state.get("area_code")
            if area_code:
                name = f"{state['area_name']} (`{area_code}`)" if state["area_name"] else None
                response += (
                    f"- **{'Current' if live else 'Last'} area:** {name or f'`{area_code}`'}, "
                    f"monster level {state.get('area_level')}, seed {state.get('area_seed')}\n"
                )
                if state.get("area_level") is not None:
                    try:
                        penalty = get_resistance_penalty(state["area_level"])
                        response += (
                            f"- **Elemental resistance penalty at area level "
                            f"{state['area_level']}:** {penalty}%\n"
                        )
                    except (OSError, ValueError, KeyError, TypeError) as e:
                        logger.warning(f"Resistance penalty lookup failed: {e}")
            else:
                response += "- **Current area:** (unknown)\n"

            if state.get("instance_server"):
                response += f"- **Instance server:** {state['instance_server']}\n"
            if state.get("afk") is not None:
                response += f"- **AFK:** {'ON' if state['afk'] else 'OFF'}\n"
            if state["deaths_since"]:
                response += f"- **Deaths since {state['deaths_since']}:** {state['deaths']}\n"
            response += f"- **Last log entry:** {state['last_activity'] or '(none)'}\n"
            response += f"\n*Log: `{state.get('log_path')}`*\n"

            if include_events:
                events = await asyncio.to_thread(reader.get_recent_events, event_limit)
                response += f"\n## Recent events ({len(events)})\n\n"
                for ev in events:
                    parts = [f"`{ev['timestamp']}`", f"**{ev['kind']}**"]
                    hidden = {"timestamp", "kind", "log_level"}
                    if ev["kind"] == "whisper" and not args.get("include_whispers"):
                        hidden |= {"who", "text"}
                    detail = {k: v for k, v in ev.items() if k not in hidden}
                    parts.append(", ".join(f"{k}={v}" for k, v in detail.items()))
                    response += "- " + " — ".join(p for p in parts if p) + "\n"

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error reading live game state: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _handle_get_game_config(self, args: dict) -> List[types.TextContent]:
        """Read the local PoE2 client config INI (poe2_production_Config.ini).

        Local file read only. Provides playstyle/context (input mode, current
        act, display, GPU). account_name is intentionally surfaced even though
        Steam auth usually leaves it blank.
        """
        try:
            full = args.get("full", False)
            config_path = args.get("config_path")

            reader = self.game_config_reader
            if config_path or reader is None:
                reader = GameConfigReader(config_path=config_path)

            if not reader.is_available():
                response = (
                    "# Game Config\n\n"
                    ":warning: **poe2_production_Config.ini not found** at any known "
                    "path.\n\n- Pass `config_path` to "
                    "`...\\Documents\\My Games\\Path of Exile 2\\poe2_production_Config.ini`.\n"
                )
                return [types.TextContent(type="text", text=response)]

            if not reader.is_game_config():
                response = (
                    "# Game Config\n\n"
                    f":warning: **`{reader.config_path}` is not a readable PoE2 config**, so "
                    "nothing from it is shown.\n\n"
                    "- This tool only reads `poe2_production_Config.ini`. Leave out "
                    "`config_path` to find it automatically.\n"
                    "- If this is that file, start the game once so it writes it again.\n"
                )
                return [types.TextContent(type="text", text=response)]

            if full:
                raw = reader.read_all()
                response = "# Game Config (full)\n\n"
                response += f"*Source: `{reader.config_path}`*\n\n"
                for section, kv in raw.items():
                    response += f"## [{section}]\n\n"
                    for k, v in kv.items():
                        response += f"- `{k}` = {v}\n"
                    response += "\n"
                return [types.TextContent(type="text", text=response)]

            s = reader.get_summary()
            response = "# Game Config\n\n"
            response += (
                "*Source: local PoE2 client config (poe2_production_Config.ini) — no network*\n\n"
            )
            response += f"- **Account name:** {s.get('account_name') or '(empty)'}\n"
            if s.get("account_name_note"):
                response += f"  *({s['account_name_note']})*\n"
            response += f"- **Gateway:** {s.get('gateway') or '(unknown)'}\n"
            response += f"- **Input mode:** {s.get('input_mode') or '(unknown)'} *(wasd vs click-to-move)*\n"
            response += f"- **Act when the game last saved its settings:** {s.get('current_act_environment') or '?'}"
            if s.get("current_act_hint"):
                response += f" *({s['current_act_hint']})*"
            response += "\n"
            response += f"- **Resolution:** {s.get('resolution') or '(unknown)'}\n"
            response += f"- **Renderer:** {s.get('renderer') or '(unknown)'}\n"
            response += f"- **Upscale:** {s.get('upscale') or '(none)'}\n"
            fps_cap = s.get("framerate_limit")
            fps_on = s.get("framerate_limit_enabled")
            response += f"- **Framerate cap:** {fps_cap} ({'enabled' if fps_on == 'true' else 'disabled'})\n"
            response += f"- **GPU:** {s.get('gpu') or '(unknown)'}\n"
            response += f"\n*Config: `{s.get('config_path')}`*\n"
            response += (
                "\n*Tip: use `get_live_game_state` for live character identity (Client.txt).*\n"
            )

            return [types.TextContent(type="text", text=response)]

        except Exception as e:
            logger.error(f"Error reading game config: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # ============================================================================
    # FORMATTING METHODS
    # ============================================================================

    def _format_gear_stats(self, gear: dict) -> str:
        """Format gear stats for display"""
        if not gear:
            return "*No gear data provided*"

        result = ""
        for key, value in gear.items():
            result += f"- {key}: {value}\n"
        return result

    # Formatting Methods

    def _format_character_analysis(
        self, character_data: dict, analysis: dict, recommendations: str, passive_analysis=None
    ) -> str:
        """Format character analysis response"""
        # Format ascendancy display - show "Not Selected" if None
        ascendancy = character_data.get("ascendancy")
        ascendancy_display = ascendancy if ascendancy else "Not Selected"

        response = f"""# Character Analysis: {character_data.get('name', 'Unknown')}

## Basic Info
- Class: {character_data.get('class', 'Unknown')}
- Level: {character_data.get('level', '?')}
- Ascendancy: {ascendancy_display}

## Build Score
- Overall Score: {analysis.get('overall_score', 0):.2f}/1.00
- Build Tier: {analysis.get('tier', 'Unknown')}

## Strengths
{self._format_list(analysis.get('strengths', []))}

## Weaknesses
{self._format_list(analysis.get('weaknesses', []))}

## Key Metrics
- DPS: {analysis.get('dps', 0):,.0f}
- Effective HP: {analysis.get('ehp', 0):,.0f}
- Defense Rating: {analysis.get('defense_rating', 0):.2f}/1.00
{self._format_resistances(analysis.get('resistances', {}))}"""

        # Add passive tree analysis if available
        if passive_analysis:
            response += f"""
## Passive Tree ({passive_analysis.total_nodes} nodes allocated)
"""
            if passive_analysis.class_start:
                response += f"- Starting Class: {passive_analysis.class_start}\n"

            if passive_analysis.keystones:
                response += f"- Keystones ({len(passive_analysis.keystones)}): "
                response += ", ".join(n.name for n in passive_analysis.keystones) + "\n"

            if passive_analysis.notables:
                response += f"- Notables ({len(passive_analysis.notables)}): "
                response += ", ".join(n.name for n in passive_analysis.notables) + "\n"

            if passive_analysis.jewel_sockets:
                response += f"- Jewel Sockets: {len(passive_analysis.jewel_sockets)}\n"

            response += f"- Small Nodes: {len(passive_analysis.small_nodes)}\n"

            if passive_analysis.tree_region:
                response += f"- Tree Region: {passive_analysis.tree_region}\n"

            if not passive_analysis.is_connected:
                response += "- WARNING: Build has disconnected nodes!\n"

            if passive_analysis.connectivity_note:
                response += f"- {passive_analysis.connectivity_note}\n"

            # Show nearest unallocated notables
            if passive_analysis.nearest_notables:
                response += "\n### Nearest Unallocated Notables\n"
                for node, dist in passive_analysis.nearest_notables[:5]:
                    response += f"- {node.name} ({dist} nodes away)\n"
                    if node.stats:
                        response += f"  - {node.stats[0]}\n"

        # #149: surface the RAW allocated node-id array so downstream tools
        # (analyze_passive_tree) can be chained on real characters instead of
        # the caller having to fabricate 80+ integers. Rendered even when the
        # summary analysis above is unavailable — the ids come straight from
        # the fetched character data.
        raw_tree = character_data.get("passive_tree")
        raw_node_ids = (
            raw_tree.get("allocated_nodes") if isinstance(raw_tree, dict) else raw_tree
        ) or []
        node_ids = sorted(
            int(n)
            for n in raw_node_ids
            if isinstance(n, int) or (isinstance(n, str) and n.isdigit())
        )
        if node_ids:
            response += f"\n### Passive Node IDs ({len(node_ids)})\n"
            response += f"`passive_node_ids`: {node_ids}\n"
            if self.passive_tree_resolver:
                unresolved = [n for n in node_ids if self.passive_tree_resolver.resolve(n) is None]
                response += f"`unresolved_node_ids` (absent from local tree): {unresolved}\n"
            response += "Feed `passive_node_ids` directly into `analyze_passive_tree`.\n"

        # Add skill gems section
        skills_section = self._format_skills_section(character_data)
        if skills_section:
            response += skills_section

        # Add gear section
        gear_section = self._format_equipment_section(character_data)
        if gear_section:
            response += gear_section

        # Add charms section (PoE2 triggered items)
        charms_section = self._format_charms_section(character_data)
        if charms_section:
            response += charms_section

        if recommendations:
            response += f"\n## AI Recommendations\n{recommendations}"

        return response

    @staticmethod
    def _format_item_entry(item: dict, slot_label: str) -> str:
        """Render one equipment item as a markdown block (header + key mods)."""
        name = item.get("name", "") or item.get("type_line", "Unknown Item")
        type_line = item.get("type_line", "")
        rarity = item.get("rarity", "Normal")
        corrupted = " (Corrupted)" if item.get("corrupted") else ""
        if isinstance(rarity, int):
            rarity = {0: "Normal", 1: "Magic", 2: "Rare", 3: "Unique"}.get(rarity, "Unknown")

        out = f"\n### {slot_label}: {name if rarity == 'Unique' else (name or type_line)}{corrupted}\n"
        if type_line and type_line != name:
            out += f"*{type_line}*\n"

        # mods shape varies: poe.ninja route = {implicit,explicit}; PoB route = flat list
        mods = item.get("mods") or {}
        max_mods = 5
        if isinstance(mods, dict):
            shown = 0
            for m in (mods.get("implicit") or [])[:2]:
                out += f"- {m} (implicit)\n"
                shown += 1
            for m in (mods.get("explicit") or [])[: max_mods - shown]:
                out += f"- {m}\n"
        elif isinstance(mods, list):
            for m in mods[:max_mods]:
                out += f"- {m}\n"
        return out

    def _format_equipment_section(self, character_data: dict) -> str:
        """Format equipped gear from character data.

        Weapon-set aware (#183 importer tag): items on weapon set 2
        ("Weapon 1/2 Swap") are rendered in a SEPARATE 'Weapon Set 2
        (swap)' section, never flattened into the active gear — because
        only one weapon set is active at a time, so a swap-set weapon's
        stats do NOT apply alongside set-1 gear. Conflating them is the
        bug that produced wrong build analysis (a swap staff's chaos read
        as if active during set-1 casting).
        """
        items = character_data.get("items", [])
        if not items:
            return ""

        response = "\n## Equipment\n"

        # Partition swap-set (weapon_set == 2) weapons out of the active gear.
        swap_items = [i for i in items if i.get("weapon_set") == 2]
        active_items = [i for i in items if i.get("weapon_set") != 2]
        if swap_items:
            response += (
                "*This build uses weapon swap. Only one weapon set is active at "
                "a time - Weapon Set 2 stats below do NOT apply while Set 1 is "
                "equipped.*\n"
            )

        # Define slot order for organized display
        slot_order = [
            "Weapon",
            "Offhand",
            "Helm",
            "BodyArmour",
            "Gloves",
            "Boots",
            "Belt",
            "Amulet",
            "Ring",
            "Ring2",
            "Flask",
            "Charm",
        ]

        # Group items by slot
        by_slot = {}
        for item in active_items:
            # `or` (not .get default): cached/older records carry an explicit
            # slot: null, which .get's default does not cover
            slot = item.get("slot") or "Unknown"
            # Normalize slot names
            if "weapon" in slot.lower():
                slot = "Weapon"
            elif "offhand" in slot.lower() or "shield" in slot.lower():
                slot = "Offhand"
            elif "helm" in slot.lower():
                slot = "Helm"
            elif "body" in slot.lower() or "armour" in slot.lower():
                slot = "BodyArmour"
            elif "glove" in slot.lower():
                slot = "Gloves"
            elif "boot" in slot.lower():
                slot = "Boots"
            elif "belt" in slot.lower():
                slot = "Belt"
            elif "amulet" in slot.lower():
                slot = "Amulet"
            elif "ring" in slot.lower():
                if "Ring" in by_slot:
                    slot = "Ring2"
                else:
                    slot = "Ring"
            elif "flask" in slot.lower():
                slot = "Flask"
            elif "charm" in slot.lower():
                slot = "Charm"

            by_slot.setdefault(slot, []).append(item)

        # Display items in order
        for slot in slot_order:
            if slot not in by_slot:
                continue
            for item in by_slot[slot]:
                response += self._format_item_entry(item, slot)

        # Show any remaining slots not in order
        for slot, slot_items in by_slot.items():
            if slot not in slot_order:
                for item in slot_items:
                    name = item.get("name", "") or item.get("type_line", "Unknown")
                    response += f"\n### {slot}: {name}\n"

        # Weapon Set 2 (swap) — rendered separately so its stats are never
        # read as active alongside the set-1 gear above.
        if swap_items:
            response += "\n## Weapon Set 2 (swap)\n"
            for item in swap_items:
                slot = item.get("slot") or "Weapon (swap)"
                response += self._format_item_entry(item, slot)

        return response

    def _format_charms_section(self, character_data: dict) -> str:
        """Format equipped charms from character data (PoE2 triggered items)"""
        charms = character_data.get("charms", [])
        if not charms:
            return ""

        response = "\n## Charms\n"
        response += "*Charms are triggered items that activate on specific conditions*\n"

        for i, charm in enumerate(charms, 1):
            name = charm.get("name", "") or charm.get("type_line", "Unknown Charm")
            type_line = charm.get("type_line", "")
            rarity = charm.get("rarity", 0)
            corrupted = " (Corrupted)" if charm.get("corrupted") else ""

            # Format rarity display
            if isinstance(rarity, int):
                rarity_map = {0: "Normal", 1: "Magic", 2: "Rare", 3: "Unique"}
                rarity_str = rarity_map.get(rarity, "Unknown")
            else:
                rarity_str = str(rarity)

            # Build charm header
            if rarity_str == "Unique":
                response += f"\n### Charm {i}: {name}{corrupted}\n"
            else:
                response += f"\n### Charm {i}: {name or type_line}{corrupted}\n"

            if type_line and type_line != name:
                response += f"*{type_line}*\n"

            # Show mods
            mods = charm.get("mods", {})
            if isinstance(mods, dict):
                if mods.get("implicit"):
                    for mod in mods["implicit"]:
                        response += f"- {mod} (implicit)\n"
                if mods.get("explicit"):
                    for mod in mods["explicit"]:
                        response += f"- {mod}\n"
            elif isinstance(mods, list):
                # Handle case where mods is just a list
                for mod in mods:
                    response += f"- {mod}\n"

        return response

    def _format_gear_recommendations(self, recommendations: dict) -> str:
        """Format gear recommendations"""
        response = "# Gear Optimization Recommendations\n\n"

        priority_upgrades = recommendations.get("priority_upgrades", [])
        for i, upgrade in enumerate(priority_upgrades[:5], 1):
            response += f"{i}. **{upgrade['slot']}** (Priority: {upgrade['priority']})\n"
            response += f"   Current: {upgrade.get('current_item', 'Empty')}\n"
            response += f"   Suggested: {upgrade['suggested_item']}\n"
            response += f"   Estimated Improvement: +{upgrade['improvement_estimate']:.1%}\n"
            response += f"   Estimated Cost: {upgrade['estimated_cost']}\n\n"

        return response

    def _format_passive_recommendations(self, recommendations: dict) -> str:
        """Format passive tree recommendations"""
        response = "# Passive Tree Optimization\n\n"

        allocations = recommendations.get("suggested_allocations", [])
        if allocations:
            response += "## Suggested Allocations\n"
            for node in allocations:
                response += f"- {node['name']}: {node['benefit']}\n"

        respecs = recommendations.get("suggested_respecs", [])
        if respecs:
            response += "\n## Suggested Respecs\n"
            for respec in respecs:
                response += f"- Remove {respec['current']}, allocate {respec['suggested']}\n"
                response += f"  Benefit: {respec['benefit']}\n"

        return response

    def _format_skill_recommendations(self, recommendations: dict) -> str:
        """Format skill recommendations"""
        response = "# Skill Setup Optimization\n\n"

        setups = recommendations.get("suggested_setups", [])
        for i, setup in enumerate(setups, 1):
            response += f"## Setup {i}: {setup['skill_name']}\n"
            response += f"Links: {', '.join(setup['supports'])}\n"
            response += f"Priority: {setup['priority']}\n\n"

        return response

    def _format_build_comparison(self, comparison: dict) -> str:
        """Format build comparison"""
        response = "# Build Comparison\n\n"

        for metric in comparison.get("metrics", []):
            response += f"## {metric['name']}\n"
            for build_result in metric["results"]:
                response += f"- {build_result['build_name']}: {build_result['value']}\n"
            response += "\n"

        return response

    def _format_dps_breakdown(self, breakdown: dict) -> str:
        """Format DPS breakdown"""
        response = f"""# DPS Breakdown

## Total DPS: {breakdown.get('total_dps', 0):,.0f}

## Damage by Type
"""
        for dmg_type, amount in breakdown.get("by_type", {}).items():
            response += (
                f"- {dmg_type}: {amount:,.0f} ({amount/breakdown.get('total_dps', 1)*100:.1f}%)\n"
            )

        response += f"""
## Modifiers Applied
- Increased Damage: +{breakdown.get('increased_damage', 0):.1f}%
- More Damage: +{breakdown.get('more_damage', 0):.1f}%
- Critical Strike Chance: {breakdown.get('crit_chance', 0):.1f}%
- Critical Strike Multiplier: {breakdown.get('crit_multi', 0):.0f}%
"""

        return response

    def _format_list(self, items: List[str]) -> str:
        """Format a list of strings as markdown"""
        return "\n".join(f"- {item}" for item in items) if items else "None identified"

    def _format_resistances(self, resistances: dict) -> str:
        """Format resistances as a display section"""
        if not resistances:
            return ""

        fire = resistances.get("fire", 0)
        cold = resistances.get("cold", 0)
        lightning = resistances.get("lightning", 0)
        chaos = resistances.get("chaos", 0)

        # Format with cap indicators
        def format_res(value, cap=75):
            if value >= cap:
                return f"{value}% (capped)"
            elif value < 0:
                return f"{value}% (NEGATIVE)"
            else:
                return f"{value}%"

        return f"""
## Resistances
- Fire: {format_res(fire)}
- Cold: {format_res(cold)}
- Lightning: {format_res(lightning)}
- Chaos: {format_res(chaos)}
"""

    def _format_skills_section(self, character_data: dict) -> str:
        """Format skill gems and their support links from character data"""
        skills = character_data.get("skills", [])
        skill_dps = character_data.get("skill_dps", [])

        if not skills and not skill_dps:
            return ""

        response = "\n## Skill Gems\n"

        # Create a DPS lookup by skill name for quick reference
        dps_lookup = {}
        for dps_entry in skill_dps:
            name = dps_entry.get("skill_name", "")
            if name:
                dps_lookup[name.lower()] = dps_entry

        # Process each skill group
        for i, skill in enumerate(skills):
            # Handle different possible structures from poe.ninja
            # Structure 1: poe.ninja format with 'allGems' array (first = main, rest = supports)
            # Structure 2: skill has 'gems' array with main + supports
            # Structure 3: skill has 'name' directly
            # Structure 4: skill has 'dps' array with skill info

            all_gems = skill.get("allGems", [])
            gems = skill.get("gems", [])
            skill_name = skill.get("name") or ""
            slot = skill.get("slot") or skill.get("socketGroup") or ""
            dps_entries = skill.get("dps", [])

            # Structure 1: poe.ninja 'allGems' format (most common)
            if all_gems:
                # First gem is the main skill, rest are supports
                main_gem = all_gems[0] if all_gems else {}
                main_name = main_gem.get("name", "Unknown Skill")
                support_gems = [g.get("name", "") for g in all_gems[1:] if g.get("name")]

                # Get DPS from the skill's dps array
                dps_str = ""
                if dps_entries:
                    for d in dps_entries:
                        dps_val = d.get("dps", 0)
                        if dps_val:
                            dps_str = f" ({dps_val:,.0f} DPS)"
                            break

                response += f"\n### {main_name}{dps_str}\n"
                if support_gems:
                    response += f"**Supports:** {', '.join(support_gems)}\n"
                else:
                    response += "(No supports)\n"

            # Structure 2: Generic 'gems' array with isSupport flags
            elif gems:
                main_gems = []
                support_gems = []

                for gem in gems:
                    gem_name = gem.get("name", gem.get("skillGem", ""))
                    gem_level = gem.get("level", gem.get("gemLevel", ""))
                    gem_quality = gem.get("quality", gem.get("gemQuality", 0))
                    is_support = gem.get("isSupport", gem.get("support", False))

                    # Detect support gems by name if not explicitly marked
                    if not is_support and "support" in gem_name.lower():
                        is_support = True

                    gem_info = gem_name
                    if gem_level:
                        gem_info += f" (Lv{gem_level}"
                        if gem_quality:
                            gem_info += f"/{gem_quality}%"
                        gem_info += ")"

                    if is_support:
                        support_gems.append(gem_info)
                    else:
                        main_gems.append(gem_info)

                # Output this skill group
                if main_gems or support_gems:
                    slot_label = f" [{slot}]" if slot else ""
                    response += f"\n### Skill Setup {i+1}{slot_label}\n"

                    if main_gems:
                        response += f"**Main Skill:** {', '.join(main_gems)}\n"

                        # Add DPS if available
                        for main in main_gems:
                            main_base = main.split(" (")[0].lower()
                            if main_base in dps_lookup:
                                dps_data = dps_lookup[main_base]
                                total_dps = dps_data.get("total_dps", 0)
                                if total_dps:
                                    response += f"**DPS:** {total_dps:,.0f}\n"
                                break

                    if support_gems:
                        response += f"**Supports:** {', '.join(support_gems)}\n"

            # Structure 3: Just a skill name
            elif skill_name:
                response += f"\n### {skill_name}\n"

                # Check for DPS data
                if skill_name.lower() in dps_lookup:
                    dps_data = dps_lookup[skill_name.lower()]
                    total_dps = dps_data.get("total_dps", 0)
                    dot_dps = dps_data.get("dot_dps", 0)
                    if total_dps:
                        response += f"- Hit DPS: {total_dps:,.0f}\n"
                    if dot_dps:
                        response += f"- DoT DPS: {dot_dps:,.0f}\n"

            # Structure 4: Only 'dps' entries
            elif dps_entries:
                for dps_entry in dps_entries:
                    dps_name = dps_entry.get("name", "Unknown Skill")
                    total_dps = dps_entry.get("dps", 0)
                    response += f"\n### {dps_name}\n"
                    if total_dps:
                        response += f"- DPS: {total_dps:,.0f}\n"

        # If we only have skill_dps but no detailed skills array
        if not skills and skill_dps:
            response += "\n### Calculated Skill DPS\n"
            for dps_entry in skill_dps:
                name = dps_entry.get("skill_name", "Unknown")
                total = dps_entry.get("total_dps", 0)
                dot = dps_entry.get("dot_dps", 0)
                response += f"- **{name}**: "
                if total:
                    response += f"{total:,.0f} DPS"
                if dot:
                    response += f" + {dot:,.0f} DoT"
                response += "\n"

        return response

    def _format_player_comparison(self, comparison: dict) -> str:
        """Format comparison to top players"""
        user_char = comparison.get("user_character", {})
        pool = comparison.get("comparison_pool", {})
        gear_comp = comparison.get("gear_comparison", {})
        skill_comp = comparison.get("skill_comparison", {})
        stat_comp = comparison.get("stat_comparison", {})
        key_diffs = comparison.get("key_differences", [])
        recommendations = comparison.get("recommendations", [])

        response = f"""# Comparison to Top Players: {user_char.get('name', 'Unknown')}

## Comparison Summary
- **Your Level**: {user_char.get('level', 0)}
- **Players Analyzed**: {pool.get('count', 0)} top players
- **Average Level**: {pool.get('avg_level', 0):.0f}
- **Level Range**: {pool.get('level_range', (0, 0))[0]} - {pool.get('level_range', (0, 0))[1]}

## ⚠️ Critical Differences
{self._format_list(key_diffs[:5])}

## 🎯 Top Recommendations
"""

        for rec in recommendations[:5]:
            priority = rec.get("priority", "Medium")
            category = rec.get("category", "General")
            text = rec.get("recommendation", "")
            response += f"\n### [{priority}] {category}\n{text}\n"

        response += f"""

## 🔧 Gear Analysis

### Popular Unique Items (Top Players)
"""
        popular_uniques = gear_comp.get("popular_uniques", {})
        for unique, count in list(popular_uniques.items())[:8]:
            usage_pct = (count / pool.get("count", 1)) * 100
            response += f"- **{unique}**: Used by {usage_pct:.0f}% of top players\n"

        response += f"""

### Your Current Uniques
{self._format_list([f"{slot}: {item}" for slot, item in gear_comp.get("user_uniques", {}).items()])}

## 💎 Skill Setup Analysis

### Popular Support Gems (Top Players)
"""
        common_supports = skill_comp.get("common_supports_in_top_players", {})
        for support, count in list(common_supports.items())[:8]:
            usage_pct = (count / pool.get("count", 1)) * 100
            response += f"- **{support}**: {usage_pct:.0f}% usage rate\n"

        response += f"""

### Your Main Skills
{self._format_list(skill_comp.get("user_main_skills", []))}

## 📊 Stat Comparison

### Key Stats vs Top Players
"""

        important_stats = [
            "life",
            "energyShield",
            "mana",
            "fireResistance",
            "coldResistance",
            "lightningResistance",
        ]
        for stat in important_stats:
            if stat in stat_comp:
                data = stat_comp[stat]
                user_val = data.get("user", 0)
                avg_val = data.get("average", 0)
                percentile = data.get("percentile", 0)

                status = "✅" if percentile >= 50 else "⚠️" if percentile >= 25 else "❌"
                response += f"- {status} **{stat}**: {user_val} (avg: {avg_val:.0f}, percentile: {percentile}%)\n"

        response += f"""

## 🏆 Top Performers

"""
        top_performers = comparison.get("top_performers", [])
        for i, performer in enumerate(top_performers[:3], 1):
            response += f"{i}. **{performer.get('name')}** (Level {performer.get('level')})\n"
            stats = performer.get("stats", {})
            response += f"   - Life: {stats.get('life', 0):,} | ES: {stats.get('es', 0):,}\n"

        response += f"""

## 💡 Action Items

**Immediate Priorities:**
"""
        for rec in recommendations[:3]:
            if rec.get("priority") in ["Critical", "High"]:
                response += f"1. {rec.get('recommendation')}\n"

        response += """

---
*Comparison based on ladder rankings and skill similarity*
"""

        return response

    @staticmethod
    def _format_trade_listings(found: Dict[str, Any]) -> str:
        """Listings of one search as text."""
        if not found["items"]:
            return "Nothing for sale matches. Lower a value, remove a mod or raise the price."
        # The site stops counting at 10,000.
        total = "10,000 or more" if found["total"] >= 10000 else f"{found['total']:,}"
        lines = [f"{total} matching. [Open on the trade site]({found['url']})"]
        for item in found["items"]:
            name = " ".join(filter(None, (item["name"], item["type"])))
            state = ", corrupted" if item["corrupted"] else ""
            price = item["price"] or "no price"
            lines.append(f"\n**{price}**: {name} (item level {item['item_level']}{state})")
            if item["properties"]:
                lines.append(f"  {', '.join(item['properties'])}")
            lines += [f"  - {mod}" for mod in item["mods"]]
        return "\n".join(lines)

    async def run(self):
        """Run the MCP server"""
        try:
            debug_log("Starting server run() method...")
            await self.initialize()

            debug_log("Initialization complete, starting MCP protocol...")
            logger.info("Starting PoE2 Build Optimizer MCP Server...")

            debug_log("Creating stdio server...")
            async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
                debug_log("stdio server created successfully")

                # Create notification options
                debug_log("Creating notification options...")
                notification_opts = NotificationOptions()

                debug_log("Creating initialization options...")
                init_options = InitializationOptions(
                    server_name="poe2-build-optimizer",
                    server_version="1.0.0",
                    capabilities=self.server.get_capabilities(
                        notification_options=notification_opts, experimental_capabilities={}
                    ),
                )

                debug_log("Running MCP server...")
                await self.server.run(read_stream, write_stream, init_options)
                debug_log("MCP server run completed")

        except Exception as e:
            debug_log(f"SERVER ERROR: {e}")
            logger.error(f"Server error: {e}")
            import traceback

            debug_log(f"Traceback:\n{traceback.format_exc()}")
            raise
        finally:
            debug_log("Running cleanup...")
            await self.cleanup()
            debug_log("Cleanup complete")


async def main():
    """Main entry point"""
    debug_log("=== main() function called ===")
    try:
        debug_log("Creating PoE2BuildOptimizerMCP instance...")
        server = PoE2BuildOptimizerMCP()
        debug_log("Server instance created, calling run()...")
        await server.run()
        debug_log("Server run() completed")
    except Exception as e:
        debug_log(f"MAIN ERROR: {e}")
        import traceback

        debug_log(f"Traceback:\n{traceback.format_exc()}")
        raise


def cli() -> None:
    """Synchronous wrapper around the async main() for the pip console entry-point.

    Without this, the `poe2-mcp` script generated from pyproject.toml's
    [project.scripts] would call main() directly, receive a coroutine, never
    await it, and exit immediately with a RuntimeWarning. See issue #56.
    """
    asyncio.run(main())


if __name__ == "__main__":
    debug_log("=== __main__ entry point ===")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        debug_log("Server interrupted by user")
    except Exception as e:
        debug_log(f"FATAL ERROR in __main__: {e}")
        import traceback

        debug_log(f"Traceback:\n{traceback.format_exc()}")
        sys.exit(1)
