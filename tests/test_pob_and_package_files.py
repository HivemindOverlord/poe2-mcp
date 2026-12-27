"""
A pip install must contain the Path of Building add-on.

Found on 2026-12-27: the wheel left out pob_addon/, so pob_install_addon failed
for everyone who installed with pip, and with it all live Path of Building
tools. scripts/package_smoke_test.py installs the add-on from a built wheel in
CI; these checks catch the cause without building one.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_both_package_lists_name_the_addon():
    """The wheel is built from the source archive, so each list needs it."""
    assert '"../pob_addon/**/*"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "recursive-include pob_addon *" in manifest


def test_replies_never_send_the_player_to_a_repo_script():
    """scripts/ is not in the package, so running one is no help to most players."""
    source = (ROOT / "src" / "mcp_server.py").read_text(encoding="utf-8")
    assert not re.findall(r"scripts/extract_\w+\.py", source)
