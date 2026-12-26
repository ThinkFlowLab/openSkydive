"""What the person reads when an instant command failed, and in Guide mode: plain words, in their language."""

import logging

import pytest

from openskydive_bridge import driver_patches, session as session_mod
from openskydive_bridge.commands import ALL
from openskydive_bridge.commands.shortcut import shown_keys
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Command, Event

from .test_instant import FailIfCalledPlanner, FakeDesktop, _chrome_session, _wait_for

KEY = "sk-" + "a1" * 12
RAW = f"ComputerUseError: key_press failed in window 4242\nwith {KEY}\nEffect: possible"
NOT_FINISHED = {"next tab": "openSkydive could not finish this command: Switch to next tab.",
                "下一个标签页": "openSkydive 未能完成此命令：切换到下一个标签页。"}


@pytest.fixture(autouse=True)
def _a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


class DeadDriver(FakeDesktop):
    """Its call never comes back with an answer: the connection is gone."""

    def __init__(self, error: Exception):
        super().__init__()
        self.error = error

    async def call(self, title, code, *, real_keys=None):
        raise self.error


class NoDriver(FakeDesktop):
    def turn(self):
        raise RuntimeError(RAW)


async def ended(desktop: FakeDesktop, text: str, mode: str, kind: str) -> Event:
    events: list[Event] = []
    session = _chrome_session(FailIfCalledPlanner(), desktop, events)
    await session.handle(Command("start", {"task": "t", "text": text, "mode": mode}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    assert end.type == kind
    return end


@pytest.mark.parametrize("words", NOT_FINISHED)
@pytest.mark.parametrize("desktop, detail, in_log", (
    (lambda: FakeDesktop(is_error=True, error_text=RAW), "after.mayHaveChanged", True),
    (lambda: FakeDesktop(is_error=True, error_text=""), "after.mayHaveChanged", False),
    (lambda: DeadDriver(RuntimeError(RAW)), "after.mayHaveChanged", True),
    (NoDriver, "after.nothingChanged", True),
), ids=("it says no", "it says nothing", "it is gone", "it does not start"))
async def test_a_failed_command_says_which_one_was_not_finished_and_the_log_has_the_drivers_words(desktop, detail, in_log, words, caplog):
    with caplog.at_level(logging.ERROR):
        failed = await ended(desktop(), words, "act", "failed")
    reason = failed.fields["reason"]
    assert reason == NOT_FINISHED[words]
    assert reason.say == {"code": "failed.instantFailed", "values": {"title": {"code": "step.nextTab", "values": {}}}}
    assert failed.fields["detail"].code == detail
    assert ("window 4242" in caplog.text) is in_log and KEY not in caplog.text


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
    ("darwin", "scroll down a little", "Press ↓ 4 times to scroll down a little."),
    ("darwin", "向下滚动一点", "按 4 次 ↓ 可向下滚动一点。"),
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
    written = {keys: shown_keys(keys) for command in ALL.values() for keys in command.keys.values() if "+" not in keys or len(keys) > 6}
    assert written == {
        "ctrl+tab": "Ctrl+Tab", "ctrl+shift+tab": "Ctrl+Shift+Tab", "cmd+shift+t": "Cmd+Shift+T", "ctrl+shift+t": "Ctrl+Shift+T",
        "alt+left": "Alt+←", "alt+right": "Alt+→", "cmd+shift+h": "Cmd+Shift+H", "alt+home": "Alt+Home", "cmd+shift+j": "Cmd+Shift+J",
        "pagedown": "Page Down", "pageup": "Page Up", "down": "↓", "up": "↑", "home": "Home", "end": "End", "cmd+down": "Cmd+↓",
        "cmd+shift+z": "Cmd+Shift+Z"}
    assert (shown_keys("cmd+["), shown_keys("ctrl+-"), shown_keys("cmd+="), shown_keys("cmd+up")) == ("Cmd+[", "Ctrl+-", "Cmd+=", "Cmd+↑")
