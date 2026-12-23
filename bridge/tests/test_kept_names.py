"""The driver's worker keeps a call's names: a later step that uses one bound to an input method counts as input."""

import asyncio

import pytest

from openskydive_bridge.code_check import check
from openskydive_bridge.code_loop import Worker, limited
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.gate import is_input
from openskydive_bridge.input_names import KEPT

from .test_session import Hands, Overlay, Scripted, event

APP = 'app = computer.app("Mail")\n'
PRESS = "press = app.element(5).click"

REACHES = {
    "a method": ([PRESS], "press()"),
    "getattr": (['press = getattr(app, "click")'], "press(at=(1, 1))"),
    "a function": (["def go():\n    app.click(at=(1, 1))"], "go()"),
    "a function that is given a default": (["def go(act=app.click):\n    act(at=(1, 1))"], "go()"),
    "a lambda": (["go = lambda: app.click(at=(1, 1))"], "go()"),
    "a list": (["steps = [app.element(5).click]"], "steps[0]()"),
    "an item taken from a list": (["steps = [app.element(5).click]"], "steps.pop()()"),
    "a loop over a list": (["steps = [app.element(5).click]"], "for step in steps:\n    step()"),
    "a loop's own name": (["for step in [app.element(5).click]:\n    pass"], "step()"),
    "a dictionary": (['acts = {"go": app.type_text}'], 'acts["go"]("x")'),
    "clicks made when read": (["clicks = (e.click() for e in [app.element(5)])"], "list(clicks)"),
    "map": (['typed = map(app.type_text, ["a"])'], "print(list(typed))"),
    "a drag": (["g = computer.begin_drag((1, 2))"], "with g:\n    pass"),
    "a drag from a stored method": (["start = app.begin_drag"], "g = start((1, 2))", "with g:\n    pass"),
    "with": (["with app.begin_drag((1, 2)) as g:\n    pass"], "print(g.status())"),
    "an alias": ([PRESS, "again = press"], "again()"),
    "an alias in an alias": ([PRESS, "a = [press]", "b = a[0]"], "b()"),
    "several names": (["press, n = app.element(5).click, 5"], "press()"),
    "rebound to a method": (["press = 5", "press = app.click"], "press(at=(1, 1))"),
    "rebound later in the same step": (["press = app.click\npress = 5"], "press(at=(1, 1))"),
    "appended": (["steps = []", "steps.append(app.click)"], "steps[0](at=(1, 1))"),
    "appended through an alias": (["steps = []", "same = steps", "same.append(app.click)"], "steps[0](at=(1, 1))"),
    "seen through an earlier alias": (["steps = []", "same = steps", "steps.append(app.click)"], "same[0](at=(1, 1))"),
    "appended by a function": (["steps = []\ndef arm():\n    steps.append(app.click)", "arm()"], "steps[0](at=(1, 1))"),
    "handed to a function that keeps it": (["steps = []\ndef keep(f):\n    steps.append(f)", "keep(app.click)"],
                                         "steps[0](at=(1, 1))"),
    "handed to a function named like a builtin": (["steps = []\ndef filter(f):\n    steps.append(f)", "filter(app.click)"],
                                                 "steps[0](at=(1, 1))"),
    "stored under a key": (["acts = {}", 'acts["go"] = app.click'], 'acts.get("go")(at=(1, 1))'),
    "added to a list": (["steps = []", "steps += [app.click]"], "steps[0](at=(1, 1))"),
    "a function that calls a kept name": ([PRESS, "def go():\n    press()"], "go()"),
    "a function whose name gets a method later": (["def go():\n    press()", PRESS], "go()"),
    "a function that returns a method": (["def give():\n    f = app.click\n    return f", "f = give()"], "f(at=(1, 1))"),
    "a function that returns a method, in a dictionary": (
        ["def give():\n    return app.click", "acts = {}", 'acts["give"] = give', 'f = acts["give"]()'], "f(at=(1, 1))"),
    "code that does not parse": ([PRESS], "press("),
}


@pytest.fixture(params=REACHES)
def reached(request):
    """The steps that keep a name, and the last one, whose text does not name an input method."""
    first, *rest = REACHES[request.param]
    return [APP + first[0], *first[1:], *rest[:-1]], rest[-1]


def test_a_step_that_uses_a_name_kept_from_an_earlier_one_is_input(reached):
    earlier, last = reached
    assert not is_input(last)
    for code in earlier:
        KEPT.note(code)
    assert is_input(last)


async def test_such_a_step_is_asked_about_before_every_click(reached):
    earlier, last = reached
    overlay = Overlay(FakeAgent([*(("Prepare", code) for code in earlier), ("Finish", last)]), confirm_all=True)
    await overlay.start()
    async with asyncio.timeout(2):
        while not (questions := overlay.of("confirm")) or "Prepare" in questions[-1].fields["question"]:
            assert overlay.of("done") == [], "the last step ran with no question"
            for question in questions:
                await overlay.send("answer", task="t1", id=question.fields["id"], allow=True)
            await asyncio.sleep(0.001)
    await overlay.session.close()


async def test_a_risky_title_on_a_kept_name_is_asked_about():
    overlay = Overlay(FakeAgent([("Look at the reply", APP + PRESS), ("Send the reply", "press()")]))
    await overlay.start()
    await overlay.until("confirm")
    assert overlay.of("confirm")[0].fields["question"] == "Send the reply?"
    await overlay.session.close()


async def test_your_hands_pause_a_step_that_uses_a_kept_name():
    KEPT.note(APP + PRESS)
    overlay = Overlay(FakeAgent([("Go on", "press()")]), confirm=False, hands_off=Hands(active=True))
    await overlay.start()
    await overlay.until("paused")
    assert overlay.of("step") == []


async def test_a_kept_name_marks_the_input_as_the_agent_s_and_the_failure_as_a_possible_change():
    marks = []

    class Marked(Hands):
        def acting(self):
            marks.append("acting")

    KEPT.note(APP + PRESS)

    async def run(on_event, authorize):
        on_event("tool_call", {"name": "computer_use", "arguments": {"title": "Go on", "code": "press()"}})
        raise RuntimeError("The window closed")

    overlay = Overlay(Scripted(run), hands_off=Marked())
    await overlay.start()
    await overlay.until("failed")
    assert marks == ["acting"]
    assert overlay.events[-1] == event("failed", reason="The window closed", detail="something may have changed; check the app")


@pytest.mark.parametrize(("earlier", "read"), [
    ([PRESS], "print(app.read().text)"),
    ([PRESS + "\npress()"], "print(app.element(5).read())"),
    (["sent = app.element(5).click()"], "print(sent)"),
    (["def go(n):\n    app.element(n).click()\n    return app.read().text", "text = go(5)"], "print(text)"),
    (["def go(n):\n    app.element(n).click()", "lines = []\nlines.append(app.read().text)\ngo(5)"], "print(lines)"),
    (["steps = [app.element(5).click]", "done = steps[0]()"], "print(done)"),
    ([PRESS], "press = app.element(5)\nprint(press.read())"),
    ([PRESS], "def press():\n    return 5\nprint(press())"),
    ([PRESS, "print(press)"], "print('press', app.read().text)"),
    (["import re\nseen = re.findall('click', app.read().text)"], "print(len(seen))"),
    (["def text(w):\n    return app.read(window=w).text"], "print(text(0))"),
])
def test_a_read_after_a_step_with_input_is_still_a_read(earlier, read):
    KEPT.note(APP + earlier[0])
    for code in earlier[1:]:
        KEPT.note(code)
    assert check(read) is None
    assert not is_input(read)


def worker(answer):
    async def reset():
        return answer

    return Worker(reset)


async def run_in(at: Worker, code: str):
    async def start():
        return "ran"

    return await limited(start, code, None, worker=at)


async def test_the_names_are_forgotten_when_the_driver_confirms_a_reset():
    at = worker("Reset")
    await run_in(at, APP + PRESS)
    assert is_input("press()")
    await at.clear()  # a pause, a stop or the end of the task
    assert not is_input("press()")


async def test_the_names_are_kept_when_the_driver_does_not_confirm_the_reset():
    class Failed:
        isError = True

    at = worker(Failed())
    await run_in(at, APP + PRESS)
    await at.clear()
    assert is_input("press()")


async def test_a_step_allowed_while_a_reset_is_under_way_is_remembered():
    going = asyncio.Event()

    async def reset():
        await going.wait()
        return "Reset"

    at = Worker(reset)
    await run_in(at, "print(1)")
    clearing = asyncio.ensure_future(at.clear())
    await asyncio.sleep(0)
    KEPT.note(APP + PRESS)  # allowed now, but it runs in the new worker
    running = asyncio.ensure_future(run_in(at, APP + PRESS))
    going.set()
    await asyncio.gather(clearing, running)
    assert is_input("press()")
