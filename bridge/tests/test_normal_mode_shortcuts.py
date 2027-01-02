"""Normal mode presses a shortcut with Ctrl or Alt on Windows without asking, through the same permission as in Safe mode.

What is known to send, discard, quit or close a document, and what an app would run as a command, still asks."""

import itertools
import re
from dataclasses import replace
from pathlib import Path

import pytest

from openskydive_bridge import authorizer
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NAME_THE_FIELD, NOT_RUN, Agreement
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.driver import _key_options
from openskydive_bridge.live_brain import translate
from openskydive_bridge.runs_commands import chord as keys_of
from openskydive_bridge.runs_commands_fixed import WINDOWS_GLOBAL_KEYS
from openskydive_bridge.watch_click import click_code
from openskydive_bridge.window_close import THE_LATEST

from .test_ask_first import Judge
from .test_foreground_shortcut import CODE, FRONT, KNOWN, authorizer_for, windows  # noqa: F401 - a fixture

PAGE = 'Window 1: "Page", App: "Chrome"; window=1\nTree: full\n0 window Page\n\t2 document Page'


def press(chord, app="Chrome"):
    return f'computer.app("{app}").press_key("{chord}", window=1)'


@pytest.mark.parametrize("safe", [False, True], ids=["normal", "safe"])
@pytest.mark.parametrize("chord, normal_asks", [
    *((chord, 0) for chord in ("ctrl+a", "ctrl+c", "ctrl+v", "ctrl+s", "ctrl+n", "ctrl+o", "ctrl+p", "alt+left", "alt+shift+f8")),
    *((chord, 0) for chord in ("ctrl+w", "ctrl+shift+w", "alt+f4")),  # closes: as before
    *((chord, 1) for chord in ("ctrl+enter", "ctrl+shift+enter", "alt+s", "ctrl+shift+d", "ctrl+q", "ctrl+shift+q", "ctrl+f4")),
])
async def test_how_often_each_kind_asks_and_what_the_driver_is_allowed(windows, chord, normal_asks, safe):  # noqa: F811
    allow, _, questions = authorizer_for(confirm=safe)
    assert await allow("Go on", press(chord)) is None
    assert len(questions) == (1 if safe else normal_asks)
    assert _key_options(allow, press(chord))["front_keys"] == {"chord": chord, "window": FRONT[1]}
    assert "front_keys" not in _key_options(allow, press(chord))  # once


async def test_a_command_still_asks(windows):  # noqa: F811
    allow, _, questions = authorizer_for()
    assert await allow("Paste it", press("ctrl+v", app="cmd")) is None
    assert len(questions) == 1


async def test_the_permission_names_the_window_in_front_and_no_other(windows):  # noqa: F811
    """The driver compares it with the window that the step names, and sends nothing when they differ (patch 0087)."""
    windows.return_value = ("notepad", "18:44")
    allow, _, questions = authorizer_for()
    assert await allow("Save", press("ctrl+s")) is None
    assert not questions and allow.front_keys(press("ctrl+s")) == {"chord": "ctrl+s", "window": "18:44"}


async def test_new_words_before_it_is_sent_cancel_it(windows, monkeypatch):  # noqa: F811
    allow, _, questions = authorizer_for()

    async def meanwhile():
        allow._confirmations.withdraw()  # noqa: SLF001
    monkeypatch.setattr(allow, "_hands_off_first", meanwhile)
    assert await allow("Save", CODE) == STEERED_NOTE
    assert not questions and not allow.front_keys(CODE)


@pytest.mark.parametrize("answer, asks", [('{"step": "no"}', 0), ('{"step": "deletes_for_good"}', 1), ('{"step": "pays"}', 1)])
async def test_one_that_deletes_for_good_or_pays_asks_once(windows, answer, asks):  # noqa: F811
    allow, _, questions = authorizer_for()
    allow.ask_first = AskFirst(Judge(answer, "might"), "Tidy up", ())
    allow.saw(PAGE)
    assert await allow("Go on", press("ctrl+d")) is None
    assert len(questions) == asks
    assert allow.front_keys(press("ctrl+d")) == {"chord": "ctrl+d", "window": FRONT[1]}


async def test_what_the_user_said_no_to_is_not_done_by_a_shortcut(windows):  # noqa: F811
    allow, _, questions = authorizer_for()
    allow.ask_first = AskFirst(Judge('{"refused": "again"}', "never"), "Send it", ())
    allow.saw(PAGE)
    allow.refused.add("Save the file", "")
    assert await allow("Save", press("ctrl+s")) == NOT_RUN["act"]
    assert not questions and not allow.front_keys(press("ctrl+s"))


@pytest.mark.parametrize("safe", [False, True], ids=["normal", "safe"])
@pytest.mark.parametrize("code", [
    f'for k in ["ctrl+s"]:\n    computer.app("Chrome").press_key(k)', 'computer.app("Chrome").press_key(str("ctrl+s"))',
    f"{press('ctrl+s')}\n{press('ctrl+s')}", 'computer.press_key("ctrl+s")'])
async def test_a_key_in_a_loop_computed_twice_or_for_the_whole_desktop_gets_no_permission(windows, code, safe):  # noqa: F811
    allow, _, _ = authorizer_for(confirm=safe)
    await allow("Save", code)
    assert not isinstance(allow.front_keys(code), dict)
    windows.assert_not_called()


async def test_no_window_is_brought_forward_for_it(windows, monkeypatch):  # noqa: F811
    allow, _, _ = authorizer_for()
    monkeypatch.setattr(allow, "_show_app", None)  # a call would fail
    assert await allow("Save", press("ctrl+s")) is None


@pytest.mark.parametrize("system", ["darwin", "linux"])
async def test_other_systems_look_at_no_window_for_it(windows, monkeypatch, system):  # noqa: F811
    monkeypatch.setattr(authorizer.sys, "platform", system)
    allow, _, questions = authorizer_for()
    assert await allow("Save", press("ctrl+s")) is None
    assert not questions and not allow.front_keys(press("ctrl+s"))
    windows.assert_not_called()


async def test_a_paste_that_may_go_into_a_password_field_is_still_refused(windows):  # noqa: F811
    allow, _, questions = authorizer_for()
    allow.saw('Window 1: "Page", App: "Chrome"; window=1\nTree: full\n0 window Page\n\t2 secure text field Password')
    code = press("ctrl+v")
    assert await allow("Paste it", code) == NAME_THE_FIELD
    assert not questions and not allow.front_keys(code)


@pytest.mark.parametrize("chord", ["ctrl+w", "alt+f4"])
async def test_a_close_of_another_window_than_the_one_used_last_is_still_held_back(windows, monkeypatch, chord):  # noqa: F811
    allow, _, questions = authorizer_for()

    async def listed(code):
        return 'app=3 window=2 "B - Chrome"\napp=3 window=1 "A - Chrome"'
    monkeypatch.setattr(allow, "_looked", listed)
    assert await allow("Close it", press(chord)) == THE_LATEST.format(app="Chrome", count=2, window=2)
    assert not questions and not allow.front_keys(press(chord))


# --- after a No -----------------------------------------------------------------------------------------------------

def refused_once(step='{"step": "unsure"}', confirm=False):
    """A run in Normal mode whose user says no to every question, and whose model has this answer about a step. None: no model."""
    allow, _, questions = authorizer_for(confirm=confirm)
    answer = allow.say_yes = allow._confirmations.answer  # noqa: SLF001
    allow._confirmations.answer = lambda name, yes: answer(name, False)  # noqa: SLF001
    judge = Judge(step, "might")
    allow.ask_first = AskFirst(judge, "Save the file", ())
    if step is None:
        allow.ask_first.without_model()
    allow.saw(PAGE)
    return allow, judge, questions


@pytest.mark.parametrize("title", ["Overwrite the file", "Save the file"])
@pytest.mark.parametrize("model", [True, False])
async def test_the_shortcut_the_user_said_no_to_is_not_pressed_whatever_the_model_says(windows, model, title):  # noqa: F811
    allow, judge, questions = refused_once('{"step": "unsure"}' if model else None)
    assert await allow("Overwrite the file", press("ctrl+s")) == NOT_RUN["act"] and len(questions) == 1
    judge.answers["step"], judged = '{"step": "no"}', len(judge.steps)  # it leaves out whether this is the same
    assert await allow(title, press("ctrl+s")) == NOT_RUN["act"]
    assert len(questions) == 1 and len(judge.steps) == judged and not allow.front_keys(press("ctrl+s"))


ANYWHERE = press("ctrl+s").replace(", window=1", "")


@pytest.mark.parametrize("model", [True, False])
@pytest.mark.parametrize("fronts", [
    [("chrome", "17:34"), FRONT], [FRONT, ("notepad", "18:44"), FRONT], [FRONT, None, FRONT]], ids=["in front only later", "there and back", "not read meanwhile"])
@pytest.mark.parametrize("code", [
    press("ctrl+s"), press("ctrl+s").replace("=1", "=(1)"), ANYWHERE, 'computer.app("Chrome").element(2).click()'],
    ids=["window", "window in brackets", "no window", "element"])
async def test_the_same_code_is_held_back_whatever_is_in_front(windows, model, code, fronts):  # noqa: F811
    allow, judge, questions = refused_once('{"step": "unsure"}' if model else None)
    windows.return_value = fronts[0]
    assert await allow("Overwrite the file", code, always_ask=True) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no"}'
    for front in fronts[1:]:
        windows.return_value = front
        assert await allow("Save the file", code) is not None and not allow.front_keys(code)
    assert len(questions) == 1


async def test_nor_does_a_window_that_is_in_front_for_a_moment_let_it_go(windows):  # noqa: F811
    allow, judge, questions = refused_once()
    assert await allow("Overwrite the file", ANYWHERE) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no"}'
    windows.side_effect = itertools.chain([FRONT, ("chrome", "17:34")], itertools.repeat(FRONT))
    assert await allow("Save the file", ANYWHERE) == NOT_RUN["act"] and len(questions) == 1 and not allow.front_keys(ANYWHERE)


@pytest.mark.parametrize("model", [True, False])
@pytest.mark.parametrize("front, first, code, words", [
    (FRONT, press("ctrl+s"), press("ctrl+s"), "Save it after all"), (("chrome", "17:34"), ANYWHERE, ANYWHERE, "Save it after all"),
    (FRONT, press("ctrl+s"), press("ctrl+p"), ""), (("chrome", "17:34"), press("ctrl+s"), press("ctrl+s").replace("window=1", "window=2"), ""),
    (("chrome", "17:34"), ANYWHERE, press("ctrl+s").replace("window=1", "window=2"), "")],
    ids=["new words", "new words, no window written", "another key", "another written window", "the other window written now"])
async def test_new_words_a_written_window_or_another_key_is_not_held_back_by_it(windows, model, front, first, code, words):  # noqa: F811
    allow, judge, questions = refused_once('{"step": "unsure"}' if model else None)
    assert await allow("Overwrite the file", first) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no"}'
    allow.saw(PAGE.replace("Window 1", "Window 2").replace("window=1", "window=2"))
    if words:
        allow.new_app_request(words)
    windows.return_value = front
    assert await allow("Save the file", code) is None
    assert len(questions) == 1 and allow.front_keys(code)["window"] == front[1]


async def test_the_key_of_a_realtime_brain_is_judged_anew_once_it_looked_at_another_window(windows):  # noqa: F811
    """Its key tool takes no window, but its code then reads the window that it looked at last. That says nothing of where
    the key goes: with the read in the code, the driver gets no permission for one window in front, as before this rule."""
    here, there = (translate("key", {"app": 3, "title": "Save", "key": "ctrl+s"}, None, window=window)["code"] for window in (1, 2))
    allow, judge, questions = refused_once()
    allow.app_is(3, "Chrome")
    assert await allow("Overwrite the file", here) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no"}'
    allow.saw(PAGE.replace("Window 1", "Window 2").replace("window=1", "window=2"))
    windows.return_value = ("chrome", "17:34")
    assert await allow("Save", here) == NOT_RUN["act"]
    assert await allow("Save", there) is None and len(questions) == 1 and not isinstance(allow.front_keys(there), dict)


POINT = 'computer.app("Chrome").point(({0}, {0}), window=1)'


@pytest.mark.parametrize("handle", ["app", "other"])
async def test_a_name_that_an_earlier_drag_had_does_not_let_the_same_code_go(windows, handle):  # noqa: F811
    allow, judge, questions = refused_once()
    code = 'app = computer.app("Chrome")\napp.press_key("ctrl+s", window=1)'
    assert await allow("Save the file", code) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no", "refused": "other"}'
    drag = f"{handle} = computer.begin_drag({POINT.format(20)})\n{handle}.move_to({POINT.format(40)})\n{handle}.release()"
    assert await allow("Move the item", drag) is None
    assert await allow("Save the file", code) == NOT_RUN["act"] and len(questions) == 1 and not allow.front_keys(code)


@pytest.mark.parametrize("by", ["computer", 'computer.app("Chrome")'])
@pytest.mark.parametrize("code, goes", [
    ("g.release()", True), ('g.release()\nprint(computer.app("Chrome").read())', True),
    (f"g.move_to({POINT.format(40)})\ng.release()", False), (f"g.release()\n{press('ctrl+s')}", False)],
    ids=["release", "release and look", "move and release", "release and a key"])
async def test_the_mouse_can_be_let_go_of_after_a_no_to_that_very_step(windows, by, code, goes):  # noqa: F811
    allow, judge, questions = refused_once()
    judge.answers["step"] = '{"step": "no", "refused": "other"}'
    assert await allow("Pick it up", f"g = {by}.begin_drag({POINT.format(20)})") is None
    assert await allow("Drop it", code, always_ask=True) == NOT_RUN["act"] and len(questions) == 1
    allow._confirmations.answer = allow.say_yes  # noqa: SLF001 - one through an app may ask again, as before this rule
    assert await allow("Drop it", code) == (None if goes else NOT_RUN["act"])
    assert await allow("Drop it", "g.release()") is None  # there is always a way to let go


@pytest.mark.parametrize("safe", [False, True], ids=["normal", "safe"])
async def test_repeated_clicking_does_not_click_what_was_refused_unless_they_agreed_to_it_since(windows, safe):  # noqa: F811
    allow, judge, questions = refused_once(confirm=safe)
    refused, other = (click_code("Chrome", at, at, 1) for at in (50, 70))
    first, second = (Agreement("Chrome", (20, 20, 180, 180), 10, 1e9, lambda: 0.0, window=1) for _ in range(2))
    assert await allow("Click repeatedly", refused, always_ask=True, repeat=first) == NOT_RUN["act"]
    judge.answers["step"] = '{"step": "no", "refused": "other"}'
    allow._confirmations.answer = allow.say_yes  # noqa: SLF001
    assert await allow("Click repeatedly", other, always_ask=True, repeat=second) is None
    assert len(questions) == (2 if safe else 1)
    assert await allow("Click", other, repeat=second) is None
    assert await allow("Click", refused, repeat=second) == (None if safe else NOT_RUN["act"])


# --- keys that another program may take -------------------------------------------------------------------------------

@pytest.mark.parametrize("launcher", [False, True], ids=["", "PowerToys Run"])
@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("chord", ["alt+space", "Option+Space", "ctrl+shift+space", "Shift+Ctrl+Space"])
async def test_a_key_that_opens_openskydive_or_a_launcher_still_asks(windows, chord, yes, launcher):  # noqa: F811
    apps = replace(KNOWN, run_keys=frozenset({keys_of("alt+space")})) if launcher else KNOWN
    allow, _, questions = authorizer_for(runs_commands=lambda: apps)
    answer = allow._confirmations.answer  # noqa: SLF001
    allow._confirmations.answer = lambda name, _: answer(name, yes)  # noqa: SLF001
    assert await allow("Go on", press(chord)) == (None if yes else NOT_RUN["act"])
    assert len(questions) == 1 and bool(allow.front_keys(press(chord))) == yes


def test_the_keys_that_open_openskydive_on_windows_are_all_known():
    source = (Path(__file__).parents[2] / "src-tauri/src/shortcuts.rs").read_text(encoding="utf-8")
    [toggle] = re.findall(r'Platform::Windows => \("([^"]+)", "Ctrl"\)', source)
    [older] = re.findall(r'OLDER_OPEN_KEY: &str = "([^"]+)"', source)
    assert {keys_of(toggle), keys_of(older)} <= WINDOWS_GLOBAL_KEYS
