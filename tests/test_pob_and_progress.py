"""
Slow tools report progress, so that clients do not give up on them.

Measured on 2026-12-27 with a real build: a support search takes 185 s, and the
official TypeScript client stopped waiting after 60 s with "Request timed out".
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import mcp.types as types
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob.client import PoBClient, PoBConnectionError
from src.utils import progress
from src.utils.pob_turns import PoBTurns, SharedLock
from src.utils.progress import NOTE, Note, with_progress


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(progress, "INTERVAL_S", 0.05)


class Session:
    """Collects what would go to the client."""

    def __init__(self, broken: bool = False) -> None:
        self.sent: list = []
        self.broken = broken

    async def send_progress_notification(self, token, progress, message, related_request_id):
        if self.broken:
            raise ConnectionError("the client is gone")
        self.sent.append((token, progress, message))


def _server(session: Session, token="t"):
    meta = SimpleNamespace(progressToken=token)
    context = SimpleNamespace(session=session, meta=meta, request_id=1)
    return SimpleNamespace(request_context=context)


async def _slow(seconds: float = 0.3) -> str:
    await asyncio.sleep(seconds)
    return "result"


@pytest.mark.asyncio
async def test_a_slow_call_reports_until_it_is_done():
    session = Session()
    assert await with_progress(_server(session), _slow()) == "result"
    count = len(session.sent)
    assert count >= 2
    values = [value for _, value, _ in session.sent]
    assert values == sorted(values)
    assert all(token == "t" and "Working" in text for token, _, text in session.sent)
    await asyncio.sleep(0.15)
    assert len(session.sent) == count  # nothing after the result


@pytest.mark.asyncio
async def test_no_messages_without_a_token_or_for_a_quick_call():
    session = Session()
    assert await with_progress(_server(session, token=None), _slow()) == "result"
    assert await with_progress(_server(session), _slow(0)) == "result"
    assert session.sent == []


@pytest.mark.asyncio
async def test_a_call_without_a_client_works():
    assert await with_progress(PoE2BuildOptimizerMCP().server, _slow(0)) == "result"


@pytest.mark.asyncio
async def test_a_failing_message_does_not_break_the_call():
    assert await with_progress(_server(Session(broken=True)), _slow()) == "result"


@pytest.mark.asyncio
async def test_an_error_and_a_cancel_pass_through():
    async def fails():
        raise ValueError("x")

    with pytest.raises(ValueError):
        await with_progress(_server(Session()), fails())
    session = Session()
    call = asyncio.create_task(with_progress(_server(session), _slow(5)))
    await asyncio.sleep(0.15)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    count = len(session.sent)
    await asyncio.sleep(0.15)
    assert len(session.sent) == count


@pytest.mark.asyncio
async def test_a_call_in_the_queue_says_what_it_waits_for(tmp_path):
    turns = PoBTurns(SharedLock(tmp_path / "lock"))
    session = Session()
    first = asyncio.create_task(turns.run("pob_find_best_supports", lambda: _slow(0.3)))
    await asyncio.sleep(0.02)
    second = with_progress(_server(session), turns.run("pob_get_build", lambda: _slow(0.3)))
    assert await second == "result"
    await first
    texts = [text for _, _, text in session.sent]
    assert texts[0].startswith("Waiting for `pob_find_best_supports`")
    assert texts[-1].startswith("Working")


def test_steps_in_path_of_building_are_counted():
    note, client = Note(), PoBClient(port=1, timeout=0.2)
    note.search = client.stop = threading.Event()
    for _ in range(2):
        with pytest.raises(PoBConnectionError):
            client._send_command("ping")
    assert note.text(12) == "Working for 12 s, 2 steps done in Path of Building"


@pytest.mark.asyncio
async def test_a_real_client_receives_them(monkeypatch):
    server = PoE2BuildOptimizerMCP()

    async def slow_tool(name, arguments):
        assert NOTE.get() is not None
        await asyncio.sleep(0.3)
        return [types.TextContent(type="text", text="done")]

    monkeypatch.setattr(server, "handle_call_tool", slow_tool)
    received = []

    async def on_progress(value, total, message):
        received.append(message)

    async with create_connected_server_and_client_session(server.server) as client:
        result = await client.call_tool("health_check", {}, progress_callback=on_progress)
    assert result.content[0].text == "done"
    assert received and received[0].startswith("Working")
