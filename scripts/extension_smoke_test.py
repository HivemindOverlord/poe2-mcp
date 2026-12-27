#!/usr/bin/env python3
"""Smoke-test the packed .mcpb the way Claude Desktop runs it.

Unpacks the extension into a folder with spaces in its name, starts the command
from its manifest with a Python that has none of our packages, and calls the
same data tools as package_smoke_test.py. The first start installs the packages.
Exits non-zero if the server doesn't start or a tool fails.

    pip install mcp
    python scripts/build_mcpb_bundle.py
    python scripts/extension_smoke_test.py poe2-mcp-1.0.0.mcpb
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import venv
import zipfile
from pathlib import Path
from typing import List, TextIO

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_smoke_test import CHECKS  # noqa: E402

TIMEOUT_SECONDS = 420  # the first start downloads packages


def server_parameters(extension: Path, python_dir: Path) -> StdioServerParameters:
    """The manifest's command, with ``python`` found in ``python_dir``."""
    manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
    config = manifest["server"]["mcp_config"]

    def fill(text: str) -> str:
        return text.replace("${__dirname}", str(extension))

    # Claude Desktop passes only a few basic variables on, as this default does
    env = get_default_environment()
    env["PATH"] = os.pathsep.join([str(python_dir), env.get("PATH", "")])
    env.update({key: fill(value) for key, value in config.get("env", {}).items()})
    # A missing data file would be downloaded at the first start and go unnoticed
    env.update({"POE2_MCP_NO_DATA_FETCH": "1", "POE2_MCP_NO_CODE_CHECK": "1"})
    command = python_dir / (config["command"] + (".exe" if os.name == "nt" else ""))
    return StdioServerParameters(
        command=str(command),
        args=[fill(arg) for arg in config["args"]],
        env=env,
        cwd=str(python_dir),
    )


async def run_checks(parameters: StdioServerParameters, log: TextIO) -> List[str]:
    """Start the server and call every tool in CHECKS; one line per failure."""
    failures: List[str] = []
    started = time.monotonic()
    async with stdio_client(parameters, errlog=log) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"started in {time.monotonic() - started:.0f} s", file=sys.stderr)
            for tool, arguments, expected in CHECKS:
                result = await session.call_tool(tool, arguments)
                text = "\n".join(getattr(part, "text", "") for part in result.content)
                if result.isError or expected not in text:
                    failures.append(
                        f"{tool} {arguments}: expected {expected!r}, got {text[:200]!r}"
                    )
    return failures


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: extension_smoke_test.py <file.mcpb>")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        extension = Path(folder) / "Claude Extensions" / "poe2 mcp"
        with zipfile.ZipFile(sys.argv[1]) as bundle:
            bundle.extractall(extension)
        python_dir = Path(folder) / "python" / ("Scripts" if os.name == "nt" else "bin")
        venv.create(python_dir.parent, with_pip=True)
        parameters = server_parameters(extension, python_dir)
        log_file = Path(folder) / "server.log"
        with log_file.open("w", encoding="utf-8") as log:
            try:
                work = asyncio.wait_for(run_checks(parameters, log), TIMEOUT_SECONDS)
                failures = asyncio.run(work)
            except Exception as error:  # did not start, stopped or hung
                failures = [f"the server did not answer: {error!r}"]
        if failures:
            print(log_file.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    print(f"{len(CHECKS)} tools called, {len(failures)} problem(s)", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
