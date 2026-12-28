import asyncio

import pytest

from openskydive_bridge.protocol import Command
from tests.test_instant import RecordingPlanner
from tests.test_session import Overlay
from tests.test_scroll_commands import Browser, Conversation, Desktop


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop", "pause"])
@pytest.mark.parametrize("matching", [True, False])
async def test_halt_read_before_start_is_bound_to_the_requested_task(kind: str, matching: bool) -> None:
    agent = RecordingPlanner()
    overlay = Overlay(agent)
    halt = Command(kind, {"task": "t1" if matching else "t2"})
    try:
        overlay.session.arrived(halt)
        await overlay.start()
        if not matching:
            await overlay.until("done")
            assert len(agent.queries) == 1
            return
        await asyncio.sleep(0)
        assert not agent.queries
        await overlay.session.handle(halt)
        if kind == "stop":
            await overlay.until("stopped")
            assert not overlay.of("done")
            return
        await overlay.until("paused")
        await overlay.send("resume", task="t1")
        await overlay.until("done")
        assert len(agent.queries) == 1
    finally:
        await overlay.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop", "pause"])
@pytest.mark.parametrize("missing", [True, False])
async def test_halt_read_during_window_lookup_precedes_input_and_handoff(
    monkeypatch: pytest.MonkeyPatch, kind: str, missing: bool
) -> None:
    page = Browser()
    if missing:
        page.windows.clear()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    halt = Command(kind, {"task": "t"})
    lookup = session._instant_step

    async def delayed(command: Command) -> object:
        result = await lookup(command)
        assert result is not None
        session.arrived(halt)
        return result

    monkeypatch.setattr(session, "_instant_step", delayed)
    try:
        await session.handle(Command("start", {"task": "t", "text": "scroll down", "mode": "act"}))
        assert not session._arbiter.free
        await asyncio.sleep(0)
        assert not said.desktop.calls and not said.planner.queries
        await session.handle(halt)
        if kind == "pause":
            await session.handle(Command("resume", {"task": "t"}))
            await asyncio.wait_for(session._worker, timeout=2)
            assert bool(page.scrolled) != missing and bool(said.planner.queries) == missing
        else:
            assert not said.desktop.calls and not said.planner.queries
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_stop_after_start_but_before_the_worker_receives_the_request() -> None:
    agent = RecordingPlanner()
    overlay = Overlay(agent)
    halt = Command("stop", {"task": "t1", "reason": "The other agent left."})
    try:
        await overlay.start()
        overlay.session.arrived(halt)
        await asyncio.sleep(0)
        assert not agent.queries
        await overlay.session.handle(halt)
        await overlay.until("failed")
        assert overlay.of("failed")[0].fields["reason"] == "The other agent left."
    finally:
        await overlay.session.close()
