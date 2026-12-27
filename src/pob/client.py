"""
Path of Building TCP Client
Communicates with the MCP Bridge addon installed in PoB.

https://github.com/HivemindOverlord/poe2-mcp
"""

import json
import logging
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterator, List, Optional, Union

try:
    from . import frame_pump
except ImportError:  # direct execution
    from src.pob import frame_pump

logger = logging.getLogger(__name__)

# PoB runs on this PC, where a listening port accepts at once even while PoB is
# busy calculating. Windows takes about 2 seconds to refuse a closed port.
CONNECT_TIMEOUT = 0.5

# For the searches, which send hundreds of commands. The slowest one took 1.3 s in PoB
# 0.28.1 (four searches at once on heavy builds).
SEARCH_TIMEOUT = 20.0
# After a longer timeout, PoB gets this long to answer a ping before it counts as frozen.
FROZEN_CHECK_S = 5.0
FROZEN = (
    "Path of Building is frozen: its port is open but it does not answer. Look at its window "
    "for an error message, or restart it"
)


class PoBConnectionError(Exception):
    """Raised when connection to PoB fails."""

    pass


class PoBCommandError(Exception):
    """Raised when a PoB command returns an error."""

    pass


class SearchStopped(BaseException):
    """The call behind a search was cancelled.

    Not an Exception: a search notes a failing candidate and goes on with the next one.
    """


class PoBClient:
    """
    Client for communicating with Path of Building's MCP Bridge addon.

    The MCP Bridge addon must be installed in PoB for this client to work.
    See pob_addon/README.md for installation instructions.

    Example:
        client = PoBClient()
        if client.is_connected():
            calcs = client.get_calcs()
            print(f"DPS: {calcs.get('TotalDPS')}")
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 49085, timeout: float = 5.0):
        """
        Initialize PoB client.

        Args:
            host: PoB bridge host (should always be localhost)
            port: PoB bridge port (default: 49085)
            timeout: Socket timeout in seconds
        """
        self.host = host
        self.port = port
        self.timeout = timeout
        self._request_id = 0
        self._connected = False
        self._last_error: Optional[str] = None
        self._frozen = False
        self.stop: Optional[threading.Event] = None  # set by KeptBuild for a search

    def _send_command(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Send a JSON-RPC command to PoB.

        Args:
            method: Command method name
            params: Optional command parameters

        Returns:
            Result from PoB

        Raises:
            PoBConnectionError: If connection fails
            PoBCommandError: If command returns an error
        """
        if self.stop is not None:
            if self.stop.is_set():
                raise SearchStopped("the call was cancelled")
            self.stop.steps = getattr(self.stop, "steps", 0) + 1  # for the progress messages
        if self._frozen and method != "ping":
            raise PoBConnectionError(FROZEN)
        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params or {},
        }

        # PoB only runs OnFrame (where the bridge reads requests) while its
        # window gets messages; keep it ticking for this call plus a short
        # linger so a recalc the command schedules completes (frames run for at
        # most timeout + linger after the last call). The pump is per port so
        # it drives the PoB instance this client talks to. No-op off Windows.
        frame_pump.keepalive(self.timeout + frame_pump.LINGER_S, port=self.port)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(min(CONNECT_TIMEOUT, self.timeout))
                try:
                    sock.connect((self.host, self.port))
                except OSError as e:
                    self._connected = False
                    self._last_error = (
                        f"Path of Building does not answer on port {self.port}. "
                        "It is closed, or the MCP Bridge addon is not loaded"
                    )
                    raise PoBConnectionError(self._last_error) from e
                sock.settimeout(self.timeout)

                # Send request
                request_bytes = (json.dumps(request) + "\n").encode("utf-8")
                sock.sendall(request_bytes)

                # Receive response
                response_bytes = b""
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    response_bytes += chunk
                    if b"\n" in response_bytes:
                        break

                if not response_bytes:
                    raise PoBConnectionError("Empty response from PoB")

                response = json.loads(response_bytes.decode("utf-8"))

                # Check for error
                if "error" in response:
                    error = response["error"]
                    self._last_error = error.get("message", str(error))
                    raise PoBCommandError(self._last_error)

                self._connected = True
                self._frozen = False
                return response.get("result", {})

        except socket.timeout:
            self._connected = False
            self._last_error = self._after_timeout()
            raise PoBConnectionError(self._last_error)
        except socket.error as e:
            self._connected = False
            self._last_error = f"Socket error: {e}"
            raise PoBConnectionError(self._last_error)
        except json.JSONDecodeError as e:
            self._last_error = f"Invalid JSON response: {e}"
            raise PoBCommandError(self._last_error)

    def _after_timeout(self) -> str:
        """Tell a frozen PoB from one slow command, so a search does not wait again and again.

        Once PoB counts as frozen, this client fails at once until a ping is answered.
        """
        if self.timeout > FROZEN_CHECK_S:
            check = PoBClient(self.host, self.port, FROZEN_CHECK_S)
            self._frozen = not check.is_connected()
        if self._frozen:
            return FROZEN
        return (
            f"Path of Building is running but did not answer within {self.timeout:g} s. "
            "It is busy or frozen; look at its window for an error message"
        )

    def leave_build(self, xml: str, name: str) -> bool:
        """Put a build back at the end of a search; False when PoB is frozen.

        A frozen PoB still gets the command: it reads what is waiting on its port
        when it recovers, and then shows this build.
        """
        if not self._frozen:
            self.load_build(xml=xml, name=name)
            return True
        try:
            PoBClient(self.host, self.port, min(1.0, FROZEN_CHECK_S)).load_build(xml=xml, name=name)
        except PoBConnectionError:
            return False
        return True

    # The addon binds 49085, but falls back to 49086-49088 if that port is busy
    # (and updates its own config.PORT). A single hardwired port can therefore
    # miss a running bridge, so discovery scans the whole range.
    BRIDGE_PORTS = (49085, 49086, 49087, 49088)
    # Where `python -m src.pob.headless` listens; looked at after the open windows.
    HEADLESS_PORT = 49100

    @classmethod
    def find_bridge(
        cls,
        host: str = "127.0.0.1",
        ports: Optional[tuple] = None,
        timeout: float = 1.5,
    ) -> Optional["PoBClient"]:
        """
        Find a running PoB bridge across the default + fallback ports.

        Returns a connected PoBClient on the first port that answers ping(), or
        None if nothing is reachable. Use this instead of assuming 49085.
        """
        return next(cls._answering(host, ports, timeout), None)

    @classmethod
    def find_bridges(
        cls,
        host: str = "127.0.0.1",
        ports: Optional[tuple] = None,
        timeout: float = 1.5,
    ) -> List["PoBClient"]:
        """Every running PoB bridge, in the order find_bridge() would pick them."""
        return list(cls._answering(host, ports, timeout))

    @classmethod
    def _answering(cls, host: str, ports: Optional[tuple], timeout: float) -> Iterator["PoBClient"]:
        ports = tuple(dict.fromkeys(ports or (*cls.BRIDGE_PORTS, cls.HEADLESS_PORT)))

        def is_open(port: int) -> bool:
            try:
                with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT):
                    return True
            except OSError:
                return False

        with ThreadPoolExecutor(max_workers=len(ports)) as pool:
            open_ports = [port for port, is_up in zip(ports, pool.map(is_open, ports)) if is_up]
        for port in open_ports:
            client = cls(host=host, port=port, timeout=timeout)
            if client.is_connected():
                yield client

    @classmethod
    def start_headless(
        cls,
        port: Optional[int] = None,
        timeout: float = 30.0,
        startup_timeout: float = 120.0,
        **kwargs,
    ) -> "PoBClient":
        """
        Opt-in: start a headless PoB bridge (no window, see src/pob/headless.py)
        and return a client for it. The GUI path (find_bridge, 49085) is unchanged.

        Args:
            port: Headless bridge port (default 49100; 49085-49088 are refused).
            timeout: Socket timeout of the returned client.
            startup_timeout: Seconds to wait for the bridge to answer ping.
            **kwargs: Passed to headless.start_headless (pob_path, cache_dir).

        Raises:
            headless.HeadlessError: PoB not installed, port busy, or startup failed.
        """
        try:
            from . import headless
        except ImportError:  # direct execution
            from src.pob import headless

        started = headless.start_headless(
            port or headless.DEFAULT_HEADLESS_PORT, timeout=startup_timeout, **kwargs
        )
        return cls(port=started, timeout=timeout)

    def is_connected(self) -> bool:
        """Check if PoB is running and responsive."""
        try:
            result = self.ping()
            return result.get("status") == "ok"
        except (PoBConnectionError, PoBCommandError):
            return False

    def get_last_error(self) -> Optional[str]:
        """Get the last error message."""
        return self._last_error

    # =========================================================================
    # System Commands
    # =========================================================================

    def ping(self) -> Dict[str, Any]:
        """
        Check if PoB is running and get status.

        Returns:
            Dict with status, version, build_loaded, uptime
        """
        return self._send_command("ping")

    def status(self) -> Dict[str, Any]:
        """
        Get detailed server status.

        Returns:
            Dict with running, port, host, uptime, requests, version
        """
        return self._send_command("status")

    # =========================================================================
    # Build Commands
    # =========================================================================

    def get_build(self, format: str = "xml") -> Dict[str, Any]:
        """
        Get current build from PoB.

        Args:
            format: "xml" for raw XML, "code" for PoB share code

        Returns:
            Dict with xml/code and format fields
        """
        return self._send_command("get_build", {"format": format})

    def load_build(
        self, xml: Optional[str] = None, code: Optional[str] = None, name: str = "MCP Build"
    ) -> Dict[str, Any]:
        """
        Load a build into PoB.

        Args:
            xml: Build XML string
            code: PoB share code (alternative to xml)
            name: Build name to display

        Returns:
            Dict with success status
        """
        params = {"name": name}
        if xml:
            params["xml"] = xml
        elif code:
            params["code"] = code
        else:
            raise ValueError("Must provide either xml or code")
        return self._send_command("load_build", params)

    def new_build(self, name: str = "MCP New Build") -> Dict[str, Any]:
        """
        Create a new empty build in PoB.

        Args:
            name: Build name

        Returns:
            Dict with success status
        """
        return self._send_command("new_build", {"name": name})

    # =========================================================================
    # Calculation Commands
    # =========================================================================

    def get_calcs(self) -> Dict[str, Any]:
        """
        Get calculation results from PoB.

        Returns:
            Dict with TotalDPS, Life, EnergyShield, resistances, etc.
        """
        return self._send_command("get_calcs")

    def get_raw_output(self) -> Dict[str, Any]:
        """
        Get full raw calculation output for advanced analysis.

        Returns:
            Dict with mainOutput and calcsOutput tables
        """
        return self._send_command("get_raw_output")

    # =========================================================================
    # Skill Commands
    # =========================================================================

    def get_skills(self) -> Dict[str, Any]:
        """
        Get all skill groups and gems.

        Returns:
            Dict with skillGroups list and mainSocketGroup index
        """
        return self._send_command("get_skills")

    def set_skill_group(self, skills: str, replace_all: bool = False) -> Dict[str, Any]:
        """
        Add or replace skill groups.

        Args:
            skills: Skill text in PoB format:
                    "SkillName Level/Quality\nSupportName Level/Quality"
            replace_all: If True, removes all existing skills first

        Returns:
            Dict with success status
        """
        return self._send_command("set_skill_group", {"skills": skills, "replace_all": replace_all})

    # =========================================================================
    # Passive Tree Commands
    # =========================================================================

    def get_passive_tree(self) -> Dict[str, Any]:
        """
        Get allocated passive nodes.

        Returns:
            Dict with class, ascendancy, nodes list, totalPoints
        """
        return self._send_command("get_passive_tree")

    def set_passive_node(self, node_id: int, allocate: bool = True) -> Dict[str, Any]:
        """
        Allocate or deallocate a passive node.

        Args:
            node_id: Passive node ID
            allocate: True to allocate, False to deallocate

        Returns:
            Dict with success status
        """
        return self._send_command("set_passive_node", {"node_id": node_id, "allocate": allocate})

    # =========================================================================
    # Item Commands
    # =========================================================================

    def get_items(self) -> Dict[str, Any]:
        """
        Get equipped items.

        Returns:
            Dict with items list (slot, name, rarity, base, etc.)
        """
        return self._send_command("get_items")

    def check_item(self, raw: str) -> Dict[str, Any]:
        """
        Modifier lines of an item text that PoB cannot calculate (addon 1.6.0+).

        Returns:
            Dict with uncounted: list of modifier lines
        """
        return self._send_command("check_item", {"raw": raw})

    # =========================================================================
    # Config Commands
    # =========================================================================

    def set_custom_mods(self, mods: str) -> Dict[str, Any]:
        """
        Set custom modifiers text.

        Args:
            mods: Custom mod text (one mod per line)

        Returns:
            Dict with success status
        """
        return self._send_command("set_custom_mods", {"mods": mods})

    def get_custom_mods(self) -> Dict[str, Any]:
        """
        Get current custom modifiers text.

        Returns:
            Dict with mods string
        """
        return self._send_command("get_custom_mods")

    def set_config(self, **config) -> Dict[str, Any]:
        """
        Set configuration options.

        Args:
            **config: Configuration key-value pairs

        Returns:
            Dict with success status
        """
        return self._send_command("set_config", config)

    def get_config(self) -> Dict[str, Any]:
        """
        Get current configuration.

        Returns:
            Dict with config options
        """
        return self._send_command("get_config")

    # =========================================================================
    # Comparison Commands
    # =========================================================================

    def compare_with_snapshot(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compare current build with a previous calculation snapshot.

        Args:
            snapshot: Previous calcs result to compare against

        Returns:
            Dict with diff (old, new, delta, percent for each stat)
        """
        return self._send_command("compare_with_snapshot", {"snapshot": snapshot})

    # =========================================================================
    # Convenience Methods
    # =========================================================================

    def get_dps(self) -> Optional[float]:
        """Get total DPS from current build."""
        try:
            calcs = self.get_calcs()
            return calcs.get("TotalDPS") or calcs.get("CombinedDPS")
        except (PoBConnectionError, PoBCommandError):
            return None

    def get_ehp(self) -> Optional[Dict[str, float]]:
        """Get effective HP stats from current build."""
        try:
            calcs = self.get_calcs()
            return {
                "life": calcs.get("Life", 0),
                "es": calcs.get("EnergyShield", 0),
                "armour": calcs.get("Armour", 0),
                "evasion": calcs.get("Evasion", 0),
                "phys_reduction": calcs.get("PhysicalDamageReduction", 0),
            }
        except (PoBConnectionError, PoBCommandError):
            return None

    def get_resistances(self) -> Optional[Dict[str, float]]:
        """Get resistance values from current build."""
        try:
            calcs = self.get_calcs()
            return {
                "fire": calcs.get("FireResist", 0),
                "cold": calcs.get("ColdResist", 0),
                "lightning": calcs.get("LightningResist", 0),
                "chaos": calcs.get("ChaosResist", 0),
            }
        except (PoBConnectionError, PoBCommandError):
            return None

    # =========================================================================
    # Enhanced Commands (v1.1.0)
    # =========================================================================

    def load_build_direct(
        self, xml: Optional[str] = None, code: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Load build XML directly into existing build (faster, no mode switch).

        Requires a build to already be loaded in PoB. This is faster than
        load_build() when you want to swap builds quickly.

        Args:
            xml: Build XML string
            code: PoB share code (alternative to xml)

        Returns:
            Dict with success status and method used
        """
        params = {}
        if xml:
            params["xml"] = xml
        elif code:
            params["code"] = code
        else:
            raise ValueError("Must provide either xml or code")
        return self._send_command("load_build_direct", params)

    def recalculate(self) -> Dict[str, Any]:
        """
        Force full calculation refresh.

        Use this after making changes to ensure calculations are up to date.

        Returns:
            Dict with success status
        """
        return self._send_command("recalculate")

    def get_full_calcs(self) -> Dict[str, Any]:
        """
        Get comprehensive calculation data.

        Returns merged mainOutput + calcsOutput with a summary section
        for quick access to key stats.

        Returns:
            Dict with main, calcs, and summary sections
        """
        return self._send_command("get_full_calcs")

    def get_skill_dps(self) -> Dict[str, Any]:
        """
        Get DPS breakdown per skill group.

        Returns:
            Dict with skills list and main_skill_index
        """
        return self._send_command("get_skill_dps")

    def get_defense_stats(self) -> Dict[str, Any]:
        """
        Get focused defense statistics.

        Returns comprehensive defense data including life, ES, armour,
        evasion, block, resistances, and max hit taken.

        Returns:
            Dict with life, energy_shield, armour, evasion, block,
            resistances, max_hit, and stun sections
        """
        return self._send_command("get_defense_stats")

    def wait_for_build(self, max_attempts: int = 10, delay: float = 0.1) -> bool:
        """
        Wait for a build to be loaded after load_build() or new_build().

        Since mode switching is async in PoB, this polls ping() until
        build_loaded becomes True.

        Args:
            max_attempts: Maximum number of attempts
            delay: Delay between attempts in seconds

        Returns:
            True if build loaded, False if timeout
        """
        import time

        for _ in range(max_attempts):
            try:
                result = self.ping()
                if result.get("build_loaded"):
                    return True
            except (PoBConnectionError, PoBCommandError):
                pass
            time.sleep(delay)
        return False

    # =========================================================================
    # Build editing (added during the bridge build-out)
    # =========================================================================

    def set_main_skill_group(self, index: int) -> Dict[str, Any]:
        """Set which socket group is the main skill (drives DPS/Average Hit)."""
        return self._send_command("set_main_skill_group", {"index": index})

    def set_displayed_skill(
        self, group_index: int, skill_index: Optional[int] = None, part: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Set the DISPLAYED active skill (and skill part) within a group.

        Essential for trigger / multi-stage skills: PoB otherwise shows the
        trigger gem (0 damage) instead of the real damaging skill.
        """
        params: Dict[str, Any] = {"group_index": group_index}
        if skill_index is not None:
            params["skill_index"] = skill_index
        if part is not None:
            params["part"] = part
        return self._send_command("set_displayed_skill", params)

    def get_skill_parts(self, group_index: Optional[int] = None) -> Dict[str, Any]:
        """List the active skills (and parts) in a group + which is displayed.

        group_index is PoB's live socket-group index. Omit it for the main group
        (addon 1.2.0+). Do not pass the XML ``mainSocketGroup``: PoB adds and
        removes item-granted groups on load, which shifts its list.
        """
        params: Dict[str, Any] = {}
        if group_index is not None:
            params["group_index"] = group_index
        return self._send_command("get_skill_parts", params)

    def get_main_skill(self) -> Dict[str, Any]:
        """PoB's main skill as calculated (addon 1.2.0+).

        Returns main_socket_group (PoB's live index), group_label, group_source,
        skill_name (mainSkill.activeEffect.grantedEffect.name), skill_part,
        show_average (PoB shows an average hit, not DPS) and is_minion.
        """
        return self._send_command("get_main_skill")

    def set_group_gems(self, index: int, gems: list) -> Dict[str, Any]:
        """
        Replace a socket group's gems in place (keeps the rest of the build).

        Args:
            index: socket group index (1-based)
            gems: list of {"name": str, "level": int, "quality": int}
        """
        return self._send_command("set_group_gems", {"index": index, "gems": gems})

    def set_group_supports(self, index: int, supports: list) -> Dict[str, Any]:
        """
        Replace only a socket group's support gems (addon 1.3.0+).

        Active gems stay as they are, including skills an item grants, which
        set_group_gems cannot rebuild by name. Supports already in the group
        keep their per-gem state.

        Args:
            index: PoB's live socket group index (1-based)
            supports: list of {"name": str, "level": int, "quality": int}
        """
        return self._send_command("set_group_supports", {"index": index, "supports": supports})

    def set_character_level(self, level: int) -> Dict[str, Any]:
        """Set the character level (controls the passive-point budget)."""
        return self._send_command("set_character_level", {"level": level})

    def set_config_input(self, key: str, value: Any) -> Dict[str, Any]:
        """Set a configTab input (e.g. detonateDeadCorpseLife, enemy settings)."""
        return self._send_command("set_config_input", {"key": key, "value": value})

    # =========================================================================
    # Introspection
    # =========================================================================

    def get_output(self, keys: Optional[list] = None) -> Dict[str, Any]:
        """Return specific output fields (avoids dumping the whole table)."""
        params = {"keys": keys} if keys else {}
        return self._send_command("get_output", params)

    def get_full_dps(self) -> Dict[str, Any]:
        """PoB Full DPS (sum of all damaging skills incl. triggered DoTs)."""
        return self._send_command("get_full_dps")

    def get_stat_breakdown(self, stat: str, minion: bool = False) -> Dict[str, Any]:
        """
        Explain WHY an output stat is what it is — PoB's modifier-by-modifier
        breakdown. Works for defensive/attribute/resist stats (e.g. "Life",
        "Armour", "FireResist"). Returns {found, lines} or {found: False,
        available: [...]}.
        """
        return self._send_command("get_stat_breakdown", {"stat": stat, "minion": minion})

    def list_config_options(self, filter: Optional[str] = None, limit: int = 400) -> Dict[str, Any]:
        """Enumerate PoB's available config options + current values."""
        params: Dict[str, Any] = {"limit": limit}
        if filter:
            params["filter"] = filter
        return self._send_command("list_config_options", params)

    def search_tree_nodes(
        self, keywords, notables_only: bool = False, limit: int = 200
    ) -> Dict[str, Any]:
        """Search the full passive tree for nodes whose stats match keyword(s)."""
        if isinstance(keywords, str):
            keywords = [keywords]
        return self._send_command(
            "search_tree_nodes",
            {"keywords": keywords, "notables_only": notables_only, "limit": limit},
        )


def settle_numbers(client: Any) -> None:
    """Make PoB calculate the open build once more before its numbers are read.

    PoB's first calculation after switching builds can still use values left by
    the previous one: 2 of 240 loads of real builds were off, by up to 2%. One
    more calculation (about 0.25 s) gave the same result after any build.
    Not needed after set_displayed_skill, which recalculates by itself.
    """
    try:
        client.recalculate()
    except (PoBCommandError, AttributeError) as e:  # older addon: use the numbers as they are
        logger.debug("PoB did not recalculate: %s", e)
