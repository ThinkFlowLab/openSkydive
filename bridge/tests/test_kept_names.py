"""The driver's worker keeps a call's names: a later step that uses one bound to an input method counts as input."""

import asyncio

import pytest

from openskydive_bridge import code_loop
from openskydive_bridge.code_check import check
from openskydive_bridge.code_loop import Cut, Worker, limited
from openskydive_bridge.driver import Driver, Driving
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.gate import is_input
from openskydive_bridge.kept_names import KeptNames, StoredStep
from openskydive_bridge.point_check import check_code

from .driven_tasks import DrivenTasks, Helper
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
    "a chain of iterators": (["from itertools import chain\nc = chain([app.click])"], "next(c)(at=(1, 1))"),
    "a named tuple's field": (["from collections import namedtuple\nPair = namedtuple('Pair', 'go n')", "a = Pair(app.click, 5)"],
                              "b = a.go\nb(at=(1, 1))"),
    "an attribute taken back": (["def a():\n    return 5", "a.go = app.click", "b = a.go"], "b(at=(1, 1))"),
    "a keyword of dict": (["a = dict(k=app.click)"], "a['k'](at=(1, 1))"),
    "added with extend": (["a = []\nb = a", "a.extend([app.click])"], "b[0](at=(1, 1))"),
    "a sort key": (["a = lambda n: app.element(n).click()"], "sorted([5, 6], key=a)"),
    "a generator over stored methods": (["a = [app.click]", "b = (f() for f in a)"], "list(b)"),
    "a lambda that adds to a list": (["a = []\nb = lambda f: a.append(f)", "b(app.click)"], "a[0](at=(1, 1))"),
    "a list that holds itself": (["a = []", "a.append(a)\na.append(app.click)"], "a[0][1](at=(1, 1))"),
    "bound under a condition": (["a = 5\nif a:\n    b = app.click"], "b(at=(1, 1))"),
    "a default that is a method": (["def a(f=app.click):\n    return f", "b = a()"], "b(at=(1, 1))"),
    "a kept function in another one": (["def a():\n    app.click()", "def b():\n    a()", "c = [b]"], "c[0]()"),
    "a deque": (["from collections import deque\nq = deque([app.click])"], "q[0](at=(1, 1))"),
    "a default": (["from collections import defaultdict\nd = defaultdict(lambda: app.click)"], "d[1](at=(1, 1))"),
    "an ordered dictionary": (["from collections import OrderedDict\nd = OrderedDict(go=app.click)"], "d['go'](at=(1, 1))"),
    "a named tuple": (["from collections import namedtuple\nP = namedtuple('P', 'go')\np = P(app.click)"], "p.go(at=(1, 1))"),
    "cast": (["from typing import cast\nf = cast(object, app.click)"], "f(at=(1, 1))"),
    "repeat": (["import itertools\nr = itertools.repeat(app.click)"], "next(r)(at=(1, 1))"),
    "an import given an app's name": (["from collections import deque as app\nq = app([press])", PRESS + "\nq = app([press])"],
                                      "q[0]()"),
    "a comprehension over a name of its own": (["steps = [app.click]"], "print([steps(at=(1, 1)) for steps in steps])"),
    "a comprehension's name used outside it": (["step = app.click"], "print([step for step in range(2)])\nstep(at=(1, 1))"),
    "a function that returns a lambda": (["def make(n):\n    return lambda: app.element(n).click()", "press = make(5)"], "press()"),
    "a list of lambdas": (["acts = [lambda: app.click(at=(1, 1))]", "act = acts[0]"], "act()"),
    "the app as an argument": (["def give(a):\n    return a.click", "f = give(app)"], "f(at=(1, 1))"),
    "a function given the app": (["def go(a):\n    a.click(at=(1, 1))"], "go(app)"),
    "an exception's argument": (["try:\n    raise ValueError(app.click)\nexcept ValueError as e:\n    held = e.args[0]"],
                                "held(at=(1, 1))"),
    "an exception kept whole": (["try:\n    raise ValueError(app.click)\nexcept ValueError as e:\n    error = e"],
                                "error.args[0](at=(1, 1))"),
    "list.append": (["steps = []", "list.append(steps, app.click)"], "steps[0](at=(1, 1))"),
    "dict.update": (["acts = {}", "dict.update(acts, go=app.click)"], 'acts["go"](at=(1, 1))'),
    "map of an append": (["steps = []", "list(map(steps.append, [app.click]))"], "steps[0](at=(1, 1))"),
    "heapq": (["import heapq\nsteps = []", "heapq.heappush(steps, app.click)"], "steps[0](at=(1, 1))"),
    "two names for one list": (["a = b = []", "a.append(app.click)"], "b[0](at=(1, 1))"),
    "one list in two places": (["a, b = [[]] * 2", "a.append(app.click)"], "b[0](at=(1, 1))"),
    "a mutable default": (["def keep(f, held=[]):\n    held.append(f)\n    return held", "keep(app.click)", "all_ = keep(None)"],
                          "all_[0](at=(1, 1))"),
    "a list from a helper": (["steps = []\ndef mine():\n    return steps", "mine().append(app.click)"], "steps[0](at=(1, 1))"),
    "an attribute of the app": (["app.go = app.click"], "app.go(at=(1, 1))"),
    "an attribute of an import": (["from collections import Counter\nCounter.go = app.click"], "Counter.go(at=(1, 1))"),
    "a copy made before the original changes": (
        ["other = app\nfor _ in range(2):\n    late = other\n    other = app.click"], "late(at=(1, 1))"),
    "a loop over a name of its own": (["steps = [app.click]"], "for steps in steps:\n    steps(at=(1, 1))"),
    "after a loop that may not run": (["press = app.click"], "for press in []:\n    pass\npress(at=(1, 1))"),
    "a rebinding that uses it": (["press = app.click"], "press = press(at=(1, 1))"),
    "added to": (["steps = [app.click]"], "steps += []"),
}


# A name that a comprehension of the same step uses for itself, bound around it in each way a step can bind one.
SAME_NAME = "\nprint([go for go in range(3)])"
REACHES |= {
    "a function and a comprehension's name": (["def go(n=5):\n    app.element(n).click()" + SAME_NAME], "go()"),
    "a class and a comprehension's name": (["class go:\n    act = app.click" + SAME_NAME], "go.act(at=(1, 1))"),
    "an import and a comprehension's name": (["from collections import deque as go" + SAME_NAME, "go.act = app.click"],
                                             "go.act(at=(1, 1))"),
    "an exception and a comprehension's name": (
        ["try:\n    raise ValueError(app.click)\nexcept ValueError as go:\n    print([go for go in range(3)])\n    kept = go"],
        "kept.args[0](at=(1, 1))"),
    "with and a comprehension's name": (["with app.begin_drag((1, 2)) as go:\n    pass" + SAME_NAME], "print(go.status())"),
    "a match and a comprehension's name": (["match app.click:\n    case go:\n        pass" + SAME_NAME], "go(at=(1, 1))"),
    "a match over a name for the app": (["go = app", "match app.click:\n    case go:\n        pass"], "go(at=(1, 1))"),
    "a match of a list": (["match [app.click, 5]:\n    case [*go]:\n        pass" + SAME_NAME], "go[0](at=(1, 1))"),
    "a match of a dictionary": (["match {'a': app.click}:\n    case {**go}:\n        pass" + SAME_NAME], "go['a'](at=(1, 1))"),
    "a walrus inside a comprehension": (["print([(go := app.click) for n in range(1)])" + SAME_NAME], "go(at=(1, 1))"),
    "a function bound before a later stored click": (["def go(n=5):\n    app.element(n).click()" + SAME_NAME, PRESS], "go()"),
}


@pytest.fixture(params=REACHES)
def reached(request):
    """The steps that keep a name, and the last one, whose text does not name an input method."""
    first, *rest = REACHES[request.param]
    return [APP + first[0], *first[1:], *rest[:-1]], rest[-1]


def test_a_step_that_uses_a_name_kept_from_an_earlier_one_is_input(reached):
    earlier, last = reached
    kept = KeptNames()
    assert not is_input(last) and not kept.used_by(last)
    for code in earlier:
        kept.note(code)
    assert kept.used_by(last)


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


async def used_with_your_hand_on_the_mouse(last, **start):
    """What ends a task whose last step comes while you move the mouse."""
    hands = Hands()

    async def run(on_event, authorize):
        await authorize("Look", APP + PRESS)
        hands.active = True
        await authorize("Go on", last)
        return "ran"

    overlay = Overlay(Scripted(run), confirm=False, hands_off=hands, watch_every=60)
    await overlay.start(**start)
    async with asyncio.timeout(2):
        while not (ended := overlay.of("paused") + overlay.of("done")):
            await asyncio.sleep(0.001)
    await overlay.session.close()
    return ended[0].type


async def test_your_hands_pause_a_step_that_uses_a_kept_name():
    assert await used_with_your_hand_on_the_mouse("press()") == "paused"
    assert await used_with_your_hand_on_the_mouse("print(app.read())") == "done"


async def test_in_background_mode_only_a_step_that_takes_the_mouse_waits_for_your_hands():
    assert await used_with_your_hand_on_the_mouse("press()", background=True) == "done"
    assert await used_with_your_hand_on_the_mouse("computer.click(at=(1, 1))", background=True) == "paused"


async def test_a_kept_name_marks_the_input_as_the_agent_s_and_the_failure_as_a_possible_change():
    marks = []

    class Marked(Hands):
        def acting(self):
            marks.append("acting")

    async def run(on_event, authorize):
        await authorize("Look", APP + PRESS)
        on_event("tool_call", {"name": "computer_use", "arguments": {"title": "Look", "code": "print(app.read())"}})
        on_event("tool_result", {"name": "computer_use", "result": {}})
        assert marks == []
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
    ([PRESS], "press = app.element(5)\nprint(press.read())"),
    ([PRESS], "def press():\n    return 5\nprint(press())"),
    ([PRESS, "print(press)"], "print('press', app.read().text)"),
    (["lines = app.read().text.splitlines()", PRESS], "lines = app.read().text.splitlines()\nprint(lines)"),
    (["lines = app.read().text.splitlines()", PRESS], "for line in app.read().text.splitlines():\n    print(line)"),
    (["def press(n):\n    app.element(n).click()", "text = app.read().text"], "print(text)"),
    (["import re\nlimit = 5", PRESS], "print(re.findall('a', app.read().text)[:limit])"),
    (["lines = app.read().text.splitlines()\nprint(lines)", "app.element(5).click()"], "print(lines)"),
    ([PRESS], "steps = [n for n in range(3)]\nprint(steps)"),
    (["print([w for w in app.read().text.split()])", PRESS], "print([w for w in app.read().text.split() if w])"),
    ([PRESS + "\nprint([w for w in app.read().text.split()])"], "print({w: 1 for w in app.read().text.split()})"),
    (["import re\nfrom collections import Counter", PRESS], "print(Counter(re.findall('a', app.read().text)))"),
    ([PRESS], check_code("Mail", "mark")),
    ([check_code("Mail", "mark"), PRESS], check_code("Mail", "mark")),
    (["import re\nseen = re.findall('click', app.read().text)"], "print(len(seen))"),
    (["def text(w):\n    return app.read(window=w).text"], "print(text(0))"),
])
def test_a_read_after_a_step_with_input_is_still_a_read(earlier, read):
    kept = KeptNames()
    for code in [APP + earlier[0], *earlier[1:]]:
        kept.note(code)
    assert check(read) is None
    assert not is_input(read) and not kept.used_by(read)


@pytest.mark.parametrize(("earlier", "read"), [
    (["def go(n):\n    app.element(n).click()\n    return app.read().text", "text = go(5)"], "print(text)"),
    (["def go(n):\n    app.element(n).click()", "lines = []\nlines.append(app.read().text)\ngo(5)"], "print(lines)"),
    (["steps = [app.element(5).click]", "done = steps[0]()"], "print(done)"),
])
def test_after_a_stored_click_a_read_of_any_other_name_counts_too(earlier, read):
    """The price of not following which name got the method. Without a stored click none of these would count."""
    kept = KeptNames()
    for code in [APP + earlier[0], *earlier[1:]]:
        kept.note(code)
    assert kept.used_by(read)


def test_a_step_that_python_would_not_run_leaves_nothing():
    kept = KeptNames()
    kept.note(APP + "def go(a, a):\n    app.click()")
    assert not kept.used_by("go(1, 2)")
    kept.allow(StoredStep("press = app.click(", "", None))
    assert not kept.stored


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
    assert at.kept.used_by("press()")
    await at.clear()  # a pause, a stop or the end of the task
    assert not at.kept.used_by("press()")


async def test_the_names_are_kept_when_the_driver_does_not_confirm_the_reset():
    class Failed:
        isError = True

    at = worker(Failed())
    await run_in(at, APP + PRESS)
    await at.clear()
    assert at.kept.used_by("press()")


async def test_a_reset_of_one_worker_leaves_the_names_of_another():
    one, other = worker("Reset"), worker("Reset")
    await run_in(one, APP + PRESS)
    await run_in(other, "print(1)")
    await other.clear()
    assert one.kept.used_by("press()") and not other.kept.used_by("press()")


async def test_a_step_allowed_while_a_reset_is_under_way_is_remembered():
    going = asyncio.Event()

    async def reset():
        await going.wait()
        return "Reset"

    at = Worker(reset)
    await run_in(at, "print(1)")
    clearing = asyncio.ensure_future(at.clear())
    await asyncio.sleep(0)
    at.kept.note(APP + PRESS)  # allowed now, but it runs in the new worker
    running = asyncio.ensure_future(run_in(at, APP + PRESS))
    going.set()
    await asyncio.gather(clearing, running)
    assert at.kept.used_by("press()")


async def test_a_step_stored_while_a_reset_is_under_way_keeps_what_it_was_allowed_with():
    going = asyncio.Event()

    async def reset():
        await going.wait()
        return "Reset"

    at, step = Worker(reset), StoredStep(APP + PRESS, "button Send", object())
    await run_in(at, "print(1)")
    clearing = asyncio.ensure_future(at.clear())
    await asyncio.sleep(0)
    at.kept.allow(step)
    running = asyncio.ensure_future(run_in(at, step.code))
    going.set()
    await asyncio.gather(clearing, running)
    assert at.kept.used_by("press()") and at.kept.stored == [step]


async def test_a_stored_step_is_kept_once_and_one_nobody_allowed_is_kept_too():
    kept, step = KeptNames(), StoredStep(APP + PRESS, "button Send", object())
    for _ in range(3):
        kept.allow(step)
        kept.note(step.code)
    assert kept.stored == [step]
    kept.note("other = app.click")
    kept.allow(StoredStep("print(1)", "", None))
    assert kept.stored == [step, StoredStep("other = app.click", "", None)]


async def test_a_step_that_uses_a_kept_name_gets_the_limit_of_input(monkeypatch):
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.02)
    at = worker("Reset")
    await run_in(at, APP + PRESS)

    async def slow():
        await asyncio.sleep(5)

    assert isinstance(await limited(slow, "press()", None, worker=at), Cut)


@pytest.mark.parametrize(("mode", "options", "ended"), [
    ("dry", {}, "not_run"), ("guide", {}, "not_run"), ("act", {"confirm_all": True}, "asked"),
])
async def test_the_names_of_a_driven_task_whose_reset_failed_count_in_the_next_one(mode, options, ended):
    """Each driven task has a Driver of its own; the helper process and its names outlive it."""
    driven = DrivenTasks(**options)
    driven.desk.failing = True
    assert (await driven.task("act", APP + PRESS, allow=True))[0] == ["ran"]
    assert (await driven.task(mode, "press()"))[0] == [ended]
    assert driven.clicks == 0
    await driven.session.close()


async def test_the_names_of_a_driven_task_end_with_a_confirmed_reset():
    driven = DrivenTasks(confirm=False)
    await driven.task("act", APP + PRESS)
    assert driven.desk.resets == 1
    assert (await driven.task("dry", "press = 5\nprint(press)", "print([press])"))[0] == ["ran", "ran"]
    await driven.session.close()


async def test_a_step_queued_before_an_interruption_does_not_use_a_kept_name():
    async def authorize(title, code):
        return None

    answers = []
    driving = Driving(Helper(), answers.append)
    driving.worker.kept.note(APP + PRESS)
    agent = Driver(driving)
    agent.step("late", "Go on", "press()", holds=1)
    agent.step("look", "Look", "print(5)", holds=1)
    agent.step("first", "Look", APP + PRESS)
    agent.finish("done")
    await agent.run("", "", lambda kind, data: None, authorize)
    assert [(a.id, a.outcome) for a in answers] == [("late", "not_run"), ("look", "ran"), ("first", "ran")]
    assert "interrupted while queued" in answers[0].note
