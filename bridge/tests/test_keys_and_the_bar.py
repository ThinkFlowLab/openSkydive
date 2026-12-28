"""Where no app can be brought back (Windows, Linux on X11), the agent's keys do not go into openSkydive's own bar, which
keeps the keyboard while the person types there."""

import asyncio

import pytest

from openskydive_bridge import authorizer as authorizer_module
from openskydive_bridge.arbiter import Arbiter, voice_soft_hold
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NAME_THE_FIELD, NOT_RUN, THEIRS_UNLESS_ASKED, Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.driver import Worker, run_step
from openskydive_bridge.fake_agent import DemoDesktop
from openskydive_bridge.gate import Gate
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp

from .test_normal_mode import CHAT, EXPLORER, LOGIN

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


def on_windows(desk, monkeypatch, platform="win32", background=False):
    monkeypatch.setattr(authorizer_module.sys, "platform", platform)
    confirmations = Confirmations()
    run = Run("t1", lambda event: None)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    return Authorizer(run, Gate("act", EveryApp()), confirmations, arbiter, on_refused=lambda title, code: None,
                      bar_in_front=desk.bar_in_front, hands_only_taking_over=background)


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


# Background mode promises that a step which needs the real keyboard asks first, and that your hands pause it.
@pytest.mark.parametrize("platform, background, code, allowed", [
    ("win32", False, PRESS[1], True),
    ("win32", True, PRESS[1], False),
    ("win32", False, 'computer.app("Calculator").read()', False),
    ("linux", False, PRESS[1], False),
    ("darwin", False, PRESS[1], False),
])
async def test_the_driver_may_press_an_app_s_key_on_the_keyboard_but_not_in_background_mode(
        monkeypatch, platform, background, code, allowed):
    assert on_windows(Desk(), monkeypatch, platform, background).front_keys(code) is allowed


async def test_a_name_an_earlier_step_left_may_press_it_too(monkeypatch):
    authorize = on_windows(Desk(), monkeypatch)
    assert await authorize("Keep it", 'press = computer.app("Calculator").press_key') is None
    assert authorize.front_keys('press("Return")') and not authorize.front_keys("x = 1")


async def test_background_mode_does_not_wait_for_the_bar(monkeypatch):
    """The key goes to the app's own window as messages, whatever is in front."""
    desk = Desk()
    desk.front, desk.gives_back_after = BAR, 1
    assert await asyncio.wait_for(on_windows(desk, monkeypatch, background=True)(*PRESS), 5) is None
    assert desk.front == BAR


async def test_background_mode_takes_a_checked_key_for_a_missed_takeover(monkeypatch):
    """It allows none, so one that was pressed all the same makes the next input steps ask."""
    authorize = on_windows(Desk(), monkeypatch, background=True)
    authorize._missed = False  # noqa: SLF001 - what app input does on this system is not the point here
    assert await authorize(*PRESS) is None
    authorize.step_ended("tool_result", {"result": {"effects": [CHECKED]}})
    assert authorize._missed is True  # noqa: SLF001


# A key on the person's keyboard is asked about as any other: Normal and Safe mode differ in the question, not in the key.
class Pressed(DemoDesktop):
    """The calls that reached the driver: whether it may use the person's keyboard, and what was in front then."""

    def __init__(self, desk):
        super().__init__()
        self.desk, self.calls = desk, []

    async def call(self, title, code, *, front_keys=False):
        self.calls.append((front_keys, self.desk.front))
        return await super().call(title, code)


async def press(monkeypatch, code, *, safe, title="Press it", answer=True, apps=CHAT, page="", deletes=False, background=False):
    """One step by a model, right after a command typed in the bar, which gives the keyboard back after one look."""
    monkeypatch.setattr(authorizer_module.sys, "platform", "win32")
    desk, confirmations, questions = Desk(), Confirmations(), []
    desk.front, desk.gives_back_after = BAR, 1

    def emit(event):
        if event.type == "confirm":
            questions.append(desk.front)
            desk.front, desk.gives_back_after = BAR, 1
            confirmations.answer(event.fields["id"], answer)
        elif event.type == "keys" and event.fields["active"]:
            run.keys.ready()

    async def judge(question):
        return '{"step": "deletes_for_good"}' if "The assistant's next step:" in question else "might"

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    authorize = Authorizer(run, Gate("act", EveryApp(), confirm=safe), confirmations, arbiter,
                           on_refused=lambda title, code: None, bar_in_front=desk.bar_in_front,
                           hands_only_taking_over=background, runs_commands=lambda: apps)
    if deletes:
        authorize.ask_first = AskFirst(judge, "Go on", (), authorize.scrub)
    if page:
        authorize.saw(page)
    desktop = Pressed(desk)
    done = await asyncio.wait_for(run_step(desktop, Worker(), title, code, lambda kind, data: None, authorize), 5)
    return done, len(questions), desktop.calls, desk


SENDING = "Send the message"
ENTER = 'computer.app("Chat").press_key("Return")'
FOR_GOOD = 'computer.app("Explorer").press_key("shift+Delete")'


async def test_a_key_on_the_real_keyboard_brings_no_question_in_normal_mode(monkeypatch):
    _, questions, calls, _ = await press(monkeypatch, ENTER, safe=False, title=SENDING)
    assert questions == 0 and calls == [(True, WORD)]


@pytest.mark.parametrize("code, apps, safe, deletes", [
    pytest.param(ENTER, CHAT, True, False, id="a sending, in safe mode"),
    pytest.param(FOR_GOOD, EXPLORER, True, False, id="deleting for good, in safe mode"),
    pytest.param(FOR_GOOD, EXPLORER, False, False, id="deleting for good, in normal mode"),
    pytest.param(ENTER, CHAT, False, True, id="what the model says deletes for good, in normal mode"),
])
@pytest.mark.parametrize("answer", [True, False])
async def test_a_key_that_is_asked_about_is_pressed_only_after_a_yes(monkeypatch, code, apps, safe, deletes, answer):
    done, questions, calls, _ = await press(monkeypatch, code, safe=safe, answer=answer, apps=apps, deletes=deletes,
                                             title=SENDING if safe else "Press it")
    assert questions == 1
    assert calls == ([(True, WORD)] if answer else [])
    assert answer or done.note == NOT_RUN["act"]


@pytest.mark.parametrize("code, note", [
    ('computer.app("Chat").element(4).press_key("ctrl+v")', THEIRS_UNLESS_ASKED),
    ('app = computer.app("Chat")\napp.press_key("Tab")\napp.type_text("x1")', NAME_THE_FIELD),
])
async def test_a_step_left_to_the_person_does_not_wait_for_the_keyboard(monkeypatch, code, note):
    done, questions, calls, desk = await press(monkeypatch, code, safe=False, page=LOGIN)
    assert (done.note, questions, calls, desk.front) == (note, 0, [], BAR)


@pytest.mark.parametrize("safe", [False, True])
async def test_background_mode_keeps_its_keys_off_the_real_keyboard_in_both_modes(monkeypatch, safe):
    _, questions, calls, _ = await press(monkeypatch, ENTER, safe=safe, title=SENDING, background=True)
    assert questions == safe and [allowed for allowed, _ in calls] == [False]
