import asyncio
from collections.abc import Callable

import pytest

from openskydive_bridge import close_app, session
from openskydive_bridge.driver import Driving
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_close_window import Desk
from tests.test_local_answers import Told, _wait_for
from tests.test_mac_theme import WaitingPlanner


def ready(monkeypatch: pytest.MonkeyPatch, desk: Desk, system: str) -> Told:
    monkeypatch.setattr(session, "PLATFORM", system)
    trial = Told(confirm=False)
    trial.session._driving = Driving(desk, lambda _: None)
    return trial


async def ended(trial: Told, words: str = "close Calculator") -> Event:
    """How a typed close ends in Normal mode, which asks nothing on the way."""
    await trial.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    event = await _wait_for(trial._events, "done", "failed", "stopped", "incomplete")
    assert not [event for event in trial._events if event.type == "confirm"]
    return event


class Looks(Desk):
    """Holds the ``nth`` look for the window until ``go`` is set."""

    def __init__(self, nth: int, found: tuple = ("one", "Calculator", 7, 3)) -> None:
        super().__init__(found)
        self.nth, self.looks = nth, 0

    async def call(self, title: str, code: str, **more: object) -> dict:
        if title == close_app.FIND_TITLE:
            self.looks += 1
            if self.looks == self.nth:
                self.at.set()
                await self.go.wait()
        return await super().call(title, code, **more)


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["win32", "darwin"])
@pytest.mark.parametrize("words", ["close Calculator", "关闭Calculator"])
async def test_normal_mode_closes_without_a_question(monkeypatch: pytest.MonkeyPatch, words: str, system: str) -> None:
    trial = ready(monkeypatch, desk := Desk(("one", "Calculator", 7, 3)), system)
    try:
        event = await ended(trial, words)
        assert event.type == "done" and "Calculator" in event.fields["summary"]
        assert desk.closes == 1 and not trial.planner.queries
        assert desk.calls[-1][1] == close_app.close_code(close_app.Found("one", "Calculator", 7, 3))
    finally:
        await trial.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("words", "told"), [
    ("close Calculator", "Closed the Calculator window used last. Windows still open: 2"),
    ("关闭Calculator", "已关闭最近用的Calculator窗口，还剩 2 个窗口")])
async def test_the_user_hears_which_of_several_windows_was_closed(monkeypatch: pytest.MonkeyPatch, words: str, told: str) -> None:
    trial = ready(monkeypatch, desk := Desk(("one", "Calculator", 7, 3, "", 2)), "win32")
    try:
        assert (await ended(trial, words)).fields["summary"] == told and desk.closes == 1
    finally:
        await trial.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["window", "app", "several", "pause", "private", "stop"])
async def test_only_the_window_found_first_can_close(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    trial = ready(monkeypatch, desk := Looks(2), "win32")
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": "close Calculator", "mode": "act"}))
        await asyncio.wait_for(desk.at.wait(), 2)
        match change:
            case "window":
                desk.found = ("one", "Calculator", 7, 4)
            case "app":
                desk.found = ("one", "Calculator", 8, 3)
            case "several":
                desk.found = ("several", "", 0, 0)
            case "private":
                await trial.session.handle(Command("private_mode", {"on": True}))
                await trial.session.handle(Command("private_mode", {"on": False}))
            case "stop" | "pause":
                await trial.session.handle(Command(change, {"task": "t"}))
                if change == "pause":
                    await trial.session.handle(Command("resume", {"task": "t"}))
        desk.go.set()
        await _wait_for(trial._events, "done", "failed", "stopped", "incomplete")
        assert not desk.closes and not trial.planner.queries
    finally:
        desk.go.set()
        await trial.session.close()


@pytest.mark.asyncio
async def test_safe_mode_leaves_the_close_to_the_task_that_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "PLATFORM", "win32")
    trial = Told()
    trial.session._driving = Driving(desk := Desk(("one", "Calculator", 7, 3)), lambda _: None)
    await trial.says("close Calculator")
    assert not desk.closes and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["missing", "ambiguous", "unmatched", "lookup", "linux", "partial", "scope", "all", "off"])
async def test_a_request_that_cannot_bind_goes_to_the_planner(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    monkeypatch.setattr(session, "PLATFORM", "linux" if reason == "linux" else "darwin")
    trial = Told(confirm=False, confirm_all=reason == "all", instant=reason != "off", scope=OneApp("Notes") if reason == "scope" else EveryApp())
    found = {"missing": ("none", "", 0, 0), "ambiguous": ("several", "", 0, 0), "unmatched": ("one", "Other", 7, 3)}
    desk = Desk(found.get(reason, ("one", "Calculator", 7, 3)))
    desk.find_fails = reason == "lookup"
    trial.session._driving = Driving(desk, lambda _: None)
    await trial.says("close Calculator then type hi" if reason == "partial" else "close Calculator")
    assert not desk.closes and len(trial.planner.queries) == 1
    assert bool(desk.calls) == (reason in {*found, "lookup"})


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_reads_no_window(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    trial = ready(monkeypatch, desk := Desk(), "darwin")
    trial.mode = mode
    await trial.says("close Calculator")
    assert not trial.planner.queries and not desk.calls and "Calculator" in trial.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["still_open", "error", "unsure"])
async def test_a_save_prompt_or_driver_error_never_repeats_a_close(monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    desk = Desk(("one", "Calculator", 7, 3), came=outcome)
    trial = ready(monkeypatch, desk, "win32")
    try:
        event = await ended(trial)
        assert event.type == "failed" and desk.closes == 1 and not trial.planner.queries
    finally:
        await trial.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["close tab", "close this tab", "close the current tab", "关闭标签页", "关闭当前标签页"])
async def test_tab_requests_skip_the_app_lookup(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    trial = ready(monkeypatch, desk := Desk(), "darwin")
    trial.mode = "dry"
    await trial.says(words)
    assert not desk.calls and not trial.planner.queries
    assert "Calculator" not in trial.said[0] and "window" not in trial.said[0] and "窗口" not in trial.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["closed", "timeout"])
async def test_a_queued_driver_call_cannot_outlive_the_request(monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    desk = Desk(("one", "Calculator", 7, 3))
    trial = ready(monkeypatch, desk, "darwin")
    pending = []

    async def record(title: str, code: str, timeout: float, may: Callable[[], bool]) -> dict | None:
        if title == close_app.CLOSE_TITLE:
            pending.append(may)
            if outcome == "timeout":
                return None
        return await desk.call(title, code)

    monkeypatch.setattr(trial.session, "_ask_driver", record)
    try:
        await ended(trial)
        assert len(pending) == 1 and not pending[0]()
    finally:
        await trial.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["private", "pause", "mode", "background", "ended"])
async def test_interrupted_first_lookup_never_asks_or_closes(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    desk = Desk(("one", "Calculator", 7, 3), wait_at=close_app.FIND_TITLE)
    trial = ready(monkeypatch, desk, "darwin")
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": "close Calculator", "mode": "act"}))
        await asyncio.wait_for(desk.at.wait(), 2)
        if change == "ended":
            trial.session.input_ended()
        elif change == "background":
            await trial.session.handle(Command("set_mode", {"mode": "act", "background": True}))
        elif change == "mode":
            await trial.session.handle(Command("set_mode", {"mode": "dry"}))
        elif change == "pause":
            await trial.session.handle(Command("pause", {"task": "t"}))
            await trial.session.handle(Command("resume", {"task": "t"}))
        else:
            await trial.session.handle(Command("private_mode", {"on": True}))
        desk.go.set()
        event = await _wait_for(trial._events, "done", "failed", "confirm")
        assert not desk.closes and event.type != "confirm" and not trial.planner.queries
    finally:
        desk.go.set()
        await trial.session.close()


@pytest.mark.asyncio
async def test_window_without_an_app_name_never_reads_the_app_list(monkeypatch: pytest.MonkeyPatch) -> None:
    trial = ready(monkeypatch, desk := Desk(), "darwin")
    await trial.says("close window")
    assert not desk.calls and len(trial.planner.queries) == 1


@pytest.mark.asyncio
async def test_a_change_reaches_the_planner_after_an_ambiguous_match(monkeypatch: pytest.MonkeyPatch) -> None:
    trial = ready(monkeypatch, desk := Desk(("several", "", 0, 0)), "darwin")
    planner = WaitingPlanner()
    trial.session._agent = planner
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": "close Calculator", "mode": "act"}))
        await asyncio.wait_for(planner.started.wait(), 2)
        await trial.session.handle(Command("follow_up", {"task": "t", "text": "Leave it alone", "steer": True}))
        assert (await _wait_for(trial._events, "steer")).fields["state"] == "taken"
        assert len(planner.steered) == 1 and not desk.closes
    finally:
        planner.release.set()
        await trial.session.close()
