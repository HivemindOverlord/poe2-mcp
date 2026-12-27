"""
Live PoE2 game-state reader — tails the client log (Client.txt).

The PoE2 client appends a structured, timestamped event stream to
`logs/Client.txt` while the game runs (verified via ProcMon: ~450 WriteFile
ops per session). This is a LOCAL data source — no API, no network — and the
only way to know the player's *current* character / zone without poe.ninja.

The game writes the same "is now level" and "has been slain" lines for party
members as for the player, so names seen joining or leaving an area are treated
as other players. The log also stays on disk after the game closes: callers get
`last_activity` and `is_live` to tell "now" from "two weeks ago".

Data flow:
    Client.txt (118MB+, append-only)
        -> _read_tail()        # read the last 1 MB; 8 or 64 MB if that isn't enough
        -> parse_line()        # regex each line into a typed event dict
        -> get_recent_events() # newest-first list of parsed events
        -> get_current_state() # collapse events into {character, level, area, ...}

Line format (after the timestamp/uptime/hash/level prefix):
    2026/06/04 10:51:25 77406656 3ef23347 [INFO Client 29396] : Name (Class) is now level 66
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Pattern, Tuple

try:
    from .client_log_languages import CLASS_NAMES, MESSAGES
except ImportError:  # direct execution
    from src.api.client_log_languages import CLASS_NAMES, MESSAGES

# Candidate install locations. Steam is the common case on this machine; the
# standalone client and a couple of alternate Steam library roots are included
# so the reader works on other users' boxes without configuration.
_DEFAULT_LOG_CANDIDATES = [
    r"C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"C:\Program Files\Steam\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\logs\Client.txt",
    r"C:\Program Files\Grinding Gear Games\Path of Exile 2\logs\Client.txt",
    r"D:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"E:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
]

# The shared line prefix: date, uptime-ms counter, hex hash, [LEVEL Client PID].
# We capture the timestamp and the trailing message body for further matching.
_PREFIX_RE = re.compile(
    r"^(?P<ts>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}) "
    r"\d+ [0-9a-fA-F]+ \[(?P<level>\w+) Client \d+\] (?P<body>.*)$"
)

# Message-body patterns, mapped to an event "kind". Order matters: the first
# match wins, so put the most specific patterns first.
_EVENT_PATTERNS = [
    # ": TomawarTheSeventh (Infernalist) is now level 66"
    (
        "level_up",
        re.compile(r"^: (?P<character>[^\s(]+) \((?P<klass>[^)]+)\) is now level (?P<level>\d+)"),
    ),
    # 'Generating level 62 area "P2_1" with seed 3720906296'
    (
        "area_change",
        re.compile(
            r'^Generating level (?P<area_level>\d+) area "(?P<area_code>[^"]+)" with seed (?P<seed>\d+)'
        ),
    ),
    # "[SCENE] Set Source [The Riverbank]": the area's display name, or a map screen
    ("scene", re.compile(r"^\[SCENE\] Set Source \[(?P<name>[^\]]+)\]$")),
    # ": SomePlayer has joined the area."
    ("party", re.compile(r"^: (?P<character>[^\s(]+) has (?P<change>joined|left) the area\.")),
    # "Connecting to instance server at 64.87.33.204:21360"
    ("instance_connect", re.compile(r"^Connecting to instance server at (?P<server>[\d.]+:\d+)")),
    # ": TomawarTheSeventh has been slain."
    ("death", re.compile(r"^: (?P<character>[^\s(]+) has been slain\.")),
    # ": AFK mode is now ON. ..." / ": AFK mode is now OFF."
    ("afk", re.compile(r"^: AFK mode is now (?P<afk_state>ON|OFF)")),
    # "@From blightblot: text"  /  "@To someone: text"
    ("whisper", re.compile(r"^@(?P<direction>From|To) (?P<who>[^:]+): (?P<text>.*)$")),
    # ": 7 Items identified"
    ("items_identified", re.compile(r"^: (?P<count>\d+) Items? identified")),
]

# Longest line that can hold one of the game's own sentences.
_MAX_SENTENCE = 400


def _sentence_patterns() -> List[Tuple[str, Dict[str, str], Pattern[str]]]:
    """(kind, fixed fields, pattern) for the sentences of every other game language.

    The sentences are the game's own text. Unlike a chat line they have no "Name: " in
    front, so the name part must not contain a colon or a space.
    """
    name, klass, number = r"(?P<character>[^\s:(（]+)", r"(?P<klass>[^)）]+)", r"(?P<{}>\d+)"
    kinds: List[Tuple[str, str, Dict[str, str], List[str]]] = [
        ("level_up", "level_up", {}, [name, klass, number.format("level")]),
        ("death", "death", {}, [name]),
        ("joined", "party", {"change": "joined"}, [name]),
        ("left", "party", {"change": "left"}, [name]),
        ("afk_on", "afk", {"afk_state": "ON"}, [".*"]),
        ("afk_off", "afk", {"afk_state": "OFF"}, []),
        ("identified", "items_identified", {}, [number.format("count")]),
        ("identified_one", "items_identified", {}, [number.format("count")]),
    ]
    found = []
    for language, texts in MESSAGES.items():
        if language == "english":  # _EVENT_PATTERNS
            continue
        for key, kind, fixed, values in kinds:
            regex = re.escape(texts[key])
            for i, value in enumerate(values):
                regex = regex.replace(re.escape(f"{{{i}}}"), value)
            found.append((kind, fixed, re.compile(rf"^(?:: )?{regex}\s*$")))
        for key, direction in (("whisper_from", "From"), ("whisper_to", "To")):
            regex = rf"^@{re.escape(texts[key])} (?P<who>[^:]+): (?P<text>.*)$"
            found.append(("whisper", {"direction": direction}, re.compile(regex)))
    return found


_SENTENCE_PATTERNS = _sentence_patterns()
# The longest fixed part of each sentence: a quick test before all the patterns.
_FIXED_PARTS = tuple(
    {
        max(re.split(r"\{\d\}", text), key=len)
        for language, texts in MESSAGES.items()
        if language != "english"
        for key, text in texts.items()
        if not key.startswith("whisper")
    }
)


def _match_event(body: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(kind, fields) of a log message in any game language."""
    for kind, pattern in _EVENT_PATTERNS:
        m = pattern.search(body)
        if m:
            return kind, m.groupdict()
    if body.startswith("["):  # "[RENDER] ...": engine lines, never translated
        return None
    if not body.startswith("@") and (
        len(body) > _MAX_SENTENCE or not any(part in body for part in _FIXED_PARTS)
    ):
        return None
    for kind, fixed, pattern in _SENTENCE_PATTERNS:
        m = pattern.match(body)
        if m:
            fields = {**fixed, **m.groupdict()}
            if "klass" in fields:
                fields["klass"] = CLASS_NAMES.get(fields["klass"], fields["klass"])
            return kind, fields
    return None


# Bookkeeping lines: parsed, but not worth listing as events.
_INTERNAL_KINDS = {"scene", "party"}
_NO_AREA_NAME = {"(null)", "(unknown)"}
_SESSION_START = "***** LOG FILE OPENING *****"

# How far back to look, in steps. Chat fills the log quickly, and a character
# at a high level can go days without a level-up line.
_WIDER_WINDOWS = (8 * 1_048_576, 64 * 1_048_576)

# A running game can be quiet for a while, but rarely for this long.
_LIVE_MINUTES = 30


def _steam_libraries() -> List[Path]:
    """Steam library folders listed by Steam itself (games can be on any drive)."""
    found: List[Path] = []
    for steam in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        try:
            text = (Path(steam) / "steamapps" / "libraryfolders.vdf").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            continue
        for raw in re.findall(r'"path"\s+"([^"]+)"', text):
            found.append(Path(raw.replace("\\\\", "\\")))
    return found


class ClientLogReader:
    """Tail-and-parse reader for the PoE2 client log.

    Stateless w.r.t. file position: every call re-reads a bounded tail window,
    so it is safe to construct once and call repeatedly. It never loads the
    full multi-hundred-MB log into memory.
    """

    def __init__(
        self, log_path: Optional[str | Path] = None, default_tail_bytes: int = 1_048_576
    ) -> None:
        """
        Args:
            log_path: explicit path to Client.txt. If None, auto-discovers.
            default_tail_bytes: how many trailing bytes to scan by default
                (1 MiB ~= several thousand lines, comfortably covers a play
                session's recent zone/level/death events).
        """
        self.default_tail_bytes = default_tail_bytes
        self.log_path: Optional[Path] = (
            self._resolve(log_path) if log_path else self._discover_log_path()
        )

    @staticmethod
    def _resolve(log_path: str | Path) -> Path:
        """Accept the log itself, the logs folder, or the game folder."""
        path = Path(str(log_path).strip().strip("\"'")).expanduser()
        for candidate in (path / "Client.txt", path / "logs" / "Client.txt"):
            if candidate.is_file():
                return candidate
        return path

    @staticmethod
    def _discover_log_path() -> Optional[Path]:
        """Return the most recently written Client.txt, or None.

        Someone can have both the Steam and the standalone game installed; the
        one last played is the one that matters.
        """
        candidates = [Path(c) for c in _DEFAULT_LOG_CANDIDATES] + [
            lib / "steamapps" / "common" / "Path of Exile 2" / "logs" / "Client.txt"
            for lib in _steam_libraries()
        ]
        existing = [p for p in candidates if p.is_file()]
        return max(existing, key=lambda p: p.stat().st_mtime) if existing else None

    def is_available(self) -> bool:
        """True if a Client.txt was located and is readable."""
        return self.log_path is not None and self.log_path.is_file()

    def _read_tail(self, max_bytes: Optional[int] = None) -> List[str]:
        """Read the last `max_bytes` of the log as decoded lines.

        Seeks to EOF-max_bytes and reads forward, dropping the (likely
        partial) first line. Decodes with errors='replace' because the log is
        UTF-8 but can contain stray bytes from chat.
        """
        if not self.is_available():
            return []
        max_bytes = max_bytes or self.default_tail_bytes
        try:
            size = self.log_path.stat().st_size
            start = max(0, size - max_bytes)
            with open(self.log_path, "rb") as f:
                f.seek(start)
                chunk = f.read()
        except OSError:
            return []

        text = chunk.decode("utf-8", errors="replace")
        # Not splitlines(): it also breaks at characters such as U+2028, so that a chat
        # message could pretend to be a log line of its own.
        lines = [line.rstrip("\r") for line in text.split("\n")]
        # Drop the first fragment if we started mid-file (it's a partial line).
        if start > 0 and lines:
            lines = lines[1:]
        return lines

    @staticmethod
    def parse_line(line: str) -> Optional[Dict[str, Any]]:
        """Parse one raw log line into a typed event dict, or None if it isn't
        one of the events we track."""
        pm = _PREFIX_RE.match(line)
        if not pm:
            return None
        body = pm.group("body")
        found = _match_event(body)
        if found is None:
            return None
        kind, fields = found
        event: Dict[str, Any] = {
            "kind": kind,
            "timestamp": pm.group("ts"),
            "log_level": pm.group("level"),
            **fields,
        }
        # Normalize numeric fields where present.
        for num_key in ("level", "area_level", "seed", "count"):
            if num_key in event and event[num_key] is not None:
                try:
                    event[num_key] = int(event[num_key])
                except (TypeError, ValueError):
                    pass
        return event

    def _scan(self, max_bytes: Optional[int] = None) -> "_Scan":
        """Scan the end of the log, looking further back until it is conclusive."""
        windows = (max_bytes,) if max_bytes else (self.default_tail_bytes, *_WIDER_WINDOWS)
        size = self.log_path.stat().st_size
        for window in windows:
            scan = _Scan(self._read_tail(window))
            if window >= size or (scan.level_up and scan.session_start):
                break
        return scan

    def get_recent_events(
        self, limit: int = 50, kinds: Optional[List[str]] = None, max_bytes: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Return up to `limit` most-recent parsed events (newest first).

        Level-ups and deaths of other players carry `other_player: True`.

        Args:
            limit: max events to return.
            kinds: optional whitelist of event kinds to include.
            max_bytes: tail window size override.
        """
        if not self.is_available():
            return []
        scan = self._scan(max_bytes)
        events = [e for e in scan.events if e["kind"] in kinds] if kinds else scan.listed()
        return events[::-1][:limit]

    def get_current_state(
        self, max_bytes: Optional[int] = None, now: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """Collapse the recent event stream into the player's latest state.

        The character is the last one that levelled up or died and isn't a
        known party member; level and class come from its last level-up.

        `now` is for tests; log timestamps are local time.
        """
        if not self.is_available():
            return {
                "available": False,
                "reason": "Client.txt not found. Game install not at a known "
                "path — pass an explicit log_path.",
                "log_path": None,
            }

        scan = self._scan(max_bytes)
        area = scan.last("area_change") or {}
        level_up = scan.level_up or {}
        afk = scan.last("afk")
        last = self._parse_ts(scan.last_activity)
        idle = ((now or datetime.now()) - last).total_seconds() / 60 if last else None
        identity = scan.identity or {}
        return {
            "available": True,
            "log_path": str(self.log_path),
            "character": identity.get("character"),
            "character_seen_at": identity.get("timestamp"),
            "ascendancy_or_class": level_up.get("klass"),
            "level": level_up.get("level"),
            "area_code": area.get("area_code"),
            "area_name": area.get("area_name"),
            "area_level": area.get("area_level"),
            "area_seed": area.get("seed"),
            "instance_server": (scan.last("instance_connect") or {}).get("server"),
            "afk": afk["afk_state"] == "ON" if afk else None,
            "deaths": scan.deaths,
            "deaths_since": scan.session_start or scan.first_activity,
            "session_start": scan.session_start,
            "last_activity": scan.last_activity,
            "idle_minutes": idle,
            "is_live": idle is not None and idle <= _LIVE_MINUTES,
            "event_count": len(scan.listed()),
        }

    @staticmethod
    def _parse_ts(ts: str) -> Optional[datetime]:
        """Parse the log timestamp 'YYYY/MM/DD HH:MM:SS' into a datetime."""
        try:
            return datetime.strptime(ts, "%Y/%m/%d %H:%M:%S")
        except (TypeError, ValueError):
            return None


class _Scan:
    """What one stretch of the log says, oldest line first."""

    def __init__(self, lines: List[str]) -> None:
        self.events: List[Dict[str, Any]] = []
        self.session_start: Optional[str] = None
        self.first_activity: Optional[str] = None
        self.last_activity: Optional[str] = None
        others = set()
        unnamed_area: Optional[Dict[str, Any]] = None

        for line in lines:
            if not line[:4].isdigit():
                continue
            self.last_activity = line[:19]
            self.first_activity = self.first_activity or line[:19]
            if line.endswith(_SESSION_START):
                self.session_start = line[:19]
                continue
            event = ClientLogReader.parse_line(line)
            if event is None:
                continue
            kind = event["kind"]
            if kind == "area_change":
                unnamed_area = event
            elif kind == "scene" and unnamed_area and event["name"] not in _NO_AREA_NAME:
                # The first scene after loading is the area; later ones are map screens.
                unnamed_area["area_name"] = event["name"]
                unnamed_area = None
            elif kind == "party":
                others.add(event["character"])
            self.events.append(event)

        for event in self.events:
            if event["kind"] in ("level_up", "death") and event["character"] in others:
                event["other_player"] = True

        own = [
            e
            for e in self.events
            if e["kind"] in ("level_up", "death") and not e.get("other_player")
        ]
        self.identity = own[-1] if own else None
        name = self.identity["character"] if self.identity else None
        self.level_up = next(
            (e for e in reversed(own) if e["kind"] == "level_up" and e["character"] == name),
            None,
        )
        since = self.session_start or ""
        self.deaths = sum(e["kind"] == "death" and e["timestamp"] >= since for e in own)

    def last(self, kind: str) -> Optional[Dict[str, Any]]:
        """The latest event of a kind, or None."""
        return next((e for e in reversed(self.events) if e["kind"] == kind), None)

    def listed(self) -> List[Dict[str, Any]]:
        """Events worth showing to a reader."""
        return [e for e in self.events if e["kind"] not in _INTERNAL_KINDS]
