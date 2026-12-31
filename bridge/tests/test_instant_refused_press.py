"""An instant command whose first press the driver refused: its script presses again, and the driver's answer is an error all the same."""

import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from openskydive_bridge import session as session_mod
from openskydive_bridge.instant import ABORT_PREFIX, MARKER_PRESSED, MARKER_SENT, MARKER_VERIFIED, Target
from openskydive_bridge.protocol import Command, Event

from .test_instant import FakeDesktop, RecordingPlanner, _chrome_session, _wait_for

DOCS, NEWS = "Docs - Google Chrome", "News - Google Chrome"
TARGETS = {"darwin": Target("Google Chrome", window=101, title=DOCS),
           "linux": Target("chrome", window=9, x11_pid=42, title=DOCS, program="Google-chrome")}
NOT_READY = "ComputerUseError: key [Window 0]: native receiver context is not ready; no requested input was sent\nEffect: none"
WENT_ON = ("Presses that were not sent: cmd+t to Google Chrome, window 0. The code went on after this error: "
           "what it did before and after it stands.")


@pytest.fixture(params=("darwin", "linux"), autouse=True)
def platform(request, monkeypatch) -> str:
    monkeypatch.setattr(session_mod, "PLATFORM", request.param)
    monkeypatch.setattr(session_mod, "APP_INPUT_TAKES_OVER", True)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    return request.param


class DriverError(Exception):
    code, effect, target = "input_unavailable", "none", "key"


class Browser:
    """A browser with one window, on a driver that refuses the first presses and says so at the end of the call."""

    def __init__(self, refusals: list[str], after: str, lists: int):
        self.refusals, self.title, self.after, self.lists = refusals, DOCS, after, lists
        self.sent: list[str] = []
        self.refused = False

    def app(self, name: str | int) -> "Browser":
        return self

    def list_windows(self, *, app_name: str) -> SimpleNamespace:
        self.lists -= 1
        if self.lists < 0:
            raise DriverError("the list of windows failed\nEffect: none")
        row = SimpleNamespace(app_id=3, window_ref=0, title=self.title, app_is_foreground=True)
        return SimpleNamespace(windows=[row], stop_reasons=())

    def read(self, *, view: str, full: bool) -> SimpleNamespace:
        return SimpleNamespace(text=f"Window 0: {json.dumps(self.title)}, App: \"Google-chrome\"; computer.app('Google-chrome').read(window=0).\n"
                                    "Tree: not expanded.")

    def press_key(self, keys: str, *, window: int, observe: str = "") -> None:
        if self.refusals:
            self.refused = True
            raise DriverError(self.refusals.pop(0))
        self.sent.append(keys)
        self.title = self.after


class PatchedDesktop(FakeDesktop):
    """Runs the script and answers as the driver does: a call with a refused press is an error, whatever its code caught."""

    def __init__(self, browser: Browser):
        super().__init__()
        self.browser = browser

    async def call(self, title: str, code: str, *, real_keys: str | None = None, front_keys: bool = False) -> Mapping[str, Any]:
        self.calls.append((title, code))
        printed, error = io.StringIO(), ""
        with contextlib.redirect_stdout(printed):
            try:
                exec(code, {"ComputerUseError": DriverError, "computer": self.browser})  # noqa: S102 - our own generated code
            except DriverError as raised:
                error = f"ComputerUseError: {raised}"
        if not error and self.browser.refused:
            error = f"{NOT_READY}\n{WENT_ON}"
        return {"content": [{"type": "text", "text": printed.getvalue() + error}], "isError": bool(error)}


class Answers(FakeDesktop):
    def __init__(self, text: str, is_error: bool):
        super().__init__()
        self.answer = {"content": [{"type": "text", "text": text}], "isError": is_error}

    async def call(self, title: str, code: str, *, real_keys: str | None = None, front_keys: bool = False) -> Mapping[str, Any]:
        self.calls.append((title, code))
        return self.answer


async def ended(desktop: FakeDesktop, platform: str, words: str, log: Path | None) -> tuple[Event, list[str], list[Event]]:
    """How the task ended, what the model was asked, and the questions; each question is answered with a yes."""
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events, instant_target=lambda: TARGETS[platform], run_log_folder=log)
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    first = await _wait_for(events, "confirm", "done", "failed")
    if first.type == "confirm":
        assert desktop.calls == []
        await session.handle(Command("answer", {"id": first.fields["id"], "allow": True}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    return end, planner.queries, [event for event in events if event.type == "confirm"]


def finished(folder: Path) -> dict[str, str | float | bool]:
    [log] = folder.glob("*.jsonl")
    return next(line for line in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if line["event"] == "instant_finished")


@pytest.mark.parametrize("printed, outcome", (
    (f"{MARKER_PRESSED}\n{MARKER_SENT}", "sent"),
    (f"{MARKER_PRESSED}\n{MARKER_VERIFIED}", "verified"),
    (f"{ABORT_PREFIX}ambiguous", "abort"),
))
async def test_what_the_script_said_last_counts_and_not_the_error_after_it(platform, printed, outcome, tmp_path):
    clean, _, _ = await ended(Answers(printed, False), platform, "new tab", None)
    end, asked, _ = await ended(Answers(f"{printed}\n{NOT_READY}\n{WENT_ON}", True), platform, "new tab", tmp_path)
    assert (end.type, end.fields["summary"], asked) == ("done", clean.fields["summary"], [])
    log = finished(tmp_path)
    assert log["outcome"] == outcome and "error_kind" not in log


@pytest.mark.parametrize("words", ("new tab", "next tab", "close this tab"))
@pytest.mark.parametrize("after", (DOCS, NEWS))
async def test_a_shortcut_that_arrived_at_the_second_try_is_done(platform, words, after):
    at_once, _, asked_at_once = await ended(PatchedDesktop(Browser([], after, 9)), platform, words, None)
    browser = Browser([NOT_READY], after, 9)
    end, asked, questions = await ended(PatchedDesktop(browser), platform, words, None)
    assert (end.type, end.fields["summary"], asked) == ("done", at_once.fields["summary"], [])
    assert len(browser.sent) == 1
    assert len(questions) == len(asked_at_once) == (words == "close this tab")


async def test_a_shortcut_refused_twice_goes_to_the_agent(platform):
    browser = Browser([NOT_READY, NOT_READY], NEWS, 9)
    end, asked, _ = await ended(PatchedDesktop(browser), platform, "new tab", None)
    assert end.type == "done" and len(asked) == 1 and browser.sent == []


async def test_a_second_press_that_may_have_arrived_is_not_done_and_not_given_to_the_agent(platform):
    browser = Browser([NOT_READY, "the window went away\nEffect: possible"], NEWS, 9)
    end, asked, _ = await ended(PatchedDesktop(browser), platform, "new tab", None)
    assert end.type == "failed" and asked == []


async def test_a_script_that_failed_after_its_press_is_not_done(platform):
    if platform == "linux":
        pytest.skip("its script lists no windows")
    end, asked, _ = await ended(PatchedDesktop(Browser([NOT_READY], NEWS, 1)), platform, "next tab", None)
    assert end.type == "failed" and asked == []


@pytest.mark.parametrize("reply", [
    f"{MARKER_SENT}\nRuntimeError: verification failed",
    f"{MARKER_VERIFIED}\nRuntimeError: verification failed",
    f"{MARKER_SENT}_FAILED\n{NOT_READY}\n{WENT_ON}",
    f"{MARKER_SENT}\n{NOT_READY}\n{WENT_ON}\nRuntimeError: another error",
    f"{MARKER_SENT}\n{NOT_READY}\n{WENT_ON}\nShortcuts that this call may have sent: cmd+t.",
])
async def test_a_marker_does_not_clear_an_unrelated_or_uncertain_error(platform, reply):
    end, asked, _ = await ended(Answers(f"{MARKER_PRESSED}\n{reply}", True), platform, "new tab", None)
    assert end.type == "failed" and asked == []
