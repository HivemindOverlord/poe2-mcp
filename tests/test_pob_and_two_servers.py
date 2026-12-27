"""
Two copies of this server (Claude Desktop and Claude Code) on one Path of Building.

Measured with a real PoB and two server processes: during a search by one copy, the other
read a half-changed build, and the build it loaded was replaced when the search ended.
"""

import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.utils.pob_turns import PoBTurns, SharedLock

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def lock_file(tmp_path):
    return tmp_path / "pob.lock"


def _copies(lock_file):
    """The queues of two server copies."""
    return PoBTurns(SharedLock(lock_file)), PoBTurns(SharedLock(lock_file))


def test_copies_take_turns(lock_file):
    first, second = _copies(lock_file)
    order = []

    async def work(name, seconds):
        order.append(f"{name} starts")
        await asyncio.sleep(seconds)
        order.append(f"{name} ends")

    async def scenario():
        search = asyncio.create_task(
            first.run("pob_find_best_supports", lambda: work("search", 0.5))
        )
        await asyncio.sleep(0.1)
        busy = second.describe()
        await second.run("pob_load_build", lambda: work("load", 0))
        await search
        return busy

    busy = asyncio.run(scenario())
    assert order == ["search starts", "search ends", "load starts", "load ends"]
    assert "pob_find_best_supports in another copy of this server has been running" in busy
    assert second.waited_for == "`pob_find_best_supports` in another copy of this server"
    assert first.describe() is None and second.describe() is None


def test_a_call_cancelled_while_it_waits_for_the_other_copy_frees_its_own_queue(lock_file):
    first, second = _copies(lock_file)

    async def nothing():
        return "done"

    async def scenario():
        search = asyncio.create_task(first.run("search", lambda: asyncio.sleep(0.5)))
        await asyncio.sleep(0.1)
        waiting = asyncio.create_task(second.run("pob_get_calcs", nothing))
        await asyncio.sleep(0.1)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        await search
        return await asyncio.wait_for(second.run("pob_get_calcs", nothing), 3)

    assert asyncio.run(scenario()) == "done"


def test_a_copy_that_is_killed_does_not_keep_the_lock(lock_file):
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from src.utils.pob_turns import SharedLock\n"
        "held = SharedLock(Path(sys.argv[1]))\n"
        "held.try_take('pob_find_gear_upgrade')\n"
        "print('ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    other = subprocess.Popen(
        [sys.executable, "-c", code, str(lock_file)], cwd=ROOT, stdout=subprocess.PIPE, text=True
    )
    try:
        assert other.stdout.readline().strip() == "ready"
        mine = SharedLock(lock_file)
        assert mine.holder()["tool"] == "pob_find_gear_upgrade"
        assert not mine.try_take("pob_get_calcs")
    finally:
        other.kill()
        other.wait(10)
    deadline = time.monotonic() + 5
    while not mine.try_take("pob_get_calcs"):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    mine.give_back()


def test_an_unusable_lock_file_does_not_stop_the_tools(tmp_path):
    turns = PoBTurns(SharedLock(tmp_path / "missing" / "pob.lock"))
    assert asyncio.run(turns.run("pob_get_calcs", lambda: asyncio.sleep(0, "done"))) == "done"
    assert turns.describe() is None
