"""
Embedding the server in a script must not leave the process running.

Without cleanup(), aiosqlite's non-daemon worker thread kept the interpreter
alive after asyncio.run() returned (found running batch tool calls for the
2026-12-15 Reddit questions). ``async with PoE2BuildOptimizerMCP()`` now
initializes and always cleans up.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

SCRIPT = textwrap.dedent(
    """
    import asyncio, sys
    sys.path.insert(0, ".")
    from src.mcp_server import PoE2BuildOptimizerMCP

    async def main():
        async with PoE2BuildOptimizerMCP() as srv:
            result = await srv.handle_call_tool("health_check", {})
            assert result and result[0].text

    asyncio.run(main())
    """
)


def test_async_with_exits_cleanly():
    env = dict(os.environ, POE2_MCP_NO_DATA_FETCH="1")
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")[-2000:]
