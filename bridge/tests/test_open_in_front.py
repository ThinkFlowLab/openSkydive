"""On macOS a request that is only to open an app ends without the brain once its window is in front, whether the app was
closed or open (open_first.py); a minimized one, and anything the bridge cannot confirm goes to the brain."""

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from openskydive_bridge import app_switch, mac_top_window, open_first, real_agent
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.mac_top_window import Window, top_pid
from openskydive_bridge.open_first import NOT_IN_FRONT_NOTE, ONLY_OPEN, OPENED_NOTE, Hints, asked_app, noted, only_answer

from .test_show_app import Front, authorizer_for
from .test_open_first import RUNNING, Toolkit, act, agent_with, authorizing

CALCULATOR = "'计算器' 1 window(s), also 'Calculator'"
MINIMIZED = "'计算器' 0 window(s), also 'Calculator'"
OTHERS = "'日历' 0 window(s), also 'Calendar'\n'科学计算器' 0 window(s)"
TARGET = app_switch.MacTarget("计算器", 41, "/System/Applications/Calculator.app", "com.apple.calculator")

INSTALLED_AT = getattr(mac_top_window, "installed_at", None)


@pytest.fixture(autouse=True)
def one_copy(monkeypatch):
    """Where macOS knows each app to be installed: one place, unless a test says otherwise."""
    at = {TARGET.bundle: [TARGET.path]}
    monkeypatch.setattr(mac_top_window, "installed_at", lambda bundle: at.get(bundle, []), raising=False)
    return at


class Desk:
    """The Mac's side: what is brought forward, and whether the window is then seen in front."""

    def __init__(self, monkeypatch, shown=True, target=TARGET):
        self.shown, self.target, self.asked, self.during = shown, target, [], lambda: None
        monkeypatch.setattr(real_agent.sys, "platform", "darwin")
        monkeypatch.setattr(app_switch, "lookup", lambda name: self.target)
        monkeypatch.setattr(open_first, "shown_in_front", self.show)

    def show(self, app, wanted, target):
        self.asked.append(app)
        self.during()
        return self.shown and wanted()


def run_of(words, asked=None, *, shows=True, refuse=None, acts=True):
    """The run's authorize in the foreground mode (``shows``: it has what brings an app forward), or in Background mode."""
    authorize = authorizing(asked if asked is not None else [], refuse=refuse, acts=acts, words=words)
    authorize._show = (lambda *given: True) if shows else None
    authorize.free, authorize.holds = True, 0
    return authorize


async def opens(words, toolkit, authorize=None, ear=None, only=True):
    sent, hints = [], Hints()
    if ear:
        hints.remember(words, ear, only)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act(words), "c", lambda kind, data: None, authorize or run_of(words))
    return answer, sent, agent


# Closed: opened, brought forward, and only then called opened.


@pytest.mark.parametrize("ear", [None, "计算器"])
async def test_a_closed_app_is_brought_forward_before_it_is_called_opened(monkeypatch, ear):
    desk, toolkit = Desk(monkeypatch), Toolkit()
    answer, sent, _ = await opens("打开计算器", toolkit, ear=ear)
    assert desk.asked == ["计算器"] and len(toolkit.calls) == 1
    assert sent == [] and answer.startswith("已打开计算器。")


async def test_a_closed_app_that_stays_behind_is_not_called_opened_and_the_brain_is_told(monkeypatch):
    Desk(monkeypatch, shown=False)
    toolkit = Toolkit()
    answer, sent, agent = await opens("打开计算器", toolkit)
    assert len(sent) == 1 and not answer.startswith("已打开")
    assert agent.given[1]["content"] == toolkit.read + noted(OPENED_NOTE, "计算器") + NOT_IN_FRONT_NOTE.format(app="计算器")
    assert len(toolkit.calls) == 1  # not opened a second time


async def test_an_app_opened_for_more_work_is_left_to_the_brain_s_own_steps(monkeypatch):
    desk, toolkit = Desk(monkeypatch), Toolkit()
    _, sent, agent = await opens("打开计算器，算 12*7", toolkit, ear="计算器", only=False)
    assert desk.asked == [] and len(sent) == 1
    assert agent.given[1]["content"] == toolkit.read + noted(OPENED_NOTE, "计算器")


async def test_background_mode_takes_no_focus(monkeypatch):
    desk = Desk(monkeypatch)
    answer, sent, _ = await opens("打开计算器", Toolkit(), run_of("打开计算器", shows=False))
    assert desk.asked == [] and sent == [] and answer.startswith("已打开计算器。")  # as before
    toolkit = Toolkit(running=CALCULATOR, closed=OTHERS)
    _, sent, _ = await opens("打开计算器", toolkit, run_of("打开计算器", shows=False))
    assert desk.asked == [] and len(sent) == 1  # an open app in Background mode: the brain's, as before


# Open already, with a window or minimized.


@pytest.mark.parametrize("running", [CALCULATOR, MINIMIZED])
@pytest.mark.parametrize("words, ear", [("打开计算器", None), ("open Calculator", None), ("请帮我打开计算器。", None),
                                        ("打开计算器。", "计算器"), ("打开计算器。", "Calculators"),
                                        ("打开计算器。", "Calculator / 计算器")])
async def test_an_open_app_is_shown_without_the_brain(monkeypatch, running, words, ear):
    desk, asked = Desk(monkeypatch), []
    toolkit = Toolkit(running=f"{running}\n{RUNNING}", closed=OTHERS)
    answer, sent, _ = await opens(words, toolkit, run_of(words, asked), ear=ear)
    assert desk.asked == ["计算器"] and sent == [] and asked == toolkit.calls == []  # only brought forward, nothing read
    assert answer.startswith(only_answer("计算器", words))


@pytest.mark.parametrize("words, ear, only", [
    ("打开计算器，算 12*7", "计算器", False), ("打开计算器，算 12*7", "计算器", True), ("打开计算器然后算五加六", "计算器", True),
    ("打开计算器并把它放到左边", None, True), ("open Calculator and add 2 and 3", "Calculator", True),
    ("别打开计算器", None, True), ("在后台打开计算器", "计算器", True), ("打开计算器", "计算器", False)])
async def test_any_more_words_about_an_open_app_are_the_brain_s(monkeypatch, words, ear, only):
    desk, toolkit = Desk(monkeypatch), Toolkit(running=CALCULATOR, closed=OTHERS)
    answer, sent, _ = await opens(words, toolkit, ear=ear, only=only)
    assert len(sent) == 1 and desk.asked == [] and not answer.startswith(("已打开", "Opened"))


@pytest.mark.parametrize("running", [CALCULATOR, MINIMIZED])
async def test_an_open_app_that_stays_behind_is_the_brain_s(monkeypatch, running):
    Desk(monkeypatch, shown=False)
    toolkit = Toolkit(running=running, closed=OTHERS)
    answer, sent, _ = await opens("打开计算器", toolkit)
    assert len(sent) == 1 and not answer.startswith("已打开") and toolkit.calls == []


async def test_private_mode_s_scope_still_says_what_may_be_shown(monkeypatch):
    desk, authorize = Desk(monkeypatch), run_of("打开计算器")
    looked = []

    async def may_look(code):
        looked.append(code)
        return "outside the shared app" if "计算器" in code else None

    authorize.may_look = may_look
    answer, sent, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS), authorize)
    assert len(sent) == 1 and desk.asked == [] and not answer.startswith("已打开") and any("计算器" in c for c in looked)


async def test_an_open_that_failed_or_was_refused_ends_nothing(monkeypatch):
    desk = Desk(monkeypatch)
    for toolkit, authorize in ((Toolkit(ok=False), run_of("打开计算器")), (Toolkit(), run_of("打开计算器", refuse="Stopped"))):
        answer, sent, _ = await opens("打开计算器", toolkit, authorize, ear="计算器")
        assert len(sent) == 1 and desk.asked == [] and not answer.startswith("已打开")


async def test_a_dry_run_and_other_systems_show_nothing(monkeypatch):
    desk = Desk(monkeypatch)
    _, sent, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS), run_of("打开计算器", acts=False))
    monkeypatch.setattr(real_agent.sys, "platform", "win32")
    _, more, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS))
    assert len(sent) == len(more) == 1 and desk.asked == []


# Never the wrong app.


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(open_first.sys, "platform", "darwin")


def entries(text):
    from openskydive_bridge.first_look import running_apps

    return running_apps(text)


@pytest.mark.parametrize("words, running, closed, found", [
    ("打开计算器", CALCULATOR, OTHERS, ("计算器", "chosen")), ("open calculator", MINIMIZED, OTHERS, ("计算器", "chosen")),
    ("打开计算器", RUNNING, f"{OTHERS}\n{MINIMIZED}", ("计算器", "chosen")),  # installed, not running
    ("打开科学计算器", CALCULATOR, OTHERS, ("科学计算器", "chosen")),
    ("打开计算", CALCULATOR, OTHERS, (None, "unknown")),  # a part of a name
    ("打开高级计算器", CALCULATOR, OTHERS, (None, "unknown")),  # an app that is not here
    ("打开计算器", f"{CALCULATOR}\n'计算器' 1 window(s)", OTHERS, (None, "several")),  # two that run have the name
    ("打开计算器", CALCULATOR, f"{OTHERS}\n'计算器' 0 window(s)", (None, "several")),  # and so has another, beside it
    ("打开计算器", CALCULATOR, f"{OTHERS}\n'Abacus' 0 window(s), also '计算器'", (None, "several")),
    ("open openSkydive", "'openSkydive' 1 window(s)", OTHERS, (None, "own_app")),
    ("打开计算器", RUNNING, OTHERS, (None, "unknown")),  # deleted since: no app has the name
    ("打开计算器", "", "", (None, "unknown"))])
def test_the_app_is_the_only_one_of_the_whole_name(on_mac, words, running, closed, found):
    assert asked_app(words, entries(running), entries(closed)) == found


@pytest.mark.parametrize("target", [None])
async def test_two_processes_of_one_name_or_a_menu_bar_app_are_the_brain_s(monkeypatch, target):
    desk = Desk(monkeypatch, target=target)  # app_switch.lookup finds no one app to switch to
    _, sent, _ = await opens("打开计算器", Toolkit(running=MINIMIZED, closed=OTHERS))
    assert len(sent) == 1 and desk.asked == []


async def test_an_app_deleted_while_it_is_opened_is_the_brain_s(monkeypatch):
    desk = Desk(monkeypatch)
    answer, sent, _ = await opens("打开计算器", Toolkit(read="Error: application not found: 计算器", ok=False))
    assert len(sent) == 1 and desk.asked == [] and not answer.startswith("已打开")


async def test_an_app_installed_since_the_last_request_is_found(monkeypatch):
    desk, toolkit = Desk(monkeypatch), Toolkit(closed=OTHERS)
    _, sent, _ = await opens("打开计算器", toolkit)
    assert len(sent) == 1 and desk.asked == []
    toolkit.closed += "\n'计算器' 0 window(s)"
    answer, sent, _ = await opens("打开计算器", toolkit)
    assert sent == [] and answer.startswith("已打开计算器。")  # each request lists the apps anew


# The ear's name fits no app: the user's own words name it, if they are the whole command.


@pytest.mark.parametrize("ear", ["Calculators", "Calculator / 计算器"])
async def test_the_user_s_own_name_is_used_when_the_ear_s_fits_no_app(monkeypatch, ear):
    Desk(monkeypatch)
    answer, sent, _ = await opens("打开计算器。", Toolkit(), ear=ear)
    assert sent == [] and answer.startswith("已打开计算器。")


@pytest.mark.parametrize("words, closed", [
    ("打开Chrome", "'Google Chrome' 0 window(s)\n'Google Chrome for Testing' 0 window(s)"),
    ("打开计算器", "'计算器' 0 window(s)\n'Abacus' 0 window(s), also '计算器'"), ("打开微信", OTHERS)])
async def test_the_user_s_own_name_opens_nothing_when_it_fits_two_apps_or_none(monkeypatch, words, closed):
    desk, toolkit = Desk(monkeypatch), Toolkit(closed=closed)
    _, sent, _ = await opens(words, toolkit, ear="Something else")
    assert len(sent) == 1 and toolkit.calls == [] and desk.asked == []


async def test_an_app_the_ear_named_that_the_words_do_not_is_still_not_opened(monkeypatch):
    Desk(monkeypatch)
    toolkit = Toolkit()
    _, sent, _ = await opens("打开计算器", toolkit, ear="日历")
    assert len(sent) == 1 and toolkit.calls == []


# A pause, a stop, a new instruction.


@pytest.mark.parametrize("running, closed", [(CALCULATOR, OTHERS), (RUNNING, f"{OTHERS}\n{MINIMIZED}")])
async def test_a_hold_while_the_app_is_shown_leaves_the_end_to_the_brain(monkeypatch, running, closed):
    desk, words = Desk(monkeypatch), "打开计算器"
    authorize = run_of(words)
    desk.during = lambda: setattr(authorize, "holds", 1)
    answer, sent, _ = await opens(words, Toolkit(running=running, closed=closed), authorize)
    assert len(sent) == 1 and not answer.startswith("已打开")


async def test_a_hold_while_a_closed_app_is_opened_leaves_it_behind(monkeypatch):
    desk, authorize, toolkit = Desk(monkeypatch), run_of("打开计算器"), Toolkit()
    read = toolkit.call

    async def held(name, inputs):
        authorize.holds = 1  # paused and resumed during the read
        return await read(name, inputs)

    toolkit.call = held
    _, sent, _ = await opens("打开计算器", toolkit, authorize)
    assert len(sent) == 1 and desk.asked == []  # your window is not covered after it


@pytest.mark.parametrize("fails", ["still paused", "an error"])
async def test_a_pause_that_goes_on_or_an_error_leaves_the_end_to_the_brain(monkeypatch, fails):
    desk, authorize = Desk(monkeypatch), run_of("打开计算器")

    def during():
        if fails == "an error":
            raise RuntimeError("no answer from macOS")
        authorize.free = False

    desk.during = during
    answer, sent, _ = await opens("打开计算器", Toolkit(), authorize)
    assert len(sent) == 1 and not answer.startswith("已打开")


@pytest.mark.parametrize("show", [lambda *given: True, None])
async def test_the_run_s_own_authorizer_says_whether_apps_come_forward(monkeypatch, show):
    Desk(monkeypatch)
    agent = agent_with(Toolkit(), [])
    agent._authorize = authorizer_for(show)
    assert agent._brings_forward() is (show is not None)
    assert agent._authorize.free is True and isinstance(agent._authorize.holds, int)


async def test_a_new_instruction_while_the_app_opens_leaves_the_end_to_the_brain(monkeypatch):
    desk, toolkit, sent = Desk(monkeypatch), Toolkit(), []
    agent = agent_with(toolkit, sent)
    agent.steered = lambda: bool(toolkit.calls)
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, run_of("打开计算器"))
    assert len(sent) == 1 and desk.asked == []


async def test_a_stop_while_the_app_is_brought_forward_ends_the_bringing(monkeypatch):
    desk, started, seen = Desk(monkeypatch), asyncio.Event(), []
    loop = asyncio.get_running_loop()

    def show(app, wanted, target):
        loop.call_soon_threadsafe(started.set)
        while wanted():
            pass
        seen.append("left")
        return False

    monkeypatch.setattr(open_first, "shown_in_front", show)
    task = asyncio.create_task(opens("打开计算器", Toolkit()))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(200):
        if seen:
            break
        await asyncio.sleep(0.01)
    assert seen == ["left"] and desk.asked == []


async def test_a_follow_up_is_told_of_the_app_that_was_shown(monkeypatch):
    Desk(monkeypatch)
    toolkit, sent = Toolkit(running=CALCULATOR, closed=OTHERS), []
    agent = agent_with(toolkit, sent)
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, run_of("打开计算器"))
    await agent.run(act("算一下"), "c", lambda kind, data: None, run_of("算一下"))
    assert len(sent) == 1 and "计算器" in agent.given[1]["content"] and "0 button" not in agent.given[1]["content"]


async def test_the_log_says_that_the_window_was_confirmed_and_whose_name_was_used(monkeypatch):
    Desk(monkeypatch)
    for words, ear, fields in (("打开计算器", "计算器", {"in_front": True, "hint": "given"}),
                               ("打开计算器", "Calculators", {"in_front": True, "hint": "words"})):
        marks, hints = [], Hints()
        hints.remember(words, ear, True)
        agent = agent_with(Toolkit(), [], hints=hints)
        agent._mark = lambda event, **given: marks.append((event, given))
        await agent.run(act(words), "c", lambda kind, data: None, run_of(words))
        (mark,) = [given for event, given in marks if event == "first_look"]
        (shown,) = [given for event, given in marks if event == "open_shown"]
        assert mark["hint"] == fields["hint"] and shown["in_front"] is True and shown["ms"] >= 0
        assert "计算器" not in json.dumps(marks, ensure_ascii=False)


def test_the_ear_is_told_that_an_open_in_the_background_is_not_only_an_open():
    assert ("background" in ONLY_OPEN["description"]) is (sys.platform == "darwin")  # only there does it come to the front


# One hold number from the request's start to the last check.


class Mac:
    """macOS as the bridge's own code sees it: the processes of the name, the app with the focus, the windows on top. At
    first another app's window covers the app's."""

    def __init__(self, monkeypatch, *, target=TARGET, front=99, windows=None, comes=True):
        self.target, self.active, self.comes = target, front, comes
        self.windows = [window(99, "Other"), window(TARGET.pid)] if windows is None else list(windows)
        self.brought, self.during = [], {}
        monkeypatch.setattr(real_agent.sys, "platform", "darwin")
        monkeypatch.setattr(app_switch, "lookup", self.lookup)
        monkeypatch.setattr(open_first.foreground.MacForeground, "front", lambda mac: self.active)
        monkeypatch.setattr(mac_top_window, "bring_to_top", self.bring)
        monkeypatch.setattr(mac_top_window, "_windows", lambda: iter(self.windows))
        monkeypatch.setattr(open_first, "settled", lambda look: look())

    def lookup(self, name):
        self.during.pop("lookup", lambda: None)()
        return self.target

    def bring(self, pid):
        self.brought.append(pid)
        if self.comes:
            self.active = pid
            self.windows.insert(0, window(pid))
        self.during.pop("bring", lambda: None)()
        return True


def window(pid, owner="计算器", layer=0, size=(400, 400), path="/System/Applications/Calculator.app/Contents/MacOS/Calculator"):
    return Window(owner, pid, layer, *size, path)


def pause_and_resume(authorize):
    authorize._arbiter.signal(pause_button("review"))
    authorize.paused(by_your_input=False)
    authorize._arbiter.signal(resume_button())
    authorize.resumed()


@pytest.mark.parametrize("running, closed", [(MINIMIZED, OTHERS), (CALCULATOR, OTHERS), (RUNNING, f"{OTHERS}\n{MINIMIZED}")])
@pytest.mark.parametrize("kind", [None, JiuwenAgent])
@pytest.mark.parametrize("when", ["the agent is built", "the apps are listed"])
async def test_a_pause_and_resume_at_any_step_before_moves_no_window(monkeypatch, running, closed, when, kind):
    mac, moved, sent = Mac(monkeypatch), [], []
    authorize = authorizer_for(lambda name, titles, wanted: moved.append(name) is None, front=Front(99))
    authorize.acts_on_apps, authorize.asked_for = True, "打开计算器"
    toolkit = Toolkit(running=running, closed=closed)
    agent = agent_with(toolkit, sent, kind=kind)
    agent._log_folder, (model, agent._agent), listing = None, (agent._agent, None), agent._refresher.opening

    async def build():  # the first request of a fresh start waits for it, in the agent's own ``run``
        if agent._agent is None and when == "the agent is built":
            pause_and_resume(authorize)
        agent._agent = model
        return model

    async def held(**given):
        done = await listing(**given)
        if when == "the apps are listed":
            pause_and_resume(authorize)
        return done

    agent._built, agent._refresher.opening = build, held
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorize)
    assert len(sent) == 1 and not answer.startswith("已打开")
    assert mac.brought == moved == toolkit.calls == []


async def test_a_pause_and_resume_while_the_process_is_looked_up_moves_no_window(monkeypatch):
    mac, moved, sent = Mac(monkeypatch), [], []
    authorize = authorizer_for(lambda name, titles, wanted: moved.append(name) is None, front=Front(99))
    authorize.acts_on_apps, authorize.asked_for = True, "打开计算器"
    loop = asyncio.get_running_loop()

    async def pause():
        pause_and_resume(authorize)

    mac.during["lookup"] = lambda: asyncio.run_coroutine_threadsafe(pause(), loop).result(3)
    agent = agent_with(Toolkit(running=MINIMIZED, closed=OTHERS), sent)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorize)
    assert len(sent) == 1 and not answer.startswith("已打开") and mac.brought == moved == []


async def test_a_pause_while_a_closed_app_s_opening_is_asked_about_opens_nothing(monkeypatch):
    desk, toolkit, given = Desk(monkeypatch), Toolkit(), run_of("打开计算器")

    async def authorize(*args, **options):
        authorize.holds += 1  # paused and resumed during the question
        return await given(*args, **options)

    vars(authorize).update(vars(given))
    _, sent, _ = await opens("打开计算器", toolkit, authorize)
    assert len(sent) == 1 and toolkit.calls == [] and desk.asked == []


# The process found first is the one that is shown and called opened.


OTHER = app_switch.MacTarget("计算器", 42, "/Applications/Other.app", "example.other")


@pytest.mark.parametrize("when", ["while the front is read", "as it comes forward", "at the last look at the processes"])
@pytest.mark.parametrize("other", [OTHER, None, TARGET.__class__("计算器", 43, TARGET.path, TARGET.bundle)])
async def test_another_process_of_the_name_is_neither_shown_nor_called_opened(monkeypatch, when, other):
    mac = Mac(monkeypatch)

    def change():
        mac.target, mac.windows = other, [window(99, "Other"), window(other.pid if other else 99)]

    if when == "while the front is read":  # the first process quits and its windows go
        monkeypatch.setattr(open_first.foreground.MacForeground, "front", lambda front: change() or 99)
    elif when == "as it comes forward":
        mac.during["bring"] = change
    else:
        mac.during["lookup"] = lambda: mac.during.update(lookup=change)
    answer, sent, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS))
    assert len(sent) == 1 and not answer.startswith("已打开")
    assert mac.brought == ([] if when == "while the front is read" else [TARGET.pid])  # the other one never


async def test_only_the_process_of_the_app_that_was_opened_is_shown(monkeypatch):
    """The driver opens an app by its name, and the name may be another app's by the time its process is looked up."""
    for target, done in ((TARGET, True), (OTHER, False), (None, False)):
        mac, toolkit = Mac(monkeypatch, target=target, windows=[window(99, "Other"), window(41), window(42)]), Toolkit()
        answer, sent, agent = await opens("打开计算器", toolkit)
        assert len(toolkit.calls) == 1 and mac.brought == ([TARGET.pid] if done else [])
        assert (sent == [] and answer.startswith("已打开计算器。")) is done
        assert done or agent.given[1]["content"].endswith(NOT_IN_FRONT_NOTE.format(app="计算器"))


async def test_an_app_whose_identity_was_not_listed_is_the_brain_s(monkeypatch):
    mac, toolkit = Mac(monkeypatch), Toolkit()
    monkeypatch.setattr(open_first, "closed_ids", lambda text: {})
    _, sent, _ = await opens("打开计算器", toolkit)
    assert len(sent) == 1 and mac.brought == [] and len(toolkit.calls) == 1


# Two copies of one app have the same name and the same identifier: only where they are tells them apart.


COPY = app_switch.MacTarget(TARGET.label, 42, "/Volumes/Backup/Calculator.app", TARGET.bundle)


@pytest.mark.parametrize("running, closed, opened", [(CALCULATOR, OTHERS, False), (RUNNING, f"{OTHERS}\n{MINIMIZED}", True)])
@pytest.mark.parametrize("target, installed, done", [
    (TARGET, [TARGET.path], True),
    (COPY, [TARGET.path], False),  # the process is of a copy that macOS does not list
    (TARGET, [TARGET.path, COPY.path], False),  # which of the two was meant, and opened, is not known
    (COPY, [TARGET.path, COPY.path], False),
    (TARGET, [], False)])  # macOS does not say
async def test_an_app_is_shown_only_when_it_runs_from_the_one_place_it_is_installed_at(
        monkeypatch, one_copy, running, closed, opened, target, installed, done):
    one_copy[TARGET.bundle] = installed
    mac = Mac(monkeypatch, target=target, windows=[window(99, "Other"), window(41), window(42)])
    toolkit = Toolkit(running=running, closed=closed)
    answer, sent, _ = await opens("打开计算器", toolkit)
    assert (sent == [] and answer.startswith("已打开计算器。")) is done
    assert ("Open 计算器" in [call["title"] for call in toolkit.calls]) is opened  # never for one that runs: the brain gets a read of it
    assert mac.brought == ([target.pid] if done else [])


@pytest.mark.parametrize("running, closed, title", [
    (CALCULATOR, OTHERS, "Read 计算器"), (RUNNING, f"{OTHERS}\n{MINIMIZED}", "Open 计算器")])
async def test_when_macos_cannot_be_asked_where_an_app_is_the_brain_goes_on(monkeypatch, running, closed, title):
    def cannot(bundle):
        raise OSError("Launch Services cannot be loaded")

    mac, toolkit = Mac(monkeypatch), Toolkit(running=running, closed=closed)
    monkeypatch.setattr(mac_top_window, "installed_at", cannot)
    answer, sent, _ = await opens("打开计算器", toolkit)
    assert len(sent) == 1 and mac.brought == [] and not answer.startswith("已打开")
    assert [call["title"] for call in toolkit.calls] == [title]


def test_one_place_written_in_two_ways_is_one_place(monkeypatch, tmp_path, one_copy):
    (tmp_path / "real" / "X.app").mkdir(parents=True)
    (tmp_path / "Applications").symlink_to(tmp_path / "real")  # as /Applications/Safari.app is
    linked, real = (str(tmp_path / name / "X.app") for name in ("Applications", "real"))
    one_copy["x"] = [real]
    monkeypatch.setattr(app_switch, "lookup", lambda name: app_switch.MacTarget("X", 5, linked, "x"))
    assert open_first.process_of("X").pid == 5
    one_copy["x"] = [real, real.replace("X.app", "Y.app")]
    assert open_first.process_of("X") is None


def test_the_identities_are_listed_only_for_an_opening_on_a_mac_and_no_model_is_given_them(capsys):
    from openskydive_bridge.restart import OPENING_LIST, _given

    apps = [SimpleNamespace(display_name=name, is_running=False, identifier=i, visible_window_count=0, aliases=())
            for name, i in (("It's \"1\"", "a.b"), ("计算器", "com.apple.calculator"), ("No id", None))]
    exec(open_first.with_closed(OPENING_LIST, "计算器", "darwin"), {"computer": SimpleNamespace(list_apps=lambda: apps)})
    listed = capsys.readouterr().out
    assert open_first.closed_ids(listed) == {"It's \"1\"": "a.b", "计算器": "com.apple.calculator"}
    assert "com.apple" not in _given(listed) and [name for name, *_ in open_first.split_listing(listed)[1]] == ["It's \"1\"", "计算器"]
    assert open_first.closed_ids(None) == open_first.closed_ids("closed app ('x', 'y')") == {}
    for app, system in (("", "darwin"), ("计算器", "linux"), ("计算器", "win32")):
        assert "closed app '" not in open_first.with_closed(OPENING_LIST, app, system)


# What is on top of the screen.


PANEL = window(7, "openSkydive", layer=3, path="/Applications/openSkydive.app/Contents/MacOS/openskydive")
OWN_WINDOW = window(7, "openSkydive", path="/Applications/openSkydive.app/Contents/MacOS/openskydive")
DIALOG = window(8, "UserNotificationCenter", layer=8, size=(260, 251),
                path="/System/Library/CoreServices/UserNotificationCenter.app/Contents/MacOS/UserNotificationCenter")
MENU_BAR = window(9, "Window Server", layer=24, size=(1710, 200),
                  path="/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/Resources/WindowServer")
DOCK = window(15, "程序坞", layer=20, size=(1710, 1107), path="/System/Library/CoreServices/Dock.app/Contents/MacOS/Dock")
SMALL = window(10, "Other", size=(190, 130))
FLOATING = window(11, "Notes on top", layer=3, path="/Applications/Notes on top.app/Contents/MacOS/x")
FULL_SCREEN = window(12, "Dimmer", layer=25, size=(1710, 1107), path="/Applications/Dimmer.app/Contents/MacOS/x")
FINDER = window(13, "访达", path="/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder")
UNKNOWN = window(14, "Gone", layer=3, path="")
# Programs under macOS's own folders, or named as if they were, that are none of the known ones.
PASSING = [window(16, "Overlay", layer=60, path=path) for path in (
    "/usr/local/bin/overlay", "/usr/bin/python3", "/System/Library/CoreServices/Spotlight.app/Contents/MacOS/Spotlight",
    "/System/Library/Input Methods/x", "/Applications/Dock.app/Contents/MacOS/Dock", f"{DOCK.path}2",
    f"/Users/Shared{DOCK.path}")]
OURS = window(TARGET.pid)


@pytest.mark.parametrize("over, seen", [
    ([], True), ([PANEL], True), ([OWN_WINDOW], True), ([DIALOG], True), ([MENU_BAR], True), ([DOCK], True), ([SMALL], True),
    ([MENU_BAR, DIALOG, PANEL, SMALL], True), ([window(99, "Other")], False), ([FINDER], False), ([FLOATING], False),
    ([FULL_SCREEN], False), ([UNKNOWN], False), ([PANEL, FLOATING], False), *(([each], False) for each in PASSING)])
def test_only_macos_s_own_overlays_and_our_panel_are_looked_through(over, seen):
    assert (top_pid([*over, OURS, window(99, "Other")]) == TARGET.pid) is seen


def test_a_floating_window_of_the_app_itself_is_the_app_s():
    assert top_pid([window(TARGET.pid, layer=3), window(99, "Other")]) == TARGET.pid
    assert top_pid([]) is None


DRIVER = "/Users/me/.openskydive/computer-use/os_adapter/macos/.build/Jiuwen CUA.app/Contents/MacOS/computer-use-driver"
SHEET = window(16, "Jiuwen CUA", path=DRIVER)


def test_the_driver_s_clear_pointer_sheet_is_looked_through_at_every_height():
    assert top_pid([SHEET, OURS]) == top_pid([SHEET._replace(layer=3), OURS]) == TARGET.pid
    assert top_pid([SHEET, window(99, "Other"), OURS]) == 99  # what it lies on is what covers the app


@pytest.mark.parametrize("path", ["", "/Applications/Jiuwen CUA.app/Contents/MacOS/computer-use-driver", f"{DRIVER}2",
                                  DRIVER.replace("Jiuwen CUA.app", "Other.app"), DRIVER.replace("computer-use-driver", "x")])
def test_a_window_that_only_has_the_driver_s_name_covers_the_app(path):
    assert top_pid([SHEET._replace(path=path), OURS]) == SHEET.pid


@pytest.mark.parametrize("front, windows, comes, brought, done", [
    (41, [OURS], False, 0, True),  # there already
    (41, [SHEET, OURS], False, 0, True),
    (41, [SHEET, window(99, "Other"), OURS], False, 1, False),
    (41, [], True, 0, False),  # it has the focus, and its only window is in the Dock
    (99, [window(99, "Other")], True, 0, False),  # minimized, hidden, or on another Space
    (41, [window(99, "Other"), OURS], True, 1, True),
    (41, [window(99, "Other"), OURS], False, 1, False),  # it has the focus, and another app's window stays over it
    (41, [PASSING[0], OURS], False, 1, False),
    (41, [PANEL, DIALOG, OURS], False, 0, True),
    (99, [OURS], False, 1, False),  # on top, but the keys go elsewhere
    (None, [PANEL, window(99, "Other"), OURS], True, 1, True)])  # the person wrote it in openSkydive's own bar
async def test_opened_is_said_only_of_the_window_on_top(monkeypatch, front, windows, comes, brought, done):
    mac = Mac(monkeypatch, front=front, windows=windows, comes=comes)
    answer, sent, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS))
    assert (sent == [] and answer.startswith("已打开计算器。")) is done and len(mac.brought) == brought


@pytest.mark.parametrize("goes", ["the focus", "the window"])
@pytest.mark.parametrize("windows, front", [([OURS], 41), (None, 99)])
async def test_an_app_covered_during_the_last_look_at_the_processes_is_not_called_opened(monkeypatch, goes, windows, front):
    mac = Mac(monkeypatch, front=front, windows=windows)

    def leave():
        if goes == "the focus":
            mac.active = 99
        else:
            mac.windows.insert(0, window(99, "Other"))

    mac.during["lookup"] = lambda: mac.during.update(lookup=leave)  # the first look is the one before it is shown
    answer, sent, _ = await opens("打开计算器", Toolkit(running=CALCULATOR, closed=OTHERS))
    assert len(sent) == 1 and not answer.startswith("已打开")


@pytest.mark.parametrize("fails", ["gone", "error", "timeout"])
def test_what_cannot_be_told_is_not_in_front(monkeypatch, fails):
    mac = Mac(monkeypatch)

    def bring(pid):
        if fails != "gone":
            raise OSError("no answer") if fails == "error" else open_first.subprocess.TimeoutExpired("lsappinfo", 1)
        return False

    monkeypatch.setattr(mac_top_window, "bring_to_top", bring)
    assert not open_first.shown_in_front("计算器", lambda: True, TARGET) and mac.brought == []


class Services:
    """The two calls of macOS's ApplicationServices that ``bring_to_top`` makes."""

    def __init__(self, running):
        self.running, self.asked = running, []

    def GetProcessForPID(self, pid, serial):  # noqa: N802 - macOS's name
        serial._obj.low = pid.value
        return 0 if pid.value in self.running else -600

    def SetFrontProcessWithOptions(self, serial, options):  # noqa: N802 - macOS's name
        self.asked.append((serial._obj.low, options.value))
        return 0


def test_a_process_is_brought_forward_by_its_number_and_one_that_quit_is_not_started(monkeypatch):
    services = Services({41})
    monkeypatch.setattr(mac_top_window.ctypes, "CDLL", lambda path: services)
    monkeypatch.setattr(open_first.subprocess, "Popen", lambda *args, **options: pytest.fail("a program was started"))
    assert mac_top_window.bring_to_top(41) and services.asked == [(41, 0)]
    assert not mac_top_window.bring_to_top(42) and services.asked == [(41, 0)]


class Rows:
    """WindowServer's list and CoreFoundation's reading of it, for ``mac_top_window._windows``."""

    def __init__(self, rows):
        self.rows, self.released = rows, 0

    def CGWindowListCopyWindowInfo(self, options, window):  # noqa: N802 - macOS's name
        return self.rows

    def CFArrayGetCount(self, rows):  # noqa: N802
        return len(rows)

    def CFArrayGetValueAtIndex(self, rows, index):  # noqa: N802
        return rows[index]

    def CFDictionaryGetValue(self, row, key):  # noqa: N802
        value = row.get(key)
        return [value] if isinstance(value, int | float) else value  # a number is an object there, also 0

    def CFNumberGetValue(self, value, kind, out):  # noqa: N802
        out._obj.value = value[0]
        return True

    def CFStringGetCString(self, name, out, size, encoding):  # noqa: N802
        out.value = name.encode()
        return True

    def CFRelease(self, rows):  # noqa: N802
        self.released += 1


class Places:
    """Launch Services' and CoreFoundation's side of ``mac_top_window.installed_at``."""

    def __init__(self, found):
        self.found, self.held = found, []

    def CFStringCreateWithCString(self, _, text, encoding):  # noqa: N802
        self.held.append(text)
        return text

    def LSCopyApplicationURLsForBundleIdentifier(self, bundle, error):  # noqa: N802
        if (found := self.found.get(bundle)) is not None:
            self.held.append(found)
        return found

    def CFArrayGetCount(self, found):  # noqa: N802
        return len(found)

    def CFArrayGetValueAtIndex(self, found, index):  # noqa: N802
        return found[index]

    def CFURLGetFileSystemRepresentation(self, url, whole, out, size):  # noqa: N802
        out.value = url or b""
        return url is not None

    def CFRelease(self, held):  # noqa: N802
        self.held.remove(held)


def test_where_an_app_is_installed_is_every_place_macos_knows(monkeypatch):
    places = Places({b"a": ["/A/计算器.app".encode(), b"/B/X.app"], b"b": [b"/A/X.app", None]})
    monkeypatch.setattr(mac_top_window, "_services", lambda: (places, places))
    assert INSTALLED_AT("a") == ["/A/计算器.app", "/B/X.app"]
    assert INSTALLED_AT("none") == INSTALLED_AT("b") == [] and places.held == []  # one that cannot be read: not known


def test_the_list_of_windows_is_read_front_to_back(monkeypatch):
    def row(pid, layer, name="计算器", alpha=1.0):
        return {"owner": name, "pid": pid, "layer": layer, "alpha": alpha, "bounds": {"width": 400.0, "height": 300.0}}

    rows = Rows([row(8, 25), row(9, 0, alpha=0), {"pid": 9}, row(41, 0), row(99, 0, None)])
    keys = {f"k_{key}": key for key in ("owner", "pid", "layer", "alpha", "bounds", "width", "height")}
    monkeypatch.setattr(mac_top_window.instant, "_mac_cg_handles", lambda: {"cg": rows, "cf": rows, **keys})
    monkeypatch.setattr(mac_top_window, "_program", lambda pid: DOCK.path)
    assert list(mac_top_window._windows()) == [
        ("计算器", 8, 25, 400, 300, DOCK.path), ("计算器", 41, 0, 400, 300, DOCK.path),
        ("", 99, 0, 400, 300, DOCK.path)]  # a faded one is none
    assert rows.released == 1 and mac_top_window.on_top(41) and mac_top_window.on_screen(99)
    assert not mac_top_window.on_top(99) and not mac_top_window.on_screen(8)
    monkeypatch.setattr(mac_top_window.instant, "_mac_cg_handles", lambda: None)
    assert list(mac_top_window._windows()) == [] and not mac_top_window.on_screen(41)


# The short way is for words that are only the command; the ear's word for it is not enough.


SHORT_WAY = ("打开计算器", "打开计算器。", "打开计算器！", "把计算器打开吧", "请打开计算器", "帮我打开计算器", "请帮我打开计算器", "麻烦打开计算器", "给我打开计算器", "我想打开计算器",
             "你帮我打开计算器", "把计算器打开", "帮我把计算器打开", "把计算器打开一下", "请把计算器打开。", "将计算器打开", "把计算器再打开", "再打开计算器", "再次打开计算器", "打开一下计算器",
             "打开计算器一下", "启动计算器", "Open Calculator",
             "open the calculator", "launch Calculator", "open up Calculator", "Please open Calculator", "open Calculator please",
             "Can you open Calculator?", "Could you open the Calculator?")
THE_BRAIN_S = ("在后台打开计算器", "后台打开计算器", "打开计算器，然后算 12×7", "打开计算器，算 12*7", "打开计算器然后算五加六", "打开计算器并把它放到左边", "把计算器打开，然后把日历打开",
               "把计算器打开放到左边", "打开计算器和日历", "别打开计算器", "不要把计算器打开", "打开计算器，算了", "打开计算器了吗", "打开计算器？", "怎么打开计算器", "先关掉日历再打开计算器",
               "重新打开计算器", "再打开一个计算器", "打开新的计算器", "打开高级计算器", "把计算器关掉再打开", "open Calculator and add 2 and 3", "open Calculator in the background",
               "open Calculator, then Calendar", "don't open Calculator", "open a new Calculator window", "why did you open Calculator?",
               "open Calculator on the left",
               # a word after the name may be the name's: only the brain can tell
               "打开计算器吧", "打开计算器应用", "打开计算器应用程序", "打开计算器软件", "打开计算器程序", "Open the Calculator app.",
               "open CalculatorApp", "open the Calculator application", "open Calculator again", "open Calculator for me")


@pytest.mark.parametrize("running, closed", [(MINIMIZED, OTHERS), (RUNNING, f"{OTHERS}\n{MINIMIZED}")])
@pytest.mark.parametrize("words", SHORT_WAY)
async def test_every_usual_way_to_say_the_one_command_ends_without_the_brain(monkeypatch, running, closed, words):
    for ear in (None, "计算器"):
        desk = Desk(monkeypatch)
        answer, sent, _ = await opens(words, Toolkit(running=running, closed=closed), run_of(words), ear=ear)
        assert sent == [] and desk.asked == ["计算器"] and answer.startswith(("已打开计算器。", "Opened 计算器."))


@pytest.mark.parametrize("running, closed", [(MINIMIZED, OTHERS), (RUNNING, f"{OTHERS}\n{MINIMIZED}")])
@pytest.mark.parametrize("shows", [True, False])
@pytest.mark.parametrize("words", THE_BRAIN_S)
async def test_any_more_words_reach_the_brain_whole_even_when_the_ear_says_only_open(monkeypatch, running, closed, shows, words):
    for ear in (None, "计算器"):
        desk = Desk(monkeypatch)
        answer, sent, _ = await opens(words, Toolkit(running=running, closed=closed), run_of(words, shows=shows), ear=ear, only=True)
        assert len(sent) == 1 and words in sent[0] and desk.asked == [] and not answer.startswith(("已打开", "Opened"))


@pytest.mark.parametrize("words, name", [
    ("Open WhatsApp", "Whats"), ("Open Cash App", "Cash"), ("open Try Again", "Try"), ("Open MyApplication", "My"),
    ("打开贴吧", "贴"), ("打开腾讯应用", "腾讯"), ("打开小程序", "小"), ("打开美图软件", "美图"), ("打开美图 App", "美图")])
@pytest.mark.parametrize("is_open", [True, False])
async def test_a_name_that_no_app_has_is_not_cut_down_to_another_app_s(monkeypatch, words, name, is_open):
    for other, done in ((name, False), (words.removeprefix("Open ").removeprefix("open ").removeprefix("打开"), True)):
        desk, listed = Desk(monkeypatch), f"'{other}' {int(is_open)} window(s)"
        toolkit = Toolkit(running=listed if is_open else RUNNING, closed=OTHERS if is_open else listed)
        answer, sent, _ = await opens(words, toolkit)
        opened = [call["title"] for call in toolkit.calls if call["title"].startswith("Open")]
        assert (sent == [] and desk.asked == [other]) is done and (done or desk.asked == opened == [])


# Two apps of the user's name for it.


@pytest.mark.parametrize("words, whole, rest", [
    ("打开看一下", "看一下", "看"), ("打开看一下。", "看一下", "看"), ("请打开看一下", "看一下", "看"),
    ("打开一下科技", "一下科技", "科技"), ("open Yes Please", "Yes Please", "Yes"), ("open The Sims", "The Sims", "Sims"),
    ("open up Next", "Up Next", "Next"), ("open Yahoo!", "Yahoo!", "Yahoo"), ("把看再打开", "看再", "看")])
async def test_words_that_may_be_the_command_s_or_a_name_s_open_an_app_only_when_one_app_fits(
        monkeypatch, words, whole, rest):
    def one(name, count):
        return f"'{name}' {count} window(s)"

    both = [(f"{one(whole, 1)}\n{one(rest, 1)}", OTHERS), (one(rest, 1), one(whole, 0)), (one(whole, 1), one(rest, 0)),
            (RUNNING, f"{one(rest, 0)}\n{one(whole, 0)}")]
    for running, closed in both:
        for ear in (None, whole, rest):
            desk, toolkit = Desk(monkeypatch), Toolkit(running=running, closed=closed)
            _, sent, _ = await opens(words, toolkit, ear=ear)
            assert len(sent) == 1 and desk.asked == toolkit.calls == [], (running, closed, ear)
    here = [(one(whole, 1), OTHERS, whole), (RUNNING, one(whole, 0), whole),
            (one(rest, 1), OTHERS, rest), (RUNNING, one(rest, 0), rest)]
    for running, closed, name in here:
        desk, toolkit = Desk(monkeypatch), Toolkit(running=running, closed=closed)
        answer, sent, _ = await opens(words, toolkit)
        assert sent == [] and desk.asked == [name] and answer.startswith(only_answer(name, words)), (running, closed)
        assert [call["title"] for call in toolkit.calls] == ([] if f"'{name}' 1" in running else [f"Open {name}"])


@pytest.mark.parametrize("running, closed", [
    ("'The Calculator' 1 window(s)\n'Calculator Please' 1 window(s)", OTHERS),
    (RUNNING, "'The Calculator' 0 window(s)\n'Calculator Please' 0 window(s)"),
    ("'The Calculator' 1 window(s)", "'Calculator Please' 0 window(s)"),
    ("'Calculator Please' 1 window(s)", "'The Calculator' 0 window(s)")])
@pytest.mark.parametrize("ear", [None, "The Calculator", "Calculator Please", "Calculator"])
async def test_words_that_can_be_cut_into_the_names_of_two_apps_open_neither(monkeypatch, running, closed, ear):
    desk, toolkit = Desk(monkeypatch), Toolkit(running=running, closed=closed)
    answer, sent, _ = await opens("Open the Calculator please", toolkit, ear=ear)
    assert len(sent) == 1 and desk.asked == toolkit.calls == [] and not answer.startswith("Opened")


def test_the_whole_command_fits_the_names_of_one_app_or_it_asks_for_none(on_mac):
    def asked(words, *names):
        return asked_app(words, entries("\n".join(f"{name!r} 1 window(s)" for name in names)), [])

    assert asked("把看一下打开一下", "看", "看一下") == ("看一下", "chosen") and asked("把看一下打开", "看") == (None, "unknown")
    assert asked("打开看一下一下", "看", "看一下") == ("看一下", "chosen")
    assert asked("打开看一下", "看一下", "看一下") == asked("打开看一下", "看", "看一下") == (None, "several")
    # Two names of the one app are no two apps.
    assert asked_app("Open the Calculator please", entries("'The Calculator' 1 window(s), also 'Calculator', 'Calculator Please'"),
                     []) == ("The Calculator", "chosen")
    assert asked("打开看一下，然后看", "看", "看一下") == asked("打开看一下\n看", "看") == (None, "unknown")
    assert asked("open C .", "C") == asked("open C!。", "C") == ("C", "chosen")
    assert asked("打开C++ (2.0)", "C++ (2.0)", "C") == ("C++ (2.0)", "chosen")


async def test_the_ear_s_short_name_does_not_open_another_app_than_the_words_name(monkeypatch):
    for running, closed in (("'看' 1 window(s)", "'看一下' 0 window(s)"), (RUNNING, "'看' 0 window(s)\n'看一下' 0 window(s)"),
                            ("'看一下' 1 window(s)", "'看' 0 window(s)")):
        desk, toolkit = Desk(monkeypatch), Toolkit(running=running, closed=closed)
        answer, sent, _ = await opens("打开看一下", toolkit, ear="看")
        assert desk.asked == toolkit.calls == [] and len(sent) == 1 and not answer.startswith("已打开")


CALCULATORS = "'Calculator Pro' 0 window(s), also 'Calculator'\n'Calculator Lite' 0 window(s), also 'Calculator'"


@pytest.mark.parametrize("ear", [None, "Calculator", "Calculator Lite", "Calculator Pro"])
@pytest.mark.parametrize("words", ["Open Calculator", "把calculator打开", "Open Calculator and add 2 and 3"])
async def test_a_name_of_two_apps_opens_neither_whichever_the_ear_wrote(monkeypatch, ear, words):
    desk, toolkit = Desk(monkeypatch), Toolkit(closed=CALCULATORS)
    _, sent, _ = await opens(words, toolkit, ear=ear)
    assert len(sent) == 1 and toolkit.calls == [] and desk.asked == []


async def test_a_name_of_a_running_and_a_closed_app_shows_neither(monkeypatch):
    pro, lite = CALCULATORS.replace("'Calculator Pro' 0", "'Calculator Pro' 1").split("\n")
    for ear in ("Calculator Pro", "Calculator Lite"):
        desk, toolkit = Desk(monkeypatch), Toolkit(running=pro, closed=lite)
        _, sent, _ = await opens("Open Calculator", toolkit, ear=ear)
        assert len(sent) == 1 and toolkit.calls == [] and desk.asked == []


async def test_the_full_name_of_one_of_them_opens_that_one(monkeypatch):
    desk = Desk(monkeypatch)
    answer, sent, _ = await opens("Open Calculator Lite", Toolkit(closed=CALCULATORS), ear="Calculator Lite")
    assert sent == [] and desk.asked == ["Calculator Lite"] and answer.startswith("Opened Calculator Lite.")


@pytest.mark.parametrize("system", ["linux", "win32"])
def test_linux_and_windows_choose_and_read_words_as_before(monkeypatch, system):
    monkeypatch.setattr(open_first.sys, "platform", system)
    assert open_first.open_or_why("Calculator Lite", "Open Calculator", [], entries(CALCULATORS)) == ("Calculator Lite", "chosen")
    assert open_first.typed("打开计算器").app == "计算器" and open_first.typed("open the Calculator app").app == "Calculator app"
    for words in ("把计算器打开", "再打开计算器", "我想打开计算器", "reopen Calculator"):
        assert open_first.typed(words) is None
    assert open_first.typed("打开一下计算器").app == "一下计算器"
