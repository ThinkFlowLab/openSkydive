"""Opening the app a spoken request asks for before the brain's first call (open_first.py), on unless
OPENSKYDIVE_OPEN_FIRST=0: the ear names the app, the bridge finds it among the closed apps the driver lists, opens and
reads it through the model's own checks, and tells the model truthfully that it did."""

import asyncio
import contextlib
import json
import re
import sys
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop, live_port, open_first, real_agent
from openskydive_bridge.first_look import look_code, running_apps
from openskydive_bridge.open_first import (BEHIND_NOTE, CLOSED_MARK, NO_WINDOW_NOTE, ONLY_OPEN, OPEN_APP, OPENED_NOTE, SWITCH,
                                           UNFINISHED_NOTE, Hints, choose_open, enabled, noted, only_answer,
                                           is_place, open_or_why, running_named, split_listing, typed,
                                           with_open_fields)
from openskydive_bridge.preamble import with_preamble
from openskydive_bridge.restart import with_apps

from .test_id_ledger import tool_output  # noqa: F401 - the toolkit's failure shape, where openJiuwen is missing


@pytest.fixture(autouse=True)
def _a_driver_without_a_read_limit(monkeypatch):
    """Whatever driver is installed: on Windows the patched one (0072) adds ``_read_within`` to the first look's call.
    A test of that limit turns it on again (``_driver_reads_within``)."""
    monkeypatch.setattr(real_agent.driver_patches, "offers_read_within", lambda: False)

ON = {}  # on by default
OFF = {SWITCH: "0"}
RUNNING = "'Notes' 1 window(s)\n'Terminal' 1 window(s)"
CLOSED = ("'计算器' 0 window(s), also 'Calculator'\n'科学计算器' 0 window(s)\n'日历' 0 window(s), also 'Calendar'\n"
          "'Google Chrome' 0 window(s)\n'Google Chrome for Testing' 0 window(s)\n'openSkydive Helper' 0 window(s)")


def act(text):
    """A request as the session sends it in Act mode: the preamble names the request's language (#292)."""
    return with_preamble("act", text, text)


def test_the_switch_is_on_unless_set_to_0():
    assert enabled({}) and enabled({SWITCH: "1"}) and enabled({SWITCH: ""})
    assert not enabled({SWITCH: "0"}) and not enabled({SWITCH: " 0 "})
    assert enabled(ON) and enabled({SWITCH: " 1 "})


@pytest.fixture
def places(monkeypatch):
    """A driver that opens the folders and Settings pages (patch 0072), or not."""
    from openskydive_bridge import driver_patches

    def given(offered=True):
        monkeypatch.setattr(driver_patches, "offers_places", lambda: offered)

    given()
    return given


def test_only_start_task_gets_the_two_fields_and_today_s_tools_are_unchanged(places):
    places(False)
    before = json.dumps(live_port.TOOLS)
    tools = with_open_fields(live_port.TOOLS)
    assert json.dumps(live_port.TOOLS) == before
    start = next(t for t in tools if t["name"] == live_port.START_TASK)
    assert start["parameters"]["properties"]["open_app"] == OPEN_APP
    assert start["parameters"]["properties"]["only_open"] == ONLY_OPEN
    assert start["parameters"]["required"] == ["text", "open_app", "only_open"]
    others = [t for t in tools if t["name"] != live_port.START_TASK]
    assert others == [t for t in live_port.TOOLS if t["name"] != live_port.START_TASK]


def test_the_ear_s_one_tool_gets_the_two_fields_for_a_request_only_and_unrequired():
    before = json.dumps(live_port.INTENT_TOOL)
    (intent,) = with_open_fields((live_port.INTENT_TOOL,))
    assert json.dumps(live_port.INTENT_TOOL) == before
    props = intent["parameters"]["properties"]
    assert props["open_app"]["type"] == "string" and props["only_open"]["type"] == "boolean"
    assert "Only for kind request" in props["open_app"]["description"]
    assert intent["parameters"]["required"] == live_port.INTENT_TOOL["parameters"]["required"]


async def test_only_a_request_s_app_to_open_is_remembered(monkeypatch):
    from openskydive_bridge import open_first
    from openskydive_bridge.live_port import LiveEvent

    from .test_live_voice import App, call

    hints = Hints()
    monkeypatch.setattr(open_first, "HINTS", hints)
    monkeypatch.setenv(SWITCH, "1")
    app = App(backend=ToolsBackend)
    await app.voice_on()
    await app.speak("计算器怎么用")
    await app.backend.says(call("intent", kind="question", evidence="计算器怎么用", open_app="计算器", only_open=True),
                           LiveEvent("turn_done"))
    assert hints.take("计算器怎么用") is None  # a question opens nothing, whatever the ear filled in
    await app.session.close()


def test_a_hint_is_taken_once_for_the_same_words_and_only_while_fresh():
    now = [100.0]
    hints = Hints(clock=lambda: now[0])
    hints.remember(" 打开计算器，算 12*7 ", "计算器", False)
    hint = hints.take("打开计算器，算 12*7")
    assert (hint.app, hint.only) == ("计算器", False)
    assert hints.take("打开计算器，算 12*7") is None  # once
    hints.remember("打开日历", "日历", True)
    now[0] += hints.TTL_S + 1
    assert hints.take("打开日历") is None  # stale: a later typed task with the same words is not the spoken one
    hints.remember("打开日历", "", True)
    assert hints.take("打开日历") is None  # the ear named no app: nothing to remember


def test_the_listing_is_split_into_what_the_model_sees_and_the_closed_apps_kept_here():
    shown, closed = split_listing(f"{RUNNING}\n{CLOSED_MARK}\n{CLOSED}")
    assert shown == RUNNING
    assert ("计算器", 0, ("Calculator",)) in closed and len(closed) == 6
    assert split_listing(RUNNING) == (RUNNING, [])


def test_the_app_the_ear_names_is_opened_only_when_closed_named_in_the_words_and_one():
    running = [("Notes", 1, ()), ("Terminal", 1, ())]
    _, closed = split_listing(f"x\n{CLOSED_MARK}\n{CLOSED}")
    assert choose_open("计算器", "打开计算器，算 12*7", running, closed) == "计算器"
    assert choose_open("Calculator", "open calculator", running, closed) == "计算器"  # nor the words': the ear writes them
    assert choose_open("Calculator", "Calculatorを開いて", running, closed) == "计算器"  # by another of its names
    assert choose_open("calculator", "open Calculator", running, closed) == "计算器"  # the ear's case does not matter
    assert choose_open("科学计算器", "打开科学计算器", running, closed) == "科学计算器"  # the longer name it says
    assert choose_open("Notes", "Open Notes", running, closed) is None  # running: read as today, not opened
    assert choose_open("微信", "打开微信", running, closed) is None  # not installed
    assert choose_open("Chrome", "打开Chrome", running, closed) is None  # two apps it could be
    assert choose_open("日历", "打开计算器", running, closed) is None  # an app the words do not name
    assert choose_open("", "打开计算器", running, closed) is None
    assert choose_open("openSkydive Helper", "open openSkydive Helper", running, closed) is None  # never itself


class Toolkit:
    """The default agent's toolkit (as in test_first_look.py), whose listing has the closed apps when asked."""

    def __init__(self, read="Window 0: \"计算器\".\nTree: full\n0 button AC", running=RUNNING, closed=CLOSED, ok=True):
        self.read, self.running, self.closed, self.ok = read, running, closed, ok
        self.calls, self.listed = [], []
        self.connection = SimpleNamespace(call=self.connection_call)

    async def call(self, name, inputs):
        self.calls.append(inputs)
        return SimpleNamespace(success=self.ok, data={"content": self.read}, error=None if self.ok else "failed")

    async def connection_call(self, name, inputs):
        self.listed.append(inputs["code"])
        text = self.running + (f"\n{CLOSED_MARK}\n{self.closed}" if CLOSED_MARK in inputs["code"] else "")
        if open_first._ITS_ID in inputs["code"]:  # every closed app here is macOS's Calculator, whatever it is called
            text += "".join(f"\nclosed app {(name, 'com.apple.calculator')!r}" for name, *_ in running_apps(self.closed))
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])


def agent_with(toolkit, sent, env=ON, hints=None, kind=None):
    from openskydive_bridge.real_agent import RealAgent

    class Agent:
        async def invoke(self, inputs):
            sent.append(inputs["query"])
            agent.given = agent.took_first_look()
            return {"output": "done"}

    agent = (kind or RealAgent)(env)
    agent._refresh_apps(toolkit)
    agent._agent = Agent()
    agent._offers_look = True
    agent.given = None
    agent._hints = hints if hints is not None else Hints()
    return agent


def authorizing(asked, refuse=None, acts=True, words=""):
    """The run's authorize; ``acts``: the session's word that this run acts on apps (Act mode); ``words``: the user's
    own words, which the session gives with it (``asked_for``)."""
    async def authorize(title, code):
        asked.append((title, code))
        return refuse

    async def may_look(code):
        return None

    authorize.may_look = may_look
    authorize.acts_on_apps = acts
    authorize.asked_for = words
    return authorize


async def test_open_and_work_the_brain_starts_with_the_app_open_and_read_and_is_told_so():
    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    hints.remember("打开计算器，算 12*7", "计算器", False)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器，算 12*7"), "c", lambda kind, data: None, authorizing(asked, words="打开计算器，算 12*7"))
    code = look_code("计算器")
    assert asked == [("Open 计算器", code)]  # asked as the model's own call would be: Private mode, sharing, the gate
    assert toolkit.calls == [{"title": "Open 计算器", "code": code}]
    assert sent == [with_apps(act("打开计算器，算 12*7"), RUNNING)]  # the model's listing is today's: no closed apps
    call, reply = agent.given
    assert json.loads(call["arguments"]) == {"title": "Open 计算器", "code": code}
    assert reply["content"] == toolkit.read + noted(OPENED_NOTE, "计算器")
    assert answer.startswith("done")  # (the fake toolkit has no worker for the reset note)


async def test_open_only_ends_without_the_brain():
    toolkit, sent, hints = Toolkit(), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == [] and toolkit.calls  # no model call
    assert answer.startswith(only_answer("计算器", "打开计算器")) and answer.startswith("已打开计算器")  # as asked
    assert agent.took_first_look() is None


NO_WINDOW = ('App: "计算器".\nTree: not expanded; no unique observation window was selected.\n'
             "Observable working window: unavailable.")
CHOICE = ('App: "计算器".\nWindow 0: "a" (not expanded); window=0\nWindow 1: "b" (not expanded); window=1\n'
          "Tree: not expanded; no unique observation window was selected.")


@pytest.mark.parametrize("only", [False, True])
async def test_on_windows_an_open_that_shows_no_window_is_not_called_opened(monkeypatch, only):
    monkeypatch.setattr(sys, "platform", "win32")
    toolkit, sent, hints = Toolkit(read=NO_WINDOW), [], Hints()
    hints.remember("打开计算器", "计算器", only)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert len(sent) == 1 and not answer.startswith("已打开")  # the brain goes on: nothing is claimed
    content = agent.given[1]["content"]
    assert content == NO_WINDOW + noted(NO_WINDOW_NOTE, "计算器") and "opened it" not in content
    assert len(toolkit.calls) == 1  # and it is not opened a second time


PREPARED = ('Window 0: "计算器".\nTree: full\n0 button AC\nObservation preparation: activation={}; window raise={}; '
            "foreground={}. Focus/stacking may have changed; no global input was sent. Redraw freshness remains unknown.")


@pytest.mark.parametrize("only", [False, True])
async def test_on_windows_an_open_left_behind_another_window_is_not_reported_as_done(monkeypatch, only):
    monkeypatch.setattr(sys, "platform", "win32")
    read = PREPARED.format("requested", "unknown", "false")
    toolkit, sent, hints = Toolkit(read=read), [], Hints()
    hints.remember("打开计算器", "计算器", only)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert len(sent) == 1 and not answer.startswith("已打开")  # the brain goes on: nothing is claimed
    assert agent.given[1]["content"] == read + noted(BEHIND_NOTE, "计算器")
    assert len(toolkit.calls) == 1  # and it is not opened a second time


@pytest.mark.parametrize("raised, front", [("requested", "true"), ("unknown", "true"), ("notRequested", "true"),
                                           ("requested", "false"), ("unsupported", "false")])
async def test_on_windows_an_open_that_was_not_kept_behind_ends_as_before(monkeypatch, raised, front):
    monkeypatch.setattr(sys, "platform", "win32")
    toolkit, sent, hints = Toolkit(read=PREPARED.format("requested", raised, front)), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == [] and answer.startswith("已打开计算器")


@pytest.mark.parametrize("system, read", [("win32", CHOICE), ("win32", 'Window 0: "计算器".\nTree: full\n0 button AC'),
                                          ("darwin", NO_WINDOW), ("linux", NO_WINDOW)])
async def test_an_open_that_shows_its_windows_and_other_systems_end_as_before(monkeypatch, system, read):
    monkeypatch.setattr(sys, "platform", system)
    toolkit, sent, hints = Toolkit(read=read), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    answer = await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == [] and answer.startswith("已打开计算器")


async def test_open_only_that_failed_goes_to_the_brain_with_the_failure():
    toolkit, sent, hints = Toolkit(read="ComputerUseError: no window", ok=False), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent and agent.given[1]["content"].startswith("ComputerUseError: no window")


async def test_nothing_is_opened_with_the_switch_off_with_no_hint_or_when_refused():
    for env, hinted, refuse in (((OFF), True, None), (ON, False, None), (ON, True, "Not run: Private mode")):
        toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
        words = "用计算器算 12*7"
        if hinted:
            hints.remember(words, "计算器", True)
        agent = agent_with(toolkit, sent, env=env, hints=hints)
        await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, refuse, words=words))
        assert toolkit.calls == [] and sent and agent.given is None
        # The closed apps are listed only when a hint may open one.
        assert any(CLOSED_MARK in code for code in toolkit.listed) == (env is ON and hinted)


async def test_an_app_already_running_is_read_as_today_not_opened():
    toolkit, sent, asked, hints = Toolkit(read="Tree: full\n0 text area"), [], [], Hints()
    hints.remember("In Notes, add a line", "Notes", True)
    agent = agent_with(toolkit, sent, hints=hints)
    await agent.run(act("In Notes, add a line"), "c", lambda kind, data: None, authorizing(asked, words="In Notes, add a line"))
    assert asked == [("Read Notes", look_code("Notes"))] and sent  # the first look; the brain still runs
    assert agent.given[1]["content"] == "Tree: full\n0 text area"


class ToolsBackend:
    """A fake ear that keeps the tools it was opened with."""

    def __new__(cls):
        from .test_live_voice import FakeBackend

        backend = FakeBackend()
        opened = backend.open

        async def open_(instructions, tools, on_event):
            backend.tools = tools
            await opened(instructions, tools, on_event)

        backend.open = open_
        return backend


async def test_the_ear_offers_the_fields_and_its_answer_is_kept_for_the_words_only_with_the_switch_on(monkeypatch):
    from openskydive_bridge import open_first
    from openskydive_bridge.live_port import LiveEvent

    from .test_live_voice import App, call

    offered = open_first.offered
    monkeypatch.setattr(open_first, "offered", lambda env: offered(env, "darwin"))  # as on a Mac
    monkeypatch.delenv("OPENSKYDIVE_AGENT", raising=False)
    monkeypatch.delenv("OPENSKYDIVE_BRAIN", raising=False)
    for on in (False, True):
        hints = Hints()
        monkeypatch.setattr(open_first, "HINTS", hints)
        monkeypatch.setenv(SWITCH, "1" if on else "0")
        app = App(backend=ToolsBackend)
        await app.voice_on()
        await app.speak("打开计算器，算 12*7")
        await app.backend.says(call("intent", kind="request", evidence="打开计算器，算 12*7", open_app="计算器",
                                    only_open=False), LiveEvent("turn_done"))
        (intent,) = app.backend.tools  # the ear's one tool (#284)
        assert ("open_app" in intent["parameters"]["properties"]) == on
        hint = hints.take("打开计算器，算 12*7")  # the words the app is sent, which the task's request carries
        assert (hint is not None) == on
        if on:
            assert (hint.app, hint.only) == ("计算器", False)
        await app.session.close()


def test_the_listing_code_prints_today_s_lines_then_the_closed_apps_not_running_under_another_entry(capsys):
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST

    def app(name, running, windows=0, identifier=None, aliases=()):
        return SimpleNamespace(display_name=name, is_running=running, visible_window_count=windows,
                               identifier=identifier, aliases=aliases)

    every = [app("计算器", False, identifier="com.apple.calculator", aliases=("Calculator",)),
             app("gnome-calculator", True, 1, identifier="org.gnome.Calculator"),
             app("Calculator", False, identifier="org.gnome.Calculator"),  # Linux: the running one's installed entry
             app("Notes", True, 1, identifier="com.apple.Notes"), app("Maps", False, identifier="com.apple.Maps"),
             app("Helper", False)]  # no identity: never offered
    computer = SimpleNamespace(list_apps=lambda: every)
    exec(OPENING_LIST, {"computer": computer})
    today = capsys.readouterr().out
    exec(with_closed(OPENING_LIST, platform="darwin"), {"computer": computer})
    shown, closed = split_listing(capsys.readouterr().out)
    assert shown == today.rstrip("\n")
    assert closed == [("计算器", 0, ("Calculator",)), ("Maps", 0, ())]


async def test_dry_run_and_guide_never_open_and_always_ask_the_brain():
    for mode in ("dry", "guide"):
        toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
        hints.remember("打开计算器", "计算器", True)
        agent = agent_with(toolkit, sent, hints=hints)
        await agent.run(with_preamble(mode, "打开计算器", "打开计算器"), "c", lambda kind, data: None,
                        authorizing(asked, acts=False, words="打开计算器"))
        assert toolkit.calls == [] and asked == [] and len(sent) == 1, mode  # the plan or the guide comes from the brain


async def test_the_session_says_only_an_act_run_acts_on_apps():
    from openskydive_bridge.protocol import parse_command
    from openskydive_bridge.scope import EveryApp
    from openskydive_bridge.session import Session

    seen = []

    class Agent:
        async def run(self, query, conversation_id, on_event, authorize):
            seen.append(getattr(authorize, "acts_on_apps", None))
            return "done"

    for mode in ("act", "dry", "guide"):
        session = Session(Agent(), lambda event: None, scope=EveryApp())
        await session.handle(parse_command(json.dumps(
            {"dir": "command", "type": "start", "task": mode, "text": "打开计算器", "mode": mode})))
        await session._worker
        await session.close()
    assert seen == [True, False, False]


async def test_a_typed_task_after_the_spoken_one_does_not_use_its_hint():
    now = [0.0]
    hints = Hints(clock=lambda: now[0])
    hints.remember("打开计算器", "计算器", True)
    assert hints.take("别的任务") is None
    assert hints.take("打开计算器") is None  # only the very next task may be the spoken one
    hints.remember("打开计算器", "计算器", True)
    now[0] += 6
    assert hints.take("打开计算器") is None  # the app starts a spoken request at once


async def test_a_follow_up_after_open_only_gives_the_brain_the_open():
    toolkit, sent, hints = Toolkit(), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == []
    await agent.run(act("再算 3+5"), "c", lambda kind, data: None, authorizing([], words="再算 3+5"))
    assert len(sent) == 1 and agent.given is not None  # the same conversation: the brain sees what was done
    assert json.loads(agent.given[0]["arguments"])["title"] == "Open 计算器"
    from openskydive_bridge.open_first import CARRIED_NOTE

    assert agent.given[1]["content"] == CARRIED_NOTE.format(app="计算器")  # what was done, not the old window


# Review of 73797e7a.


def test_an_app_running_under_the_same_name_is_never_opened_again():
    # Linux: the app the user started has no identity, and its installed entry is listed as closed.
    assert choose_open("Firefox", "open Firefox", [("Firefox", 1, ())], [("Firefox", 0, ())]) is None
    assert choose_open("firefox", "open Firefox", [("Firefox", 1, ())], [("Firefox", 0, ())]) is None


def test_no_closed_app_is_listed_while_a_window_app_runs_without_identity(capsys):
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST

    def app(name, running, identifier=None, windows=None):
        return SimpleNamespace(display_name=name, is_running=running,
                               visible_window_count=int(running) if windows is None else windows,
                               identifier=identifier, aliases=())

    def closed_of(every):
        exec(with_closed(OPENING_LIST, platform="darwin"), {"computer": SimpleNamespace(list_apps=lambda: every)})
        return split_listing(capsys.readouterr().out)[1]

    installed = [app("Calculator", False, "org.gnome.Calculator.desktop"), app("Maps", False, "org.gnome.Maps.desktop")]
    # Linux: the user's gnome-calculator has no identity, so what is "closed" cannot be told: nothing is offered.
    assert closed_of([app("gnome-calculator", True), *installed]) == []
    assert closed_of([app("desktop-helper", True), *installed]) == []
    # A windowless process without identity does not say which window app it is (4 of 96 on this Mac, 12-22).
    assert closed_of([app("agent", True, windows=0), app("Notes", True, "com.apple.Notes"), *installed]) == [
        ("Calculator", 0, ()), ("Maps", 0, ())]


def test_a_name_two_apps_share_opens_neither():
    closed = [("Mail", 0, ("Post",)), ("Postbox", 0, ("Post",))]
    assert choose_open("Post", "open Post", [], closed) is None
    assert choose_open("Mail", "open Mail", [], closed) == "Mail"


def test_the_ear_s_name_must_be_the_app_s_whole_name_and_the_words_must_mean_that_app():
    closed = [("Microsoft Edge", 0, ()), ("计算器", 0, ("Calculator",)), ("科学计算器", 0, ())]
    assert choose_open("Microsoft", "open Microsoft Teams", [], closed) is None  # not Edge
    assert choose_open("Microsoft", "open Microsoft Edge", [], closed) is None  # the ear's name is not one of its names
    assert choose_open("Microsoft Edge", "open Microsoft Edge", [], closed) == "Microsoft Edge"
    assert choose_open("计算器", "打开科学计算器", [], closed) is None  # the words name the longer app
    assert choose_open("科学计算器", "打开科学计算器", [], closed) == "科学计算器"


def test_the_answer_to_an_open_only_request_is_in_the_request_s_language():
    from openskydive_bridge.open_first import only_answer

    assert only_answer("计算器", "打开计算器") == "已打开计算器。"
    assert only_answer("Calculator", "Open Calculator") == "Opened Calculator."


def test_an_app_named_like_the_mark_does_not_split_the_listing():
    tricky = f"'{CLOSED_MARK}' 1 window(s)\n'Notes' 1 window(s)"
    shown, closed = split_listing(f"{tricky}\n{CLOSED_MARK}\n'日历' 0 window(s), also 'Calendar'")
    assert shown == tricky and closed == [("日历", 0, ("Calendar",))]
    shown, closed = split_listing(tricky)
    assert shown == tricky and closed == []


async def test_a_follow_up_gets_no_element_numbers_from_the_open_and_none_after_a_while():
    now = [100.0]
    toolkit, sent, hints = Toolkit(), [], Hints(clock=lambda: now[0])
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    agent._clock = lambda: now[0]
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    await agent.run(act("再算 3+5"), "c", lambda kind, data: None, authorizing([], words="再算 3+5"))
    content = agent.given[1]["content"]
    assert "button" not in content and "read" in content.lower()  # what was done, no tree to click from
    hints.remember("打开计算器", "计算器", True)
    await agent.run(act("打开计算器"), "d", lambda kind, data: None, authorizing([], words="打开计算器"))
    now[0] += 600
    agent.given = None
    await agent.run(act("再算 3+5"), "d", lambda kind, data: None, authorizing([], words="再算 3+5"))
    assert agent.given is None  # too long ago: nothing carried


# --- On by default: the same checks as the model's own calls, and today's path whenever it cannot open ------------


def gated(scope, asked=None):
    """The run's authorize, judged by the real gate in Act mode as Authorizer does: ``may_look`` for the bridge's own
    listing, the call itself for the open (Private mode's scope refuses what reaches past the shared app)."""
    from openskydive_bridge.gate import Decision, Gate, OutOfScope

    gate = Gate("act", scope)

    def judged(title, code):
        decision = gate.check(title, code)
        if isinstance(decision, OutOfScope):
            return decision.note
        return None if decision is Decision.ALLOW else "Not run"

    async def authorize(title, code):
        if asked is not None:
            asked.append((title, code))
        return judged(title, code)

    async def may_look(code):
        return judged("", code)

    authorize.may_look, authorize.acts_on_apps = may_look, True
    return authorize


def test_private_mode_s_gate_refuses_the_closed_app_listing_and_an_open_outside_the_shared_app():
    from openskydive_bridge.gate import Gate, OutOfScope
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST
    from openskydive_bridge.scope import OneApp

    gate = Gate("act", OneApp("Notes"))
    for platform in ("darwin", "linux", "win32"):
        assert isinstance(gate.check("", with_closed(OPENING_LIST, "计算器", platform)), OutOfScope)
    assert isinstance(gate.check("Open 计算器", look_code("计算器")), OutOfScope)


async def test_private_mode_opens_no_app_outside_the_shared_one_with_the_default_on():
    from openskydive_bridge.scope import OneApp

    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    hints.remember("打开计算器，算 12*7", "计算器", False)
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    authorize = gated(OneApp("Notes"), asked)
    authorize.asked_for = "打开计算器，算 12*7"
    await agent.run(act("打开计算器，算 12*7"), "c", lambda kind, data: None, authorize)
    assert toolkit.calls == [] and asked == [] and toolkit.listed == []  # nothing listed, opened or asked about
    assert sent == [act("打开计算器，算 12*7")] and agent.given is None  # the brain, as today


async def test_with_the_default_on_an_open_goes_through_the_gate_and_any_refusal_of_the_run_opens_nothing():
    """The open is judged by the real gate as the model's own call; a refusal the run's authorizer gives (a no, a
    pause or a stop as Authorizer reports them) opens nothing. That the arbiter refuses while paused or stopped is
    Authorizer's own (test_authorizer.py), unchanged here."""
    from openskydive_bridge.scope import EveryApp

    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    hints.remember("打开计算器，算 12*7", "计算器", False)
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    authorize = gated(EveryApp(), asked)
    authorize.asked_for = "打开计算器，算 12*7"
    await agent.run(act("打开计算器，算 12*7"), "c", lambda kind, data: None, authorize)
    assert asked == [("Open 计算器", look_code("计算器"))] and toolkit.calls  # the gate saw it and let it run
    for refusal in ("Not run: the user said no", "Paused", "Stopped"):  # a no, a pause, a stop: nothing opens
        toolkit, sent, hints = Toolkit(), [], Hints()
        hints.remember("打开计算器", "计算器", True)
        agent = agent_with(toolkit, sent, env={}, hints=hints)
        await agent.run(act("打开计算器"), "c", lambda kind, data: None,
                        authorizing([], refusal, words="打开计算器"))
        assert toolkit.calls == [] and sent  # the brain gets the task, as today


async def test_a_stop_or_a_pause_that_comes_while_the_apps_are_listed_opens_nothing():
    """The hold comes after the run was let list the apps and before the open. With the real Authorizer and Arbiter:
    a stop ends the run there (the session signals it, then cancels the run), a pause waits, and the open runs only
    once the pause is over."""
    import asyncio

    from openskydive_bridge.arbiter import Arbiter, pause_button, resume_button, stop
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.run import Run
    from openskydive_bridge.scope import EveryApp

    for hold in (stop(), pause_button("Paused")):
        toolkit, sent, hints, listing, go_on = Toolkit(), [], Hints(), asyncio.Event(), asyncio.Event()
        lists = toolkit.connection_call

        async def slow(name, inputs):
            listing.set()
            await go_on.wait()
            return await lists(name, inputs)

        toolkit.connection = SimpleNamespace(call=slow)
        hints.remember("打开计算器，算 12*7", "计算器", False)
        agent = agent_with(toolkit, sent, env={}, hints=hints)
        run, confirmations = Run("t1", lambda event: None), Confirmations()
        arbiter = Arbiter(lambda: confirmations.waiting)
        arbiter.begin(run.say)
        authorize = Authorizer(run, Gate("act", EveryApp()), confirmations, arbiter,
                               on_refused=lambda title, code: None, acts_on_apps=True)
        authorize.asked_for = "打开计算器，算 12*7"
        task = asyncio.ensure_future(agent.run(act("打开计算器，算 12*7"), "c", lambda kind, data: None, authorize))
        await asyncio.wait_for(listing.wait(), 5)
        arbiter.signal(hold)
        go_on.set()
        if hold.action is stop().action:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert task.cancelled() and toolkit.calls == [] and sent == []
            continue
        await asyncio.sleep(0.1)
        assert toolkit.calls == [] and sent == [] and not task.done()  # paused: nothing opened, nothing asked
        arbiter.signal(resume_button())
        await asyncio.wait_for(task, 5)
        assert [each["code"] for each in toolkit.calls] == [look_code("计算器")] and sent


async def test_with_the_default_on_today_s_path_runs_when_the_ear_names_no_app_two_apps_or_a_running_one():
    for ear, words in ((None, "打开计算器，算 12*7"), ("Chrome", "打开Chrome"), ("Notes", "In Notes, add a line")):
        toolkit, sent, asked, hints = Toolkit(read="Tree: full\n0 text area"), [], [], Hints()
        if ear is not None:
            hints.remember(words, ear, True)
        agent = agent_with(toolkit, sent, env={}, hints=hints)
        await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
        assert sent  # the brain gets the task
        assert all(not title.startswith("Open ") for title, _ in asked)  # nothing opened
        if ear == "Notes":  # running: the first look reads it, as with the switch off
            assert asked == [("Read Notes", look_code("Notes"))]


def test_the_ear_is_offered_the_fields_only_where_an_open_can_happen(monkeypatch):
    from openskydive_bridge.open_first import offered

    assert offered({}, "darwin") and not offered({SWITCH: "0"}, "darwin")
    for platform in ("linux", "win32"):  # their drivers tell a closed app from a running one only with patch 0011
        assert not offered({}, platform)
        with monkeypatch.context() as patched:
            patched.setattr("openskydive_bridge.driver_patches.offers_closed_apps", lambda: True)
            assert offered({}, platform) and not offered({SWITCH: "0"}, platform)
            assert not offered({"OPENSKYDIVE_AGENT": "classic"}, platform)
            assert not offered({"OPENSKYDIVE_BRAIN": "qwen-omni"}, platform)
    assert not offered({"OPENSKYDIVE_AGENT": "classic"}, "darwin")  # the classic agent never opens
    assert not offered({"OPENSKYDIVE_BRAIN": "qwen-omni"}, "darwin")  # nor the Qwen brain
    # Nor the experimental brains: Gemini Live, whose one session is ear and brain, and the local brain.
    assert not offered({"OPENSKYDIVE_BRAIN": "gemini-live"}, "darwin")
    assert not offered({"OPENSKYDIVE_BRAIN": "qwen4-local"}, "darwin")
    assert not offered({"OPENSKYDIVE_AGENT": "nonsense"}, "darwin")  # a choice the bridge refuses


# Linux and Windows (driver patch 0011): the driver is asked for the one app the ear named.


class NamedDriver:
    """computer.list_apps(closed=name) as the patched driver answers: the running apps, the closed one of exactly
    that name, and after it the installed ones with a longer name that holds it."""

    def __init__(self, installed):
        self.installed, self.asked = installed, []

    def list_apps(self, *, closed=None):
        self.asked.append(closed)
        running = [SimpleNamespace(display_name="gnome-terminal", is_running=True, visible_window_count=1,
                                   identifier=None, aliases=("Terminal",))]  # Linux gives a running app no identity
        rows = {name: SimpleNamespace(display_name=name, is_running=False, visible_window_count=0, identifier=None,
                                      aliases=others) for name, others in self.installed.items()}
        called = [name for name, others in self.installed.items() if closed in (name, *others)]
        longer = [name for name, others in self.installed.items()
                  if called and name not in called and any(closed in n for n in (name, *others))]
        return running + [rows[name] for name in called + longer]


def _named_listing(capsys, platform, ear, installed):
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST

    driver = NamedDriver(installed)
    exec(with_closed(OPENING_LIST, ear, platform), {"computer": driver})
    shown, closed = split_listing(capsys.readouterr().out)
    assert driver.asked == [ear]  # one call, for that name only
    assert shown == "'gnome-terminal' 1 window(s), also 'Terminal'"  # the model is given the running ones only
    return [("gnome-terminal", 1, ("Terminal",))], closed


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_elsewhere_the_named_closed_app_is_listed_and_chosen(capsys, platform):
    running, closed = _named_listing(capsys, platform, "计算器", {"计算器": ("Calculator",), "记事本": ()})
    assert closed == [("计算器", 0, ("Calculator",))]
    assert choose_open("计算器", "打开计算器，算 12*7", running, closed) == "计算器"
    assert choose_open("计算器", "算 12*7", running, closed) is None  # the request's words must name it too


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_elsewhere_the_words_that_name_an_app_of_a_longer_name_do_not_open_the_shorter_one(capsys, platform):
    installed = {"Calculator": ("计算器",), "Science": ("科学计算器",)}
    running, closed = _named_listing(capsys, platform, "计算器", installed)
    assert closed == [("Calculator", 0, ("计算器",)), ("Science", 0, ("科学计算器",))]
    assert open_or_why("计算器", "打开科学计算器", running, closed) == (None, "longer_name")
    assert choose_open("计算器", "打开计算器", running, closed) == "Calculator"


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("ear", ["计时本", "记事", "it's \"x\"\\n')\ncomputer.app('Mail').read()"])
def test_a_misheard_or_unknown_name_lists_and_opens_nothing(capsys, platform, ear):
    running, closed = _named_listing(capsys, platform, ear, {"记事本": ("Notepad",)})
    assert closed == [] and choose_open(ear, f"打开{ear}", running, closed) is None


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
async def test_the_ear_s_name_reaches_the_listing(monkeypatch, platform):
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST, Refresher

    codes = []

    class Run:
        async def may_look(self, code):
            codes.append(code)
            return None

    async def driver(name, inputs):
        codes.append(inputs["code"])
        return SimpleNamespace(isError=False, content=[SimpleNamespace(
            type="text", text=f"'Files' 1 window(s)\n{CLOSED_MARK}\n'记事本' 0 window(s)")])

    monkeypatch.setattr("sys.platform", platform)
    refresher = Refresher(None, driver, Run)
    assert await refresher.opening(closed="记事本") == "'Files' 1 window(s)"
    assert codes == [with_closed(OPENING_LIST, "记事本", platform)] * 2  # what was judged is what was run
    assert ("closed='记事本'" in codes[0]) == (platform != "darwin")
    assert refresher.closed_apps == [("记事本", 0, ())]


class FailingLookup:
    """A driver whose list_apps fails when a closed app is asked for (an unexpected reply to the Windows lookup)."""

    def __init__(self, plain_fails=False):
        self.codes, self.plain_fails = [], plain_fails

    async def __call__(self, name, inputs):
        self.codes.append(inputs["code"])
        failed = CLOSED_MARK in inputs["code"] or self.plain_fails
        text = "ValueError: Native discovery changed the requested session or application" if failed else RUNNING
        return SimpleNamespace(isError=failed, content=[SimpleNamespace(type="text", text=text)])


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
async def test_a_failed_lookup_of_the_closed_app_does_not_cost_the_task_its_app_list(monkeypatch, platform):
    from openskydive_bridge.open_first import with_closed
    from openskydive_bridge.restart import OPENING_LIST, Refresher

    judged = []

    class Run:
        async def may_look(self, code):
            judged.append(code)
            return None

    monkeypatch.setattr("sys.platform", platform)
    driver = FailingLookup()
    refresher = Refresher(None, driver, Run)
    assert await refresher.opening(closed="记事本") == RUNNING
    assert refresher.closed_apps == []  # nothing to open
    assert judged == driver.codes == [with_closed(OPENING_LIST, "记事本", platform), OPENING_LIST]


async def test_the_plain_listing_after_a_failed_lookup_is_made_once_and_only_if_the_run_still_lets_it():
    from openskydive_bridge.restart import Refresher

    driver, refused = FailingLookup(plain_fails=True), []
    let = SimpleNamespace(may_look=lambda code: _answer(None))
    assert await Refresher(None, driver, lambda: let).opening(closed="记事本") is None
    assert len(driver.codes) == 2

    async def stopped_after_one(code):
        refused.append(code)
        return None if len(refused) == 1 else "Not run"

    driver = FailingLookup()
    run = SimpleNamespace(may_look=stopped_after_one)
    assert await Refresher(None, driver, lambda: run).opening(closed="记事本") is None
    assert len(refused) == 2 and len(driver.codes) == 1


async def test_both_listings_count_toward_the_limit_without_what_is_between_them():
    from openskydive_bridge.restart import Refresher

    now = [0.0]
    driver = FailingLookup()

    async def slow(name, inputs):
        now[0] += 2.0
        return await driver(name, inputs)

    async def paused(code):
        now[0] += 10.0
        return None

    run = SimpleNamespace(may_look=paused)
    refresher = Refresher(None, slow, lambda: run, clock=lambda: now[0])
    assert await refresher.opening(closed="记事本") == RUNNING
    assert refresher.listing_driver_s == 4.0 and refresher.listing_ms == 24000.0


class ToolkitWithoutLookup(Toolkit):
    """The lookup of the closed app fails; the plain listing works."""

    async def connection_call(self, name, inputs):
        result = await super().connection_call(name, inputs)
        return SimpleNamespace(isError=CLOSED_MARK in inputs["code"], content=result.content)


async def test_after_a_failed_lookup_the_ear_s_name_alone_reads_no_running_app(monkeypatch):
    """Whether the words name a closed app of a longer name (Outlook Express) is not known then."""
    monkeypatch.setattr("sys.platform", "win32")
    words = "open outlook express and read it"
    for kind in (Toolkit, ToolkitWithoutLookup):
        toolkit, sent, asked, hints = kind(running="'Outlook' 1 window(s)", closed="'Outlook Express' 0 window(s)"), [], [], Hints()
        hints.remember(words, "Outlook", False)
        agent = agent_with(toolkit, sent, env={}, hints=hints)
        await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
        assert toolkit.calls == [] and asked == []
        assert "'Outlook' 1 window(s)" in sent[0]  # the model still has the list


@pytest.mark.parametrize("words, ear, running, closed", [
    ("Open Outlook Express and read it", "Outlook Express", "Outlook", "Outlook Express"),
    ("打开科学计算器，算 12*7", "科学计算器", "计算器", "科学计算器")])
async def test_after_a_failed_lookup_no_running_app_of_a_shorter_name_is_read(monkeypatch, words, ear, running, closed):
    monkeypatch.setattr("sys.platform", "win32")
    toolkit = ToolkitWithoutLookup(running=f"'{running}' 1 window(s)", closed=f"'{closed}' 0 window(s)")
    sent, asked, hints = [], [], Hints()
    hints.remember(words, ear, False)
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert toolkit.calls == [] and asked == [] and f"'{running}' 1 window(s)" in sent[0]


async def test_no_look_is_sent_when_the_listing_took_the_whole_limit(monkeypatch):
    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.0)
    toolkit, sent, asked = Toolkit(), [], []
    agent = agent_with(toolkit, sent, env={})
    await agent.run(act("In Notes, add a line"), "c", lambda kind, data: None, authorizing(asked, words="In Notes, add a line"))
    assert sent and toolkit.calls == [] and asked == [] and agent.given is None


async def _answer(value):
    return value


@pytest.mark.parametrize("words", ["不要打开计算器", "别打开计算器，直接告诉我 12*7", "Do not open 计算器"])
async def test_an_app_the_ear_leaves_out_is_not_opened_though_the_words_have_its_name(monkeypatch, words):
    """What the words ask for is the ear's to say (OPEN_APP's description); an empty open_app opens nothing."""
    monkeypatch.setattr("sys.platform", "win32")
    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    hints.remember(words, "", False)
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert sent and asked == [] and toolkit.calls == []
    assert not any(CLOSED_MARK in code for code in toolkit.listed)  # nor is it looked up


async def test_a_running_app_listed_by_its_program_is_read_by_its_start_menu_name_never_opened():
    """Windows lists the classic Calculator as win32calc; patch 0011 puts its launch entry's name beside it."""
    toolkit, asked, hints = Toolkit(running="'win32calc' 1 window(s), also '计算器'", closed=""), [], Hints()
    hints.remember("打开计算器，算 12*7", "计算器", True)
    agent = agent_with(toolkit, [], hints=hints)
    await agent.run(act("打开计算器，算 12*7"), "c", lambda kind, data: None,
                    authorizing(asked, words="打开计算器，算 12*7"))
    assert asked == [("Read win32calc", look_code("win32calc"))] and agent.given is not None


# The run log says why no app was chosen: counts and fixed words, never a name or the user's words.


async def _first_look_mark(words, ear=None, *, acts=True, **driver):
    toolkit, marks, hints = Toolkit(**driver), [], Hints()
    if ear:
        hints.remember(words, ear, False)
    agent = agent_with(toolkit, [], hints=hints)
    agent._mark = lambda event, **fields: marks.append((event, fields))
    await agent.run(act(words), "c", lambda kind, data: None, authorizing([], acts=acts, words=words))
    (mark,) = [fields for event, fields in marks if event == "first_look"]
    assert isinstance(mark.pop("list_ms"), float)
    return mark


@pytest.mark.parametrize("words, ear, driver, said", [
    ("算 12*7", None, {}, {"why": "none_named", "named": 0, "hint": "none", "closed": 0}),
    ("打开记时本", "记时本", {}, {"why": "none_named", "named": 0, "hint": "given", "open": "unknown"}),
    ("算 12*7", "计算器", {}, {"why": "none_named", "named": 0, "hint": "given", "open": "not_in_words"}),
    ("Copy from Notes into Mail", None, {"running": "'Notes' 1 window(s)\n'Mail' 1 window(s)"},
     {"why": "several_named", "named": 2, "windowed": 2, "hint": "none"}),
    ("In Notes, add a line", None, {"running": "'Notes' 0 window(s)"}, {"why": "no_window", "windowed": 0}),
    ("In Notes, add a line", None, {"running": ""}, {"why": "not_listed", "windowed": 0}),
])
async def test_the_log_says_why_no_app_was_chosen(words, ear, driver, said):
    mark = await _first_look_mark(words, ear, **driver)
    assert mark["ok"] is None and mark["request"] is True
    assert {key: mark.get(key) for key in said} == said
    names = ("Notes", "Mail", "计算", "记时本", "12*7")
    assert not any(name in str(mark) for name in names)


async def test_the_log_says_a_hint_was_left_out_where_the_run_opens_nothing():
    mark = await _first_look_mark("打开计算器", "计算器", acts=False)
    assert mark["hint"] == "not_used" and mark["why"] == "none_named"


async def test_the_log_of_a_look_that_was_made_has_the_same_counts():
    mark = await _first_look_mark("打开计算器", "计算器")
    assert mark["ok"] is True and mark["opened"] is True and mark["hint"] == "given" and mark["open"] == "chosen"
    assert "why" not in mark and mark["ms"] >= 0
    mark = await _first_look_mark("In Notes, add a line", "Notes")
    assert mark["ok"] is True and mark["named"] == 1 and mark["open"] == "running" and "opened" not in mark


def test_an_open_that_is_not_made_has_its_reason():
    running, closed = [("Notes", 1, ())], [("计算器", 0, ()), ("科学计算器", 0, ()), ("openSkydive", 0, ())]
    for said, request, why in (("Notes", "open Notes", "running"), ("微信", "打开微信", "unknown"),
                               ("计算器", "算一下", "not_in_words"), ("计算器", "打开科学计算器", "longer_name"),
                               ("openSkydive", "open openSkydive", "own_app"), ("计算器", "打开计算器", "chosen")):
        assert open_or_why(said, request, running, closed)[1] == why


def test_the_words_may_have_the_name_in_another_case_only_for_the_one_app_the_ear_names():
    """The ear wrote "打开 calculator" for "Calculator" 4 times of 4 (Linux, 12-23)."""
    closed = [("Calculator", 0, ()), ("Notes", 0, ())]
    assert open_or_why("Calculator", "打开 calculator 算一下 12 乘以 7。", [], closed) == ("Calculator", "chosen")
    # The ear names no app to open: "notes" is a word, closed or running.
    assert open_or_why("", "把 notes 发给他", [], closed) == (None, "unknown")
    assert running_named("", "把 notes 发给他", [("Notes", 1, ())], []) is None
    # Two apps whose names differ in case only: the name does not say which.
    twins = [("Notes", 0, ()), ("notes", 0, ())]
    assert open_or_why("notes", "open notes", [], twins) == (None, "unknown")
    assert running_named("notes", "open notes", [("Notes", 1, ())], twins[1:]) is None
    # The name is the start of another app's, which is the one the words name, in any case.
    chrome, testing = ("Google Chrome", 0, ()), ("Google Chrome for Testing", 0, ())
    words = "open google chrome for testing"
    assert open_or_why("Google Chrome", words, [], [chrome, testing]) == (None, "longer_name")
    assert running_named("Google Chrome", words, [("Google Chrome", 1, ())], [testing]) is None
    assert open_or_why("Google Chrome", "open google chrome", [], [chrome, testing]) == ("Google Chrome", "chosen")
    # A name inside a longer word, or one the words do not have, is still none.
    assert open_or_why("Notes", "open keynotes", [], closed) == (None, "not_in_words")
    assert open_or_why("Notes", "open the calculator", [], closed) == (None, "not_in_words")


def test_a_running_app_the_ear_names_is_read_when_it_has_a_window():
    running = [("gnome-calculator", 1, ("Calculator",)), ("Mail", 0, ()), ("openSkydive", 1, ())]
    assert running_named("Calculator", "用 calculator 算 12*7", running, []) == "gnome-calculator"
    assert running_named("Calculator", "算 12*7", running, []) is None  # the words do not name it
    assert running_named("Mail", "open mail", running, []) is None  # no window to read
    assert running_named("openSkydive", "open openskydive", running, []) is None  # never itself


async def test_a_running_app_named_in_another_case_is_read_only_when_the_ear_names_it():
    driver = {"running": "'Calculator' 1 window(s)\n'Notes' 1 window(s)", "closed": ""}
    for ear, words, read in (("Calculator", "打开 calculator 算 12*7", "Calculator"), (None, "把 notes 发给他", None),
                             ("Calculator", "把 Notes 里的数用 calculator 算一下", "Notes")):  # as written comes first
        toolkit, asked, hints = Toolkit(**driver), [], Hints()
        if ear:
            hints.remember(words, ear, True)
        sent = []
        agent = agent_with(toolkit, sent, hints=hints)
        await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
        assert asked == ([(f"Read {read}", look_code(read))] if read else []) and sent  # read, not opened


# The limit on getting ready (code_loop.PREPARE_LIMIT): the driver's work before the brain's first call, the listing
# and the open with its read. What the user takes (a pause, a question) is not counted.


class HangingToolkit(Toolkit):
    """A driver whose open is sent and never answers; its worker's reset waits for ``reset_done``."""

    def __init__(self, hangs=1, **options):
        super().__init__(**options)
        self.hangs, self.opening, self.resetting = hangs, asyncio.Event(), asyncio.Event()
        self.reset_done, self.resets = asyncio.Event(), 0
        self.reset_done.set()

    async def call(self, name, inputs):
        self.calls.append(inputs)
        if len(self.calls) <= self.hangs:
            self.opening.set()
            await asyncio.Event().wait()
        return SimpleNamespace(success=True, data={"content": self.read}, error=None)

    async def connection_call(self, name, inputs):
        if "code" in inputs:
            return await super().connection_call(name, inputs)
        self.resets += 1
        self.resetting.set()
        await self.reset_done.wait()
        return SimpleNamespace(isError=False, content=[])


def _real_run(words):
    """The real Authorizer and Arbiter of a run in Act mode."""
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.run import Run
    from openskydive_bridge.scope import EveryApp

    run, confirmations = Run("t1", lambda event: None), Confirmations()
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    authorize = Authorizer(run, Gate("act", EveryApp()), confirmations, arbiter,
                           on_refused=lambda title, code: None, acts_on_apps=True)
    authorize.asked_for = words
    return arbiter, authorize


def _spoken(toolkit, sent, words, only=False):
    hints, marks = Hints(), []
    hints.remember(words, "计算器", only)
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    agent._mark = lambda event, **fields: marks.append((event, fields))
    return agent, marks


@pytest.mark.parametrize("words, only", [("打开计算器，算 12*7", False), ("打开计算器", True)])
async def test_an_open_past_the_limit_is_cut_and_the_brain_is_told_the_app_may_still_be_opening(
        monkeypatch, words, only):
    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.1)
    toolkit, sent = HangingToolkit(), []
    agent, marks = _spoken(toolkit, sent, words, only)
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words)), 3)
    assert len(sent) == 1 and len(toolkit.calls) == 1 and toolkit.resets == 1  # opened once, by nobody again
    content = agent.given[1]["content"]
    assert noted(UNFINISHED_NOTE, "计算器") in content and noted(OPENED_NOTE, "计算器") not in content
    assert "15 s" not in content  # not the limit of the model's own calls
    (mark,) = [fields for event, fields in marks if event == "first_look"]
    assert mark["cut"] is True and mark["ok"] is False


class SlowToolkit(HangingToolkit):
    """A driver that opens the window at once and collects its content until the time it was given, or for ever."""

    async def call(self, name, inputs):
        within = inputs.get(real_agent.READ_WITHIN)
        if within is None:
            return await super().call(name, inputs)
        self.calls.append(inputs)
        await asyncio.sleep(within / 1000)
        return SimpleNamespace(success=True, data={"content": self.read}, error=None)


def _driver_reads_within(monkeypatch, offers=True):
    monkeypatch.setattr(real_agent.driver_patches, "offers_read_within", lambda: offers)
    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.8)
    monkeypatch.setattr(real_agent, "READ_RESERVE", 0.4)


@pytest.mark.parametrize("listing_s", (0, 0.2))
async def test_an_opened_window_that_is_slow_to_read_is_given_as_far_as_it_was_read(monkeypatch, listing_s):
    _driver_reads_within(monkeypatch)
    words = "打开计算器，算 12*7"
    toolkit, sent = SlowToolkit(), []
    lists = toolkit.connection_call

    async def listed(name, inputs):
        await asyncio.sleep(listing_s)
        return await lists(name, inputs)

    toolkit.connection = SimpleNamespace(call=listed)
    agent, marks = _spoken(toolkit, sent, words)
    brain, session, reset = agent._agent.invoke, agent.session, []

    async def asked(inputs):
        reset.append((toolkit.resets, agent.session - session))
        return await brain(inputs)

    agent._agent.invoke = asked
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words)), 5)
    assert reset == [(0, 0)] and len(sent) == 1  # the driver's worker is the one that read the window
    (call,) = toolkit.calls
    assert 0 < call[real_agent.READ_WITHIN] <= 400 - listing_s * 1000  # what the listing left, less the reserve
    assert real_agent.READ_WITHIN not in str(agent.given)  # the model is shown no argument of the bridge's
    assert toolkit.read in agent.given[1]["content"] and noted(OPENED_NOTE, "计算器") in agent.given[1]["content"]
    (mark,) = [fields for event, fields in marks if event == "first_look"]
    assert mark["ok"] is True and "cut" not in mark


async def test_only_the_first_look_and_only_a_driver_that_can_is_told_how_long_to_read(monkeypatch):
    _driver_reads_within(monkeypatch, offers=False)
    words = "打开计算器，算 12*7"
    toolkit, sent = SlowToolkit(), []
    agent, _ = _spoken(toolkit, sent, words)
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words)), 5)
    assert real_agent.READ_WITHIN not in toolkit.calls[0] and toolkit.resets == 1  # cut at the limit, as before

    _driver_reads_within(monkeypatch)
    toolkit = HangingToolkit(hangs=0)
    agent, _ = _spoken(toolkit, [], words)
    await toolkit.call("computer_use", {"title": "Read", "code": look_code("计算器"), real_agent.READ_WITHIN: 1})
    assert real_agent.READ_WITHIN not in toolkit.calls[0]  # the model's own word is dropped


async def test_the_first_look_carries_the_time_to_read_and_the_shortcuts_that_ask_and_the_model_can_give_neither(monkeypatch):
    _driver_reads_within(monkeypatch)
    words = "打开计算器，算 12*7"
    toolkit = SlowToolkit()
    agent, _ = _spoken(toolkit, [], words)
    authorize = authorizing([], words=words)
    authorize.not_asked = lambda code: ["ctrl+w"]
    brain = agent._agent.invoke
    given = {"title": "Read", "code": look_code("计算器"), real_agent.READ_WITHIN: 1, real_agent.ASK_FIRST: []}

    async def asked(inputs):
        with contextlib.suppress(asyncio.TimeoutError):  # this toolkit hangs in a call with no time to read
            await asyncio.wait_for(toolkit.call("computer_use", dict(given)), 0.2)
        return await brain(inputs)

    agent._agent.invoke = asked
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorize), 5)
    look, own = toolkit.calls[:2]
    assert 0 < look[real_agent.READ_WITHIN] <= 400 and look[real_agent.ASK_FIRST] == ["ctrl+w"]
    assert real_agent.READ_WITHIN not in own and own[real_agent.ASK_FIRST] == ["ctrl+w"]


async def test_the_listing_counts_toward_the_limit_and_a_pause_does_not(monkeypatch):
    from openskydive_bridge.arbiter import pause_button, resume_button

    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.6)
    words = "打开计算器，算 12*7"
    toolkit, sent = HangingToolkit(), []
    lists = toolkit.connection_call

    async def slow(name, inputs):
        await asyncio.sleep(0.4 if "code" in inputs else 0)
        return await lists(name, inputs)

    toolkit.connection = SimpleNamespace(call=slow)
    agent, _ = _spoken(toolkit, sent, words)
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words)), 5)
    seconds = float(re.search(r"Stopped after ([\d.]+) s", agent.given[1]["content"])[1])
    assert seconds <= 0.21  # what the listing left

    toolkit, sent = HangingToolkit(hangs=0), []
    agent, _ = _spoken(toolkit, sent, words)
    arbiter, authorize = _real_run(words)
    arbiter.signal(pause_button("Paused"))
    task = asyncio.ensure_future(agent.run(act(words), "c", lambda kind, data: None, authorize))
    await asyncio.sleep(0.8)  # longer than the limit
    assert toolkit.calls == [] and not task.done()
    arbiter.signal(resume_button())
    await asyncio.wait_for(task, 5)
    assert len(toolkit.calls) == 1 and noted(OPENED_NOTE, "计算器") in agent.given[1]["content"]


async def test_a_stop_after_the_limit_ends_the_run_with_no_second_open_and_no_brain(monkeypatch):
    """The limit is reached and the driver's worker is being reset when the user stops."""
    from openskydive_bridge.arbiter import stop

    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.1)
    words = "打开计算器，算 12*7"
    toolkit, sent = HangingToolkit(), []
    toolkit.reset_done.clear()
    agent, _ = _spoken(toolkit, sent, words)
    arbiter, authorize = _real_run(words)
    task = asyncio.ensure_future(agent.run(act(words), "c", lambda kind, data: None, authorize))
    await asyncio.wait_for(toolkit.resetting.wait(), 3)
    arbiter.signal(stop())
    task.cancel()
    await asyncio.sleep(0.05)
    toolkit.reset_done.set()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    assert task.cancelled() and sent == [] and len(toolkit.calls) == 1


async def test_a_stop_while_the_app_is_being_opened_cuts_the_open_and_asks_no_brain():
    from openskydive_bridge.arbiter import stop

    words = "打开计算器，算 12*7"
    toolkit, sent = HangingToolkit(), []
    agent, _ = _spoken(toolkit, sent, words)
    arbiter, authorize = _real_run(words)
    task = asyncio.ensure_future(agent.run(act(words), "c", lambda kind, data: None, authorize))
    await asyncio.wait_for(toolkit.opening.wait(), 3)
    arbiter.signal(stop())
    task.cancel()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    assert task.cancelled() and sent == [] and len(toolkit.calls) == 1 and toolkit.resets == 1


async def test_element_numbers_from_before_the_limit_are_refused_after_it(monkeypatch):
    """The cut resets the driver's worker, which numbers the elements anew: a number the model has from an earlier
    turn must not reach the driver, which would press another button."""
    from openskydive_bridge.id_ledger import STALE_IDS

    monkeypatch.setattr(code_loop, "PREPARE_LIMIT", 0.1)
    words, sent = "打开计算器，算 12*7", []
    toolkit = HangingToolkit(hangs=0)
    agent, _ = _spoken(toolkit, sent, words)
    click = "app = computer.app('计算器')\napp.element(0).click()"
    # An earlier turn's read gave the model the number, which works in that driver session.
    await toolkit.call("computer_use", {"title": "Read", "code": look_code("计算器")})
    agent.ledger.plan()
    assert (await toolkit.call("computer_use", {"title": "AC", "code": click})).success
    sent_before, session = len(toolkit.calls), agent.session
    toolkit.hangs = sent_before + 1
    await asyncio.wait_for(agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words)), 3)
    assert agent.session == session + 1 and len(toolkit.calls) == sent_before + 1
    out = await toolkit.call("computer_use", {"title": "AC", "code": click})
    assert out.error == STALE_IDS and len(toolkit.calls) == sent_before + 1  # refused here, not sent


# Folders and Settings pages (patch 0072).


def test_the_driver_opens_every_place_the_ear_is_offered():
    """The two lists are written in two repositories: the driver's is in the patch."""
    from pathlib import Path

    from openskydive_bridge.open_first import PLACES

    (patch,) = (Path(__file__).parents[2] / "scripts" / "computer-use-patches").glob("0072-*.patch")
    known = re.findall(r'^\+.*new NativePlace\("place:([a-z-]+)"', patch.read_text(encoding="utf-8"), re.MULTILINE)
    assert sorted(known) == sorted(PLACES) and len(set(known)) == len(known)


def test_the_ear_is_offered_the_places_only_where_the_driver_opens_them(places):
    from openskydive_bridge.open_first import FIELDS, PLACES

    for offered in (True, False):
        places(offered)
        for tool, props in ((t, t["parameters"]["properties"]) for t in with_open_fields(
                (live_port.INTENT_TOOL, *live_port.TOOLS)) if t["name"] in ("intent", live_port.START_TASK)):
            assert ("open_place" in props) == offered and "open_app" in props
            assert "open_place" not in tool["parameters"].get("required", [])
            if offered:
                assert props["open_place"]["enum"] == list(PLACES)
            # Beside the English names of the places the ear translated a spoken "计算器", which no app here is called.
            assert ("never translate" in props["open_app"]["description"]) == offered
    assert "open_place" in FIELDS


def test_only_a_place_of_the_list_is_kept_and_only_where_the_driver_opens_it(places):
    def kept(app, place, offered=True):
        places(offered)
        hints = Hints()
        hints.remember("words", app, True, place)
        hint = hints.take("words")
        return hint and hint.app

    assert kept("", "downloads") == kept("下载", "downloads") == "place:downloads"
    assert kept("", "C:/secret") is None and kept("", ["downloads"]) is None and kept("", None) is None
    assert kept("place:downloads", None) is None  # not a name the ear may write itself
    assert kept("", "downloads", offered=False) is None and kept("计算器", "downloads", offered=False) == "计算器"


async def test_the_place_the_ear_picks_reaches_the_task(monkeypatch, places):
    from openskydive_bridge import open_first
    from openskydive_bridge.live_port import LiveEvent

    from .test_live_voice import App, call

    hints = Hints()
    monkeypatch.setattr(open_first, "HINTS", hints)
    monkeypatch.setattr(open_first, "offered", lambda env: True)
    app = App(backend=ToolsBackend)
    await app.voice_on()
    await app.speak("看看我下载的东西")
    await app.backend.says(call("intent", kind="request", evidence="看看我下载的东西", open_place="downloads",
                                only_open=True), LiveEvent("turn_done"))
    hint = hints.take("看看我下载的东西")
    assert (hint.app, hint.only) == ("place:downloads", True)
    await app.session.close()


FOLDER = 'App: "文件资源管理器".\nWindow 0: "下载".\nTree: full\n0 list item report.pdf'


@pytest.mark.parametrize("words", ["看看我下载的东西，找到报告", "Find the report in my downloads"])
async def test_a_place_is_opened_in_any_words_and_its_window_is_the_brain_s_first_step(monkeypatch, places, words):
    monkeypatch.setattr(sys, "platform", "win32")
    toolkit, sent, asked, hints = Toolkit(read=FOLDER), [], [], Hints()
    hints.remember(words, "", False, "downloads")
    agent = agent_with(toolkit, sent, hints=hints)
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert asked == [("Open Downloads", look_code("place:downloads"))]  # asked as the model's own call would be
    assert len(sent) == 1 and len(toolkit.listed) == 1 and "closed=" not in toolkit.listed[0]  # no name to look up
    content = agent.given[1]["content"]
    assert content == FOLDER + noted(OPENED_NOTE, "place:downloads")
    assert "place:" not in content and "was not running" not in content


async def test_opening_a_place_alone_ends_without_the_brain_and_a_failed_one_goes_to_it(monkeypatch, places):
    monkeypatch.setattr(sys, "platform", "win32")
    for ok, read in ((True, FOLDER), (True, NO_WINDOW), (False, "failed")):
        toolkit, sent, hints = Toolkit(read=read, ok=ok), [], Hints()
        hints.remember("打开下载", "", True, "downloads")
        agent = agent_with(toolkit, sent, hints=hints)
        answer = await agent.run(act("打开下载"), "c", lambda kind, data: None, authorizing([], words="打开下载"))
        assert len(toolkit.calls) == 1
        if read == FOLDER:
            assert sent == [] and answer.startswith("已打开“下载”文件夹。")
        else:
            assert len(sent) == 1 and not answer.startswith("已打开") and agent.given is not None
    assert only_answer("place:settings-wifi", "wifi settings please") == "Opened Wi-Fi settings."


async def test_private_mode_opens_no_place(places):
    from openskydive_bridge.scope import OneApp

    toolkit, sent, asked, hints = Toolkit(read=FOLDER), [], [], Hints()
    hints.remember("打开下载", "", True, "downloads")
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    authorize = gated(OneApp("Notes"), asked)
    authorize.asked_for = "打开下载"
    await agent.run(act("打开下载"), "c", lambda kind, data: None, authorize)
    assert toolkit.calls == [] and len(sent) == 1


async def split_by_the_ear(monkeypatch, words, first, rest, app, place):
    """The hints left by a sentence the ear cut in two: its first call quotes only the opening and says only_open; its
    second is dropped (one call per sentence)."""
    from openskydive_bridge import open_first
    from openskydive_bridge.live_port import LiveEvent

    from .test_live_voice import App, call

    hints = Hints()
    monkeypatch.setattr(open_first, "HINTS", hints)
    monkeypatch.setattr(open_first, "offered", lambda env: True)
    voice = App(backend=ToolsBackend)
    await voice.voice_on()
    await voice.speak(words)
    await voice.backend.says(call("intent", kind="request", evidence=first, open_app=app, open_place=place,
                                  only_open=True),
                             call("intent", kind="request", evidence=rest), LiveEvent("turn_done"))
    await voice.session.close()
    return hints


@pytest.mark.parametrize("words, first, rest, app, place", [
    ("打开计算器，算 12*7", "打开计算器", "算 12*7", "计算器", ""),
    ("打开下载文件夹，把最新的那个文件删掉", "打开下载文件夹", "把最新的那个文件删掉", "", "downloads"),
    ("Open the settings and turn on dark mode", "Open the settings", "turn on dark mode", "", "settings"),
])
async def test_a_request_the_ear_splits_in_two_calls_is_not_over_once_it_is_open(
        monkeypatch, places, words, first, rest, app, place):
    """The task has all the words, so opening is not all of it (live, 2026-12-27)."""
    hints = await split_by_the_ear(monkeypatch, words, first, rest, app, place)
    hint = hints.take(words)
    assert hint is not None and hint.only is False


@pytest.mark.parametrize("words, first, rest", [
    ("打开下载文件夹，把最新的那个文件删掉", "打开下载文件夹", "把最新的那个文件删掉"),
    ("Open my downloads folder and delete the newest file", "Open my downloads folder", "delete the newest file"),
])
async def test_the_deletion_after_a_split_opening_is_the_agent_s_and_is_asked_about(monkeypatch, places, words, first, rest):
    """The folder opens first; the second half then goes to the agent with all the words, and its deletion is asked
    about by the real gate as in any task."""
    from openskydive_bridge.scope import EveryApp

    hints = await split_by_the_ear(monkeypatch, words, first, rest, "", "downloads")
    toolkit, sent, asked, deletion = Toolkit(read=FOLDER), [], [], []
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    authorize = gated(EveryApp(), asked)
    authorize.asked_for = words
    brain = agent._agent.invoke

    async def then_deletes(inputs):
        answer = await brain(inputs)
        deletion.append(await authorize("Delete the newest file", 'app = computer.app("explorer")\napp.press_key("Delete")'))
        return answer

    agent._agent.invoke = then_deletes
    await agent.run(act(words), "c", lambda kind, data: None, authorize)
    assert len(toolkit.calls) == 1 and len(sent) == 1 and words in sent[0]  # opened once, then the agent has it all
    assert len(asked) == 2 and deletion == ["Not run"]  # allowed the opening, not the deletion without a yes


# A task that is typed, or handed over by another program (MCP): no model has judged its words.


@pytest.mark.parametrize("words", ["打开计算器", "请帮我打开计算器。", "启动 计算器", "Open 计算器", "please launch 计算器"])
async def test_a_typed_task_that_is_only_to_open_one_app_opens_it_without_the_brain(words):
    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    answer = await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert asked == [("Open 计算器", look_code("计算器"))] and sent == []
    assert "计算器" in answer


@pytest.mark.parametrize("words", [
    "别打开计算器", "计算器怎么用", "打开计算器，算了", "打开计算器的时候报错", "打开计算器，算 12*7", "计算器", "打开计算器吗",
    "Don't open 计算器", "open 计算器 and add 2 and 3", "How do I open 计算器", "打开微信", "打开计算器\n算 12*7"])
async def test_any_other_typed_words_open_nothing_and_are_the_brain_s(words):
    toolkit, sent, asked, hints = Toolkit(), [], [], Hints()
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert len(sent) == 1 and asked == [] and toolkit.calls == []


async def test_a_typed_open_that_failed_is_the_brain_s_and_a_dry_run_or_the_switch_off_opens_nothing():
    for ok, acts, env, calls in ((False, True, {}, 1), (True, False, {}, 0), (True, True, OFF, 0)):
        toolkit, sent, hints = Toolkit(ok=ok), [], Hints()
        agent = agent_with(toolkit, sent, env=env, hints=hints)
        await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器", acts=acts))
        assert len(sent) == 1 and len(toolkit.calls) == calls


def test_a_typed_name_that_two_apps_have_opens_neither():
    hint = typed("open Notes")
    assert (hint.app, hint.only) == ("Notes", True)
    assert open_or_why(hint.app, "open Notes", [], [("Notes", 0, ()), ("Sticky", 0, ("Notes",))]) == (None, "unknown")
    assert typed("start music") is None  # to play it, also where an app is called Music
    assert typed(None) is None and typed("") is None and typed("open") is None


@pytest.mark.parametrize("words", [
    "open place:downloads", "打开 place:downloads", "open place:settings-vpn", "open place: Paris", "open place:"])
async def test_typed_words_that_look_like_a_place_open_none_and_are_the_brain_s(places, words):
    assert typed(words) is None
    toolkit, sent, asked, hints = Toolkit(read=FOLDER), [], [], Hints()
    agent = agent_with(toolkit, sent, env={}, hints=hints)
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert len(sent) == 1 and asked == [] and toolkit.calls == []


# The same for a folder or a Settings page. Its name must have the word for what it is.


@pytest.mark.parametrize("words, place", [
    ("打开下载文件夹", "downloads"), ("请帮我打开“下载”文件夹。", "downloads"), ("打开 下载 文件夹", "downloads"),
    ("open the Downloads folder", "downloads"), ("Please open downloads folder", "downloads"),
    ("打开 Wi-Fi 设置", "settings-wifi"), ("打开wifi设置", "settings-wifi"), ("打开 WLAN 设置", "settings-wifi"),
    ("open wi fi settings", "settings-wifi"), ("打开 Bluetooth 设置", "settings-bluetooth"),
    ("打开此电脑", "this-pc"), ("open This PC", "this-pc"), ("打开桌面文件夹", "desktop-folder"),
    ("打开 Windows 设置", "settings"), ("打开 Windows 更新设置", "settings-update"),
    ("打开启动应用设置", "settings-startup-apps"), ("启动蓝牙设置", "settings-bluetooth"),
    ("打开 Wi-Fi 设置页", "settings-wifi"), ("打开 WLAN 设置页面。", "settings-wifi"),
    ("open the Wi-Fi settings page", "settings-wifi"), ("打开 Windows 设置页", "settings"),
    ("打开 Windows 更新设置页面", "settings-update"),
])
def test_a_typed_command_names_a_place_in_any_task_of_a_conversation(places, words, place):
    for first in (True, False):
        hint = typed(words, first)
        assert (hint.app, hint.only) == (f"place:{place}", True)


@pytest.mark.parametrize("words, place", [
    ("打开账户设置", "settings-accounts"), ("open account settings", "settings-accounts"),
    ("打开通知设置", "settings-notifications"), ("打开麦克风隐私设置", "settings-microphone"),
    ("打开语言设置", "settings-language"), ("打开应用设置", "settings-apps"), ("open the proxy settings", "settings-proxy"),
    ("打开回收站", "recycle-bin"), ("open the Recycle Bin", "recycle-bin"), ("打开个人文件夹", "home-folder"),
    ("打开文档文件夹", "documents"), ("打开图片文件夹", "pictures"), ("open the Music folder", "music"),
    ("打开视频文件夹", "videos"), ("打开显示设置", "settings-display"),
    ("打开账户设置页", "settings-accounts"), ("open display settings page", "settings-display"),
])
def test_a_name_that_something_else_may_have_too_is_a_place_only_in_the_first_task(places, words, place):
    assert typed(words, True).app == f"place:{place}"
    for later in (typed(words), typed(words, False)):  # when it is not known, it is taken as a later one
        assert not is_place(later.app)


def names_no_place(hint):
    return hint is None or not is_place(hint.app)


@pytest.mark.parametrize("words", [
    "打开蓝牙", "打开 Wi-Fi", "打开 VPN", "打开音乐", "打开下载", "打开相机", "打开麦克风", "打开通知", "打开设置", "打开显示",
    "打开 Windows 更新", "open Bluetooth", "open music", "open downloads", "open Windows Update", "open settings",
    "启动应用设置", "launch apps settings", "别打开下载文件夹", "不要打开 Wi-Fi 设置", "打开下载文件夹，算了", "打开下载文件夹吗",
    "打开下载文件夹里的报告", "打开下载文件夹并删掉最新的文件", "打开 Wi-Fi 设置然后关掉 Wi-Fi", "怎么打开 Wi-Fi 设置",
    "打开 Chrome 的下载文件夹", "打开微信通知设置", "打开浏览器的账户设置", "打开下载文件夹\n删掉报告", "打开下载设置", "打开蓝牙文件夹",
    "打开回收站文件夹", "打开回收站设置", "关闭 Wi-Fi 设置", "下载文件夹", "Wi-Fi 设置", "Don't open Wi-Fi settings",
    "How do I open Wi-Fi settings", "open Wi-Fi settings and turn it off", "open the Downloads folder in Chrome",
    "打开 Wi-Fi 设置页然后关掉 Wi-Fi", "别打开 Wi-Fi 设置页", "怎么打开 Wi-Fi 设置页", "打开 Wi-Fi 设置页吗", "打开 Wi-Fi 设置页，算了",
    "打开 Wi-Fi 页面", "打开 Wi-Fi 页", "打开设置页", "open settings page", "启动应用设置页", "打开微信通知设置页", "打开下载文件夹页面",
    "open the Wi-Fi settings page and turn it off", "Don't open the Wi-Fi settings page", "open the Wi-Fi page",
])
def test_other_typed_words_name_no_place(places, words):
    assert all(names_no_place(typed(words, first)) for first in (True, False))


def test_no_two_places_have_one_typed_name_and_each_opens_by_both_its_names(places):
    from openskydive_bridge.open_first import PLACES, _name_and_kind, _typed_places

    seen = {}
    for key, place in PLACES.items():
        for name, word in ((place.english, " settings"), (place.chinese, "设置")):
            if key.startswith("settings") and not _name_and_kind(name)[1]:
                name += word
            assert seen.setdefault(_name_and_kind(name), key) == key
    # A folder that is called by one bare word needs "folder" too.
    for key in ("downloads", "documents", "pictures", "music", "videos"):
        for words in (f"open {PLACES[key].english} folder", f"打开{PLACES[key].chinese}"):
            assert typed(words, True).app == f"place:{key}"
    # And every Settings page with "page" after "settings".
    for (name, kind), key in _typed_places().items():
        for words in (f"open {name} settings page", f"打开{name}设置页", f"打开{name}设置页面") if kind == "settings" else ():
            assert typed(words, True).app == f"place:{key}"


async def test_a_typed_place_opens_without_the_brain_and_only_where_the_driver_can(monkeypatch, places):
    monkeypatch.setattr(sys, "platform", "win32")
    for offered in (True, False):
        places(offered)
        toolkit, sent, asked = Toolkit(read=FOLDER), [], []
        agent = agent_with(toolkit, sent, env={}, hints=Hints())
        answer = await agent.run(act("打开下载文件夹"), "c", lambda kind, data: None, authorizing(asked, words="打开下载文件夹"))
        if offered:
            assert asked == [("Open Downloads", look_code("place:downloads"))]
            assert sent == [] and answer.startswith("已打开“下载”文件夹。")
        else:
            assert len(sent) == 1 and asked == [] and toolkit.calls == []


async def test_a_typed_place_that_failed_is_the_brain_s_and_a_dry_run_or_the_switch_off_opens_none(monkeypatch, places):
    monkeypatch.setattr(sys, "platform", "win32")
    for ok, acts, env, calls in ((False, True, {}, 1), (True, False, {}, 0), (True, True, OFF, 0)):
        toolkit, sent = Toolkit(read=FOLDER, ok=ok), []
        agent = agent_with(toolkit, sent, env=env, hints=Hints())
        await agent.run(act("打开下载文件夹"), "c", lambda kind, data: None, authorizing([], words="打开下载文件夹", acts=acts))
        assert len(sent) == 1 and len(toolkit.calls) == calls


async def test_private_mode_opens_no_typed_place(places):
    from openskydive_bridge.scope import OneApp

    toolkit, sent, asked = Toolkit(read=FOLDER), [], []
    agent = agent_with(toolkit, sent, env={}, hints=Hints())
    authorize = gated(OneApp("Notes"), asked)
    authorize.asked_for, authorize.first_task = "打开下载文件夹", True
    await agent.run(act("打开下载文件夹"), "c", lambda kind, data: None, authorize)
    assert toolkit.calls == [] and len(sent) == 1


@pytest.mark.parametrize("first", [True, False])
async def test_only_the_first_task_s_run_opens_a_name_that_something_else_may_have_too(monkeypatch, places, first):
    monkeypatch.setattr(sys, "platform", "win32")
    for words, opens in (("打开账户设置", first), ("打开图片文件夹", first), ("打开 Wi-Fi 设置", True)):
        toolkit, sent = Toolkit(read=FOLDER), []
        agent = agent_with(toolkit, sent, env={}, hints=Hints())
        authorize = authorizing([], words=words)
        authorize.first_task = first
        await agent.run(act(words), "c", lambda kind, data: None, authorize)
        assert len(toolkit.calls) == opens and len(sent) == (not opens)
