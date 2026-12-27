"""
Progress messages for slow tools.

Many MCP clients give up on a call after 60 s, the default of the official
TypeScript library, unless progress messages arrive. A support search with
default settings takes about 3 minutes.

    client sends a progress token --> with_progress() --> tool runs
                                          |--> every INTERVAL_S: "Working for 45 s ..."

A client that sends no token gets no messages, as the MCP spec asks.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from contextvars import ContextVar
from typing import Any, Awaitable, Optional

logger = logging.getLogger(__name__)

INTERVAL_S = 5.0


class Note:
    """What the running call can say about itself."""

    def __init__(self) -> None:
        self.waiting_for = ""  # another tool that has to finish first
        self.search: Optional[threading.Event] = None  # PoBClient counts .steps on it

    def text(self, seconds: float) -> str:
        if self.waiting_for:
            return f"Waiting for {self.waiting_for} to finish ({seconds:.0f} s)"
        steps = getattr(self.search, "steps", 0)
        done = f", {steps} steps done in Path of Building" if steps else ""
        return f"Working for {seconds:.0f} s{done}"


NOTE: ContextVar[Optional[Note]] = ContextVar("progress_note", default=None)


async def _report(context: Any, token: Any, note: Note) -> None:
    started = time.monotonic()
    while True:
        await asyncio.sleep(INTERVAL_S)
        seconds = time.monotonic() - started
        try:
            await context.session.send_progress_notification(
                token,
                progress=round(seconds, 1),  # only has to grow; the end is not known
                message=note.text(seconds),
                related_request_id=str(context.request_id),
            )
        except Exception as e:  # noqa: BLE001 - progress must never break the tool
            logger.debug(f"Progress messages stopped: {e!r}")
            return


async def with_progress(server: Any, call: Awaitable[Any]) -> Any:
    """Await ``call`` and report progress to the client if it asked for it."""
    try:
        context = server.request_context
    except LookupError:  # called without a client, as scripts and tests do
        return await call
    token = getattr(getattr(context, "meta", None), "progressToken", None)
    if token is None:
        return await call
    note = Note()
    before = NOTE.set(note)
    reporter = asyncio.create_task(_report(context, token, note))
    try:
        return await call
    finally:
        NOTE.reset(before)
        reporter.cancel()
        # No message may follow the result
        await asyncio.gather(reporter, return_exceptions=True)
