import asyncio
import io
import itertools
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from openskydive_bridge import driver_patches
from openskydive_bridge.arbiter import VOICE_SOFT
from openskydive_bridge.authorizer import INTERRUPTED
from openskydive_bridge.code_loop import Cut, WhenReady, limited
from tests.test_always_ask import CLICK, authorizer_for
from openskydive_bridge.commands import scroll
from openskydive_bridge.instant import InstantStep, Target, build_step, match
from openskydive_bridge.instant_agent import InstantAgent
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_instant import SLOWEST_READ_SEEN_S, _wait_for
from tests.test_scroll_commands import CHROME, Browser, Conversation, Desktop, EDGE, GONE, IN_THE_PAGE


@pytest.fixture(autouse=True)
def support(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


@pytest.mark.parametrize("words", ["keep scrolling and click", "don't keep scrolling", "继续滚动并点击", "keep scrolling?", "keep scrolling\nstop", "faster", "stop"])
def test_only_a_whole_start_request(words: str) -> None:
    assert match(words) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["win32", "darwin"])
@pytest.mark.parametrize("words,direction", [("keep scrolling", "down"), ("继续向上滚动", "up")])
async def test_stop_when_the_page_stays_still(monkeypatch: pytest.MonkeyPatch, system: str, words: str, direction: str) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser(tree=IN_THE_PAGE if system == "darwin" else None)
    said = Conversation(monkeypatch, system, Desktop(page))
    try:
        done = await said.say(words)
        assert done.type == "done" and not said.planner.queries
        assert not page.pressed and len(page.scrolled) >= 2
        assert all((way, at, window) == (direction, EDGE, 9) for way, at, _, window in page.scrolled)
        assert len(page.scrolled) <= 5
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("word", ["stop", "停止", "pause", "private_mode"])
async def test_stop_between_turns_sends_no_more_input(monkeypatch: pytest.MonkeyPatch, word: str) -> None:
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    try:
        await said.session.handle(Command("start", {"task": "t", "text": "keep scrolling down", "mode": "act"}))
        async with asyncio.timeout(2):
            while not page.scrolled and not said.planner.queries:
                await asyncio.sleep(0)
        assert len(page.scrolled) == 1
        if word in {"stop", "停止"}:
            await said.session.handle(Command("follow_up", {"task": "t", "text": word, "steer": True}))
        elif word == "private_mode":
            await said.session.handle(Command("private_mode", {"on": True}))
        else:
            await said.session.handle(Command("pause", {"task": "t"}))
            await said.session.handle(Command("resume", {"task": "t"}))
        await _wait_for(said.events, "done", "stopped", "failed")
        assert len(page.scrolled) == 1 and not said.planner.queries
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("slow", [2, 4], ids=["before the first turn", "between turns"])
async def test_a_window_that_is_named_late_does_not_end_the_scroll(monkeypatch: pytest.MonkeyPatch, slow: int) -> None:
    page, reads = Browser(), itertools.count(1)
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    read = said.session._instant_target

    def late() -> Target | None:
        if next(reads) == slow:
            time.sleep(SLOWEST_READ_SEEN_S)
        return read()

    said.session._instant_target = late
    try:
        await said.session.handle(Command("start", {"task": "t", "text": "keep scrolling down", "mode": "act"}))
        async with asyncio.timeout(6):
            while len(page.scrolled) < 4 and not said.planner.queries:
                await asyncio.sleep(0.01)
        assert next(reads) > slow and not said.planner.queries
        assert "done" not in [event.type for event in said.events]
    finally:
        await said.session.close()


@pytest.mark.asyncio
async def test_speed_controls_and_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    delays: list[float] = []
    now = [5.0]
    monkeypatch.setattr(scroll, "monotonic", lambda: now[0])

    async def record(wait: Awaitable[bool], timeout: float) -> None:
        delays.append(timeout)
        task = asyncio.ensure_future(wait)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise TimeoutError

    monkeypatch.setattr(scroll.asyncio, "wait_for", record)
    run = scroll.Scrolling()
    assert not run.steer("faster then close") and await run.again()
    for words in ("faster", "快点", "慢一点", "slower", "慢点", "快一点"):
        assert run.steer(words) and await run.again()
    assert delays == [0.6, 0.25, 0.25, 0.6, 1.2, 1.2, 0.6]
    now[0] = 34.99
    assert run.active()
    now[0] = 35
    assert not run.active() and not run.steer("faster") and not await run.again()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["stop scrolling", "停", "停止滚动"])
async def test_stopping_does_not_wait_for_the_next_turn(words: str) -> None:
    run = scroll.Scrolling()
    assert run.steer(words)
    assert not run.active() and not run.steer("faster")
    assert not await asyncio.wait_for(run.again(), 0.2)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_previews_show_the_limit_without_input(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    try:
        done = await said.say("keep scrolling", mode)
        assert not said.desktop.calls and not said.planner.queries
        assert "30" in done.fields["summary"]
    finally:
        await said.session.close()


@pytest.mark.asyncio
async def test_a_changed_target_ends_repetition_without_planning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page), instant_target=lambda: replace(CHROME, window=8) if page.scrolled else CHROME)
    try:
        done = await said.say("keep scrolling")
        assert done.type == "done" and not said.planner.queries
        assert len(page.scrolled) == 1
    finally:
        await said.session.close()


@pytest.mark.asyncio
async def test_no_second_attempt_at_the_middle_or_handoff_when_the_edge_stays_still(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Browser(moves_at=())
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    try:
        result = await said.say("继续向下滚动")
        assert result.fields["summary"].code == "done.notMoved"
        assert not said.planner.queries and len(page.scrolled) == 1
    finally:
        await said.session.close()


@pytest.mark.asyncio
async def test_steering_while_scrolling_with_one_shared_app(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page), scope=OneApp(CHROME.app))
    try:
        await said.session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        async with asyncio.timeout(2):
            while not page.scrolled and not said.planner.queries:
                await asyncio.sleep(0)
        await said.session.handle(Command("private_mode", {"on": False}))
        await said.session.handle(Command("follow_up", {"task": "t", "text": "faster and quit", "steer": True}))
        assert [event.fields["state"] for event in said.events if event.type == "steer"][-1] == "not_taken"
        for word in ("faster", "慢点", "stop"):
            await said.session.handle(Command("follow_up", {"task": "t", "text": word, "steer": True}))
            assert [event.fields["state"] for event in said.events if event.type == "steer"][-1] == "taken"
        await _wait_for(said.events, "done")
        assert len(page.scrolled) == 1 and not said.planner.queries
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["stop", "pause", "none"])
async def test_window_loss_during_first_read(monkeypatch: pytest.MonkeyPatch, interrupt: str) -> None:
    page = Browser()
    page.windows.clear()
    desktop = Desktop(page)
    started, release = asyncio.Event(), asyncio.Event()
    real = desktop.call

    async def delayed(title: str, code: str, **flags: str) -> object:
        started.set()
        await release.wait()
        return await real(title, code, **flags)

    monkeypatch.setattr(desktop, "call", AsyncMock(side_effect=delayed))
    said = Conversation(monkeypatch, "darwin", desktop)
    try:
        await said.session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        await asyncio.wait_for(started.wait(), 2)
        if interrupt == "stop":
            await said.session.handle(Command("follow_up", {"task": "t", "text": "stop", "steer": True}))
            assert (await _wait_for(said.events, "steer")).fields["state"] == "taken"
        if interrupt == "pause":
            for action in ("pause", "resume"):
                await said.session.handle(Command(action, {"task": "t"}))
        release.set()
        await _wait_for(said.events, "done", "failed")
        assert not page.scrolled and len(said.planner.queries) == int(interrupt == "none")
    finally:
        release.set()
        await said.session.close()


@pytest.mark.parametrize("words,mode,active", [("keep scrolling", "act", True), ("keep scrolling", "dry", False), ("scroll down", "act", False)])
def test_only_active_continuous_scroll_accepts_steering(words: str, mode: str, active: bool) -> None:
    step = build_step(match(words), target=CHROME, scope=EveryApp(), platform="darwin")
    assert step
    agent = InstantAgent(step, Desktop(Browser()), mode=mode)
    assert agent.scrolling is active
    agent.hold_changed("paused", VOICE_SOFT)
    assert agent.steer("faster") is active
    agent.hold_changed("resumed", "voice")
    assert agent.steer("slower") is active
    agent.hold_changed("paused", "user_input")
    assert not agent.steer("faster")


@pytest.mark.asyncio
async def test_window_loss_after_moving_never_retargets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser("", GONE)
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    try:
        done = await said.say("keep scrolling")
        assert done.type == "done" and len(page.scrolled) == 2
        assert not said.planner.queries
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("signal", ["faster", "慢点", "expired", "private", "stop"])
async def test_controls_during_lookup_and_dispatch(monkeypatch: pytest.MonkeyPatch, signal: str) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    saved = session._ready_for
    worker = session._driving.worker
    original = worker.running
    entered, release = asyncio.Event(), asyncio.Event()
    speed = signal in {"faster", "慢点"}

    async def delayed(step: InstantStep, current: Target | None) -> str | None:
        if speed and step.seen is not None and len(page.scrolled) == 1:
            entered.set()
            await release.wait()
        return await saved(step, current)

    async def blocked(start: Callable[[], Awaitable[object]]) -> object:
        if not speed and len(page.scrolled) == 1:
            entered.set()
            await release.wait()
        return await original(start)

    monkeypatch.setattr(session, "_ready_for", delayed)
    monkeypatch.setattr(worker, "running", blocked)
    try:
        await session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        await asyncio.wait_for(entered.wait(), 3)
        if signal == "private":
            await session.handle(Command("private_mode", {"on": True}))
        elif signal == "expired":
            monkeypatch.setattr(scroll, "monotonic", lambda: float("inf"))
        else:
            await session.handle(Command("follow_up", {"task": "t", "text": signal, "steer": True}))
            assert (await _wait_for(said.events, "steer")).fields["state"] == "taken"
        release.set()
        done = await _wait_for(said.events, "done", "stopped", "failed")
        assert not said.planner.queries
        assert done.fields["summary"].code == "done.keptDown"
        if speed:
            assert len(page.scrolled) > 1
        else:
            assert len(page.scrolled) == 1
    finally:
        release.set()
        await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("turns", [0, 1])
async def test_private_request_cancels_the_wheel_before_the_handler_runs(monkeypatch: pytest.MonkeyPatch, turns: int) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    worker = session._driving.worker
    original = worker.running
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked(start: Callable[[], Awaitable[object]]) -> object:
        if page.delivered and len(page.scrolled) == turns:
            entered.set()
            await release.wait()
        return await original(start)

    monkeypatch.setattr(worker, "running", blocked)
    try:
        await session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        await asyncio.wait_for(entered.wait(), 3)
        switch = Command("private_mode", {"on": True})
        session.arrived(switch)
        release.set()
        result = await _wait_for(said.events, "done", "stopped", "failed")
        assert not said.planner.queries and len(page.scrolled) == turns
        if turns:
            assert result.fields["summary"].code == "done.keptDown"
        else:
            assert result.fields["summary"].code == "done.interrupted"
        await session.handle(switch)
    finally:
        release.set()
        await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop", "pause"])
@pytest.mark.parametrize("missing", [False, True])
async def test_halt_during_the_first_target_lookup_cancels_the_scroll(
    monkeypatch: pytest.MonkeyPatch, kind: str, missing: bool
) -> None:
    page = Browser()
    if missing:
        page.windows.clear()
    said = Conversation(monkeypatch, "darwin", Desktop(page))
    session = said.session
    halt = Command(kind, {"task": "t"})
    lookup = session._instant_step

    async def delayed(command: Command) -> tuple[InstantStep, float, float] | None:
        result = await lookup(command)
        session.arrived(halt)
        return result

    monkeypatch.setattr(session, "_instant_step", delayed)
    try:
        await session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        assert not session._arbiter.free
        await session.handle(halt)
        if kind == "pause":
            await session.handle(Command("resume", {"task": "t"}))
        await _wait_for(said.events, "done", "stopped", "failed")
        assert not page.scrolled and not said.planner.queries
    finally:
        await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("difference,width,turns", [(3, 800, 4), (2, 250, 4), (1, 1000, 1), (3, 249, 1)])
async def test_subtle_motion_on_a_long_page(monkeypatch: pytest.MonkeyPatch, difference: int, width: int, turns: int) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()

    def frame() -> bytes:
        offset = min(3, len(page.scrolled))
        out = io.BytesIO()
        with Image.new("RGB", (1064, 638), "white") as image:
            image.paste((225 + offset * difference, 235, 250), (0, 150, width, 600))
            y = 470 + 14 * offset
            if width > 250:
                image.paste("gray", (990, y, 998, y + 44))
            image.save(out, "PNG")
        return out.getvalue()

    monkeypatch.setattr(page, "picture", frame)
    said = Conversation(monkeypatch, "win32", Desktop(page))
    try:
        done = await said.say("keep scrolling")
        assert done.type == "done" and not said.planner.queries
        assert len(page.scrolled) == turns
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["win32", "darwin"])
async def test_page_change_during_worker_start_cancels_the_next_turn(monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    current = CHROME
    said = Conversation(monkeypatch, system, Desktop(page), instant_target=lambda: current)
    worker = said.session._driving.worker
    original = worker.running

    async def delayed(start: Callable[[], Awaitable[object]]) -> object:
        nonlocal current
        if len(page.scrolled) == 1:
            current = replace(CHROME, title="Another page")
            page.windows[0].title = current.title
        return await original(start)

    monkeypatch.setattr(worker, "running", delayed)
    try:
        done = await said.say("keep scrolling")
        assert done.fields["summary"].code == "done.keptDown"
        assert len(page.scrolled) == 1 and not said.planner.queries
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("after", [0, 1])
async def test_continuous_scroll_never_brings_a_window_over_a_popup(monkeypatch: pytest.MonkeyPatch, after: int) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    said = Conversation(monkeypatch, "win32", Desktop(page), instant_target=lambda: replace(CHROME, small_window=99) if len(page.scrolled) >= after else CHROME)
    raised: list[int] = []

    class Show:
        def bring(self, window: int, wanted: Callable[[], bool]) -> bool:
            raised.append(window)
            return wanted()

    monkeypatch.setattr(said.session, "_show", Show())
    try:
        await said.say("keep scrolling")
        assert not raised and not said.planner.queries
        assert len(page.scrolled) == after
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [None, "window changed"])
async def test_worker_returns_or_uses_the_grant_once(reason: str | None) -> None:
    dispatch = AsyncMock(return_value="ok")
    checks: list[bool] = []

    def authorize(**kwargs: bool) -> str | None:
        checks.append(kwargs.get("cancelled", False))
        return None

    result = await limited(dispatch, CLICK, None, before_dispatch=WhenReady(AsyncMock(return_value=reason), authorize))
    if reason:
        assert isinstance(result, Cut) and not result.started and checks == [True]
        dispatch.assert_not_called()
    else:
        assert result == "ok" and checks == [False]
        dispatch.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [True, False])
async def test_a_withdrawn_scroll_or_an_explicit_cancellation_gives_back_control(cancelled: bool) -> None:
    authorize, _, _ = authorizer_for()
    assert await authorize("Click Next", CLICK) is None
    authorize.dispatch_allowed = lambda: cancelled
    assert authorize.before_dispatch(cancelled=cancelled) == INTERRUPTED


@pytest.mark.asyncio
@pytest.mark.parametrize("system,words", [("win32", "faster"), ("darwin", "慢点")])
@pytest.mark.parametrize("change", ["resume", "target", "stop", "early_release", "button", "voice"])
async def test_speed_request_overlapping_a_recheck(monkeypatch: pytest.MonkeyPatch, system: str, words: str, change: str) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser()
    current = CHROME
    said = Conversation(monkeypatch, system, Desktop(page), instant_target=lambda: current)
    session = said.session
    saved = session._ready_for
    entered, finish, checked = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def delayed(step: InstantStep, target: Target | None) -> str | None:
        if len(page.scrolled) == 1 and not entered.is_set():
            entered.set()
            await finish.wait()
            checked.set()
        return await saved(step, target)

    monkeypatch.setattr(session, "_ready_for", delayed)
    try:
        await session.handle(Command("start", {"task": "t", "text": "keep scrolling", "mode": "act"}))
        await asyncio.wait_for(entered.wait(), 2)
        hands = session._voice_hands()
        assert hands.soft_hold()
        steer = asyncio.create_task(hands.steer(words))
        await _wait_for(said.events, "voice_steer")
        await session.handle(Command("follow_up", {"task": "t", "text": words, "steer": True}))
        assert await steer
        if change == "early_release":
            current = replace(CHROME, title="Another page")
            assert hands.release_soft_hold()
        finish.set()
        await asyncio.wait_for(checked.wait(), 2)
        assert len(page.scrolled) == 1
        if change == "target":
            current = replace(CHROME, title="Another page")
        if change == "stop":
            await session.handle(Command("follow_up", {"task": "t", "text": "stop", "steer": True}))
        elif change == "button":
            await session.handle(Command("resume", {"task": "t"}))
        elif change == "voice":
            assert hands.resume()
        elif change != "early_release":
            assert hands.release_soft_hold()
        await _wait_for(said.events, "done")
        assert (len(page.scrolled) > 1) == (change in {"resume", "button", "voice"}) and not said.planner.queries
    finally:
        finish.set()
        await session.close()


@pytest.mark.asyncio
async def test_speaking_cannot_extend_the_scroll_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scroll, "monotonic", lambda: 10.0)
    active = scroll.Scrolling()
    active.speaking(True)
    monkeypatch.setattr(scroll, "monotonic", lambda: 39.99)
    async with asyncio.timeout(0.25):
        assert not await active.ready_to_scroll()
    assert not active.active()


@pytest.mark.asyncio
async def test_two_voice_interruptions_must_both_finish_before_rechecking(monkeypatch: pytest.MonkeyPatch) -> None:
    active = scroll.Scrolling()
    active.speaking(True)
    waiting = asyncio.Event()
    wait = active._quiet.wait

    async def observed() -> bool:
        waiting.set()
        return await wait()

    monkeypatch.setattr(active._quiet, "wait", observed)
    ready = asyncio.create_task(active.ready_to_scroll())
    try:
        await asyncio.wait_for(waiting.wait(), 1)
        waiting.clear()
        active.speaking(False)
        active.speaking(True)
        second_wait = asyncio.create_task(waiting.wait())
        done, _ = await asyncio.wait((second_wait, ready), timeout=1, return_when=asyncio.FIRST_COMPLETED)
        second_wait.cancel()
        assert done == {second_wait}
        active.speaking(False)
        assert await asyncio.wait_for(ready, 1)
    finally:
        active.stop()
        await ready


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["win32", "darwin"])
@pytest.mark.parametrize("change", ["late", "still", "lost", "different"])
async def test_confirm_motion_before_another_turn(monkeypatch: pytest.MonkeyPatch, system: str, change: str) -> None:
    monkeypatch.setattr(scroll, "INTERVALS", (0.001, 0.002, 0.003))
    page = Browser(moves_at=())
    frame = page.picture
    pictures: list[int] = []

    def delayed() -> bytes:
        pictures.append(len(page.scrolled))
        if len(pictures) == 2:
            if change == "lost":
                page.windows.clear()
            if change == "different":
                page.windows[0].app_id = 7
        if len(pictures) == 3 and change != "still":
            page.at = 1
        return frame()

    monkeypatch.setattr(page, "picture", delayed)
    said = Conversation(monkeypatch, system, Desktop(page))
    try:
        done = await said.say("keep scrolling")
        assert done.type == "done" and not said.planner.queries
        assert len(page.scrolled) == (2 if change == "late" else 1)
        if change == "late":
            assert pictures == [0, 1, 1, 2, 2]
        if change == "still":
            assert pictures == [0, 1, 1]
    finally:
        await said.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["badge", "replacement", "stop"])
async def test_verification_after_a_turn_cannot_restart_it(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    page = Browser(moves_at=())
    original = page.windows[0]
    extra = SimpleNamespace(app_id=5, window_ref=42, title="Sharing", app_is_foreground=True)

    def target() -> Target:
        if not page.scrolled:
            return CHROME
        if change == "stop":
            said.session._instant_agent.steer("stop")
            return CHROME
        if change == "replacement":
            original.window_ref = 17
        page.windows = [extra, original]
        return replace(CHROME, mac_rows=(False, True))

    said = Conversation(monkeypatch, "darwin", Desktop(page), instant_target=target)
    try:
        done = await said.say("keep scrolling")
        assert len(page.scrolled) == 1 and not said.planner.queries
        assert done.fields["summary"].code == "done.notMoved"
    finally:
        await said.session.close()
