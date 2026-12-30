"""Acceptance, driver-contract & unit tests for the zero-model Instant fast path (#417 / #508)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import io
import itertools
import json
import sys
import time
import weakref
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from typing import Any, Mapping
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import authorizer as authorizer_mod, code_check, code_loop, driver_patches, instant, instant_agent, session as session_mod
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import (
    ABORT_PREFIX,
    MARKER_SENT,
    MARKER_VERIFIED,
    Target,
    build_step,
    is_browser,
    match,
    plan,
    target_matches,
)
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.runs_commands import Apps
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.server import serve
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
        self.real_keys: list[str | None] = []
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

    async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool = False) -> Mapping[str, Any]:
        self.calls.append((title, code))
        self.real_keys.append(real_keys)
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
    """The targets here are windows of macOS and Windows; test_instant_linux.py has those of Linux."""
    if session_mod.PLATFORM == "linux":
        monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.fixture(autouse=True)
def _driver_with_real_keys(monkeypatch):
    """These tests build Windows steps on every system, also beside a driver that has no patch 0063."""
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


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
    # Not commands
    "下一页",
    "上一页",
    "again",
    "a little more",
    "find",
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
    expected_mac_call = (
        'press_key("cmd+=", window=row.window_ref, observe="none")'
        if mac_step.skip_postwrite_observe
        else 'press_key("cmd+=", window=row.window_ref)'
    )
    assert expected_mac_call in mac_step.code
    assert not takes_over_input(mac_step.code)
    assert not keys_to_front(mac_step.code)
    assert code_check.check(mac_step.code) is None

    win_step = plan("zoom out", target=Target("Microsoft Edge", window=42, title="Home"), scope=EveryApp(), platform="win32")
    assert win_step is not None
    assert 'computer.list_windows(app_name="Microsoft Edge")' in win_step.code
    expected_win_call = (
        'press_key("ctrl+-", window=row.window_ref, observe="none")'
        if win_step.skip_postwrite_observe
        else 'press_key("ctrl+-", window=row.window_ref)'
    )
    assert expected_win_call in win_step.code
    assert not takes_over_input(win_step.code)
    assert not keys_to_front(win_step.code)
    assert code_check.check(win_step.code) is None

    # Unverified platforms, and a window without the title that Linux finds it by, fall back to the planner
    assert plan("next tab", target=Target("Firefox", window=999), scope=EveryApp(), platform="linux") is None
    assert plan("next tab", target=Target("Safari", window=7), scope=EveryApp(), platform="freebsd") is None
    # Missing target or missing window id -> NEVER emits global computer.press_key, falls back to planner
    assert plan("next tab", target=None, scope=EveryApp(), platform="darwin") is None
    assert plan("next tab", target=Target("Safari", window=""), scope=EveryApp(), platform="darwin") is None
    # Non-browser or helper process -> falls back
    assert plan("zoom in", target=Target("Xcode", window=7), scope=EveryApp(), platform="darwin") is None
    assert plan("zoom in", target=Target("Google Chrome Helper", window=8), scope=EveryApp(), platform="darwin") is None


@pytest.mark.parametrize("cached", (None, (3, 7)))
def test_windows_finds_the_window_by_its_program(cached):
    """A browser with a profile of its own has an app ID of its own, which the driver shows in place of the browser's name."""
    chrome = Target("Google Chrome", window=42, title="Docs - Google Chrome", program="chrome")
    step = build_step(match("next tab"), target=chrome, scope=EveryApp(), platform="win32", cached_binding=cached)
    assert step is not None
    assert 'computer.list_windows(app_name="chrome")' in step.code
    assert "Google Chrome\")" not in step.code
    assert step.target == chrome
    assert target_matches(step.target, chrome, EveryApp()) is None


@pytest.mark.parametrize("cached", (None, (3, 7)))
@pytest.mark.parametrize("words, chord", (("next tab", "ctrl+tab"), ("zoom in", "ctrl+=")))
def test_windows_names_the_chord_beside_the_code(words, chord, cached):
    """A browser in front on Windows takes the driver's own messages for ctrl+tab as a plain Tab."""
    chrome = Target("Google Chrome", window=42, title="Docs - Google Chrome", program="chrome")
    on_windows = build_step(match(words), target=chrome, scope=EveryApp(), platform="win32", cached_binding=cached)
    on_a_mac = build_step(match(words), target=chrome, scope=EveryApp(), platform="darwin", cached_binding=cached)
    assert on_windows is not None and on_a_mac is not None
    assert on_windows.real_keys == chord and f'press_key("{chord}"' in on_windows.code
    assert on_a_mac.real_keys is None
    assert "real" not in on_windows.code


@pytest.mark.parametrize("cached", (None, (3, 7)))
def test_windows_leaves_it_to_the_agent_where_real_keys_cannot_go(monkeypatch, cached):
    """The old way would press a plain Tab in the browser in front."""
    chrome = Target("Google Chrome", window=42, title="Docs - Google Chrome", program="chrome")

    def built(platform):
        return build_step(match("next tab"), target=chrome, scope=EveryApp(), platform=platform, cached_binding=cached)

    monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", "1")
    assert built("win32") is None and built("darwin") is not None
    monkeypatch.delenv("OPENSKYDIVE_BACKGROUND_INPUT")
    assert built("win32") is not None
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: False)
    assert built("win32") is None and built("darwin") is not None


def test_private_mode_uses_no_real_keys_and_leaves_it_to_the_agent_on_windows():
    chrome = Target("Google Chrome", window=42, title="Docs - Google Chrome", program="chrome")
    assert plan("next tab", target=chrome, scope=OneApp("Google Chrome"), platform="win32") is None
    step = plan("next tab", target=chrome, scope=OneApp("Google Chrome"), platform="darwin")
    assert step is not None and 'computer.app("Google Chrome")' in step.code and not step.real_keys


REFUSED = "real keys go only to a browser or a Windows app that is in front; the key was not sent\nEffect: none"


@pytest.mark.asyncio
@pytest.mark.parametrize("told, for_the_agent", ((REFUSED, True), ("driver exited", False)))
async def test_a_key_that_the_driver_did_not_send_is_for_the_agent(told, for_the_agent):
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, FakeDesktop(is_error=True, error_text=told), events)
    await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done" if for_the_agent else "failed")
    await session.close()
    assert len(planner.queries) == int(for_the_agent)


@pytest.mark.parametrize("told, sent_nothing", (
    (REFUSED, True),
    ("key sent, the window went away\nEffect: possible", False),
    ("two of four events were accepted\nEffect: partial", False),
    ("the window said Effect: none\nEffect: possible", False),
    (f"{instant.MARKER_PRESSED}\nthe list of windows failed\nEffect: none", False),
))
def test_only_a_key_that_was_never_sent_goes_to_the_agent(told, sent_nothing):
    step = plan("next tab", target=Target("Safari", window=7), scope=EveryApp(), platform="darwin")
    failure = instant_agent._failure(step, ({"type": "text", "text": told},))
    assert isinstance(failure, instant_agent.WindowNotFound) is sent_nothing


@pytest.mark.parametrize("cached", (None, (3, 7)))
@pytest.mark.parametrize("words", ("next tab", "zoom in"))
def test_the_script_says_that_it_pressed_right_after_the_press(words, cached):
    chrome = Target("Google Chrome", window=42, title="Docs - Google Chrome", program="chrome")
    step = build_step(match(words), target=chrome, scope=EveryApp(), platform="win32", cached_binding=cached)
    lines = [line.strip() for line in step.code.splitlines()]
    press = next(n for n, line in enumerate(lines) if ".press_key(" in line)
    assert lines[press + 1] == f'print("{instant.MARKER_PRESSED}")'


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
@pytest.mark.parametrize("code", ["missing", "incomplete"])
async def test_a_window_the_driver_cannot_find_hands_the_request_to_the_agent_as_the_same_task(code):
    """The driver may know the browser by another name: nothing was sent, so the agent does the request once."""
    planner = RecordingPlanner()
    desktop = FakeDesktop(reply_text=f"{ABORT_PREFIX}{code}")
    events: list[Event] = []
    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: Target("Google Chrome", window=101, title="Tab 1"),
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t1", "text": "next tab", "mode": "act"}))
    done = await _wait_for(events, "done")
    assert len(desktop.calls) == 1
    assert len(planner.queries) == 1 and "next tab" in planner.queries[0]
    assert (done.fields["task"], done.fields["summary"]) == ("t1", "Planner handled it.")
    assert [event.type for event in events if event.type in ("done", "failed", "stopped")] == ["done"]
    await session.handle(Command("follow_up", {"task": "t1", "text": "and again", "mode": "act"}))
    while len(planner.queries) < 2:
        await asyncio.sleep(0.005)
    assert "next tab" not in planner.queries[1], "the agent has the request already, so no recap"
    await session.close()


@pytest.mark.asyncio
async def test_private_mode_chosen_while_the_window_is_looked_up_keeps_the_request_from_the_agent():
    events: list[Event] = []

    class PrivateMeanwhile(FakeDesktop):
        async def call(self, title, code, **options):
            await session.handle(Command("private_mode", {"on": True}))
            return await super().call(title, code, **options)

    session = Session(
        FailIfCalledPlanner(),
        lambda _: None,
        confirm=True,
        driving=Driving(PrivateMeanwhile(reply_text=f"{ABORT_PREFIX}missing"), lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: Target("Google Chrome", window=101, title="Tab 1"),
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t1", "text": "next tab", "mode": "act"}))
    done = await _wait_for(events, "done")
    assert "Private mode" in done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
async def test_the_agent_that_took_over_hears_of_a_pause_and_takes_a_new_instruction():
    events: list[Event] = []
    heard: list[tuple[str, ...]] = []
    started, end = asyncio.Event(), asyncio.Event()

    class Planner(RecordingPlanner):
        async def run(self, *args, **kwargs):
            started.set()
            await end.wait()
            return await super().run(*args, **kwargs)

        def steer(self, text):
            heard.append(("steer", text))
            return True

        def hold_changed(self, event, by):
            heard.append((event,))

    session = Session(
        Planner(),
        lambda _: None,
        confirm=True,
        driving=Driving(FakeDesktop(reply_text=f"{ABORT_PREFIX}missing"), lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: Target("Google Chrome", window=101, title="Tab 1"),
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t1", "text": "next tab", "mode": "act"}))
    await asyncio.wait_for(started.wait(), 5)
    await session.handle(Command("follow_up", {"task": "t1", "text": "the one after", "mode": "act"}))
    await session.handle(Command("pause", {"task": "t1"}))
    await session.handle(Command("resume", {"task": "t1"}))
    end.set()
    await _wait_for(events, "done")
    assert [entry[0] for entry in heard] == ["steer", "paused", "resumed"]
    assert "the one after" in heard[0][1]
    await session.close()


@pytest.mark.asyncio
async def test_a_window_no_longer_in_front_stops_and_is_not_handed_over():
    planner = FailIfCalledPlanner()
    events: list[Event] = []
    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(FakeDesktop(reply_text=f"{ABORT_PREFIX}not_foreground"), lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: Target("Google Chrome", window=101, title="Tab 1"),
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t1", "text": "next tab", "mode": "act"}))
    done = await _wait_for(events, "done")
    assert "no longer in the foreground" in done.fields["summary"]
    await session.close()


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


SLOWEST_READ_SEEN_S = 0.627  # macOS on a busy GitHub Mac, where the median is about 0.04


def _session_with_slow_read(slow: int, seconds: float, planner, desktop: FakeDesktop, events: list[Event]) -> Session:
    """The window in front is Chrome's; read number ``slow`` takes this long to say so."""
    reads = itertools.count(1)

    def read() -> Target:
        if next(reads) == slow:
            time.sleep(seconds)
        return Target("Google Chrome", window=101, title="Tab 1")

    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=read)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    return session


@pytest.mark.asyncio
async def test_a_busy_computer_that_names_the_window_late_still_gets_the_command():
    events, desktop, planner = [], FakeDesktop(), FailIfCalledPlanner()
    session = _session_with_slow_read(1, SLOWEST_READ_SEEN_S, planner, desktop, events)
    await session.handle(Command("start", {"task": "t-late", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(desktop.calls) == 1
    assert planner.calls == 0
    await session.close()


@pytest.mark.asyncio
async def test_esc_is_given_back_soon_when_the_window_is_named_late_before_a_key():
    """While a key step runs, Esc Esc cannot stop the task."""
    events, given = [], []
    desktop, planner = FakeDesktop(), FailIfCalledPlanner()
    session = _session_with_slow_read(2, SLOWEST_READ_SEEN_S, planner, desktop, events)
    heard = session._emit

    def on_event(event: Event) -> None:
        if event.type == "keys":
            given.append((event.fields["active"], time.monotonic()))
        heard(event)

    session._emit = on_event
    await session.handle(Command("start", {"task": "t-esc", "text": "zoom in", "mode": "act"}))
    done = await _wait_for(events, "done")
    assert [active for active, _ in given] == [True, False]
    assert given[1][1] - given[0][1] < SLOWEST_READ_SEEN_S - 0.1
    assert desktop.calls == []
    assert "timed out" in done.fields["summary"]
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("halt,ending", [("stop", "stopped"), ("pause", "paused")])
async def test_a_halt_that_comes_while_the_window_is_read_sends_nothing(halt, ending):
    events, desktop, planner = [], FakeDesktop(), FailIfCalledPlanner()
    session = _session_with_slow_read(1, SLOWEST_READ_SEEN_S, planner, desktop, events)
    lines: asyncio.Queue[str] = asyncio.Queue()
    server = asyncio.create_task(serve(lines.get, session))
    lines.put_nowait(json.dumps({"dir": "command", "type": "start", "task": "t-halt", "text": "zoom in", "mode": "act"}) + "\n")
    await asyncio.sleep(0.1)
    lines.put_nowait(json.dumps({"dir": "command", "type": halt, "task": "t-halt"}) + "\n")
    await _wait_for(events, ending)
    await asyncio.sleep(0.1)
    assert desktop.calls == []
    assert planner.calls == 0
    lines.put_nowait("")
    await server


@pytest.mark.asyncio
async def test_a_window_that_is_never_named_leaves_the_command_to_the_agent_and_says_so_in_the_log(monkeypatch, caplog):
    monkeypatch.setattr(session_mod, "TARGET_READ_TIMEOUT_S", 0.05)
    events, desktop, planner = [], FakeDesktop(), RecordingPlanner()
    session = _session_with_slow_read(1, 0.3, planner, desktop, events)
    with caplog.at_level("WARNING", logger=session_mod.__name__):
        await session.handle(Command("start", {"task": "t-never", "text": "zoom in", "mode": "act"}))
        await _wait_for(events, "done")
    assert desktop.calls == []
    assert len(planner.queries) == 1
    assert "The window in front was not read" in caplog.text and "TimeoutError" in caplog.text
    assert "zoom in" not in caplog.text
    await session.close()


@pytest.mark.asyncio
async def test_no_window_in_front_is_said_in_the_log(caplog):
    planner, desktop, events = RecordingPlanner(), FakeDesktop(), []
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=lambda: None)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    with caplog.at_level("WARNING", logger=session_mod.__name__):
        await session.handle(Command("start", {"task": "t-none", "text": "zoom in", "mode": "act"}))
        await _wait_for(events, "done")
    assert "No window was in front for an instant command" in caplog.text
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
    """Follow-ups in other words, early partial speech, and missing/non-browser targets must stay on the planner path."""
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

    # 1. Start a normal task, then a follow_up that is no command -> follow_up must go to planner!
    await session.handle(Command("start", {"task": "t1", "text": "open docs", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(planner.queries) == 1
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab and reload", "mode": "act"}))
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

    def fake_show(name: str, titles: tuple[str, ...], wanted) -> bool:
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
async def test_a_linux_window_whose_class_is_unknown_is_for_the_planner(monkeypatch):
    """The Linux driver finds the app by its window class: without one, Session._start falls back cleanly."""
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


def _chrome_session(planner, desktop: FakeDesktop, events: list[Event], **given: Any) -> Session:
    """A session with one Chrome window in front, which every instant command finds; ``given`` goes to Session."""
    settings = {
        "driving": Driving(desktop, lambda _: None),
        "instant": True,
        "instant_target": lambda: Target("Google Chrome", window=101, title="Docs"),
        "scope": EveryApp(),
        **given,
    }
    session = Session(planner, lambda _: None, confirm=True, **settings)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    return session


async def _said(session: Session, events: list[Event], kind: str, text: str, **fields: Any) -> Event:
    """Sends a request of task "t1" and waits for its end."""
    events.clear()
    await session.handle(Command(kind, {"task": "t1", "text": text, "mode": "act", **fields}))
    return await _wait_for(events, "done")


@pytest.mark.asyncio
async def test_a_command_said_again_after_the_first_ended_runs_without_the_model():
    """The app sends whatever follows a finished task as a follow_up."""
    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await _said(session, events, "start", "next tab")
    done = await _said(session, events, "follow_up", "zoom in", previous_request="next tab", previous_summary="Shortcut sent.")
    assert [title for title, _ in desktop.calls] == ["Switch to next tab", "Zoom in"]
    assert done.fields["summary"] == "Shortcut sent."
    await session.close()


@pytest.mark.asyncio
async def test_a_task_after_a_command_that_ran_without_the_model_is_not_the_first_of_its_conversation():
    """The model's agent never saw the command, so only the session can tell."""
    events: list[Event] = []
    first: list[bool] = []

    class Planner(RecordingPlanner):
        async def run(self, query, conversation_id, on_event, authorize):
            first.append(authorize.first_task)
            return await super().run(query, conversation_id, on_event, authorize)

    session = _chrome_session(Planner(), FakeDesktop(), events)
    await _said(session, events, "start", "next tab")
    await _said(session, events, "follow_up", "打开账户设置", previous_request="next tab", previous_summary="Shortcut sent.")
    assert first == [False]
    await session.close()


@pytest.mark.asyncio
async def test_the_model_hears_once_of_a_command_that_ran_between_two_of_its_turns():
    events: list[Event] = []
    desktop = FakeDesktop()
    conversations: list[str] = []

    class Planner(RecordingPlanner):
        async def run(self, query, conversation_id, on_event, authorize):
            conversations.append(conversation_id)
            return await super().run(query, conversation_id, on_event, authorize)

    planner = Planner()
    session = _chrome_session(planner, desktop, events)
    await _said(session, events, "start", "open docs")
    await _said(session, events, "follow_up", "next tab", previous_request="open docs", previous_summary="Opened.")
    assert (len(desktop.calls), len(planner.queries)) == (1, 1)
    await _said(session, events, "follow_up", "now sum it up", previous_request="next tab", previous_summary="Shortcut sent.")
    await _said(session, events, "follow_up", "shorter", previous_request="now sum it up", previous_summary="Done.")
    assert [query.count("next tab") for query in planner.queries] == [0, 1, 0]
    assert len(set(conversations)) == 1, "the model keeps its own conversation"
    await session.close()


@pytest.mark.asyncio
async def test_the_model_hears_of_a_task_of_an_earlier_bridge_also_when_a_command_came_first():
    """The bridge can start anew between two turns, and a request after a Stop comes as a new task."""
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events)
    await _said(session, events, "follow_up", "next tab", previous_request="open docs", previous_summary="Opened.")
    assert (len(desktop.calls), planner.queries) == (1, [])
    await _said(session, events, "follow_up", "sum it up", previous_request="next tab", previous_summary="Shortcut sent.")
    query = planner.queries[0]
    assert (query.count("open docs"), query.count("next tab")) == (1, 1)
    assert query.index("open docs") < query.index("next tab") < query.index("sum it up")
    await session.close()


@pytest.mark.asyncio
async def test_the_model_hears_of_every_command_since_its_last_turn_once_and_in_order():
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, FakeDesktop(), events)
    await _said(session, events, "start", "open docs")
    await _said(session, events, "follow_up", "next tab", previous_request="open docs", previous_summary="Opened.")
    await _said(session, events, "follow_up", "zoom in", previous_request="next tab", previous_summary="Shortcut sent.")
    await _said(session, events, "follow_up", "sum it up", previous_request="zoom in", previous_summary="Shortcut sent.")
    await _said(session, events, "follow_up", "shorter", previous_request="sum it up", previous_summary="Done.")
    query = planner.queries[1]
    assert "open docs" not in query, "the model did that one itself"
    assert (query.count("next tab"), query.count("zoom in"), query.count("Carry on from there.")) == (1, 1, 1)
    assert query.index("next tab") < query.index("zoom in") < query.index("sum it up")
    assert "Earlier in this task" not in planner.queries[2]
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("first, before", [("start", 0), ("follow_up", 1)], ids=["the model's own turn", "a turn it never saw"])
async def test_retrying_a_failed_command_repeats_no_recap(first, before):
    """Retry sends the failed request again, with the recap that came with it, and nothing says that it is a retry."""
    events: list[Event] = []
    desktop = FakeDesktop(is_error=True, error_text="driver exited")
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events)
    earlier = {"previous_request": "open docs", "previous_summary": "Opened."}
    if first == "start":
        await _said(session, events, "start", "open docs")
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab", "mode": "act", **earlier}))
    await _wait_for(events, "failed")
    desktop._is_error = False
    await _said(session, events, "follow_up", "next tab", **earlier)
    await _said(session, events, "follow_up", "sum it up", previous_request="next tab", previous_summary="Shortcut sent.")
    query = planner.queries[-1]
    assert (query.count("open docs"), query.count("next tab")) == (before, 1)
    await session.close()


@pytest.mark.asyncio
async def test_a_task_resumed_twice_after_a_stop_is_recapped_each_time():
    """Each Resume after a Stop is a new task for the bridge, and brings the same recap."""
    events: list[Event] = []
    started = asyncio.Event()

    class Planner(RecordingPlanner):
        async def run(self, query, *args):
            self.queries.append(query)
            started.set()
            await asyncio.Event().wait()

    planner = Planner()
    session = _chrome_session(planner, FakeDesktop(), events)
    earlier = {"previous_request": "book flights to Paris", "previous_summary": "Stopped."}
    for task in ("t2", "t3"):
        started.clear()
        await session.handle(Command("follow_up", {"task": task, "text": "Go on", "mode": "act", **earlier}))
        await asyncio.wait_for(started.wait(), 5)
        await session.handle(Command("stop", {"task": task}))
    assert [query.count("Paris") for query in planner.queries] == [1, 1]
    await session.close()


@pytest.mark.asyncio
async def test_a_follow_up_command_whose_window_is_not_found_goes_to_the_model_with_the_turns_it_missed():
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events)
    await _said(session, events, "follow_up", "next tab", previous_request="open docs", previous_summary="Opened.")
    desktop._reply_text = f"{ABORT_PREFIX}missing"
    await _said(session, events, "follow_up", "zoom in", previous_request="next tab", previous_summary="Shortcut sent.")
    query = planner.queries[0]
    assert (query.count("open docs"), query.count("next tab"), query.count("zoom in")) == (1, 1, 1)
    await _said(session, events, "follow_up", "sum it up", previous_request="zoom in", previous_summary="Done.")
    assert "Earlier in this task" not in planner.queries[1]
    await session.close()


@pytest.mark.asyncio
async def test_the_model_hears_of_a_limited_number_of_commands_the_newest_ones():
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, FakeDesktop(), events)
    turns = session_mod.UNHEARD_MOST + 2
    await _said(session, events, "start", "next tab")
    for n in range(1, turns):
        await _said(session, events, "follow_up", "next tab", previous_request="next tab", previous_summary=f"end {n}.")
    await _said(session, events, "follow_up", "sum it up", previous_request="next tab", previous_summary=f"end {turns}.")
    assert planner.queries[0].count("Earlier in this task") == session_mod.UNHEARD_MOST
    assert '"end 2."' not in planner.queries[0] and '"end 3."' in planner.queries[0]
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_follow_up_command_sends_nothing_in_dry_run_and_guide(mode):
    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await _said(session, events, "start", "next tab")
    await session.handle(Command("set_mode", {"mode": mode}))
    await _said(session, events, "follow_up", "next tab")
    assert len(desktop.calls) == 1
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("halt", ["pause", "stop"])
async def test_a_pause_or_a_stop_before_a_follow_up_command_is_sent_holds_it_back(halt):
    """It arrives while the bridge looks up the window in front, just before the shortcut would go."""
    events: list[Event] = []
    desktop = FakeDesktop()
    looks: list[int] = []
    loop = asyncio.get_running_loop()

    def window() -> Target:
        looks.append(1)
        if len(looks) == 4:  # each command looks twice: this is the last look of the second one
            loop.call_soon_threadsafe(session.arrived, Command(halt, {"task": "t1"}))
            time.sleep(0.05)
        return Target("Google Chrome", window=101, title="Docs")

    session = _chrome_session(FailIfCalledPlanner(), desktop, events, instant_target=window)
    await _said(session, events, "start", "next tab")
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab", "mode": "act"}))
    async with asyncio.timeout(5):
        while len(looks) < 4:
            await asyncio.sleep(0.005)
    await asyncio.sleep(0.1)
    assert len(desktop.calls) == 1
    await session.handle(Command("stop", {"task": "t1"}))
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("without", [
    {"instant": False},
    {"driving": None},
    {"instant_target": None},
], ids=["switched off", "no driver", "no way to read the window in front"])
async def test_the_model_gets_every_command_where_instant_commands_cannot_run(without):
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events, **without)
    await _said(session, events, "start", "next tab")
    await _said(session, events, "follow_up", "zoom in")
    assert (len(planner.queries), desktop.calls) == (2, [])
    await session.close()


@pytest.mark.asyncio
async def test_words_typed_while_the_task_ran_are_never_a_command_of_their_own():
    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await _said(session, events, "start", "next tab")
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab", "steer": True}))
    assert [(event.type, event.fields["state"]) for event in events] == [("steer", "not_taken")]
    assert len(desktop.calls) == 1
    await session.close()


@pytest.mark.asyncio
async def test_a_command_typed_during_a_task_is_a_change_to_that_task():
    events: list[Event] = []
    heard: list[str] = []
    started, end = asyncio.Event(), asyncio.Event()

    class Planner(RecordingPlanner):
        async def run(self, *args, **kwargs):
            started.set()
            await end.wait()
            return await super().run(*args, **kwargs)

        def steer(self, text):
            heard.append(text)
            return True

    desktop = FakeDesktop()
    session = _chrome_session(Planner(), desktop, events)
    await session.handle(Command("start", {"task": "t1", "text": "open docs", "mode": "act"}))
    await asyncio.wait_for(started.wait(), 5)
    await session.handle(Command("follow_up", {"task": "t1", "text": "next tab", "steer": True}))
    end.set()
    await _wait_for(events, "done")
    assert heard == ["next tab"]
    assert desktop.calls == []
    await session.close()


@pytest.mark.asyncio
async def test_a_follow_up_command_sends_nothing_once_private_mode_was_chosen():
    events: list[Event] = []
    desktop = FakeDesktop()
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events)
    await _said(session, events, "start", "next tab")
    await session.handle(Command("private_mode", {"on": True}))
    await _said(session, events, "follow_up", "next tab")
    assert (len(desktop.calls), len(planner.queries)) == (1, 1)
    await session.close()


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

    # 2. First follow-up ("再来三次") -> planner gets recap containing original request & outcome once
    events.clear()
    await session.handle(
        Command(
            "follow_up",
            {
                "task": "t-zoom",
                "text": "再来三次",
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
    assert "再来三次" in first_query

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
        async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool = False) -> Mapping[str, Any]:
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
    expected_postwrite = not instant.supports_press_key_observe_none()
    assert tab_t.driver_timing_combined is False
    assert tab_t.input_includes_postwrite_observation is expected_postwrite

    assert zoom_t.action == "zoom_in"
    assert zoom_t.outcome == "sent"
    assert zoom_t.cua_window_lookup_ms == 8.5
    assert zoom_t.cua_input_ms == 142.3
    assert zoom_t.cua_verify_ms is None
    assert zoom_t.driver_timing_combined is False
    assert zoom_t.input_includes_postwrite_observation is expected_postwrite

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
    assert finished["next_tab"]["input_includes_postwrite_observation"] is expected_postwrite
    assert "cua_verify_ms" not in finished["zoom_in"]
    assert finished["zoom_in"]["cua_input_ms"] == 142.3
    await session.close()


@pytest.mark.asyncio
async def test_instant_stage_timing_reports_combined_driver_time_in_private_mode_and_dry_guide_not_run(monkeypatch):
    """OneApp (Private mode) forbids imports so driver_timing_combined=True is explicitly reported;
    Dry run and Guide record outcome='not_run' with zero driver calls."""
    from openskydive_bridge.instant import InstantTiming

    # On Windows a shortcut in Private mode goes to the agent (tested above): no driver time to report there.
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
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
            def press_key(self, chord: str, *, window=None, observe="default"):
                calls["press"].append((chord, window, observe))

        class FakeComputer:
            def list_windows(self, *, app_name: str):
                calls["list"] += 1
                title = "Tab A" if calls["list"] == 1 else "Tab B"
                return SimpleNamespace(
                    stop_reasons=(),
                    windows=(SimpleNamespace(app_id=7, window_ref=11, title=title, app_is_foreground=True),),
                )

            def app(self, app_id: int):
                return FakeAppHandle()

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exec(step.code, {"computer": FakeComputer()})
        content = ({"type": "text", "text": buf.getvalue()},)
        parsed = _parse_script_timings(content)
        outcome, code = _parse_outcome(content)
        assert "lookup" in parsed and parsed["lookup"] >= 0.0
        assert "input" in parsed and parsed["input"] >= 0.0
        assert calls["press"] == [(
            "ctrl+tab" if expect_verify else "cmd+=",
            11,
            "none" if step.skip_postwrite_observe else "default",
        )]
        if expect_verify:
            assert "verify" in parsed and parsed["verify"] >= 0.0
            assert (outcome, code) == ("verified", "")
        else:
            assert "verify" not in parsed
            assert (outcome, code) == ("sent", "")


# ---- #513 P0 Second PR: latency optimizations & safety boundaries --------------------------------


@pytest.mark.asyncio
async def test_observe_none_still_refused_for_model_and_external_driver_but_allowed_for_instant(monkeypatch):
    """Model code and external MCP Driver steps must never pass observe='none'; only bridge-owned Instant may."""
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer, BRIDGE_ONLY_NOTE
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.run import Run

    events: list[Event] = []
    run = Run("t-auth", events.append, keys_timeout=0.5)
    run.keys.ready()
    auth = Authorizer(
        run,
        Gate("act", EveryApp(), confirm=True),
        Confirmations(),
        Arbiter(),
        on_refused=lambda title, code: None,
    )

    # 1. Model / external code with observe="none" is strictly refused by Authorizer.
    model_code = 'computer.app("Google Chrome").press_key("ctrl+tab", window=1, observe="none")'
    refusal = await auth("Switch tab", model_code)
    assert refusal == BRIDGE_ONLY_NOTE

    # 2. Bridge-owned Instant step with observe="none" is allowed when bridge_owned=True.
    bridge_refusal = await auth("Switch tab", model_code, bridge_owned=True)
    assert bridge_refusal is None

    # 3. External Driver session step with observe="none" is refused and never touches desktop.
    desktop = FakeDesktop()
    answers: list[Any] = []
    drv_events: list[Event] = []
    session = Session(
        FailIfCalledPlanner(),
        drv_events.append,
        confirm=True,
        driving=Driving(desktop, answers.append),
        scope=EveryApp(),
    )
    await session.handle(Command("drive", {"task": "t-drv", "text": "zoom", "mode": "act"}))
    await session.handle(Command("step", {"task": "t-drv", "id": "s1", "title": "Zoom", "code": model_code}))
    for _ in range(100):
        if answers:
            break
        await asyncio.sleep(0.01)
    assert len(answers) == 1
    assert answers[0].outcome == "not_run"
    assert answers[0].note == BRIDGE_ONLY_NOTE
    assert desktop.calls == []
    await session.handle(Command("finish", {"task": "t-drv", "summary": "done"}))
    await _wait_for(drv_events, "done")
    await session.close()

    # 4. Private mode (OneApp) never uses observe="none" or window cache, even when driver supports it.
    monkeypatch.setattr(instant, "supports_press_key_observe_none", lambda: True)
    one_app_step = instant.build_step(
        instant.match("next tab"),
        target=Target("Safari", window=10, title="Home"),
        scope=OneApp("Safari"),
        platform="darwin",
        cached_binding=(1, 2),
    )
    assert one_app_step is not None
    assert one_app_step.skip_postwrite_observe is False
    assert one_app_step.used_window_cache is False
    assert "observe=" not in one_app_step.code


@pytest.mark.asyncio
async def test_instant_skip_postwrite_observe_flag_tracks_driver_support(monkeypatch):
    """InstantTiming.input_includes_postwrite_observation accurately tracks supports_press_key_observe_none()."""
    from openskydive_bridge.instant import InstantTiming, TIMING_PREFIX

    for supported in (True, False):
        monkeypatch.setattr(instant, "supports_press_key_observe_none", lambda s=supported: s)
        events: list[Event] = []
        timings: list[InstantTiming] = []
        desktop = FakeDesktop(reply_text=f"{TIMING_PREFIX}lookup=5.0 input=20.0\n{MARKER_SENT}")
        target = Target("Google Chrome", window=101, title="Docs", visible_count=1)
        session = Session(
            FailIfCalledPlanner(),
            lambda _: None,
            confirm=True,
            driving=Driving(desktop, lambda _: None),
            scope=EveryApp(),
            instant=True,
            instant_target=lambda: target,
            on_instant_timing=timings.append,
        )
        session._emit = session._to_the_app(_auto_ack_keys(session, events))
        await session.handle(Command("start", {"task": f"t-{supported}", "text": "zoom in", "mode": "act"}))
        await _wait_for(events, "done")
        assert len(desktop.calls) == 1
        assert ('observe="none"' in desktop.calls[0][1]) is supported
        assert len(timings) == 1
        assert timings[0].input_includes_postwrite_observation is (not supported)
        await session.close()


@pytest.mark.asyncio
async def test_instant_window_binding_cache_hits_on_warm_worker_and_invalidates_strictly(monkeypatch):
    """Warm-worker (app_id, window_ref) binding is reused across consecutive commands on the same window,
    preserving tab verification via worker memory, and strictly invalidates on any state/safety change."""
    from openskydive_bridge.instant import InstantTiming, BINDING_PREFIX, TIMING_PREFIX

    monkeypatch.setattr(instant, "supports_press_key_observe_none", lambda: True)

    class StatefulWorkerDesktop(FakeDesktop):
        """Simulates a real warm Python worker preserving globals across calls until reset()."""

        def __init__(self) -> None:
            super().__init__()
            self.worker_globals: dict[str, Any] = {}
            self.tab_index = 0
            self.list_calls = 0
            self.press_calls: list[tuple[int, str, int, str]] = []
            self.force_abort = False

        async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool = False) -> Mapping[str, Any]:
            self.calls.append((title, code))
            if self.force_abort:
                return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=4.0\n{ABORT_PREFIX}ambiguous"}], "isError": False}

            desktop_ref = self

            class FakeApp:
                def __init__(self, app_id: int) -> None:
                    self.app_id = app_id

                def press_key(self, chord: str, *, window: int, observe: str = "default") -> None:
                    desktop_ref.press_calls.append((self.app_id, chord, window, observe))
                    if chord in ("ctrl+tab", "ctrl+shift+tab"):
                        desktop_ref.tab_index = (desktop_ref.tab_index + 1) % 3

            class FakeComputer:
                def list_windows(self, *, app_name: str) -> Any:
                    desktop_ref.list_calls += 1
                    return SimpleNamespace(
                        stop_reasons=(),
                        windows=(SimpleNamespace(
                            app_id=42,
                            window_ref=7,
                            title=f"Tab {desktop_ref.tab_index}",
                            app_is_foreground=True,
                        ),),
                    )

                def app(self, app_id: int) -> FakeApp:
                    return FakeApp(app_id)

            self.worker_globals["computer"] = FakeComputer()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exec(code, self.worker_globals)
            return {"content": [{"type": "text", "text": buf.getvalue()}], "isError": False}

        async def reset(self) -> Mapping[str, Any]:
            self.worker_globals.clear()
            return await super().reset()

    desktop = StatefulWorkerDesktop()
    planner = RecordingPlanner()
    timings: list[InstantTiming] = []
    events: list[Event] = []
    current_target = [Target("Google Chrome", window=101, title="Tab 0", visible_count=2)]

    session = Session(
        planner,
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: current_target[0],
        on_instant_timing=timings.append,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    async def run_cmd(tid: str, text: str) -> InstantTiming:
        events.clear()
        before = len(timings)
        await session.handle(Command("start", {"task": tid, "text": text, "mode": "act"}))
        await _wait_for(events, "done")
        assert len(timings) == before + 1
        return timings[-1]

    # 1. Cold first next_tab: full lookup (miss) -> verified + populates cache
    t1 = await run_cmd("t1", "next tab")
    assert t1.window_cache_hit is False
    assert t1.outcome == "verified"
    assert t1.cua_window_lookup_ms is not None
    assert desktop.list_calls == 2  # pre-dispatch lookup + post-switch verify

    # 2. Warm second next_tab (even though tab title changed from Tab 0 -> Tab 1 inside same window!):
    # cache HIT -> 0 pre-dispatch list_windows, still verified via worker instant_last_title!
    current_target[0] = Target("Google Chrome", window=101, title="Tab 1", visible_count=2)
    t2 = await run_cmd("t2", "next tab")
    assert t2.window_cache_hit is True
    assert t2.outcome == "verified"
    assert t2.cua_window_lookup_ms is None
    assert desktop.list_calls == 3  # ONLY post-switch verify, no pre-dispatch lookup!
    assert desktop.press_calls[-1] == (42, "ctrl+tab", 7, "none")

    # 3. Warm zoom_in on same window -> cache HIT, 0 list_windows calls at all!
    current_target[0] = Target("Google Chrome", window=101, title="Tab 2", visible_count=2)
    t3 = await run_cmd("t3", "zoom in")
    assert t3.window_cache_hit is True
    assert t3.cua_window_lookup_ms is None
    assert t3.cua_verify_ms is None
    assert desktop.list_calls == 3

    # 4. Warm zoom_out with same title -> cache HIT
    t4 = await run_cmd("t4", "zoom out")
    assert t4.window_cache_hit is True
    assert desktop.list_calls == 3

    # 5. Window switch (window=101 -> window=202, same browser!) -> MUST MISS cache!
    current_target[0] = Target("Google Chrome", window=202, title="Tab 2", visible_count=2)
    t5 = await run_cmd("t5", "zoom in")
    assert t5.window_cache_hit is False
    assert t5.cua_window_lookup_ms is not None

    # 6. visible_count changes (2 -> 3) -> MUST MISS cache!
    current_target[0] = Target("Google Chrome", window=202, title="Tab 2", visible_count=3)
    t6 = await run_cmd("t6", "zoom in")
    assert t6.window_cache_hit is False

    # 7. Title changes unexpectedly after zoom -> MUST MISS cache!
    desktop.tab_index = 2
    current_target[0] = Target("Google Chrome", window=202, title="Tab 0", visible_count=3)
    # Sync mock window title so lookup succeeds cleanly on the new page
    desktop.tab_index = 0
    t7 = await run_cmd("t7", "zoom in")
    assert t7.window_cache_hit is False
    assert t7.outcome == "sent"
    assert session._instant_cache is not None

    # 8. Stop clears cache -> next command misses, then repopulates cache!
    await session.handle(Command("stop", {"task": "t7"}))
    assert session._instant_cache is None
    t8 = await run_cmd("t8", "zoom in")
    assert t8.window_cache_hit is False
    assert t8.outcome == "sent"

    # 9. Worker reset invalidates cache even if session cache wasn't manually cleared!
    assert session._instant_cache is not None
    await session._driving.worker.reset()
    t9 = await run_cmd("t9", "zoom in")
    assert t9.window_cache_hit is False

    # 10. Planner task (_ask) clears cache!
    assert session._instant_cache is not None
    events.clear()
    await session.handle(Command("start", {"task": "t-plan", "text": "open settings", "mode": "act"}))
    await _wait_for(events, "done")
    assert session._instant_cache is None

    # 11. TTL expiry invalidates cache!
    t10 = await run_cmd("t10", "zoom in")
    assert session._instant_cache is not None
    stale = session._instant_cache
    session._instant_cache = instant.CachedWindowBinding(
        app=stale.app,
        os_window=stale.os_window,
        title=stale.title,
        visible_count=stale.visible_count,
        app_id=stale.app_id,
        window_ref=stale.window_ref,
        worker_token=stale.worker_token,
        holds=stale.holds,
        saved_at=stale.saved_at - instant.WINDOW_CACHE_TTL_S - 1.0,
        match_title=stale.match_title,
    )
    t11 = await run_cmd("t11", "zoom in")
    assert t11.window_cache_hit is False

    # 12. In-script abort clears cache!
    assert session._instant_cache is not None
    desktop.force_abort = True
    # Force cache miss via window change so full script runs and aborts
    current_target[0] = Target("Google Chrome", window=303, title="Tab 2", visible_count=3)
    t12 = await run_cmd("t12", "zoom in")
    assert t12.outcome == "abort"
    assert session._instant_cache is None

    await session.close()


def test_the_mac_app_in_front_is_asked_for_each_time(monkeypatch):
    shown = [("0x1", '"CFBundleIdentifier"="com.google.Chrome"\n"pid"=4321\n'), ("0x2", f'"CFBundleIdentifier"="{instant.OWN_BUNDLE_ID}"\n"pid"=5\n'),
             ("0x3", '"CFBundleIdentifier"="com.apple.TextEdit"\n"pid"=77\n'), ("", "")]
    monkeypatch.setattr(instant, "_lsappinfo", lambda what, *_: shown[0][0] if what == "front" else shown.pop(0)[1])
    assert [instant._mac_front_state() for _ in range(4)] == [("app", 4321), ("own", None), ("app", 77), ("unknown", None)]


@pytest.mark.asyncio
async def test_patched_computer_use_press_key_observe_none_skips_postwrite_observation():
    """When computer-use with patch 0002 is installed, App.press_key(..., observe='none') skips
    WriteWithObservation while default press_key still observes."""
    computer_mod = pytest.importorskip("computer_use.client.computer")
    obs_mod = pytest.importorskip("computer_use.interaction.write.request.observation")

    if "observe" not in inspect.signature(computer_mod.App.press_key).parameters:
        pytest.skip("installed computer-use does not include patch 0002 observe parameter")

    # Verify WriteWithObservation.observe() returns observation_status='not_requested' for intent.kind=='key'
    # when POSTWRITE_VIEW is 'none', even when the owner has an active instance directory.
    class FakeBody:
        contract = SimpleNamespace(effects=frozenset())

    class FakeController:
        port = SimpleNamespace(platform="macos")

    wrapper = obs_mod.WriteWithObservation(FakeController(), FakeBody())
    fake_request = SimpleNamespace(
        owner=SimpleNamespace(_instance=SimpleNamespace(directory={"platform": "macos"}, anchor=None)),
        intent=SimpleNamespace(kind="key"),
    )
    token = obs_mod.POSTWRITE_VIEW.set("none")
    try:
        outcome = await wrapper.observe(fake_request, obs_mod.ObservedAction({"status": "dispatched"}), "ok", None)
    finally:
        obs_mod.POSTWRITE_VIEW.reset(token)

    assert outcome.observation_status == "not_requested"
    assert outcome.observation is None


@pytest.mark.asyncio
@pytest.mark.parametrize("platform_key", ["darwin", "win32"])
async def test_warm_cached_tab_switch_verification_uses_current_rechecked_title_not_stale_worker_title(
    monkeypatch, platform_key
):
    """PR #527 review regression: warm cached tab switches must verify against the current command's
    rechecked title (never a stale title from an earlier command), normalize surrounding/blank whitespace
    on post-action catalogue titles, and emit 'sent' when no trustworthy pre-action title is available."""
    from openskydive_bridge.instant import InstantTiming

    monkeypatch.setattr(instant, "supports_press_key_observe_none", lambda: True)
    monkeypatch.setattr(session_mod, "PLATFORM", platform_key)

    class ControlledTabDesktop(FakeDesktop):
        def __init__(self) -> None:
            super().__init__()
            self.worker_globals: dict[str, Any] = {}
            self.driver_title = "Tab A"
            self.next_title_after_press: str | None = None
            self.list_calls = 0

        async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool = False) -> Mapping[str, Any]:
            self.calls.append((title, code))
            desktop_ref = self

            class FakeApp:
                def press_key(self, chord: str, *, window: int, observe: str = "default") -> None:
                    if desktop_ref.next_title_after_press is not None:
                        desktop_ref.driver_title = desktop_ref.next_title_after_press

            class FakeComputer:
                def list_windows(self, *, app_name: str) -> Any:
                    desktop_ref.list_calls += 1
                    return SimpleNamespace(
                        stop_reasons=(),
                        windows=(SimpleNamespace(
                            app_id=42,
                            window_ref=7,
                            title=desktop_ref.driver_title,
                            app_is_foreground=True,
                        ),),
                    )

                def app(self, app_id: int) -> FakeApp:
                    return FakeApp()

            self.worker_globals["computer"] = FakeComputer()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exec(code, self.worker_globals)
            return {"content": [{"type": "text", "text": buf.getvalue()}], "isError": False}

    desktop = ControlledTabDesktop()
    timings: list[InstantTiming] = []
    events: list[Event] = []
    current_target = [Target("Google Chrome", window=101, title="Tab A", visible_count=1)]

    session = Session(
        FailIfCalledPlanner(),
        lambda _: None,
        confirm=True,
        driving=Driving(desktop, lambda _: None),
        scope=EveryApp(),
        instant=True,
        instant_target=lambda: current_target[0],
        on_instant_timing=timings.append,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))

    async def run_tab(tid: str) -> InstantTiming:
        events.clear()
        before = len(timings)
        await session.handle(Command("start", {"task": tid, "text": "next tab", "mode": "act"}))
        await _wait_for(events, "done")
        assert len(timings) == before + 1
        return timings[-1]

    # 1. Seed warm window binding cache on Tab A (switches Tab A -> Tab A2)
    desktop.driver_title = "Tab A"
    desktop.next_title_after_press = "Tab A2"
    t0 = await run_tab("t0")
    assert t0.window_cache_hit is False
    assert t0.outcome == "verified"

    # 2. User manually switches to Tab B in the same window; next shortcut is a NO-OP (stays on Tab B).
    # Must NOT falsely report 'verified' by comparing Tab B against cached Tab A2!
    current_target[0] = Target("Google Chrome", window=101, title="Tab B", visible_count=1)
    desktop.driver_title = "Tab B"
    desktop.next_title_after_press = "Tab B"
    t1 = await run_tab("t1")
    assert t1.window_cache_hit is True
    assert t1.outcome == "sent"

    # 3. Reverse case: user is on Tab B and shortcut genuinely switches BACK to previously seen Tab A2.
    # Must report 'verified' because current rechecked title (Tab B) != post-action title (Tab A2)!
    current_target[0] = Target("Google Chrome", window=101, title="Tab B", visible_count=1)
    desktop.driver_title = "Tab B"
    desktop.next_title_after_press = "Tab A2"
    t2 = await run_tab("t2")
    assert t2.window_cache_hit is True
    assert t2.outcome == "verified"

    # 4. Surrounding whitespace on an unchanged catalogue title (" Tab B " vs stripped "Tab B")
    # must be normalized and report 'sent', not 'verified'.
    current_target[0] = Target("Google Chrome", window=101, title="Tab B", visible_count=1)
    desktop.driver_title = " Tab B "
    desktop.next_title_after_press = " Tab B "
    t_ws = await run_tab("t-ws")
    assert t_ws.window_cache_hit is True
    assert t_ws.outcome == "sent"

    # 5. Whitespace-only post-action title is insufficient evidence to verify a switch -> 'sent'.
    current_target[0] = Target("Google Chrome", window=101, title="Tab B", visible_count=1)
    desktop.driver_title = "Tab B"
    desktop.next_title_after_press = "   \t  "
    t_blank = await run_tab("t-blank")
    assert t_blank.window_cache_hit is True
    assert t_blank.outcome == "sent"

    # 6. Middle-ellipsis truncated unchanged title on a cached no-op must report 'sent', not 'verified'.
    full_title = "Very Long Document Title - Google Chrome"
    current_target[0] = Target("Google Chrome", window=101, title=full_title, visible_count=1)
    desktop.driver_title = "Very Long Document…Chrome"
    desktop.next_title_after_press = "Very Long Document…Chrome"
    t3 = await run_tab("t3")
    assert t3.window_cache_hit is True
    assert t3.outcome == "sent"

    # 7. No trustworthy pre-action title (target.title is None, e.g. macOS without Screen Recording):
    # warm cached tab switch must report 'sent' only and skip post-action list_windows.
    before_lists = desktop.list_calls
    current_target[0] = Target("Google Chrome", window=101, title=None, visible_count=1)
    desktop.driver_title = "Tab C"
    desktop.next_title_after_press = "Tab D"
    t4 = await run_tab("t4")
    assert t4.window_cache_hit is True
    assert t4.outcome == "sent"
    assert desktop.list_calls == before_lists

    await session.close()


@pytest.mark.asyncio
async def test_jiuwen_agent_gated_refuses_model_observe_none_without_bridge_owned():
    """PR #527 review regression: ordinary model-generated code going through JiuwenAgent._gated
    (without bridge_owned=True) must still be refused with BRIDGE_ONLY_NOTE."""
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer, BRIDGE_ONLY_NOTE
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.run import Run

    events: list[Event] = []
    run = Run("t-jiuwen-gate", events.append, keys_timeout=0.5)
    run.keys.ready()
    auth = Authorizer(
        run,
        Gate("act", EveryApp(), confirm=True),
        Confirmations(),
        Arbiter(),
        on_refused=lambda title, code: None,
    )
    agent = JiuwenAgent({})
    agent._authorize = auth  # noqa: SLF001

    model_code = 'computer.app("Google Chrome").press_key("ctrl+tab", window=1, observe="none")'
    # Ordinary model call through _gated cannot opt out of observation checks.
    assert await agent._gated("Switch tab", model_code) == BRIDGE_ONLY_NOTE  # noqa: SLF001
    # Explicit bridge_owned=True forwards cleanly to Authorizer.
    assert await agent._gated("Switch tab", model_code, bridge_owned=True) is None  # noqa: SLF001



RECEIPT = {"effects": [{"stage": "input", "device": "keyboard", "transport": "globalHID", "state": "invoked"}]}


async def _instant_on_windows(monkeypatch, desktop, **options):
    """What the app hears when the person says "next tab" with the Windows step and this desktop."""
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    target = Target("Google Chrome", window=42, title="Docs", program="chrome")
    events: list[Event] = []
    planner = FailIfCalledPlanner()
    session = Session(
        planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
        instant=True, instant_target=lambda: target, **options,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t-win", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")
    return session, events, planner


@pytest.mark.asyncio
@pytest.mark.parametrize("observe_none", (True, False))
async def test_a_command_with_real_keys_runs_unasked_and_its_receipt_counts_as_expected(monkeypatch, caplog, observe_none):
    monkeypatch.setattr(instant, "supports_press_key_observe_none", lambda: observe_none)

    class Receipts(FakeDesktop):
        async def call(self, title, code, **options):
            return {**await super().call(title, code, **options), "structuredContent": RECEIPT}

    desktop = Receipts(reply_text=MARKER_SENT)
    session, events, planner = await _instant_on_windows(monkeypatch, desktop)
    assert [event.type for event in events].count("confirm") == 0
    assert len(desktop.calls) == 1 and desktop.real_keys == ["ctrl+tab"]
    assert planner.calls == 0
    assert "was not recognised as doing so" not in caplog.text
    assert session._authorize._missed is False  # noqa: SLF001 - later steps would each be asked about
    await session.close()


@pytest.mark.asyncio
async def test_a_command_with_real_keys_waits_until_the_bar_gave_the_keyboard_back(monkeypatch):
    """Typed in the bar, the command runs while the bar still has the keyboard: the driver would send nothing."""
    looks = iter((True, True))
    waited = []

    def bar_in_front():
        waited.append(next(looks, False))
        return waited[-1]

    class AfterTheWait(FakeDesktop):
        async def call(self, title, code, **options):
            assert waited == [True, True, False]
            return await super().call(title, code, **options)

    desktop = AfterTheWait(reply_text=MARKER_SENT)
    session, _, _ = await _instant_on_windows(monkeypatch, desktop, bar_in_front=bar_in_front)
    assert len(desktop.calls) == 1
    await session.close()


@pytest.mark.asyncio
async def test_only_a_step_with_real_keys_may_use_the_persons_keyboard_unannounced():
    """Any other receipt of it makes every later input step count, as before: a step the gate did not see through."""
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.run import Run

    looks: list[bool] = []

    def authorizer():
        run = Run("t", lambda _: None, keys_timeout=0.5)
        run.keys.ready()
        return Authorizer(run, Gate("act", EveryApp(), confirm=True), Confirmations(), Arbiter(),
                          on_refused=lambda title, code: None, bar_in_front=lambda: looks.append(False) or False)

    def receipt(auth):
        auth.step_ended("tool_result", {"result": RECEIPT})
        return auth._missed  # noqa: SLF001

    own = 'computer.app(3).press_key("ctrl+tab", window=7, observe="none")'
    assert receipt(authorizer())  # of no step it knows
    quiet = authorizer()
    assert await quiet("Next tab", own, bridge_owned=True) is None
    assert looks == [] and receipt(quiet)
    real = authorizer()
    assert await real("Next tab", own, bridge_owned=True) is None
    await real.real_keys_next()
    assert looks == [False] and not receipt(real)
    assert receipt(real)  # that step alone
    never_sent = authorizer()
    assert await never_sent("Next tab", own, bridge_owned=True) is None
    await never_sent.real_keys_next()
    assert await never_sent("Next tab", own, bridge_owned=True) is None
    assert receipt(never_sent)  # not the one after it either


@pytest.mark.asyncio
async def test_the_bar_that_keeps_the_keyboard_leaves_the_command_to_the_driver_which_refuses_it(monkeypatch):
    """The person types on in the bar: after BRING_LIMIT the step goes, the driver sends nothing, and the agent gets it."""
    monkeypatch.setattr(authorizer_mod, "BRING_LIMIT", 0.1)
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    looks: list[bool] = []
    events: list[Event] = []
    planner = RecordingPlanner()
    desktop = FakeDesktop(is_error=True, error_text=REFUSED)
    session = Session(
        planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
        instant_target=lambda: Target("Google Chrome", window=42, title="Docs", program="chrome"),
        bar_in_front=lambda: looks.append(True) or True,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t-win", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done")
    assert len(looks) > 1 and desktop.real_keys == ["ctrl+tab"] and len(planner.queries) == 1
    assert session._authorize._missed is False  # noqa: SLF001
    await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ("pause", "stop"))
async def test_a_pause_or_a_stop_while_the_bar_has_the_keyboard_sends_nothing(monkeypatch, change):
    """A pause or a stop during that wait: the step, and what it was allowed, are gone."""
    monkeypatch.setattr(authorizer_mod, "BRING_LIMIT", 5.0)
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    waiting = asyncio.Event()
    events: list[Event] = []
    desktop = FakeDesktop()
    session = Session(
        FailIfCalledPlanner(), lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
        instant=True, instant_target=lambda: Target("Google Chrome", window=42, title="Docs", program="chrome"),
        bar_in_front=lambda: waiting.set() or True,
    )
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t-win", "text": "next tab", "mode": "act"}))
    await asyncio.wait_for(waiting.wait(), 2)
    await session.handle(Command(change, {"task": "t-win"}))
    await asyncio.sleep(0.2)
    assert desktop.calls == [] and desktop.real_keys == []
    await session.close()


@pytest.mark.parametrize("title, shown", (("Docs - Google Chrome ", "Docs - Google Chrome"), ("  ", None)))
def test_windows_reads_the_browser_under_the_bar_with_its_program(monkeypatch, title, shown):
    """The command was typed in openSkydive's bar, which is then in front."""

    class Show:
        def __init__(self, user32, kernel32):
            pass

        def _program(self, window):
            return instant.OWN_PROGRAM

        def _listed(self):
            return [(1, "openSkydive", instant.OWN_PROGRAM), (42, title, "chrome")]

    monkeypatch.setattr(instant, "_user32", lambda: SimpleNamespace(GetForegroundWindow=lambda: 1, IsWindowEnabled=lambda window: True))
    monkeypatch.setattr(instant, "_kernel32", lambda: SimpleNamespace())
    monkeypatch.setattr(instant, "_declare_show", lambda user32, kernel32: None)
    monkeypatch.setattr(instant, "WindowsShow", Show)
    monkeypatch.setattr(instant, "instant_window", lambda user32, window, cloaked: True)
    read = instant._win_target_reader()  # noqa: SLF001
    assert read is not None and read() == Target("Google Chrome", window=42, title=shown, program="chrome")



TERMINAL_OPEN = Apps(commands=frozenset({"terminal"}), others=frozenset({"google chrome"}), open=True)


@pytest.mark.asyncio
async def test_a_command_in_a_row_reaches_the_browser_while_a_terminal_is_open(monkeypatch):
    """The second one uses the window that the first one found, which its code names by the driver's number only."""
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    desktop, events = FakeDesktop(reply_text=f"{instant.BINDING_PREFIX}app_id=5 window_ref=2\n{MARKER_SENT}"), []
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events, runs_commands=lambda: TERMINAL_OPEN)
    await _said(session, events, "start", "zoom in")
    second = await _said(session, events, "follow_up", "zoom in")
    await session.close()
    assert len(desktop.calls) == 2 and "computer.app(5)" in desktop.calls[1][1] and planner.queries == []
    assert second.fields["summary"] == "Shortcut sent."


@pytest.mark.asyncio
async def test_a_command_in_a_row_is_asked_about_once_its_app_runs_commands(monkeypatch):
    """The number stands for the app by its name, which is judged anew for each command."""
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    desktop, events = FakeDesktop(reply_text=f"{instant.BINDING_PREFIX}app_id=5 window_ref=2\n{MARKER_SENT}"), []
    apps = [TERMINAL_OPEN]
    session = _chrome_session(RecordingPlanner(), desktop, events, runs_commands=lambda: apps[0])
    await _said(session, events, "start", "zoom in")
    apps[0] = Apps(commands=frozenset({"terminal", "google chrome"}), open=True)
    events.clear()
    await session.handle(Command("follow_up", {"task": "t1", "text": "zoom in", "mode": "act"}))
    question = await _wait_for(events, "confirm")
    await session.close()
    assert "Google Chrome" in question.fields["question"] and len(desktop.calls) == 1


@pytest.mark.parametrize("cached, named", ((None, []), ((5, 2), [(5, "Google Chrome")]), ((0, 0), [(0, "Google Chrome")])))
def test_only_a_number_from_an_earlier_command_is_named(cached, named):
    step = build_step(match("zoom in"), target=Target("Google Chrome", window=101), scope=EveryApp(), platform="darwin",
                      cached_binding=cached)
    told = []
    instant_agent._name_app(SimpleNamespace(app_is=lambda number, name: told.append((number, name))), step)
    instant_agent._name_app(lambda title, code: None, step)  # a stand-in that judges no apps
    assert told == named


@pytest.mark.parametrize("words", ["scroll to the top", "scroll to the bottom"])
async def test_no_windows_scroll_key_without_focus_evidence(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    monkeypatch.setattr(instant.driver_patches, "offers_real_keys", lambda: True)
    events: list[Event] = []
    desktop, planner = FakeDesktop(), RecordingPlanner()
    session = _chrome_session(planner, desktop, events)
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(events, "done")
    assert desktop.real_keys == [] and len(planner.queries) == 1
    await session.close()
