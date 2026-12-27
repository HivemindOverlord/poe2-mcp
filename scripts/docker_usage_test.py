#!/usr/bin/env python3
"""Use the Docker image in the ways README.md describes, and in some it doesn't.

docker_smoke_test.py only starts the plain image. This one calls the data tools in every
documented setup (mounted builds, named volume, no network) and with a write-protected
container, another user and the player's own folder as the data folder. It also checks that
`docker stop` is quick. Exits non-zero on any failure.

    pip install mcp
    docker build -t poe2-mcp .
    python scripts/docker_usage_test.py [image]   # default image: poe2-mcp
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_smoke_test import CHECKS  # noqa: E402

Check = Tuple[str, Dict[str, Any], str]
TIMEOUT_SECONDS = 180
STOP_SECONDS = 5  # Docker kills a container that ignores the stop signal after 10 s

BUILD = (
    "<PathOfBuilding2><Build level='90' className='Witch' ascendClassName='Lich'/>"
    "<Tree activeSpec='1'><Spec nodes='4'/></Tree></PathOfBuilding2>"
)
LOG = (
    "2026/12/27 12:00:00 1 abc [INFO Client 1] : Tester (Lich) is now level 90\n"
    '2026/12/27 12:00:05 2 abc [DEBUG Client 1] Generating level 80 area "MapVaalCity" with seed 1\n'
)
IN_CONTAINER = "Running in a container"
WINDOWS_FILE = "C:\\Users\\Me\\Documents\\Builds\\My Build.xml"
ADVICE: List[Check] = [
    ("import_pob", {"pob_file_path": WINDOWS_FILE}, "/files/My Build.xml"),
    ("pob_status", {}, IN_CONTAINER),
    ("get_live_game_state", {}, "/files/Client.txt"),
    ("setup_trade_auth", {}, "-e POESESSID"),
    ("report_error", {}, "/app/logs"),
]


async def _call(image: str, flags: Sequence[str], checks: Sequence[Check], log: Any) -> List[str]:
    parameters = StdioServerParameters(
        command="docker", args=["run", "-i", "--rm", *flags, image], env=None
    )
    failures = []
    async with stdio_client(parameters, errlog=log) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for tool, arguments, expected in checks:
                result = await session.call_tool(tool, arguments)
                text = "\n".join(getattr(part, "text", "") for part in result.content)
                if expected not in text:
                    failures.append(
                        f"{tool} {arguments}: expected {expected!r}, got {text[:300]!r}"
                    )
    return failures


def run(label: str, image: str, flags: Sequence[str], checks: Sequence[Check]) -> int:
    """Start one container, call the tools, print the result; returns the number of failures."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
        try:
            work = asyncio.wait_for(_call(image, flags, checks, log), TIMEOUT_SECONDS)
            failures = asyncio.run(work)
        except Exception as error:  # did not start, stopped or hung
            failures = [f"the server did not answer: {error!r}"]
        print(f"{'FAIL' if failures else 'ok  '} {label} ({len(checks)} calls)", file=sys.stderr)
        for failure in failures:
            print(f"     {failure}", file=sys.stderr)
        if failures:
            log.seek(0)
            print(log.read()[-3000:], file=sys.stderr)
    return len(failures)


def stop_time(image: str) -> int:
    """1 when `docker stop` has to wait for Docker to kill the server."""
    name = f"poe2-mcp-stop-{uuid.uuid4().hex[:8]}"
    server = subprocess.Popen(
        ["docker", "run", "-i", "--rm", "--name", name, image],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    for line in server.stderr or ():
        if "Starting MCP server" in line:
            break
    time.sleep(3)
    started = time.monotonic()
    subprocess.run(["docker", "stop", name], check=True, capture_output=True)
    seconds = time.monotonic() - started
    server.kill()
    slow = seconds > STOP_SECONDS
    print(f"{'FAIL' if slow else 'ok  '} docker stop took {seconds:.1f} s", file=sys.stderr)
    return int(slow)


def main() -> int:
    image = sys.argv[1] if len(sys.argv) > 1 else "poe2-mcp"
    volume = f"poe2-mcp-test-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        root.chmod(0o755)
        builds = root / "Path of Building (PoE2)" / "Builds"
        logs, own, locked = root / "logs", root / "own data", root / "locked data"
        for path in (builds, logs, own, locked):
            path.mkdir(parents=True)
        own.chmod(0o777)
        locked.chmod(0o555)
        (builds / "My Build.xml").write_text(BUILD, encoding="utf-8")
        (logs / "Client.txt").write_text(LOG, encoding="utf-8")

        def mount(source: Path, target: str, *options: str) -> List[str]:
            return ["--mount", ",".join(["type=bind", f"src={source}", f"dst={target}", *options])]

        files: List[Check] = [
            ("import_pob", {"pob_file_path": "/builds/My Build.xml"}, "Lich"),
            ("get_live_game_state", {"log_path": "/poe2-logs/Client.txt"}, "MapVaalCity"),
        ]
        read_only = [*mount(builds, "/builds", "readonly"), *mount(logs, "/poe2-logs", "readonly")]
        health: Check = ("health_check", {}, "ALL SYSTEMS OPERATIONAL")
        keep = ["-v", f"{volume}:/app/data", "-e", "POE2_MCP_AUTO_UPDATE=1"]
        failed = 0
        try:
            failed += run("plain", image, [], [*CHECKS, *ADVICE, health])
            failed += run("mounted files", image, read_only, files)
            failed += run("named volume, first run", image, keep, [*CHECKS, health])
            failed += run("named volume, second run", image, keep, [*CHECKS, health])
            old = "rm -r /app/data/game/support_gems /app/data/game/mods; echo '{}' > /app/data/game/version.json"
            subprocess.run(
                ["docker", "run", "--rm", "--entrypoint", "sh", *keep[:2], image, "-c", old],
                check=True,
            )
            failed += run("volume of an older image", image, keep, [*CHECKS, health])
            failed += run("no network", image, ["--network", "none"], [*CHECKS, health])
            failed += run("write-protected", image, ["--read-only", "--tmpfs", "/tmp"], CHECKS)
            failed += run("another user", image, ["--user", "4321:4321"], CHECKS)
            own_folder = [*mount(own, "/app/data"), "--network", "none"]
            failed += run("own empty folder for data", image, own_folder, [*CHECKS, health])
            wrong: Check = ("health_check", {}, "Use a named volume")
            failed += run("folder it can't write to", image, mount(locked, "/app/data"), [wrong])
            failed += stop_time(image)
        finally:
            subprocess.run(["docker", "volume", "rm", "-f", volume], capture_output=True)
            # The server wrote these as another user
            subprocess.run(
                ["docker", "run", "--rm", "--entrypoint", "sh", *mount(own, "/own"), image]
                + ["-c", "rm -rf /own/* /own/.[!.]*"],
                capture_output=True,
            )
    print("all setups work" if not failed else f"{failed} problem(s)", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
