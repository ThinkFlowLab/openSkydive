"""Acceptance, driver-contract & unit tests for the zero-model Instant fast path (#417 / #508)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import time
import weakref
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from typing import Any, Mapping
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import code_check, code_loop, instant, session as session_mod
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import (
    ABORT_PREFIX,
    MARKER_SENT,
    MARKER_VERIFIED,
    Target,
    is_browser,
    match,
    plan,
    target_matches,
)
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
        reply_text: str = MARKER_SENT,
        call_delay: float = 0.0,
        cold_connect_delay: float = 0.0,
    ):
        self.calls: list[tuple[str, str]] = []
        self.resets: int = 0
        self.turns: int = 0
        self.connects: int = 0
        self._connected = False
        self._is_error = is_error
        self._error_text = error_text
        self._reply_text = reply_text
        self._call_delay = call_delay
        self._cold_connect_delay = cold_connect_delay

    @asynccontextmanager
    async def turn(self):
        self.turns += 1
        if not self._connected:
            if self._cold_connect_delay:
                await asyncio.sleep(self._cold_connect_delay)
            self._connected = True
            self.connects += 1
        yield

    async def call(self, title: str, code: str) -> Mapping[str, Any]:
        self.calls.append((title, code))
        if self._call_delay:
            await asyncio.sleep(self._call_delay)
        if self._is_error:
            return {"content": [{"type": "text", "text": self._error_text}], "isError": True}
        return {"content": [{"type": "text", "text": self._reply_text}], "isError": False}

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

    def __init__(self) -> None:
        self.queries: list[str] = []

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


@pytest.fixture(autouse=True)
def _verified_session_platform(monkeypatch):
    """Session acceptance tests exercise verified platforms even when pytest runs on Linux CI."""
    if session_mod.PLATFORM not in instant.VERIFIED_PLATFORMS:
        monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


# ---- 1. Pure grammar, browser allowlist, scope & target-binding checks ---------------------------


def test_enabled_switch():
    assert instant.enabled({}) is True
    assert instant.enabled({"OPENSKYDIVE_INSTANT": "1"}) is True
    assert instant.enabled({"OPENSKYDIVE_INSTANT": "0"}) is False
    assert instant.enabled({"OPENSKYDIVE_INSTANT": " 0 "}) is False


@pytest.mark.parametrize("app,expected", [
    ("Safari", True),
    ("Safari Technology Preview", True),
    ("Google Chrome", True),
    ("Google Chrome Beta", True),
    ("Google Chrome Canary", True),
    ("Google Chrome Dev", True),
    ("chrome.exe", True),
    ("Microsoft Edge", True),
    ("Microsoft Edge Beta", True),
    ("Microsoft Edge Canary", True),
    ("Firefox", True),
    ("Firefox Developer Edition", True),
    ("Firefox Nightly", True),
    ("Brave Browser", True),
    ("Arc", True),
    ("Safari浏览器", True),
    # Helper/companion processes and unrelated apps must be rejected
    ("Safari Helper", False),
    ("Safari Web Content", False),
    ("Google Chrome Helper", False),
    ("Google Chrome Helper (Renderer)", False),
    ("Firefox Notes", False),
    ("Microsoft Edge WebView2", False),
    ("Chrome Remote Desktop", False),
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


def test_build_step_uses_directed_driver_window_binding_and_checks_platform_and_target():
    chrome_win = Target("Google Chrome", window=101, title="Docs - Google Chrome")
    mac_step = plan("zoom in", target=chrome_win, scope=EveryApp(), platform="darwin")
    assert mac_step is not None
    assert 'computer.list_windows(app_name="Google Chrome")' in mac_step.code
    assert 'press_key("cmd+=", window=row.window_ref)' in mac_step.code
    assert not takes_over_input(mac_step.code)
    assert not keys_to_front(mac_step.code)
    assert code_check.check(mac_step.code) is None

    win_step = plan("zoom out", target=Target("Microsoft Edge", window=42, title="Home"), scope=EveryApp(), platform="win32")
    assert win_step is not None
    assert 'computer.list_windows(app_name="Microsoft Edge")' in win_step.code
    assert 'press_key("ctrl+-", window=row.window_ref)' in win_step.code
    assert not takes_over_input(win_step.code)
    assert not keys_to_front(win_step.code)
    assert code_check.check(win_step.code) is None

    # Unverified platforms (including Linux where list_windows is unsupported) fall back to planner
    assert plan("next tab", target=Target("Firefox", window=999), scope=EveryApp(), platform="linux") is None
    assert plan("next tab", target=Target("Safari", window=7), scope=EveryApp(), platform="freebsd") is None
    # Missing target or missing window id -> NEVER emits global computer.press_key, falls back to planner
    assert plan("next tab", target=None, scope=EveryApp(), platform="darwin") is None
    assert plan("next tab", target=Target("Safari", window=""), scope=EveryApp(), platform="darwin") is None
    # Non-browser or helper process -> falls back
    assert plan("zoom in", target=Target("Xcode", window=7), scope=EveryApp(), platform="darwin") is None
    assert plan("zoom in", target=Target("Google Chrome Helper", window=8), scope=EveryApp(), platform="darwin") is None


def test_private_mode_scope_and_target_matches():
    safari_w1 = Target("Safari", window=101, title="Apple")
    safari_w2 = Target("Safari", window=202, title="News")
    notes_w1 = Target("Notes", window=303)

    # Private mode sharing Notes refuses Safari target
    assert plan("next tab", target=safari_w1, scope=OneApp("Notes"), platform="darwin") is None
    # Private mode sharing Safari uses computer.app("Safari") only (no list_windows) and establishes context via read
    step = plan("next tab", target=safari_w1, scope=OneApp("Safari"), platform="darwin")
    assert step is not None
    assert "list_windows" not in step.code
    assert 'app = computer.app("Safari")' in step.code
    assert 'app.read(view="tree")' in step.code
    assert 'app.press_key("ctrl+tab")' in step.code
    assert OneApp("Safari").refusal(step.code) is None
    assert code_check.check(step.code) is None

    assert target_matches(step.target, safari_w1, OneApp("Safari")) is None
    assert target_matches(step.target, safari_w2, OneApp("Safari")) is not None
    assert target_matches(step.target, notes_w1, OneApp("Safari")) is not None
    assert target_matches(step.target, None, OneApp("Safari")) is not None


# ---- 2. Real pinned computer-use driver pipeline tests (macOS + Windows fresh workers) -----------


def _run_on_real_driver_pipeline(
    *,
    platform_name: str,
    app_name: str,
    code: str,
    window_titles: list[tuple[str, str]],
    after_titles: list[tuple[str, str]] | None = None,
    stop_reasons: list[str] | None = None,
) -> tuple[list[tuple[str, dict[str, Any]]], str]:
    """Execute generated Instant code against the pinned computer-use AgentInterfacePipeline on a fresh worker."""
    computer_mod = pytest.importorskip("computer_use.client.computer")
    factory_mod = pytest.importorskip("computer_use.client.factory")
    contracts_mod = pytest.importorskip("computer_use.native.contracts")
    lifecycle_mod = pytest.importorskip("computer_use.native.lifecycle")

    class DirectExecutor:
        def call(self, fn):
            res = fn()
            return asyncio.run(res) if asyncio.iscoroutine(res) else res

        run = call

    def make_surface(key: str, title: str) -> dict[str, Any]:
        return {
            "window": key,
            "instance": "inst:" + key,
            "surface": "surf:" + key,
            "node": "node:" + key,
            "title": title,
            "kind": "window",
            "nativeWindow": True,
            "accessibility": True,
            "modal": False,
            "parent": None,
            "parentState": "none",
        }

    writes: list[tuple[str, dict[str, Any]]] = []
    current_titles = list(window_titles)

    async def directory(token, target, query, timeout_ms=None, **kw):
        kind = query["kind"]
        surfaces = [make_surface(k, t) for k, t in current_titles]
        if kind == "windowCatalogue":
            return {
                "kind": "windowCatalogue",
                "session": "s1",
                "platform": platform_name,
                "appName": app_name,
                "observed": {"id": "o1", "startedAt": 1, "completedAt": 2},
                "stopReasons": list(stop_reasons or ()),
                "windows": [
                    {"selector": "app:browser", "window": s, "appIsForeground": True}
                    for s in surfaces
                ],
            }
        if kind == "surfaces":
            return {
                "kind": "surfaces",
                "session": "s1",
                "application": "app:browser",
                "platform": platform_name,
                "observed": {"id": "o2", "startedAt": 3, "completedAt": 4},
                "surfaces": surfaces,
                "focusedWindow": surfaces[0]["window"] if surfaces else None,
                "stopReasons": list(stop_reasons or ()),
                "rootDiscoveryComplete": not stop_reasons,
                "endedWindows": [],
                "provider": {"status": "notRequested", "attribute": None, "writeStatus": None},
            }
        raise AssertionError(f"Unexpected directory query: {query}")

    conn = SimpleNamespace(
        session="s1",
        session_identity=(1, "s1"),
        platform=platform_name,
        capabilities=("nativeWindowCatalogue",),
        retain_session=lambda _: nullcontext(),
        canonical=lambda t: t or contracts_mod.Binding("s1", None, None, None),
        close=lambda: None,
    )
    port = SimpleNamespace(
        connection=conn,
        connect=AsyncMock(return_value=conn),
        begin_read=AsyncMock(return_value=SimpleNamespace(token="tok1", target=None, app_change_baseline=None)),
        finish=AsyncMock(return_value=contracts_mod.Cleanup.COMPLETE),
        directory=AsyncMock(side_effect=directory),
        platform=platform_name,
    )
    port.calls = lifecycle_mod.CallLifecycle(port)
    controller = factory_mod.session_controller(port)
    controller._executor = DirectExecutor()

    async def fake_write(action, control):
        writes.append((action.target.root_window, dict(action.intent.parameters)))
        if after_titles is not None:
            current_titles[:] = list(after_titles)
        return SimpleNamespace(status="dispatched", observation=None, window_lifecycle="observed", choices=())

    controller.interfaces.write.arun = AsyncMock(side_effect=fake_write)

    computer = computer_mod.Computer.__new__(computer_mod.Computer)
    computer._allow_global_input = True
    computer._app_provider = None
    computer._executor = controller._executor
    computer._controller = controller
    computer._apps = weakref.WeakValueDictionary()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(code, {"computer": computer})  # noqa: S102 - executing our own generated code under test
    return writes, buf.getvalue()


@pytest.mark.parametrize("platform_key,driver_platform,text,expected_key", [
    ("darwin", "macos", "next tab", "ctrl+Tab"),
    ("darwin", "macos", "previous tab", "ctrl+shift+Tab"),
    ("darwin", "macos", "zoom in", "super+="),
    ("darwin", "macos", "zoom out", "super+-"),
    ("darwin", "macos", "reset zoom", "super+0"),
    ("win32", "windows", "next tab", "ctrl+Tab"),
    ("win32", "windows", "previous tab", "ctrl+shift+Tab"),
    ("win32", "windows", "zoom in", "ctrl+="),
    ("win32", "windows", "zoom out", "ctrl+-"),
    ("win32", "windows", "reset zoom", "ctrl+0"),
])
def test_real_driver_pipeline_accepts_all_10_fresh_worker_chords_on_targeted_window(
    platform_key, driver_platform, text, expected_key
):
    """Fresh worker (no prior observation) with 2 Chrome windows: A focused, B targeted by title."""
    step = plan(
        text,
        target=Target("Google Chrome", window=202, title="Tab 2 - Google Chrome"),
        scope=EveryApp(),
        platform=platform_key,
    )
    assert step is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name=driver_platform,
        app_name="Google Chrome",
        code=step.code,
        window_titles=[("A", "Tab 1 - Google Chrome"), ("B", "Tab 2 - Google Chrome")],
        after_titles=[("A", "Tab 1 - Google Chrome"), ("B", "Tab 3 - Google Chrome")],
    )
    assert writes == [("B", {"key": expected_key})]
    if step.action in ("next_tab", "prev_tab"):
        assert MARKER_VERIFIED in out
    else:
        assert MARKER_SENT in out


def test_real_driver_pipeline_aborts_ambiguous_missing_or_incomplete_windows_with_zero_writes():
    """Never guess window 0 when 2 windows share a title, OS title is missing, or catalogue is incomplete."""
    # 1. Two Chrome windows with identical titles -> ambiguous, 0 writes
    step_dup = plan(
        "next tab",
        target=Target("Google Chrome", window=101, title="New Tab"),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step_dup is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_dup.code,
        window_titles=[("A", "New Tab"), ("B", "New Tab")],
    )
    assert writes == []
    assert f"{ABORT_PREFIX}ambiguous" in out

    # 2. Two Chrome windows when OS title is unavailable (None) -> ambiguous, 0 writes
    step_notitle = plan(
        "zoom in",
        target=Target("Google Chrome", window=101, title=None),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step_notitle is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_notitle.code,
        window_titles=[("A", "Docs"), ("B", "Mail")],
    )
    assert writes == []
    assert f"{ABORT_PREFIX}ambiguous" in out

    # 3. Incomplete catalogue (stop_reasons) -> incomplete, 0 writes
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_dup.code,
        window_titles=[("A", "New Tab")],
        stop_reasons=["catalogue time budget exceeded"],
    )
    assert writes == []
    assert f"{ABORT_PREFIX}incomplete" in out

    # 4. Target window disappeared -> missing, 0 writes
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_dup.code,
        window_titles=[("A", "Other Page")],
    )
    assert writes == []
    assert f"{ABORT_PREFIX}missing" in out


def test_real_driver_pipeline_single_tab_noop_reports_sent_not_verified():
    """When title does not change after next_tab (e.g. only 1 tab open), report SENT rather than VERIFIED."""
    step = plan(
        "next tab",
        target=Target("Google Chrome", window=101, title="Only Tab"),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step.code,
        window_titles=[("A", "Only Tab")],
        after_titles=[("A", "Only Tab")],
    )
    assert writes == [("A", {"key": "ctrl+Tab"})]
    assert MARKER_SENT in out
    assert MARKER_VERIFIED not in out


def test_real_driver_pipeline_matches_middle_ellipsis_titles_and_skips_untitled_zoom_bubble():
    """Handles computer-use's middle-ellipsis title truncation and Chrome's transient untitled zoom bubble."""
    # 1. Middle-ellipsis truncated title returned by list_windows
    full_title = (
        "ThinkFlowLab/openSkydive: Open-source alternative to OpenAI Skydive. "
        "Control your desktop by voice, text or MCP with any model. macOS, Windows and Linux."
    )
    truncated = "ThinkFlowLab/openSkydive: Ope…l. macOS, Windows and Linux."
    step_trunc = plan(
        "zoom in",
        target=Target("Google Chrome", window=101, title=full_title),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step_trunc is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_trunc.code,
        window_titles=[("A", "Other Tab"), ("B", truncated)],
    )
    assert writes == [("B", {"key": "super+="})]
    assert MARKER_SENT in out

    # 2. Chrome transient untitled zoom popup bubble at index 0 + 2 real titled windows (visible_count=2)
    step_bubble = plan(
        "zoom in",
        target=Target("Google Chrome", window=202, title=None, visible_count=2),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step_bubble is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_bubble.code,
        window_titles=[("BUBBLE", ""), ("WIN2", "Win2-TabY"), ("WIN1", "Win1-TabA")],
    )
    assert writes == [("WIN2", {"key": "super+="})]
    assert MARKER_SENT in out

    # 3. Window count changed between bind and dispatch -> abort ambiguous, 0 writes
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step_bubble.code,
        window_titles=[("WIN3", "Win3"), ("WIN2", "Win2-TabY"), ("WIN1", "Win1-TabA")],
    )
    assert writes == []
    assert f"{ABORT_PREFIX}ambiguous" in out


# ---- 3. Session acceptance tests -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_acceptance_instant_verified_vs_sent_and_abort_summaries():
    planner = FailIfCalledPlanner()
    current = Target("Google Chrome", window=101, title="Tab 1")

    # 1. Verified tab switch -> "已切换到下一个标签页。"
    desktop_verified = FakeDesktop(reply_text=MARKER_VERIFIED)
    events: list[Event] = []
    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop_verified, lambda _: None),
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
    assert len(desktop_verified.calls) == 1
    assert done.fields["summary"] == "已切换到下一个标签页。"
    await session.close()

    # 2. Unverified / zoom / single-tab -> honest "Shortcut sent." (never claims zoomed/switched)
    desktop_sent = FakeDesktop(reply_text=MARKER_SENT)
    events.clear()
    session2 = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop_sent, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: current,
    )
    session2._emit = session2._to_the_app(_auto_ack_keys(session2, events))
    await session2.handle(Command("start", {"task": "t2", "text": "zoom in", "mode": "act"}))
    done2 = await _wait_for(events, "done")
    assert planner.calls == 0
    assert len(desktop_sent.calls) == 1
    assert done2.fields["summary"] == "Shortcut sent."
    await session2.close()

    # 3. In-script ambiguity abort -> honest refusal, 0 planner retries
    desktop_abort = FakeDesktop(reply_text=f"{ABORT_PREFIX}ambiguous")
    events.clear()
    session3 = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop_abort, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: current,
    )
    session3._emit = session3._to_the_app(_auto_ack_keys(session3, events))
    await session3.handle(Command("start", {"task": "t3", "text": "next tab", "mode": "act"}))
    done3 = await _wait_for(events, "done")
    assert planner.calls == 0
    assert "multiple browser windows matched" in done3.fields["summary"]
    await session3.close()


@pytest.mark.asyncio
async def test_acceptance_same_browser_window_switch_during_confirmation_aborts_dispatch():
    """Switching from Chrome window 101 to Chrome window 202 while confirming must stop with 0 dispatches."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    active = [Target("Google Chrome", window=101, title="Tab 1")]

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
    active[0] = Target("Google Chrome", window=202, title="Tab 2")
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
    reads = [Target("Safari", window=11, title="A"), Target("Safari", window=22, title="B")]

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
async def test_acceptance_stop_during_slow_recheck_aborts_immediately_without_dispatch(monkeypatch):
    """A slow OS target recheck must run off the event loop and abort immediately when Stop arrives."""
    monkeypatch.setattr(session_mod, "TARGET_READ_TIMEOUT_S", 5.0)
    events: list[Event] = []
    import threading

    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    calls = 0
    in_recheck = asyncio.Event()
    release_recheck = threading.Event()
    loop = asyncio.get_running_loop()

    def slow_reader() -> Target | None:
        nonlocal calls
        calls += 1
        if calls == 1:
            return Target("Google Chrome", window=101, title="Tab 1")
        loop.call_soon_threadsafe(in_recheck.set)
        release_recheck.wait(timeout=3.0)
        return Target("Google Chrome", window=101, title="Tab 1")

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=slow_reader,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    try:
        await session.handle(Command("start", {"task": "t-slow-stop", "text": "next tab", "mode": "act"}))
        await asyncio.wait_for(in_recheck.wait(), timeout=2.0)
        t0 = time.perf_counter()
        await session.handle(Command("stop", {}))
        await _wait_for(events, "stopped")
        stop_ms = (time.perf_counter() - t0) * 1000.0

        # Stop completed before the blocked recheck thread was released (well under its 3 s wait).
        assert not release_recheck.is_set()
        assert stop_ms < 1500.0
        assert desktop.calls == []
        assert planner.calls == 0
        key_states = [e.fields.get("active") for e in events if e.type == "keys"]
        assert key_states == [True, False]
    finally:
        release_recheck.set()
        await session.close()


@pytest.mark.asyncio
async def test_acceptance_slow_recheck_timeout_fails_closed_without_dispatch(monkeypatch):
    """If the async target recheck times out, abort with 0 dispatches and release Esc keys."""
    monkeypatch.setattr(session_mod, "TARGET_READ_TIMEOUT_S", 0.05)
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    calls = 0

    def timeout_reader() -> Target | None:
        nonlocal calls
        calls += 1
        if calls == 1:
            return Target("Google Chrome", window=101, title="Tab 1")
        time.sleep(0.3)
        return Target("Google Chrome", window=101, title="Tab 1")

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=timeout_reader,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-recheck-timeout", "text": "zoom in", "mode": "act"}))
    done = await _wait_for(events, "done")

    assert desktop.calls == []
    assert planner.calls == 0
    assert "timed out" in done.fields["summary"]
    key_states = [e.fields.get("active") for e in events if e.type == "keys"]
    assert key_states == [True, False]
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_refusal_dry_run_and_guide_dispatch_nothing():
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    target = Target("Safari", window=55, title="Home")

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
    target = Target("Google Chrome", window=88, title="Docs")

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
    planner = RecordingPlanner()
    current: list[Target | None] = [Target("Google Chrome", window=101, title="Docs")]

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
    current[0] = Target("Google Chrome", window=101, title="Docs")
    events.clear()
    await session.handle(Command("start", {"task": "t5", "text": "下一页", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 6
    assert desktop.calls == []
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_bridge_cold_and_warm_latency_separately():
    """Bridge-layer cold (simulated lazy connect) and warm instant runs with 0 planner calls.

    Verifies structural warm-worker reuse (1 lazy connect, 0 resets across 21 commands) and
    relative cold vs warm ordering without brittle absolute wall-clock targets on shared CI runners.
    """
    desktop = FakeDesktop(cold_connect_delay=0.15)
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=501, title="Docs")

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
    )

    async def run_once(task_id: str, text: str) -> float:
        done_flag = asyncio.Event()
        terminal: list[str] = []

        def on_event(ev: Event) -> None:
            if ev.type == "keys" and ev.fields.get("active") is True:
                asyncio.create_task(session.handle(Command("keys_ready", {"task": ev.fields["task"]})))
            elif ev.type in ("done", "failed"):
                terminal.append(ev.type)
                done_flag.set()

        session._emit = session._to_the_app(on_event)
        t0 = time.perf_counter()
        await session.handle(Command("start", {"task": task_id, "text": text, "mode": "act"}))
        await asyncio.wait_for(done_flag.wait(), timeout=2.0)
        assert terminal == ["done"], f"Expected done terminal event, got {terminal!r}"
        return (time.perf_counter() - t0) * 1000.0

    # Cold run
    cold_ms = await run_once("cold-0", "next tab")

    # Warm runs
    warm_ms = [await run_once(f"warm-{i}", "zoom in") for i in range(20)]
    warm_ms.sort()
    warm_p50 = warm_ms[len(warm_ms) // 2]

    assert planner.calls == 0
    assert len(desktop.calls) == 21
    assert desktop.connects == 1  # lazy connect happens once on the cold run only
    assert desktop.resets == 0  # clean instant completions keep the worker warm
    assert cold_ms >= 100.0
    assert warm_p50 < cold_ms
    await session.close()


@pytest.mark.asyncio
async def test_acceptance_private_mode_toggle_during_confirmation_aborts_dispatch():
    """Turning on Private mode while confirming an instant step must abort before dispatch."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=777, title="Docs")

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
    target = Target("Safari", window=888, title="Home")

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
    """macOS reader resolves the underlying browser window + title when openSkydive's bar has focus, and fails closed otherwise."""
    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("own", None))
    monkeypatch.setattr(
        instant,
        "_mac_front_window",
        lambda pid: ("Google Chrome", 4242, "Docs - Google Chrome") if pid is None else None,
    )
    reader = instant._mac_target_reader(None)
    assert reader() == Target(app="Google Chrome", window=4242, title="Docs - Google Chrome")

    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("app", 9001))
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: ("Safari", 5151, None) if pid == 9001 else None)
    assert reader() == Target(app="Safari", window=5151, title=None)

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
    chrome = Target("Google Chrome", window=101, title="Docs")
    safari = Target("Safari", window=303, title="News")
    active = [chrome]
    show_calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_show(name: str, titles: tuple[str, ...] = ()) -> bool:
        show_calls.append((name, titles))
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
    key_states = [e.fields.get("active") for e in events if e.type == "keys"]
    assert key_states == [True, False]
    await session.close()


@pytest.mark.asyncio
async def test_before_dispatch_accepts_cancelled_kwarg_when_cut_before_start():
    """driver.run_step forwards cancelled=True cleanly when limited() cuts before worker start."""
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
        recheck_target=None,
    )
    await releaser
    assert execution.outcome == "not_run"
    assert desktop.calls == []
    assert cancelled_calls == [True]


@pytest.mark.asyncio
async def test_acceptance_linux_session_falls_back_to_planner(monkeypatch):
    """On Linux (where windowCatalogue is unsupported), Session._start must fall back cleanly to the planner."""
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner()
    target = Target("Google Chrome", window=101, title="Docs")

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

    await session.handle(Command("start", {"task": "t-linux", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")

    assert len(planner.queries) == 1
    assert desktop.calls == []
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("platform_key", ["darwin", "win32"])
async def test_p0_stale_title_during_confirmation_aborts_without_redirecting_to_other_window(
    monkeypatch, platform_key
):
    """P0 regression (#508): if window A (OS ID 101) changes title from 'New Tab' to 'Report' while B still shows
    'New Tab', recheck must abort with 0 writes and 0 planner retries instead of redirecting to B."""
    monkeypatch.setattr(session_mod, "PLATFORM", platform_key)
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = FailIfCalledPlanner()
    active = [Target("Google Chrome", window=101, title="New Tab")]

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

    await session.handle(Command("start", {"task": f"t-stale-title-{platform_key}", "text": "next tab", "mode": "act"}))
    confirm_ev = await _wait_for(events, "confirm")

    # Window A stays foreground with OS ID 101, but its title changes to 'Report' (or disappears to None)
    active[0] = Target("Google Chrome", window=101, title="Report")
    await session.handle(Command("answer", {"id": confirm_ev.fields["id"], "allow": True}))
    done = await _wait_for(events, "done")

    assert desktop.calls == []
    assert planner.calls == 0
    assert "title changed" in done.fields["summary"]
    assert target_matches(
        Target("Google Chrome", window=101, title="New Tab"),
        Target("Google Chrome", window=101, title=None),
        EveryApp(),
    ) is not None
    await session.close()


def test_p1_disappearing_target_after_tab_switch_reports_sent_not_verified():
    """P1 regression (#508): if window A disappears after press_key and only B remains with a different title,
    report INSTANT_SENT (not INSTANT_VERIFIED) with 1 write to A and no retry."""
    step = plan(
        "next tab",
        target=Target("Google Chrome", window=101, title="Tab A"),
        scope=EveryApp(),
        platform="darwin",
    )
    assert step is not None
    writes, out = _run_on_real_driver_pipeline(
        platform_name="macos",
        app_name="Google Chrome",
        code=step.code,
        window_titles=[("A", "Tab A"), ("B", "Tab B")],
        # After press_key, A disappeared and only B remains in the second catalogue
        after_titles=[("B", "Tab B")],
    )
    assert writes == [("A", {"key": "ctrl+Tab"})]
    assert MARKER_SENT in out
    assert MARKER_VERIFIED not in out


@pytest.mark.asyncio
async def test_p1_first_follow_up_after_instant_includes_recap_exactly_once():
    """P1 regression (#508): first follow-up after an Instant task must hand off previous_request and
    previous_summary to the planner once; subsequent follow-ups do not duplicate the recap."""
    events: list[Event] = []
    desktop = FakeDesktop(reply_text=MARKER_SENT)
    planner = RecordingPlanner()
    target = Target("Google Chrome", window=101, title="Docs")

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

    # 1. Initial Instant turn ("放大") -> 0 planner calls, 1 desktop dispatch
    await session.handle(Command("start", {"task": "t-zoom", "text": "放大", "mode": "act"}))
    done1 = await _wait_for(events, "done")
    assert len(planner.queries) == 0
    assert len(desktop.calls) == 1
    assert done1.fields["summary"] == "已发送快捷键。"

    # 2. First follow-up ("再来一次") -> planner gets recap containing original request & outcome once
    events.clear()
    await session.handle(
        Command(
            "follow_up",
            {
                "task": "t-zoom",
                "text": "再来一次",
                "mode": "act",
                "previous_request": "放大",
                "previous_summary": "已发送快捷键。",
            },
        )
    )
    await _wait_for(events, "done")
    assert len(planner.queries) == 1
    assert len(desktop.calls) == 1
    first_query = planner.queries[0]
    assert first_query.count("放大") == 1
    assert first_query.count("已发送快捷键。") == 1
    assert "再来一次" in first_query

    # 3. Second follow-up on the same task -> planner already has conversation memory, no duplicate recap
    events.clear()
    await session.handle(
        Command(
            "follow_up",
            {
                "task": "t-zoom",
                "text": "恢复一下",
                "mode": "act",
                "previous_request": "放大",
                "previous_summary": "已发送快捷键。",
            },
        )
    )
    await _wait_for(events, "done")
    assert len(planner.queries) == 2
    assert "Earlier in this task" not in planner.queries[1]
    assert "恢复一下" in planner.queries[1]
    await session.close()


@pytest.mark.asyncio
async def test_instant_stage_timing_separates_all_stages_and_writes_privacy_safe_run_log(tmp_path):
    """#513 First PR: separates target_lookup, build_step, authorize, recheck, driver_call and in-script
    CUA lookup/input/verify timings without changing dispatch or leaking user text/titles to RunLog."""
    import json
    from openskydive_bridge.instant import InstantTiming, TIMING_PREFIX

    class TimedDesktop(FakeDesktop):
        async def call(self, title: str, code: str) -> Mapping[str, Any]:
            self.calls.append((title, code))
            if "after = computer.list_windows" in code:
                text = f"{TIMING_PREFIX}lookup=11.2 input=184.6 verify=9.4\n{MARKER_VERIFIED}"
            else:
                text = f"{TIMING_PREFIX}lookup=8.5 input=142.3\n{MARKER_SENT}"
            return {"content": [{"type": "text", "text": text}], "isError": False}

    events: list[Event] = []
    timings: list[InstantTiming] = []
    desktop = TimedDesktop()
    planner = FailIfCalledPlanner()
    secret_title = "Confidential Bank Statement Account 99887766"
    target = Target("Google Chrome", window=101, title=secret_title)

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
        run_log_folder=tmp_path,
        on_instant_timing=timings.append,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    # 1. Tab switch -> all stages including cua_verify_ms
    await session.handle(Command("start", {"task": "t-tab", "text": "Please switch to the next tab", "mode": "act"}))
    await _wait_for(events, "done")

    # 2. Zoom -> cua_window_lookup_ms + cua_input_ms, cua_verify_ms is None
    events.clear()
    await session.handle(Command("start", {"task": "t-zoom", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done")

    assert planner.calls == 0
    assert len(timings) == 2

    tab_t, zoom_t = timings
    assert tab_t.action == "next_tab"
    assert tab_t.mode == "act"
    assert tab_t.scope == "every_app"
    assert tab_t.outcome == "verified"
    assert tab_t.abort_code is None
    assert tab_t.total_ms >= 0.0
    assert tab_t.target_lookup_ms >= 0.0
    assert tab_t.build_step_ms >= 0.0
    assert tab_t.authorize_ms is not None and tab_t.authorize_ms >= 0.0
    assert tab_t.recheck_ms is not None and tab_t.recheck_ms >= 0.0
    assert tab_t.driver_call_ms is not None and tab_t.driver_call_ms >= 0.0
    assert tab_t.cua_window_lookup_ms == 11.2
    assert tab_t.cua_input_ms == 184.6
    assert tab_t.cua_verify_ms == 9.4
    assert tab_t.driver_overhead_ms is not None and tab_t.driver_overhead_ms >= 0.0
    assert tab_t.driver_timing_combined is False
    assert tab_t.input_includes_postwrite_observation is True

    assert zoom_t.action == "zoom_in"
    assert zoom_t.outcome == "sent"
    assert zoom_t.cua_window_lookup_ms == 8.5
    assert zoom_t.cua_input_ms == 142.3
    assert zoom_t.cua_verify_ms is None
    assert zoom_t.driver_timing_combined is False
    assert zoom_t.input_includes_postwrite_observation is True

    # Verify privacy-safe JSONL RunLogs: numbers and fixed enums only; zero user text, titles, app names or code.
    log_files = sorted(tmp_path.glob("*.jsonl"))
    assert len(log_files) == 2
    raw_all = "\n".join(p.read_text(encoding="utf-8") for p in log_files)
    for forbidden in (
        "Please switch to the next tab",
        "zoom in",
        secret_title,
        "99887766",
        "Google Chrome",
        "press_key",
        "list_windows",
    ):
        assert forbidden not in raw_all
    entries = [json.loads(line) for line in raw_all.splitlines() if line.strip()]
    finished = {e["action"]: e for e in entries if e["event"] == "instant_finished"}
    assert set(finished) == {"next_tab", "zoom_in"}
    assert finished["next_tab"]["cua_window_lookup_ms"] == 11.2
    assert finished["next_tab"]["cua_input_ms"] == 184.6
    assert finished["next_tab"]["cua_verify_ms"] == 9.4
    assert finished["next_tab"]["input_includes_postwrite_observation"] is True
    assert "cua_verify_ms" not in finished["zoom_in"]
    assert finished["zoom_in"]["cua_input_ms"] == 142.3
    await session.close()


@pytest.mark.asyncio
async def test_instant_stage_timing_reports_combined_driver_time_in_private_mode_and_dry_guide_not_run():
    """OneApp (Private mode) forbids imports so driver_timing_combined=True is explicitly reported;
    Dry run and Guide record outcome='not_run' with zero driver calls."""
    from openskydive_bridge.instant import InstantTiming

    events: list[Event] = []
    timings: list[InstantTiming] = []
    desktop = FakeDesktop(reply_text=MARKER_SENT)
    planner = FailIfCalledPlanner()
    target = Target("Safari", window=202, title="Private Page")

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=OneApp("Safari"),
        instant=True,
        instant_target=lambda: target,
        on_instant_timing=timings.append,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    # OneApp Act run -> combined driver time explicitly flagged, zero imports in script
    await session.handle(Command("start", {"task": "t-oneapp", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(desktop.calls) == 1
    assert "import " not in desktop.calls[0][1]

    # Dry run & Guide -> zero inputs, driver_call_ms is None
    for mode in ("dry", "guide"):
        events.clear()
        await session.handle(Command("start", {"task": f"t-{mode}", "text": "zoom out", "mode": mode}))
        await _wait_for(events, "done")

    assert len(desktop.calls) == 1
    assert planner.calls == 0
    assert len(timings) == 3

    priv_t, dry_t, guide_t = timings
    assert priv_t.scope == "one_app"
    assert priv_t.outcome == "sent"
    assert priv_t.driver_call_ms is not None and priv_t.driver_call_ms >= 0.0
    assert priv_t.cua_window_lookup_ms is None
    assert priv_t.cua_input_ms is None
    assert priv_t.cua_verify_ms is None
    assert priv_t.driver_timing_combined is True
    assert priv_t.input_includes_postwrite_observation is False

    for t, expected_mode in ((dry_t, "dry"), (guide_t, "guide")):
        assert t.mode == expected_mode
        assert t.outcome == "not_run"
        assert t.authorize_ms is not None
        assert t.recheck_ms is None
        assert t.driver_call_ms is None
        assert t.driver_timing_combined is False
    await session.close()


@pytest.mark.asyncio
async def test_instant_stage_timing_abort_records_lookup_only_and_abort_code():
    """When in-script window lookup aborts, timing records lookup_ms + abort_code with zero input_ms."""
    from openskydive_bridge.instant import InstantTiming, TIMING_PREFIX

    events: list[Event] = []
    timings: list[InstantTiming] = []
    desktop = FakeDesktop(reply_text=f"{TIMING_PREFIX}lookup=14.7\n{ABORT_PREFIX}ambiguous")
    planner = FailIfCalledPlanner()
    target = Target("Google Chrome", window=101, title="Dup")

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: target,
        on_instant_timing=timings.append,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    await session.handle(Command("start", {"task": "t-abort", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")

    assert planner.calls == 0
    assert len(timings) == 1
    t = timings[0]
    assert t.outcome == "abort"
    assert t.abort_code == "ambiguous"
    assert t.cua_window_lookup_ms == 14.7
    assert t.cua_input_ms is None
    assert t.cua_verify_ms is None
    assert t.driver_timing_combined is False
    assert t.input_includes_postwrite_observation is False
    await session.close()


def test_every_app_generated_script_emits_real_timing_marker_when_executed():
    """Executing the generated EveryApp script emits numeric INSTANT_TIMING alongside outcome marker."""
    from openskydive_bridge.instant_agent import _parse_outcome, _parse_script_timings

    tab_step = instant.plan(
        "next tab",
        target=Target("Google Chrome", window=101, title="Tab A"),
        scope=EveryApp(),
        platform="darwin",
    )
    zoom_step = instant.plan(
        "zoom in",
        target=Target("Google Chrome", window=101, title="Tab A"),
        scope=EveryApp(),
        platform="darwin",
    )
    assert tab_step is not None and zoom_step is not None
    assert code_check.check(tab_step.code) is None
    assert code_check.check(zoom_step.code) is None

    for step, expect_verify in ((tab_step, True), (zoom_step, False)):
        calls = {"list": 0, "press": []}

        class FakeAppHandle:
            def press_key(self, chord: str, *, window=None):
                calls["press"].append((chord, window))

        class FakeComputer:
            def list_windows(self, *, app_name: str):
                calls["list"] += 1
                title = "Tab A" if calls["list"] == 1 else "Tab B"
                return SimpleNamespace(
                    stop_reasons=(),
                    windows=(SimpleNamespace(app_id="chrome-1", window_ref=1, title=title, app_is_foreground=True),),
                )

            def app(self, app_id: str):
                return FakeAppHandle()

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exec(step.code, {"computer": FakeComputer()})
        content = ({"type": "text", "text": buf.getvalue()},)
        parsed = _parse_script_timings(content)
        outcome, code = _parse_outcome(content)
        assert "lookup" in parsed and parsed["lookup"] >= 0.0
        assert "input" in parsed and parsed["input"] >= 0.0
        if expect_verify:
            assert "verify" in parsed and parsed["verify"] >= 0.0
            assert (outcome, code) == ("verified", "")
        else:
            assert "verify" not in parsed
            assert (outcome, code) == ("sent", "")
