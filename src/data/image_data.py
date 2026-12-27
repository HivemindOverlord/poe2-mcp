"""
Fill the container's data folder from the copy of the game data in the image.

    /app/image_data (part of the image) --fill()--> /app/data (often a volume or a folder)

Docker fills only a new named volume from the image. A folder of the player's started
empty, and a volume kept the files of the image it was made with; the downloaded bundle
doesn't have all files, so tools failed.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, List, Optional

try:
    from .data_distributor import release_order
except ImportError:  # direct execution
    from src.data.data_distributor import release_order  # type: ignore

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
IMAGE_DATA = BASE_DIR / "image_data"  # made by the Dockerfile; nothing else has it
VERSION_FILES = {"game/version.json": "released_as", "version.json": "release_tag"}


def _release(folder: Path) -> Any:
    """Sort key of the newest release named in a data folder, or None."""
    found = []
    for name, key in VERSION_FILES.items():
        try:
            tag = json.loads((folder / name).read_text(encoding="utf-8")).get(key)
        except (OSError, ValueError, AttributeError):
            continue
        order = release_order(tag)
        if order:
            found.append(order)
    return max(found, default=None)


def _copy(source: Path, target: Path) -> None:
    """Copy so that a stop in the middle leaves no half file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    shutil.copyfile(source, part)
    os.replace(part, target)


def fill(image: Path = IMAGE_DATA, data: Optional[Path] = None) -> int:
    """Copy missing files, or all of them when the image has a newer release.

    Someone who turned downloads off uses their own files, so those are never replaced.
    Returns the number of files written; 0 outside a container.
    """
    data = data or BASE_DIR / "data"
    if not image.is_dir():
        return 0
    there, here = _release(image), _release(data)
    own_files = os.environ.get("POE2_MCP_NO_DATA_FETCH") == "1"
    newer = bool(there and here and there > here) and not own_files
    sources: List[Path] = [p for p in image.rglob("*") if p.is_file()]
    # The version last: after a stop in the middle the next start does the rest
    sources.sort(key=lambda p: p.relative_to(image).as_posix() in VERSION_FILES)
    written = 0
    try:
        for source in sources:
            target = data / source.relative_to(image)
            if newer or not target.exists():
                _copy(source, target)
                written += 1
    except OSError as e:
        logger.warning(f"Could not fill {data} from the image: {e}")
    return written
