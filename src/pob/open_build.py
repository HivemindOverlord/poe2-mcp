"""
Keeps the player's open build safe while a search changes it in Path of Building.

    open build --write_copy()--> file --> search changes the build in PoB
        --> put back: the file is deleted
        --> PoB closed, crashed or hangs: the file stays and the message names it
        --> call cancelled: the next command raises SearchStopped, then put back as above

The file is written before the search starts, so it is also there when this server
is closed in the middle of a search.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from ..config import CACHE_DIR
    from ..utils.pob_turns import STOP
    from .client import FROZEN
except ImportError:  # direct execution
    from src.config import CACHE_DIR  # type: ignore
    from src.pob.client import FROZEN  # type: ignore
    from src.utils.pob_turns import STOP  # type: ignore

logger = logging.getLogger(__name__)

SEARCH_DIR = Path(CACHE_DIR) / "pob_search_builds"
KEEP_COPIES = 10
SHOW_HOURS = 24


class BuildNotPutBack(RuntimeError):
    """A search stopped and PoB no longer has the player's build; the message says where it is."""


def write_copy(xml: str, name: Optional[str], folder: Path, keep: int = KEEP_COPIES) -> Path:
    """Write a build to ``folder``, which keeps its newest ``keep`` files."""
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w-]+", "_", name or "build").strip("_")[:40] or "build"
    while True:
        path = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}_{safe}.xml"
        try:  # "x" never overwrites a file
            with open(path, "x", encoding="utf-8") as file:
                file.write(xml)
            break
        except FileExistsError:
            # Before Python 3.13 the Windows clock moves in steps of up to 16 ms.
            time.sleep(0.001)
    for old in sorted(folder.glob("*.xml"))[:-keep]:
        old.unlink(missing_ok=True)
    return path


def left_over_copies(folder: Optional[Path] = None) -> List[Path]:
    """Copies from the last day whose build was not put back, newest first."""
    oldest = time.time() - SHOW_HOURS * 3600
    files = [p for p in (folder or SEARCH_DIR).glob("*.xml") if p.stat().st_mtime >= oldest]
    return sorted(files, reverse=True)


class KeptBuild:
    """Context manager around a search: puts ``xml`` back into PoB at the end.

    With no ``xml`` (nothing was open, or the caller does not want it back) it does nothing.
    Afterwards ``result`` holds "restored" and, if that failed, "restore_error".
    """

    def __init__(self, client: Any, xml: Optional[str], name: Optional[str]) -> None:
        self.client, self.xml, self.name = client, xml, name
        self.copy: Optional[Path] = None
        self.result: Dict[str, Any] = {}
        self.sent = False  # PoB is frozen, but the command that puts the build back waits there

    def __enter__(self) -> "KeptBuild":
        self.client.stop = STOP.get()
        if self.xml:
            try:
                self.copy = write_copy(self.xml, self.name, SEARCH_DIR)
            except OSError as e:
                logger.warning(f"The open build could not be saved before the search: {e}")
        return self

    def __exit__(self, kind: Any, error: Optional[BaseException], trace: Any) -> None:
        self.client.stop = None  # putting the build back must not be stopped
        if not self.xml:
            return
        name = self.name or "Restored build"
        try:
            leave = getattr(self.client, "leave_build", self.client.load_build)
            if leave(xml=self.xml, name=name) is False:
                self.sent = True
                raise ConnectionError(FROZEN)
        except Exception as e:  # noqa: BLE001 - reported with the result or the search's error
            self.result = {"restored": False, "restore_error": f"{e}. {self._where()}"}
            if isinstance(error, Exception):
                raise BuildNotPutBack(
                    f"{error}. Your build was not put back into Path of Building. {self._where()}"
                ) from error
            return
        self.result = {"restored": True}
        if self.copy:
            try:
                self.copy.unlink(missing_ok=True)
            except OSError as e:
                logger.warning(f"Could not delete {self.copy}: {e}")

    def _where(self) -> str:
        if not self.copy:
            return "It could not be saved to a file either; reload it from your own save."
        text = (
            f"It is saved as it was before the search in {self.copy}. Start Path of Building "
            "again and load that file with pob_load_build."
        )
        if self.sent:
            text += (
                " If Path of Building recovers without a restart, it loads your build by itself."
            )
        return text
