"""What the person reads when an instant command failed, and in Guide mode: plain words, in their language."""

import asyncio
import json
import logging
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from openskydive_bridge import authorizer, driver_patches, session as session_mod
from openskydive_bridge.commands import ALL
from openskydive_bridge.commands.shortcut import chord_of, shown_keys
from openskydive_bridge.instant import MARKER_PRESSED, Target, plan
from openskydive_bridge.instant_agent import InstantAgent, _failure
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.runs_commands import Apps
from openskydive_bridge.scope import EveryApp

from .test_instant import FailIfCalledPlanner, FakeDesktop, RecordingPlanner, _chrome_session, _wait_for

KEY = "sk-" + "a1" * 12
RAW = f"ComputerUseError: key_press failed in window 4242\nwith {KEY}\nEffect: possible"
NOT_FINISHED = {"next tab": "openSkydive could not finish this command: Switch to next tab.",
                "下一个标签页": "openSkydive 未能完成此命令：切换到下一个标签页。"}
UNSURE = {"next tab": "This command may or may not have run: Switch to next tab.", "下一个标签页": "此命令可能已执行，也可能没有：切换到下一个标签页。"}


@pytest.fixture(autouse=True)
def _a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


class DeadDriver(FakeDesktop):
    """Its call never comes back with an answer: the connection is gone."""

    def __init__(self, error: Exception):
        super().__init__()
        self.error = error

    async def call(self, title, code, *, real_keys=None, front_keys=False):
        raise self.error


class NoDriver(FakeDesktop):
    def __init__(self, said: str):
        super().__init__()
        self.said = said

    def turn(self):
        raise RuntimeError(self.said)


async def ended(desktop: FakeDesktop, text: str, mode: str, kind: str) -> Event:
    events: list[Event] = []
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await session.handle(Command("start", {"task": "t", "text": text, "mode": mode}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    assert end.type == kind
    return end


@pytest.mark.parametrize("words", NOT_FINISHED)
@pytest.mark.parametrize("desktop, said, detail, in_log", (
    (lambda: FakeDesktop(is_error=True, error_text=RAW), UNSURE, "after.mayHaveChanged", True),
    (lambda: FakeDesktop(is_error=True, error_text=""), UNSURE, "after.mayHaveChanged", False),
    (lambda: DeadDriver(RuntimeError(RAW)), NOT_FINISHED, "after.mayHaveChanged", True),
    (lambda: NoDriver(RAW), NOT_FINISHED, "after.nothingChanged", True),
), ids=("it says no", "it says nothing", "it is gone", "it does not start"))
async def test_a_failed_command_says_which_one_was_not_finished_and_the_log_has_the_drivers_words(desktop, said, detail, in_log, words, caplog):
    with caplog.at_level(logging.WARNING):
        failed = await ended(desktop(), words, "act", "failed")
    reason = failed.fields["reason"]
    assert reason == said[words]
    assert reason.say == {"code": "failed.instantUnsure" if said == UNSURE else "failed.instantFailed", "values": {"title": {"code": "step.nextTab", "values": {}}}}
    assert failed.fields["detail"].code == detail
    assert ("window 4242" in caplog.text) is in_log and KEY not in caplog.text


@pytest.mark.parametrize("words, code, said", (
    ("Effect: none", "computer.app('A').press_key('x')", NOT_FINISHED), ("Effect: possible", "computer.app('A').press_key('x')", UNSURE), ("", "computer.app('A').press_key('x')", UNSURE),
    (f"{MARKER_PRESSED}\nEffect: none", f"print('{MARKER_PRESSED}')", UNSURE),  # the key went out, and a later call did nothing
))
def test_only_a_command_that_surely_did_nothing_is_called_unfinished(words, code, said):
    """Else the person says it again, and it runs twice."""
    step = replace(plan("next tab", target=Target("Google Chrome", window=101, title="Docs"), scope=EveryApp(), platform="darwin"), code=code)
    assert str(_failure(step, ({"type": "text", "text": f"another key came between\n{words}"},))) == said["next tab"]


async def test_what_the_driver_needs_from_the_person_is_still_said():
    unpatched = Message("failed.unpatched", names="0063")
    failed = await ended(DeadDriver(RuntimeError(unpatched)), "next tab", "act", "failed")
    assert failed.fields["reason"].say == unpatched.say


@pytest.mark.parametrize("platform, words, said", (
    ("darwin", "next tab", "Press Ctrl+Tab to switch to next tab."),
    ("darwin", "new tab", "Press Cmd+T to open a new tab."),
    ("win32", "new tab", "Press Ctrl+T to open a new tab."),
    ("darwin", "新建标签页", "按 Cmd+T 可新建标签页。"),
    ("win32", "新建标签页", "按 Ctrl+T 可新建标签页。"),
    ("win32", "scroll to the top", "Press Home to scroll to the top."),
    ("win32", "滚动到底部", "按 End 可滚动到底部。"),
))
async def test_guide_says_which_keys_to_press_on_this_system(platform, words, said, monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", platform)
    desktop = FakeDesktop()
    done = await ended(desktop, words, "guide", "done")
    assert done.fields["summary"] == said and desktop.calls == []


async def test_a_dry_run_keeps_its_sentence():
    assert (await ended(FakeDesktop(), "next tab", "dry", "done")).fields["summary"] == "Dry run: Switch to next tab (nothing clicked or pressed)."
    assert (await ended(FakeDesktop(), "下一个标签页", "dry", "done")).fields["summary"] == "预览完成：切换到下一个标签页（未执行）。"


def test_keys_are_written_as_on_the_keyboard():
    written = {keys: shown_keys(keys) for command in ALL.values() for way in command.keys.values() if (keys := chord_of(way)) and ("+" not in keys or len(keys) > 6)}
    assert written == {
        "ctrl+tab": "Ctrl+Tab", "ctrl+shift+tab": "Ctrl+Shift+Tab", "cmd+shift+t": "Cmd+Shift+T", "ctrl+shift+t": "Ctrl+Shift+T",
        "alt+left": "Alt+←", "alt+right": "Alt+→", "cmd+shift+h": "Cmd+Shift+H", "alt+home": "Alt+Home", "cmd+shift+j": "Cmd+Shift+J",
        "home": "Home", "end": "End", "cmd+shift+z": "Cmd+Shift+Z", "ctrl+shift+z": "Ctrl+Shift+Z"}
    assert [shown_keys(keys) for keys in ("cmd+[", "ctrl+-", "cmd+=")] == ["Cmd+[", "Ctrl+-", "Cmd+="]


class Reads:
    """The browser in front; the second look, right before the keys are sent, does what ``second`` does."""

    def __init__(self, second):
        self.second, self.looks = second, 0

    def __call__(self) -> Target:
        self.looks += 1
        if self.looks == 2:
            self.second()
        return Target("Google Chrome", window=101, title="Docs")


def _fails() -> None:
    raise OSError("no window list")


async def test_a_window_that_cannot_be_read_again_is_told_with_its_code():
    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events, instant_target=Reads(_fails))
    await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act"}))
    done = await _wait_for(events, "done")
    await session.close()
    assert done.fields["summary"].say == Message("done.windowUnread").say and desktop.calls == []


INTERRUPTED = {"next tab": "Not run: the task was interrupted before anything was sent.",
               "下一个标签页": "未执行：任务在发送前被中断。"}


@pytest.mark.parametrize("words", INTERRUPTED)
async def test_a_command_that_a_pause_held_back_says_so(words):
    events: list[Event] = []
    desktop, looking, seen = FakeDesktop(), threading.Event(), threading.Event()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events, instant_target=Reads(lambda: (looking.set(), seen.wait(0.25))))
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    assert await asyncio.to_thread(looking.wait, 2)
    await session.handle(Command("pause", {"task": "t"}))
    await session.handle(Command("resume", {"task": "t"}))
    done = await _wait_for(events, "done")
    seen.set()
    await session.close()
    assert done.fields["summary"] == INTERRUPTED[words] and desktop.calls == []
    assert done.fields["summary"].say == Message("done.interrupted").say


@pytest.mark.parametrize("words, said", (("next tab", "Not run: Switch to next tab. Nothing was sent."),
                                         ("下一个标签页", "未执行：切换到下一个标签页。没有发送任何操作。")))
@pytest.mark.parametrize("note", (authorizer.WRITE_THE_NUMBER, "Not run: interrupted before the desktop was ready."))
async def test_a_reason_written_for_a_model_is_not_what_the_person_reads(note, words, said, caplog):
    async def refuses(title: str, code: str) -> str:
        return note

    desktop, timed = FakeDesktop(), []
    step = plan(words, target=Target("Safari", window=7), scope=EveryApp(), platform="darwin")
    with caplog.at_level(logging.WARNING):
        summary = await InstantAgent(step, desktop, on_timing=timed.append).run(words, "c", lambda kind, data: None, refuses)
    assert summary == said and summary.code == "done.notSent" and desktop.calls == []
    assert note in caplog.text and [(each.outcome, each.error_kind) for each in timed] == [("not_run", None)]


@pytest.mark.parametrize("said", ("ComputerUseError: 429 in window 4242", "402 more credits https://evil.example/a?token=zzz",
                                  "401 unauthorized in window 4242"))
async def test_words_of_the_driver_that_read_like_a_providers_choose_no_sentence(said):
    failed = await ended(NoDriver(said), "next tab", "act", "failed")
    assert failed.fields["reason"] == NOT_FINISHED["next tab"]




@pytest.mark.parametrize("words", UNSURE)
async def test_a_command_that_a_pause_cut_off_says_that_it_may_have_run(words):
    events: list[Event] = []
    desktop = FakeDesktop(call_delay=5.0)
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(events, "step")
    while not desktop.calls:
        await asyncio.sleep(0.005)
    await session.handle(Command("pause", {"task": "t"}))
    failed = await _wait_for(events, "failed")
    await session.close()
    assert failed.fields["reason"] == UNSURE[words]
    assert failed.fields["reason"].say == {"code": "failed.instantUnsure", "values": {"title": {"code": "step.nextTab", "values": {}}}}


def _slow_apps() -> Apps:
    time.sleep(0.3)
    return Apps(commands=frozenset({"terminal"}), open=True)


async def test_a_command_whose_app_is_not_known_in_time_says_why(monkeypatch, tmp_path):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.05)
    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(FailIfCalledPlanner(), desktop, events, runs_commands=_slow_apps, run_log_folder=tmp_path)
    await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act"}))
    failed = await _wait_for(events, "failed")
    await session.close()
    assert failed.fields["reason"] == ("This step was not done: Switch to next tab. openSkydive could not find out in time which app "
                                       "would get the input.") and desktop.calls == []
    assert failed.fields["reason"].code == "failed.appNotReadInTime"
    assert _finished(tmp_path)["error_kind"] == "app_not_read_in_time"


def _finished(folder: Path) -> dict[str, str | float | bool]:
    """The run log's last line about the command, which has nothing of the driver's words."""
    [log] = folder.glob("*.jsonl")
    lines = log.read_text(encoding="utf-8")
    assert "4242" not in lines and "Docs" not in lines
    return next(line for line in map(json.loads, lines.splitlines()) if line["event"] == "instant_finished")


@pytest.mark.parametrize("desktop, kind", (
    (lambda: FakeDesktop(is_error=True, error_text=RAW), "driver"),
    (lambda: DeadDriver(ValueError("window 4242")), "python"),
    (lambda: NoDriver(RAW), "driver"),
    (lambda: NoDriver("gone from window 4242"), "other"),
    (lambda: FakeDesktop(is_error=True, error_text=""), "other"),
    (FakeDesktop, None),
))
async def test_the_run_log_has_the_kind_of_the_error_and_not_its_text(desktop, kind, tmp_path):
    events: list[Event] = []
    session = _chrome_session(FailIfCalledPlanner(), desktop(), events, run_log_folder=tmp_path)
    await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act"}))
    await _wait_for(events, "done", "failed")
    await session.close()
    assert _finished(tmp_path).get("error_kind") == kind


# A Mac's answer in a real Chrome, with the windows that the script listed before it.
NOT_READY = f"""app=0 window=4242 'Docs' (foreground app)
ComputerUseError: key [Window 0 / working window]: native receiver context is not ready; no requested input was sent {KEY}
Effect: none
Stopped at selection (window, missingMechanism)."""


@pytest.mark.parametrize("said, kind", (
    (NOT_READY, "receiver_not_ready"),
    (NOT_READY.replace("native receiver context is not ready", "the window closed"), "driver"),
))
async def test_why_a_key_was_refused_is_kept_though_the_agent_gets_the_request(said, kind, tmp_path, caplog):
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, FakeDesktop(is_error=True, error_text=said), events, run_log_folder=tmp_path)
    with caplog.at_level(logging.WARNING):
        await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act"}))
        await _wait_for(events, "done")
    await session.close()
    assert len(planner.queries) == 1 and _finished(tmp_path)["error_kind"] == kind
    assert "Stopped at selection (window, missingMechanism)." in caplog.text and KEY not in caplog.text
