"""
One tool at a time on the open Path of Building.

The search tools change the open build many times and put it back at the end.
Another tool that reads or loads a build in between gets a half-changed build,
or has its own build overwritten by the restore. Clients send calls in parallel,
so the tools queue here:

    tool call -> PoBTurns.run() -> wait for the turn -> handler -> next in line
"""

import asyncio
import time
from typing import Any, Awaitable, Callable, Optional

# These two do not touch the open build.
WITHOUT_TURN = frozenset({"pob_status", "pob_install_addon"})


def needs_turn(tool: str) -> bool:
    return tool.startswith("pob_") and tool not in WITHOUT_TURN


class PoBTurns:
    """A first-come, first-served queue for tools that use the open build."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._tool: Optional[str] = None
        self._since = 0.0

    async def run(self, tool: str, call: Callable[[], Awaitable[Any]]) -> Any:
        """Run ``call`` when it is this tool's turn.

        A call cancelled while it waits never runs. One cancelled while it runs
        keeps the turn until it is done: its worker thread cannot be stopped and
        still has to put the build back.
        """
        await self._lock.acquire()
        self._tool, self._since = tool, time.monotonic()
        task = asyncio.ensure_future(call())
        task.add_done_callback(self._finish)
        return await asyncio.shield(task)

    def _finish(self, task: "asyncio.Future[Any]") -> None:
        self._tool = None
        self._lock.release()
        if not task.cancelled():
            task.exception()  # mark as seen when nobody waits for it any more

    def busy_with(self) -> Optional[str]:
        """The tool whose turn it is, or None."""
        return self._tool

    def describe(self) -> Optional[str]:
        """One line for pob_status while a tool is at work."""
        if self._tool is None:
            return None
        seconds = time.monotonic() - self._since
        return (
            f"Busy: {self._tool} has been running for {seconds:.0f} s. "
            "Other PoB tools wait until it is done."
        )
