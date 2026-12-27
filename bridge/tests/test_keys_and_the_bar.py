"""Where no app can be brought back (Windows, Linux on X11), the agent's keys do not go into openSkydive's own bar, which
keeps the keyboard while the person types there."""

import asyncio

import pytest

from openskydive_bridge import authorizer as authorizer_module
from openskydive_bridge.arbiter import Arbiter, voice_soft_hold
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp

BAR, WORD = "bar", "word"
CLICK = ("Click the field", "computer.click(target=(100, 100))")
TYPE = ("Type the text", 'computer.type_text("hello")')
SENT = {"result": {"transport": "globalHID", "state": "invoked"}}


class Desk:
    """What is in front; the bar gives the keyboard back ``gives_back_after`` looks from now, or keeps it (None)."""

    def __init__(self):
        self.front, self.gives_back_after = WORD, None

    def bar_in_front(self):
        if self.front == BAR and self.gives_back_after is not None:
            self.gives_back_after -= 1
            if self.gives_back_after < 0:
                self.front = WORD
        return self.front == BAR


async def typing_step(desk, *, spoken_yes, gives_back_after, readable=True):
    """The agent clicks in Word, then a hold or a question ends with the bar in front: its next step types."""
    confirmations = Confirmations()

    def emit(event):
        if event.type == "confirm":
            desk.front, desk.gives_back_after = BAR, gives_back_after
            confirmations.answer(event.fields["id"], True)

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    authorize = Authorizer(run, Gate("act", EveryApp(), confirm=spoken_yes), confirmations, arbiter,
                           on_refused=lambda title, code: None, bar_in_front=desk.bar_in_front if readable else None)
    assert await authorize(*CLICK) is None
    desk.front = WORD  # the click brings the app it reaches to the front
    authorize.step_ended("tool_result", SENT)
    if not spoken_yes:
        arbiter.signal(voice_soft_hold(), running=True)
        desk.front, desk.gives_back_after = BAR, gives_back_after
        arbiter.let_go_of_speaking()
    return await authorize(*TYPE)


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(authorizer_module, "BRING_LIMIT", 0.12)


@pytest.mark.parametrize("spoken_yes", [False, True])
async def test_keys_do_not_go_into_the_bar_while_the_person_types_there(spoken_yes):
    desk = Desk()
    note = await asyncio.wait_for(typing_step(desk, spoken_yes=spoken_yes, gives_back_after=None), 5)
    assert desk.front == BAR
    assert note is not None and note.startswith("Not run: computer.type_text, press_key and paste type into the app in front")


@pytest.mark.parametrize("spoken_yes", [False, True])
async def test_keys_wait_for_the_bar_to_give_the_keyboard_back(spoken_yes):
    desk = Desk()
    assert await asyncio.wait_for(typing_step(desk, spoken_yes=spoken_yes, gives_back_after=1), 5) is None
    assert desk.front == WORD


async def test_keys_run_where_nothing_can_tell_what_is_in_front():
    assert await asyncio.wait_for(typing_step(Desk(), spoken_yes=False, gives_back_after=None, readable=False), 5) is None


# The driver presses a key on the person's keyboard for a Windows app in front, such as Calculator (driver patch 0069).
PRESS = ("Press Enter", 'computer.app("Calculator").press_key("Return", window=1)')
CHECKED = {"stage": "input", "device": "keyboard", "transport": "globalHID", "state": "invoked",
           "mechanism": "SendInput to the checked window in front"}
PLAIN = {**CHECKED, "mechanism": "SendInput"}


def on_windows(desk, monkeypatch, platform="win32"):
    monkeypatch.setattr(authorizer_module.sys, "platform", platform)
    confirmations = Confirmations()
    run = Run("t1", lambda event: None)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    return Authorizer(run, Gate("act", EveryApp()), confirmations, arbiter, on_refused=lambda title, code: None,
                      bar_in_front=desk.bar_in_front)


@pytest.mark.parametrize("platform, front", [("win32", WORD), ("linux", BAR)])
async def test_a_key_for_an_app_waits_on_windows_until_the_bar_gives_the_keyboard_back(monkeypatch, platform, front):
    """The driver can press it for the window in front only, and that is the bar right after a command typed there."""
    desk = Desk()
    desk.front, desk.gives_back_after = BAR, 1
    assert await asyncio.wait_for(on_windows(desk, monkeypatch, platform)(*PRESS), 5) is None
    assert desk.front == front


async def test_a_key_for_an_app_is_still_sent_while_the_person_types_in_the_bar(monkeypatch):
    """It goes to the app's own window as messages then, never into the bar."""
    desk = Desk()
    desk.front = BAR
    assert await asyncio.wait_for(on_windows(desk, monkeypatch)(*PRESS), 5) is None


@pytest.mark.parametrize("result, missed", [
    ({"impact": {"effects": [CHECKED]}}, False),
    ([{"effects": [CHECKED, CHECKED]}, {"effects": [{**PLAIN, "transport": "windowMessage"}]}], False),
    ({"effects": [{**CHECKED, "state": "possible"}]}, False),
    ({"effects": [PLAIN]}, True),
    ({"effects": [CHECKED, PLAIN]}, True),
    ({"effects": [{**CHECKED, "device": "mouse"}]}, True),
    ([{"effects": [CHECKED]}, "A desktop input event was sent."], True),
    ("SendInput to the checked window in front. A desktop input event was sent.", True),
])
async def test_only_a_key_the_driver_checked_the_window_for_is_no_missed_takeover(monkeypatch, result, missed):
    authorize = on_windows(Desk(), monkeypatch)
    assert await authorize(*PRESS) is None
    authorize.step_ended("tool_result", {"result": result})
    assert authorize._missed is missed  # noqa: SLF001 - every later input step is asked about as taking over
