"""
One tool at a time on the open Path of Building.

The search tools change the open build many times and put it back at the end.
Another tool that reads or loads a build in between gets a half-changed build,
or has its own build overwritten by the restore. Clients send calls in parallel,
so the tools queue here:

    tool call -> PoBTurns.run() -> wait for the turn -> handler -> next in line

Claude Desktop and Claude Code each start their own copy of this server, and both can
use the same PoB window. SharedLock is the queue between those copies: a lock on a file
in the temp folder. The system releases it when a copy ends, even after a crash.
"""

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

try:
    import msvcrt
except ImportError:  # not Windows
    msvcrt = None  # type: ignore[assignment]
    import fcntl

from .progress import NOTE

logger = logging.getLogger(__name__)

# Set when nobody waits for the running call any more (Esc, or the app was closed).
# asyncio.to_thread passes it on to the worker thread; KeptBuild hands it to the client.
STOP: ContextVar[Optional[threading.Event]] = ContextVar("pob_stop", default=None)

RETRY_S = 0.2
# Windows also blocks reading of a locked byte, so the lock is behind the text.
_LOCK_AT = 4096

# These two do not touch the open build.
WITHOUT_TURN = frozenset({"pob_status", "pob_install_addon"})


def needs_turn(tool: str) -> bool:
    return tool.startswith("pob_") and tool not in WITHOUT_TURN


def _default_lock_file() -> Path:
    user = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"poe2-mcp-pob-{user}.lock"


class SharedLock:
    """A lock between copies of this server. The file says which tool holds it."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or _default_lock_file()
        self._fd: Optional[int] = None

    def _open_locked(self) -> Optional[int]:
        """A file descriptor with the lock, or None while another copy has it."""
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if msvcrt:
                os.lseek(fd, _LOCK_AT, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        return fd

    def try_take(self, tool: str) -> bool:
        """Take the lock if it is free. Also True when the file cannot be used at all."""
        try:
            fd = self._open_locked()
        except OSError as e:
            logger.warning(f"No lock between copies of this server: {e}")
            return True
        if fd is None:
            return False
        self._fd = fd
        text = json.dumps({"tool": tool, "since": time.time()}).encode()
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, text.ljust(_LOCK_AT - 1))
        return True

    def give_back(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            if msvcrt:
                os.lseek(fd, _LOCK_AT, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)  # this ends the lock on other systems

    def holder(self) -> Optional[Dict[str, Any]]:
        """{"tool", "since"} of the other copy that has the lock, or None."""
        if self._fd is not None or not self.path.exists():
            return None
        try:
            fd = self._open_locked()
        except OSError:
            return None
        if fd is not None:
            os.close(fd)
            return None
        try:
            with open(self.path, "rb", buffering=0) as file:  # a buffer reads up to the lock
                found = json.loads(file.read(_LOCK_AT - 1))
            return {"tool": str(found["tool"]), "since": float(found["since"])}
        except (OSError, ValueError, KeyError, TypeError):  # it is being written right now
            return {"tool": "a PoB tool", "since": time.time()}


class PoBTurns:
    """A first-come, first-served queue for tools that use the open build."""

    def __init__(self, shared: Optional[SharedLock] = None) -> None:
        self._lock = asyncio.Lock()
        self._shared = shared or SharedLock()
        self.waited_for = ""  # what the call that runs now had to wait for
        self._tool: Optional[str] = None
        self._since = 0.0

    async def run(self, tool: str, call: Callable[[], Awaitable[Any]]) -> Any:
        """Run ``call`` when it is this tool's turn.

        A call cancelled while it waits never runs. One cancelled while it runs
        keeps the turn until it is done: STOP ends a search at its next command, and
        the search then still has to put the build back.
        """
        before = f"`{self._tool}`" if self._tool else ""
        note = NOTE.get()
        if note:
            note.waiting_for = before
        await self._lock.acquire()
        try:
            while not self._shared.try_take(tool):
                other = self._shared.holder()
                if other:
                    before = f"`{other['tool']}` in another copy of this server"
                    if note:
                        note.waiting_for = before
                await asyncio.sleep(RETRY_S)
        except BaseException:  # cancelled while waiting
            self._lock.release()
            raise
        self.waited_for = before
        self._tool, self._since = tool, time.monotonic()
        stop = threading.Event()
        if note:
            note.waiting_for, note.search = "", stop
        token = STOP.set(stop)
        try:
            task = asyncio.ensure_future(call())  # the task keeps a copy of STOP
        finally:
            STOP.reset(token)
        task.add_done_callback(self._finish)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            stop.set()
            raise

    def _finish(self, task: "asyncio.Future[Any]") -> None:
        self._tool = None
        self._shared.give_back()
        self._lock.release()
        if not task.cancelled():
            task.exception()  # mark as seen when nobody waits for it any more

    def describe(self) -> Optional[str]:
        """One line for pob_status while a tool is at work."""
        tool, seconds = self._tool, time.monotonic() - self._since
        if tool is None:
            other = self._shared.holder()
            if other is None:
                return None
            tool = f"{other['tool']} in another copy of this server"
            seconds = max(0.0, time.time() - other["since"])
        return (
            f"Busy: {tool} has been running for {seconds:.0f} s. "
            "Other PoB tools wait until it is done."
        )
