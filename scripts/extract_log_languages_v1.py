#!/usr/bin/env python3
"""
Write ``src/api/client_log_languages.py`` from the local PoE2 install.

The game writes chat-style log lines ("X has been slain.") in the player's language.
get_live_game_state needs those sentences, and the class names in them, per language.

Data flow:
    bundles --bun_extract_file--> backenderrors / clientstrings / characters / ascendancy
    .datc64 per language --Table.column()--> text per id --> Python module

Run it after a patch that adds a language or a class, then format it with black:
    python scripts/extract_log_languages_v1.py [--extracted DIR]
"""

from __future__ import annotations

import argparse
import pprint
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract_balance_tables_v1 import BUN_EXTRACT, find_poe2_install

OUTPUT = Path(__file__).resolve().parent.parent / "src" / "api" / "client_log_languages.py"
FILES_RE = r"^data/balance/([^/]+/)?(backenderrors|clientstrings|characters|ascendancy)\.datc64$"
# table, id in that table, name in the module
MESSAGES = (
    ("backenderrors", "LevelUp", "level_up"),
    ("backenderrors", "PlayerSlain", "death"),
    ("backenderrors", "PlayerJoined", "joined"),
    ("backenderrors", "PlayerDisconnected", "left"),
    ("backenderrors", "AFKModeEnabled", "afk_on"),
    ("backenderrors", "AFKModeDisabled", "afk_off"),
    ("clientstrings", "IdentifyItemsChatMessage", "identified"),
    ("clientstrings", "IdentifyItemsChatMessageSingle", "identified_one"),
    ("clientstrings", "ChatBoxFrom", "whisper_from"),
    ("clientstrings", "ChatBoxTo", "whisper_to"),
)
# table, an English name that only its name column holds
CLASS_TABLES = (("characters", "Witch"), ("ascendancy", "Titan"))
SEPARATOR = b"\xbb" * 8


class Table:
    """Text columns of a .datc64 file, found by offset."""

    def __init__(self, path: Path) -> None:
        self.data = path.read_bytes()
        self.count = struct.unpack_from("<I", self.data, 0)[0]
        self.end = self.data.index(SEPARATOR)
        self.row_size = (self.end - 4) // self.count

    def _text(self, offset: int) -> Optional[str]:
        start = self.end + offset
        if offset < 8 or offset % 2 or start >= len(self.data):
            return None
        stop = start
        while stop < len(self.data) and self.data[stop : stop + 4] != b"\0\0\0\0":
            stop += 2
        return self.data[start:stop].decode("utf-16-le", "replace")

    def column(self, offset: int) -> List[Optional[str]]:
        rows = (4 + i * self.row_size for i in range(self.count))
        return [self._text(struct.unpack_from("<Q", self.data, r + offset)[0]) for r in rows]

    def column_with(self, value: str) -> int:
        """Offset of the first text column that contains ``value``."""
        for offset in range(0, self.row_size - 7):
            if value in self.column(offset):
                return offset
        raise ValueError(f"No column contains {value!r}; the table layout has changed")


def read_languages(balance: Path) -> Dict[str, Dict[str, str]]:
    folders = {"english": balance}
    folders.update({p.name: p for p in sorted(balance.iterdir()) if p.is_dir()})
    result: Dict[str, Dict[str, str]] = {}
    for language, folder in folders.items():
        texts = {}
        for name in ("backenderrors", "clientstrings"):
            table = Table(folder / f"{name}.datc64")
            texts[name] = dict(zip(table.column(0), table.column(8)))
        result[language] = {key: texts[table][id_] for table, id_, key in MESSAGES}
    return result


def read_classes(balance: Path) -> Dict[str, str]:
    """Translated class name -> English class name."""
    result: Dict[str, str] = {}
    for name, marker in CLASS_TABLES:
        english = Table(balance / f"{name}.datc64")
        offset = english.column_with(marker)
        names = english.column(offset)
        for folder in sorted(p for p in balance.iterdir() if p.is_dir()):
            for own, translated in zip(names, Table(folder / f"{name}.datc64").column(offset)):
                if not own or not translated or own.startswith("[DNT") or own == translated:
                    continue
                if result.setdefault(translated, own) != own:
                    raise ValueError(f"{translated!r} means both {result[translated]} and {own}")
    return result


def extract(target: Path) -> Path:
    install = find_poe2_install()
    if install is None:
        raise SystemExit("PoE2 install not found; set POE2_PATH.")
    if not BUN_EXTRACT.exists():
        raise SystemExit(f"{BUN_EXTRACT} not found; build ooz first.")
    subprocess.run(
        [str(BUN_EXTRACT), "extract-files", "--regex", str(install), str(target), FILES_RE],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--extracted", type=Path, help="folder that already holds data/balance")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        balance = (args.extracted or extract(Path(folder))) / "data" / "balance"
        languages, classes = read_languages(balance), read_classes(balance)
    text = (
        '"""Game text per language for client_log_reader.\n\n'
        "Generated from the game files by scripts/extract_log_languages_v1.py; do not edit.\n"
        '"""\n\n'
        f"MESSAGES = {pprint.pformat(languages, width=96, sort_dicts=False)}\n\n"
        f"CLASS_NAMES = {pprint.pformat(classes, width=96, sort_dicts=False)}\n"
    )
    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(languages)} languages, {len(classes)} translated class names -> {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
