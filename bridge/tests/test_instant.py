"""Acceptance & unit tests for the zero-model Instant fast path (#417 first PR)."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any, Mapping

import pytest

from openskydive_bridge import code_loop, instant
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import takes_over_input
from openskydive_bridge.instant import Target, is_browser, match, plan, target_matches
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session


class FakeDesktop:
    """Fake Desktop recording every dispatch without touching the real OS."""

    def __init__(
        self,
        *,
        is_error: bool = False,
        error_text: str = "driver failed",
        call_delay: float = 0.0,
        cold_connect_delay: float = 0.0,
    ):
        self.calls: list[tuple[str, str]] = []
        self.resets: int = 0
        self.turns: int = 0
        self._connected = False
        self._is_error = is_error
        self._error_text = error_text
        self._call_delay = call_delay
        self._cold_connect_delay = cold_connect_delay

    @asynccontextmanager
    async def turn(self):
        self.turns += 1
        if not self._connected:
            if self._cold_connect_delay:
                await asyncio.sleep(self._cold_connect_delay)
            self._connected = True
        yield

    async def call(self, title: str, code: str) -> Mapping[str, Any]:
        self.calls.append((title, code))
        if self._call_delay:
            await asyncio.sleep(self._call_delay)
        if self._is_error:
            return {"content": [{"type": "text", "text": self._error_text}], "isError": True}
        return {"content": [{"type": "text", "text": "ok"}], "isError": False}

    async def reset(self) -> None:
        self.resets += 1

    async def close(self) -> None:
        pass


class FailIfCalledPlanner:
    """Planner stub that fails the test immediately if called on an instant match."""

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, query: str, conversation_id: str, on_event, authorize) -> str:
        self.calls += 1
        pytest.fail(f"Planner must not be called on an instant match, got query: {query!r}")

    async def close(self) -> None:
        pass


class RecordingPlanner:
    """Planner stub for verifying pre-commit fallbacks."""

    def __init__(self, *, support_early: bool = False) -> None:
        self.queries: list[str] = []
        if support_early:
            self.expect_more = lambda words: None

    async def run(self, query: str, conversation_id: str, on_event, authorize) -> str:
        self.queries.append(query)
        return "Planner handled it."

    async def close(self) -> None:
        pass


async def _wait_for(events: list[Event], *kinds: str, timeout: float = 2.0) -> Event:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for ev in events:
            if ev.type in kinds:
                return ev
        await asyncio.sleep(0.005)
    raise AssertionError(f"Timed out waiting for {kinds!r}; got {[e.type for e in events]}")


def _auto_ack_keys(session: Session, events: list[Event]):
    def on_event(ev: Event) -> None:
        events.append(ev)
        if ev.type == "keys" and ev.fields.get("active") is True:
            asyncio.create_task(session.handle(Command("keys_ready", {"task": ev.fields["task"]})))

    return on_event


# ---- 1. Pure grammar, scope & target-binding checks ----------------------------------------------


def test_enabled_switch():
    assert instant.enabled({}) is True
    assert instant.enabled({"OPENSKYDIVE_INSTANT": "1"}) is True
    assert instant.enabled({"OPENSKYDIVE_INSTANT": "0"}) is False
    assert instant.enabled({"OPENSKYDIVE_INSTANT": " 0 "}) is False


@pytest.mark.parametrize("app,expected", [
    ("Safari", True),
    ("Google Chrome", True),
    ("Google Chrome Canary", True),
    ("chrome.exe", True),
    ("Microsoft Edge Beta", True),
    ("Firefox Developer Edition", True),
    ("Arc", True),
    ("Safari浏览器", True),
    ("Xcode", False),
    ("Mail", False),
    ("Notes", False),
    ("Terminal", False),
    ("", False),
    (None, False),
])
def test_browser_allowlist(app, expected):
    assert is_browser(app) is expected


@pytest.mark.parametrize("text,expected_action", [
    ("next tab", "next_tab"),
    ("previous tab", "prev_tab"),
    ("prev tab", "prev_tab"),
    ("switch to next tab", "next_tab"),
    ("switch to the previous tab", "prev_tab"),
    ("go to next tab", "next_tab"),
    ("please next tab", "next_tab"),
    ("下一个标签页", "next_tab"),
    ("上一个标签", "prev_tab"),
    ("切到下一个标签页", "next_tab"),
    ("帮我切换到上一个标签页", "prev_tab"),
    ("zoom in", "zoom_in"),
    ("zoom out", "zoom_out"),
    ("reset zoom", "zoom_reset"),
    ("zoom reset", "zoom_reset"),
    ("放大", "zoom_in"),
    ("放大页面", "zoom_in"),
    ("缩小视图", "zoom_out"),
    ("恢复默认大小", "zoom_reset"),
    ("重置缩放", "zoom_reset"),
])
def test_first_pr_tab_and_zoom_matches(text, expected_action):
    got = match(text)
    assert got is not None
    assert got.action == expected_action


@pytest.mark.parametrize("text", [
    # Deferred commands (must stay on planner in first PR)
    "下一页",
    "上一页",
    "page down",
    "page up",
    "scroll down",
    "scroll up",
    "往下滚",
    "again",
    "a little more",
    "reload",
    "刷新",
    "刷新页面",
    "go back",
    "后退",
    "go forward",
    "前进",
    "new tab",
    "新建标签页",
    "find",
    "页内查找",
    "undo",
    "撤销",
    # Negations & questions
    "don't zoom in",
    "do not switch to next tab",
    "never zoom out",
    "zoom in?",
    "请不要放大",
    "别切到下一个标签页",
    "放大一下吗",
    "怎么缩小",
    # Compound / multi-step tasks
    "next tab and reload",
    "zoom in then take a screenshot",
    "switch to next tab and click Submit",
    "下一个标签页然后刷新",
    "放大页面，然后点击登录",
    # Invalid / malformed
    "next tab\nzoom in",
    "x" * 100,
    "",
    "   ",
])
def test_deferred_and_guarded_requests_return_none(text):
    assert match(text) is None


def test_build_step_uses_directed_app_input_only_and_checks_platform_and_target():
    chrome_win = Target("Google Chrome", window=101, driver_window=0)
    mac_step = plan("zoom in", target=chrome_win, scope=EveryApp(), platform="darwin")
    assert mac_step is not None
    assert mac_step.code == 'computer.app("Google Chrome").press_key("cmd+=", window=0)'
    assert not takes_over_input(mac_step.code)

    win_step = plan("zoom out", target=Target("Microsoft Edge", window=42), scope=EveryApp(), platform="win32")
    assert win_step is not None
    assert win_step.code == 'computer.app("Microsoft Edge").press_key("ctrl+-")'
    assert not takes_over_input(win_step.code)

    lin_step = plan("next tab", target=Target("Firefox", window=999), scope=EveryApp(), platform="linux")
    assert lin_step is not None
    assert lin_step.code == 'computer.app("Firefox").press_key("ctrl+tab")'

    # Missing target or missing window id -> NEVER emits global computer.press_key, falls back to planner
    assert plan("next tab", target=None, scope=EveryApp(), platform="darwin") is None
    assert plan("next tab", target=Target("Safari", window=""), scope=EveryApp(), platform="darwin") is None
    # Non-browser target -> falls back
    assert plan("zoom in", target=Target("Xcode", window=7), scope=EveryApp(), platform="darwin") is None
    # Unverified platform -> falls back
    assert plan("next tab", target=Target("Safari", window=7), scope=EveryApp(), platform="freebsd") is None


def test_private_mode_scope_and_target_matches():
    safari_w1 = Target("Safari", window=101)
    safari_w2 = Target("Safari", window=202)
    notes_w1 = Target("Notes", window=303)

    # Private mode sharing Notes refuses Safari target
    assert plan("next tab", target=safari_w1, scope=OneApp("Notes"), platform="darwin") is None
    # Private mode sharing Safari accepts Safari target and rejects same-browser window switch
    step = plan("next tab", target=safari_w1, scope=OneApp("Safari"), platform="darwin")
    assert step is not None
    assert step.code == 'computer.app("Safari").press_key("ctrl+tab")'
    assert target_matches(step.target, safari_w1, OneApp("Safari")) is None
    assert target_matches(step.target, safari_w2, OneApp("Safari")) is not None
    assert target_matches(step.target, notes_w1, OneApp("Safari")) is not None
    assert target_matches(step.target, None, OneApp("Safari")) is not None


# ---- 2. Session acceptance tests -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_acceptance_instant_success_dispatches_once_with_zero_planner_calls():
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    current = Target("Google Chrome", window=101, driver_window=0)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        task_model=("openrouter/qwen4", False),
        instant=True,
        instant_target=lambda: current,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t1", "text": "切换到下一个标签页", "mode": "act"}))
    done = await _wait_for(events, "done")

    assert planner.calls == 0
    assert not any(e.type == "task_model" for e in events)
    assert len(desktop.calls) == 1
    assert desktop.calls[0][1] == 'computer.app("Google Chrome").press_key("ctrl+tab", window=0)'
    assert done.fields["summary"] == "已切换到下一个标签页。"
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_same_browser_window_switch_during_confirmation_aborts_dispatch():
    """Switching from Chrome window 101 to Chrome window 202 while confirming must stop with 0 dispatches."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    active = [Target("Google Chrome", window=101)]

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        confirm_all=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: active[0],
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-switch", "text": "zoom in", "mode": "act"}))
    confirm_ev = await _wait_for(events, "confirm")

    # User switches to another window of the SAME browser before clicking Allow
    active[0] = Target("Google Chrome", window=202)
    await session.handle(Command("answer", {"id": confirm_ev.fields["id"], "allow": True}))
    done = await _wait_for(events, "done")

    assert desktop.calls == []
    assert planner.calls == 0
    assert "target window changed" in done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_stale_target_before_dispatch_does_not_dispatch():
    """Even without confirmation, if the target becomes stale between bind and dispatch, stop cleanly."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    reads = [Target("Safari", window=11), Target("Safari", window=22)]

    def read_target() -> Target | None:
        return reads.pop(0) if len(reads) > 1 else reads[0]

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=read_target,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-stale", "text": "next tab", "mode": "act"}))
    done = await _wait_for(events, "done")

    assert desktop.calls == []
    assert planner.calls == 0
    assert "target window changed" in done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_refusal_dry_run_and_guide_dispatch_nothing():
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    target = Target("Safari", window=55)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        confirm_all=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )

    # Dry run -> 0 dispatches, 0 planner calls
    events: list[Event] = []
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t-dry", "text": "zoom in", "mode": "dry"}))
    done = await _wait_for(events, "done")
    assert desktop.calls == []
    assert planner.calls == 0
    assert any(e.type == "step" for e in events)
    assert "Dry run" in done.fields["summary"]

    # Guide -> 0 dispatches, 0 planner calls
    events.clear()
    await session.handle(Command("start", {"task": "t-guide", "text": "zoom out", "mode": "guide"}))
    await _wait_for(events, "done")
    assert desktop.calls == []
    assert planner.calls == 0

    # Act with confirm_all + user Skip -> 0 dispatches, 0 planner calls
    events.clear()
    await session.handle(Command("start", {"task": "t-skip", "text": "next tab", "mode": "act"}))
    confirm_ev = await _wait_for(events, "confirm")
    await session.handle(Command("answer", {"id": confirm_ev.fields["id"], "allow": False}))
    skip_done = await _wait_for(events, "done")
    assert desktop.calls == []
    assert planner.calls == 0
    assert "Skipped" in skip_done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_timeout_after_input_reports_uncertainty_and_never_retries_planner(monkeypatch):
    """A timeout after input dispatch must report uncertain outcome, reset worker, and never call planner."""
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
    events: list[Event] = []
    desktop = FakeDesktop(call_delay=2.0)
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=88)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-timeout", "text": "next tab", "mode": "act"}))
    failed = await _wait_for(events, "failed")

    assert len(desktop.calls) == 1
    assert desktop.resets >= 1
    assert planner.calls == 0
    assert not any(e.type == "done" for e in events)
    assert "reason" in failed.fields
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_follow_up_early_and_untargeted_fall_back_to_planner():
    """Follow-ups, early partial speech, and missing/non-browser targets must stay on the planner path."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner(support_early=True)
    current: list[Target | None] = [Target("Google Chrome", window=101)]

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: current[0],
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    # 1. Start a normal task, then follow_up with "next tab" -> follow_up must go to planner!
    await session.handle(Command("start", {"task": "t1", "text": "open docs", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 1
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 2
    assert desktop.calls == []

    # 2. early=True partial speech -> must go to planner!
    events.clear()
    await session.handle(Command("start", {"task": "t2", "text": "next tab", "mode": "act", "early": True}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 3
    assert desktop.calls == []

    # 3. Unresolvable target (None) -> must fall back to planner (never global computer.press_key)
    current[0] = None
    events.clear()
    await session.handle(Command("start", {"task": "t3", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 4
    assert desktop.calls == []

    # 4. Non-browser target -> must fall back to planner
    current[0] = Target("Xcode", window=7)
    events.clear()
    await session.handle(Command("start", {"task": "t4", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 5
    assert desktop.calls == []

    # 5. Deferred command ("下一页") -> must fall back to planner
    current[0] = Target("Google Chrome", window=101)
    events.clear()
    await session.handle(Command("start", {"task": "t5", "text": "下一页", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 6
    assert desktop.calls == []
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_cold_and_warm_latency_separately():
    """Measure cold (lazy desktop connect) and warm instant runs separately, with 0 planner calls."""
    desktop = FakeDesktop(cold_connect_delay=0.03)
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=501)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )

    # Cold run (first lazy connection)
    cold_events: list[Event] = []
    session._emit = session._to_the_app(_auto_ack_keys(session, cold_events))
    t0 = time.perf_counter()
    await session.handle(Command("start", {"task": "cold-0", "text": "next tab", "mode": "act"}))
    await _wait_for(cold_events, "done")
    cold_ms = (time.perf_counter() - t0) * 1000.0

    # Warm runs (20 runs after desktop connection is up)
    warm_ms: list[float] = []
    for i in range(20):
        ev_list: list[Event] = []
        session._emit = session._to_the_app(_auto_ack_keys(session, ev_list))
        t1 = time.perf_counter()
        await session.handle(Command("start", {"task": f"warm-{i}", "text": "zoom in", "mode": "act"}))
        await _wait_for(ev_list, "done")
        warm_ms.append((time.perf_counter() - t1) * 1000.0)

    warm_ms.sort()
    warm_p50 = warm_ms[len(warm_ms) // 2]
    assert planner.calls == 0
    assert len(desktop.calls) == 21
    assert cold_ms >= 25.0  # reflects cold lazy connect
    assert warm_p50 < 20.0
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_private_mode_toggle_during_confirmation_aborts_dispatch():
    """Turning on Private mode while confirming an instant step must abort before dispatch."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=777)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        confirm_all=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-priv", "text": "zoom in", "mode": "act"}))
    confirm_ev = await _wait_for(events, "confirm")
    await session.handle(Command("private_mode", {"on": True}))
    await session.handle(Command("answer", {"id": confirm_ev.fields["id"], "allow": True}))
    done = await _wait_for(events, "done")

    assert desktop.calls == []
    assert planner.calls == 0
    assert "Private mode" in done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_stop_mid_dispatch_resets_worker_and_closes_cleanly():
    """Cancelling an in-flight instant dispatch via Esc Esc / stop resets the worker and never retries planner."""
    events: list[Event] = []
    desktop = FakeDesktop(call_delay=5.0)
    planner = FailIfCalledPlanner()
    target = Target("Safari", window=888)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-stop", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "step")
    await session.handle(Command("stop", {}))
    await _wait_for(events, "stopped")
    await session.close()

    assert len(desktop.calls) == 1
    assert desktop.resets >= 1
    assert planner.calls == 0


def test_mac_target_reader_handles_own_bar_and_active_app(monkeypatch):
    """macOS reader resolves the underlying browser window when openSkydive's bar has focus, and fails closed otherwise."""
    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("own", None))
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: ("Google Chrome", 4242) if pid is None else None)
    reader = instant._mac_target_reader(None)
    assert reader() == Target(app="Google Chrome", window=4242)

    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("app", 9001))
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: ("Safari", 5151) if pid == 9001 else None)
    assert reader() == Target(app="Safari", window=5151)

    # Active app with no layer-0 window -> fails closed (None)
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: None)
    assert reader() is None

    # Unknown front state -> fails closed (None)
    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("unknown", None))
    assert reader() is None


@pytest.mark.asyncio
async def test_acceptance_app_switch_during_confirmation_never_raises_old_browser_and_releases_keys():
    """Switching to another app during confirmation must NOT trigger Authorizer._show_app to yank Chrome back,
    must abort with 0 dispatches, and must release held Esc keys cleanly."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    chrome = Target("Google Chrome", window=101)
    safari = Target("Safari", window=303)
    active = [chrome]
    show_calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_show(name: str, titles: tuple[str, ...] = ()) -> bool:
        show_calls.append((name, titles))
        # If Authorizer called show, it would bring Chrome back to front and hide the user's app switch!
        active[0] = chrome
        return True

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        confirm_all=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        show=fake_show,
        instant=True,
        instant_target=lambda: active[0],
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-app-switch", "text": "zoom in", "mode": "act"}))
    confirm_ev = await _wait_for(events, "confirm")

    # User switches to Safari before clicking Allow
    active[0] = safari
    await session.handle(Command("answer", {"id": confirm_ev.fields["id"], "allow": True}))
    done = await _wait_for(events, "done")

    assert show_calls == []
    assert desktop.calls == []
    assert planner.calls == 0
    assert "target window changed" in done.fields["summary"]
    # Esc key hold acquired in Authorizer._make_way must be released when before_dispatch rejects
    key_states = [e.fields.get("active") for e in events if e.type == "keys"]
    assert key_states == [True, False]
    await session.close()


@pytest.mark.asyncio
async def test_before_dispatch_accepts_cancelled_kwarg_when_cut_before_start():
    """driver.run_step's before_dispatch wrapper must accept cancelled=True from code_loop.limited."""
    from openskydive_bridge.code_loop import Worker
    from openskydive_bridge.driver import run_step

    desktop = FakeDesktop()
    worker = Worker()
    cancelled_calls: list[bool] = []

    class CutBeforeStartAuth:
        async def __call__(self, title: str, code: str, *, risky: bool = False):
            return None

        def before_dispatch(self, *, cancelled: bool = False) -> str | None:
            cancelled_calls.append(cancelled)
            return "Not run: interrupted." if cancelled else None

        async def held(self) -> str:
            return "pause"

    # Block worker with a pending reset so limited() cuts with started=False and calls before_dispatch(cancelled=True)
    gate = asyncio.Event()

    async def slow_reset():
        await gate.wait()

    worker.set_reset(slow_reset)
    worker.clear_soon()
    await asyncio.sleep(0)

    async def release():
        await asyncio.sleep(0.02)
        gate.set()

    releaser = asyncio.create_task(release())
    execution = await run_step(
        desktop,
        worker,
        "Switch to next tab",
        'computer.app("Google Chrome").press_key("ctrl+tab")',
        lambda kind, data: None,
        CutBeforeStartAuth(),
        recheck_target=lambda: None,
    )
    await releaser
    assert execution.outcome == "not_run"
    assert desktop.calls == []
    assert cancelled_calls == [True]
