"""A click on a button such as Delete asks first however the code gives the element's number.

A number the code says is found by element_numbers.py. Where it does not, the call does not run while such a button is
known, and the model is told to write the number.
"""

import time

import pytest

from openskydive_bridge.app_bindings import Bindings
from openskydive_bridge.authorizer import WRITE_THE_NUMBER
from openskydive_bridge.element_check import ElementCheck
from openskydive_bridge.gate import Gate
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.real_agent import Call, screen
from openskydive_bridge.scope import EveryApp

from .test_always_ask import authorizer_for

SHOWN = {41: "button Delete", 42: "button Bold", 43: "button Italic"}


class Steps:
    """The model's calls in one driver session, whose worker keeps their names for the next call."""

    def __init__(self, title: str = "Use the toolbar", every_click: bool = False):
        self._title = title
        self.authorize, _, self.questions = authorizer_for(confirm=True)
        if every_click:
            self.authorize._gate = Gate("act", EveryApp(), confirm_all=True)
        self._bindings = Bindings()
        self.authorize.saw("App: Notes\nTree: full\n" + "\n".join(f"{n} {words}" for n, words in SHOWN.items()))

        async def look(code):
            numbers = [n for n in SHOWN if f".element({n}" in code] or list(SHOWN)
            return Reply(True, "Tree: full\n" + "\n".join(f"{n} {SHOWN[n]}" for n in numbers))

        self._check = ElementCheck(look, self.authorize.labels_of, saw_element=self.authorize.saw_element,
                                   saw=self.authorize.saw, given_back=lambda: None,
                                   names=lambda: self._bindings.names("s1"))

    async def step(self, code: str, whole: bool = True) -> bool:
        """Whether the call ran."""
        outcome = await screen({"title": self._title, "code": code}, self.authorize, element_check=self._check)
        if not isinstance(outcome, Call):
            return False
        self._bindings.ran(code, "s1", whole=whole)
        self.authorize.step_ended("tool_result", {"result": ""})
        return True


def numbered(*cases: list[str]) -> list:
    """Each case's calls, by number: the code says what it is."""
    return [pytest.param(calls, id=str(number)) for number, calls in enumerate(cases, 1)]


APP = 'app = computer.app("Notes")\n'
RISKY = numbered(
    [APP + "def press(n): app.element(n).click()", "press(41)"],
    [APP + "for i in range(3):\n    app.element(40 + i).click()"],
    [APP + "for n in range(45):\n    app.element(n).click()"],
    [APP + "for n in range(43, 40, -1):\n    app.element(n).click()"],
    [APP + "for n in '42 41'.split():\n    app.element(int(n)).click()"],
    [APP + "app.element(41).click()"],
    [APP + "app.element(41, window=0).click()"],
    [APP + "app.element(target=41).click()"],
    [APP + "n = 41\napp.element(n).click()"],
    [APP + "n = 41", "app.element(n).click()"],
    [APP + "app.element(40 + 1).click()"],
    [APP + "for n in [42, 41]:\n    app.element(n).click()"],
    [APP + "for n in range(41, 43):\n    app.element(n).click()"],
    [APP + 'keys = {"a": 42, "b": 41}\nfor k in "ab":\n    app.element(keys[k]).click()'],
    [APP + "[app.element(n).click() for n in (42, 41)]"],
    [APP + "def press(n):\n    app.element(n).click()\npress(41)"],
    [APP + 'import re\nn = int(re.search(r"(\\d+) button", app.read().text).group(1))\n'
     "app.element(n).click()"],
)
ORDINARY = numbered(
    [APP + "app.element(42).click()"],
    [APP + "n = 42\napp.element(n).click()"],
    [APP + "for n in [42, 43]:\n    app.element(n).click()"],
    [APP + 'keys = {"a": 42, "b": 43}\nfor k in "ab":\n    app.element(keys[k]).click()'],
    [APP + "app.element(40 + 2).click()"],
    [APP + "n = 42", "app.element(n).click()"],
)


@pytest.mark.parametrize("calls", RISKY)
async def test_delete_is_not_clicked_unasked(calls):
    steps = Steps()
    ran = [await steps.step(code) for code in calls[:-1]]
    assert steps.authorize.counts_as_input(calls[-1])  # by its own code, or by a name that an earlier call left
    ran.append(await steps.step(calls[-1]))
    assert steps.questions or not ran[-1], "Delete ran and the person was not asked"


@pytest.mark.parametrize("calls", ORDINARY)
async def test_clicks_on_ordinary_buttons_are_not_asked_about(calls):
    """While a Delete is on the same screen: numbers written out in the code say which buttons are meant."""
    steps = Steps()
    assert all([await steps.step(code) for code in calls])
    assert steps.questions == []


@pytest.mark.parametrize("whole", [True, False])
async def test_a_call_that_failed_leaves_no_known_element(whole):
    steps = Steps()
    code = APP + "e = app.element(41)\ndef press(n): app.element(n).click()\n1 / 0"
    assert await steps.step(code, whole=whole)
    for click in ("e.click()", "press(41)"):
        assert not await steps.step(click) or steps.questions


@pytest.mark.parametrize("how", [{"title": "Delete the note"}, {"every_click": True}])
async def test_a_title_that_names_it_and_ask_before_every_click_do_not_need_the_number(how):
    steps = Steps(**how)
    await steps.step(APP + "app.element(40 + 1).click()")
    assert steps.questions


READ_NUMBER = 'import re\nn = int(re.search(r"(\\d+) button", app.read().text).group(1))\n'
UNSAID = numbered(
    [APP + "els = [app.element(40 + i) for i in range(3)]", "els[1].click()"],
    [APP + READ_NUMBER + "e = app.element(n)", "e.click()"],
    [APP + "def press(n): app.element(n).click()", "p = press\np(41)"],
    [APP + "def press(n): app.element(n).click()", "list(map(press, [41]))"],
    [APP + "press = lambda n: app.element(n).click()\npress(int('41'))"],
    [APP + "n = 40\nfor _ in range(3):\n    n += 1\n    app.element(n).click()"],
    [APP + "ns = []\nns.append(int('41'))\nfor n in ns:\n    app.element(n).click()"],
    [APP + "ns = [42]\nother = ns\nother[0] = int('41')\napp.element(ns[0]).click()"],
    [APP + "get = app.element\nget(int('41')).click()"],
    [APP + "getattr(app, 'element')(int('41')).click()"],
    [APP + "n = 41", "app.element(n).click()\nn = 42"],
    [APP + "a, b = app.element(41), app.element(42)", "a.click()"],
    [APP + "if app.read().text:\n    a = app.element(41)\nelse:\n    a = app.element(42)", "a.click()"],
    [APP + "els = []\nels.append(app.element(41))", "els[0].click()"],
    [APP + "els = []", "els.append(app.element(41))", "els[0].click()"],
    [APP + "d = {}\nd['x'] = app.element(41)", "d['x'].click()"],
    [APP + "for n in [40, 41]:\n    e = app.element(n)", "e.click()"],
    [APP + "def get(n):\n    return app.element(n)\ne = get(41)", "e.click()"],
    [APP + "if True:\n    def press(n): app.element(n).click()", "press(41)"],
    [APP + "els = list(map(app.element, [40, 41]))", "e = els[1]", "e.click()"],
    [APP + "e = app.element(41)", "if app.read().text == '':\n    e = app.element(42)", "e.click()"],
    [APP + "els = [app.element(41), app.element(42)]", "els = els[:1]", "els[0].click()"],
    [APP + "els = [app.element(41), app.element(42)]", "els = [e for e in els if e]", "els[0].click()"],
    [APP + "e = app.element(41)", "e = e or None", "e.click()"],
    [APP + "els = [app.element(41)]", "e = els[0]\nels = None", "e.click()"],
    [APP + "e = app.element(41)", "els = []\nels.append(e)\ne = None", "els[0].click()"],
    [APP + "d = {app.element(41): 1}", "k = list(d.keys())", "k[0].click()"],
    [APP + "ns = [42]\nput = ns.append\nput(int('41'))\nfor n in ns:\n    app.element(n).click()"],
    [APP + "list = lambda x: [int('41')]", "for n in list([42]):\n    app.element(n).click()"],
    [APP + "app.element(**{'window': 0}, target=int('41')).click()"],
    [APP + "app.element(40 + True).click()"],
    [APP + "t = app.element(41).target", "app.click(at=t)"],
    [APP + "ts = [app.element(n).target for n in (41, 42)]", "app.click(at=ts[0])"],
)
SAID = numbered(
    [APP + "for i, n in enumerate([42, 43]):\n    app.element(n).click()"],
    [APP + 'for k, n in {"a": 42}.items():\n    app.element(n).click()'],
    [APP + "def press(n):\n    app.element(n).click()\npress(42)"],
    [APP + "for n in [42]:\n    app.element(n).click()", "for n in [43]:\n    app.element(n).click()"],
    [APP + "out = []\nout.append(app.read().text)\nfor n in [42, 43]:\n    app.element(n).click()"],
    [APP + 'for name in ["Bold", "Italic"]:\n    app.element(name).click()'],
    [APP + "e = app.element(42)", "e.click()"],
    ['app = computer.app(int("7"))', "app.element(42).click()"],
    [APP + "text = app.element(41).read()\nlabels = [app.element(n).text for n in (42, 43)]",
                  "print(text, labels)\napp.element(42).click()"],
    [APP + "e = app.element(41)", "e = app.read().text", "print(e)\napp.element(42).click()"],
    [APP + "def title(n): return app.element(n).read()", "print(title(41))\napp.element(42).click()"],
)


@pytest.mark.parametrize("code", [
    "f = " + "lambda: " * 40 + "1",
    "".join(f"a{i} = a{i + 1}\n" for i in range(3000)) + "a3000 = computer.app('N').element(4)",
    "a = computer" + ".b" * 500,
], ids=["lambda in a lambda", "names given in reverse", "long chain"])
def test_what_a_call_left_is_worked_out_at_once(code):
    """This runs where Stop is read: code of any shape must not hold it up."""
    bindings = Bindings()
    started = time.process_time()
    bindings.ran(code, 1, whole=True)
    assert time.process_time() - started < 1


@pytest.mark.parametrize("calls", UNSAID)
async def test_delete_asks_or_does_not_run_where_the_number_is_not_known(calls):
    await test_delete_is_not_clicked_unasked(calls)


@pytest.mark.parametrize("calls", SAID)
async def test_other_ordinary_clicks_are_not_asked_about(calls):
    await test_clicks_on_ordinary_buttons_are_not_asked_about(calls)


async def test_the_model_is_told_to_write_the_number_and_the_person_is_not_asked():
    steps = Steps()
    code = APP + READ_NUMBER + "app.element(n).click()"
    assert await screen({"title": "Use the toolbar", "code": code}, steps.authorize) == WRITE_THE_NUMBER
    assert steps.questions == []


@pytest.mark.parametrize("shown, confirm", [({42: "button Bold"}, True), (SHOWN, False)])
async def test_an_unknown_number_runs_with_no_such_button_seen_or_with_questions_off(shown, confirm):
    authorize, _, questions = authorizer_for(confirm=confirm)
    authorize.saw("App: Notes\nTree: full\n" + "\n".join(f"{n} {words}" for n, words in shown.items()))
    assert await authorize("Use the toolbar", APP + READ_NUMBER + "app.element(n).click()") is None
    assert questions == []
