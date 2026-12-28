import asyncio

import pytest

from openskydive_bridge.protocol import Command
from tests.test_driving import READ, Driven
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


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop", "pause"])
@pytest.mark.parametrize("deferred", [False, True])
async def test_stopped_driver_answers_every_queued_step_once(kind: str, deferred: bool) -> None:
    driven = Driven()
    halt = Command(kind, {"task": "t1"})
    try:
        driven.session.arrived(halt)
        await driven.begin()
        await driven.step(READ)
        if deferred:
            await asyncio.sleep(0)
        await driven.session.handle(halt)
        if kind == "pause":
            await driven.send("stop", task="t1")
        assert [(a.id, a.outcome) for a in driven.answers] == [("s1", "stopped")]
    finally:
        await driven.session.close()


@pytest.mark.asyncio
async def test_pause_arriving_between_start_and_dispatch_blocks_the_planner() -> None:
    agent = RecordingPlanner()
    overlay = Overlay(agent)
    halt = Command("pause", {"task": "t1"})
    try:
        await overlay.start()
        overlay.session.arrived(halt)
        await asyncio.sleep(0)
        assert not agent.queries
        await overlay.session.handle(halt)
        await overlay.send("resume", task="t2")
        await asyncio.sleep(0)
        assert not agent.queries and overlay.session._arbiter.paused
        await overlay.send("resume", task="t1")
        await overlay.until("done")
    finally:
        await overlay.session.close()


@pytest.mark.asyncio
async def test_handling_pause_for_a_different_task_keeps_the_current_task_running() -> None:
    agent = RecordingPlanner()
    overlay = Overlay(agent)
    pause = Command("pause", {"task": "t2"})
    try:
        overlay.session.arrived(pause)
        await overlay.start()
        await overlay.session.handle(pause)
        assert overlay.session._arbiter.free
        await overlay.until("done")
    finally:
        await overlay.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("request_text", ["scroll down", "keep scrolling"])
async def test_stop_with_the_missing_window_result_prevents_planner_handoff(monkeypatch: pytest.MonkeyPatch, request_text: str) -> None:
    page = Browser()
    page.windows.clear()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    halt = Command("stop", {"task": "t"})
    call = said.desktop.call

    async def ending(title: str, code: str, **flags: str) -> object:
        result = await call(title, code, **flags)
        session.arrived(halt)
        return result

    monkeypatch.setattr(said.desktop, "call", ending)
    try:
        await session.handle(Command("start", {"task": "t", "text": request_text, "mode": "act"}))
        await asyncio.wait_for(asyncio.shield(session._worker), timeout=2)
        assert not said.planner.queries and not page.scrolled
        await session.handle(halt)
        assert any(event.type == "stopped" for event in said.events)
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_pause_with_missing_window_defers_the_planner_until_resume(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Browser()
    page.windows.clear()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    halt = Command("pause", {"task": "t"})
    call = said.desktop.call
    arrived = asyncio.Event()
    entered = asyncio.Event()
    admit = session._arbiter.admit

    async def delayed(title: str, code: str, **flags: str) -> object:
        result = await call(title, code, **flags)
        session.arrived(halt)
        arrived.set()
        return result

    async def waiting() -> None:
        if arrived.is_set():
            entered.set()
        await admit()

    monkeypatch.setattr(said.desktop, "call", delayed)
    monkeypatch.setattr(session._arbiter, "admit", waiting)
    try:
        await session.handle(Command("start", {"task": "t", "text": "scroll down", "mode": "act"}))
        await asyncio.wait_for(arrived.wait(), 2)
        async with asyncio.timeout(2):
            while not entered.is_set() and not said.planner.queries:
                await asyncio.sleep(0)
        assert not said.planner.queries
        await session.handle(halt)
        await session.handle(Command("resume", {"task": "t"}))
        await asyncio.wait_for(asyncio.shield(session._worker), timeout=2)
        assert len(said.planner.queries) == 1 and not page.scrolled
    finally:
        await session.close()
