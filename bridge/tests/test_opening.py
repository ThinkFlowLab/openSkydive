"""What the app does before a spoken task's first model call: a look at the window in front, then more of the words."""

import asyncio
import json
import re

import pytest

from openskydive_bridge.early_speech import SPEAKING, STARTED
from openskydive_bridge.live_brain import REDRAWN, GaveUp

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_early_start import agent_with, needs_computer_use  # noqa: F401 - a fixture
from .test_jiuwen_agent import _allow, _messages, _until
from .test_live_brain import SYSTEM, FakeWire, act, gemini, png, preamble_act, result, sent
from .test_live_brain_early import LISTEN_TOOL, hear, listened
from .test_live_voice import App, Steerable

TREE = 'App: "Mail".\nTree: full\n0 window Mail\n\t34 button Newsletters'
CLICK = ("computer_use", {"title": "Open Newsletters", "code": 'app = computer.app("Mail")\napp.element(34).click()'})
TYPED = "Open Newsletters"


# ---- v2 cloud: the agent's own model client ------------------------------------------------------
def run_code(connection):
    return [inputs["code"] for name, inputs in connection.calls if name == "computer_use" and "list_apps" not in inputs["code"]]


async def test_the_first_model_call_has_the_window_and_more_words(needs_computer_use):  # noqa: F811
    connection = Connection(lambda name, inputs: TREE)
    agent, model = agent_with([tool_reply(CLICK), text_reply("Done.")], connection)
    agent.expect_more("In the mail")
    agent.look_first("Mail")
    run = asyncio.create_task(agent.run(STARTED + "In the mail", "o1", lambda kind, data: None, _allow))
    try:
        await _until(lambda: run_code(connection))
        await asyncio.sleep(0.1)
        assert model.requests == []  # the app waits for words, not the model
        assert agent.steer("In the mail window, open Newsletters.")
        assert await asyncio.wait_for(run, 5) == "Done."
    finally:
        run.cancel()
        await agent.close()
        model.close()
    first = _messages(model.requests[0])
    assert run_code(connection)[0] == 'app = computer.app("Mail")\napp.read(view="tree", full=True)'
    assert any(m["role"] == "tool" and "34 button Newsletters" in str(m["content"]) for m in first)
    assert "has finished speaking" in str(first[-1]["content"]) and "open Newsletters." in str(first[-1]["content"])
    assert len(model.requests) == 2 and run_code(connection)[1] == CLICK[1]["code"]  # its numbers were the model's to use


async def test_the_look_is_asked_about_and_a_refused_one_leaves_the_task_going(needs_computer_use):  # noqa: F811
    connection = Connection(lambda name, inputs: TREE)
    agent, model = agent_with([text_reply("Done.")], connection)
    agent.expect_more("In the mail")
    agent.look_first("Mail")
    asked = []

    async def refuse(title, code):
        asked.append(code)
        return "Not run: this app is not shared."

    run = asyncio.create_task(agent.run(STARTED + "In the mail", "o2", lambda kind, data: None, refuse))
    try:
        await _until(lambda: asked)
        await asyncio.sleep(0.05)
        agent.steer("In the mail window, open Newsletters.")
        assert await asyncio.wait_for(run, 5) == "Done."
    finally:
        run.cancel()
        await agent.close()
        model.close()
    assert run_code(connection) == []


async def test_a_typed_task_and_the_next_task_have_no_opening(needs_computer_use):  # noqa: F811
    connection = Connection(lambda name, inputs: TREE)
    agent, model = agent_with([text_reply("One."), text_reply("Two.")], connection)
    try:
        assert await agent.run(TYPED, "o3", lambda kind, data: None, _allow) == "One."
        agent.look_first("Mail")
        agent.expect_more("In the mail")
        run = asyncio.create_task(agent.run(STARTED + "In the mail", "o4", lambda kind, data: None, _allow))
        await _until(lambda: run_code(connection))
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        connection.calls.clear()
        assert await agent.run(TYPED, "o5", lambda kind, data: None, _allow) == "Two."
    finally:
        await agent.close()
        model.close()
    assert run_code(connection) == [] and len(model.requests) == 2


# ---- v2 one session: the brain hands the same opening out itself ---------------------------------
def started(words):
    return [SYSTEM, {"role": "user", "content": preamble_act() + STARTED + words}]


REFUSED_LIST = "Not run: this test shares only Mail."
LISTED = "[app=1 'Notes' (running) · 1 window 'Notes']\n[app=2 'Mail' (running) · 1 window 'Mock Mail']"


@pytest.mark.parametrize(("listing", "handle"), [(REFUSED_LIST, 'computer.app("Mail")'), (LISTED, "computer.app(2)")])
def test_the_brain_looks_at_the_front_app_and_listens_with_no_model_call(listing, handle):
    b = gemini([[act(1, "click", app=1 if listing == REFUSED_LIST else 2, element=34, title="Open Newsletters")]], start=True)
    b.front = lambda: "Mail"
    history = started("IN THE MAIL")
    apps = hear(b, history).calls[0]
    history += result(apps["id"], listing)
    look = hear(b, history).calls[0]
    assert look["name"] == "computer_use" and handle in look["args"]["code"] and "full=True" in look["args"]["code"]
    pic = png(10, 10)
    history += result(look["id"], TREE, pic)
    listen = hear(b, history).calls
    assert [c["name"] for c in listen] == ["listen"] and b.calls == 0
    history += listened(listen[0]["id"], SPEAKING.format(words="IN THE MAIL WINDOW OPEN NEWSLETTERS"))
    click = hear(b, history).calls[0]
    assert b.calls == 1 and "element(34)" in click["args"]["code"] and handle in click["args"]["code"]
    texts = [s[1] for s in sent() if s[0] == "text"]
    assert any("34 button Newsletters" in t for t in texts) and any("OPEN NEWSLETTERS" in t for t in texts)
    assert ("picture", pic) in sent()


def test_every_task_has_its_opening_not_only_the_first():
    b = gemini([[act(1, "finish", answer="Archived")], [act(2, "finish", answer="Sorted")]], start=True)
    b.front = lambda: "Mail"
    for words, call_id in (("IN THE MAIL", "c1"), ("SORT THE MAIL", "c2")):
        history = started(words)
        names = []
        while (reply := hear(b, history)).calls:
            names.append(reply.calls[0]["args"].get("title", "listen"))
            said = {"List the running apps": REFUSED_LIST, "Look at the window": TREE}
            history += (listened(reply.calls[0]["id"], SPEAKING.format(words=words + " NOW")) if names[-1] == "listen"
                        else result(reply.calls[0]["id"], said[names[-1]]))
        assert names == ["List the running apps", "Look at the window", "listen"], call_id
    assert b.calls == 2


def test_the_brain_only_listens_when_no_app_may_be_looked_at():
    b = gemini([[act(1, "listen")]], start=True)
    history = started("OPEN CALCULATOR AND")
    apps = hear(b, history).calls[0]
    history += result(apps["id"], REFUSED_LIST)
    assert [c["name"] for c in hear(b, history).calls] == ["listen"] and b.calls == 0


def test_the_brain_does_not_listen_for_a_typed_request():
    b = gemini([[act(1, "finish", answer="Done")]], start=True)
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Open Newsletters"}]
    apps = hear(b, history).calls[0]
    history += result(apps["id"], REFUSED_LIST)
    assert hear(b, history).text == "Done" and b.calls == 1


# ---- the session: which app is in front ----------------------------------------------------------
class Front:
    def __init__(self, name):
        self._name = name

    def front(self):
        return 7 if self._name else None

    def name(self, app):
        return self._name

    def bring_back(self, app):
        return True


class Looking(Steerable):
    def __init__(self):
        super().__init__([("Reading", "app.read()")] * 3, step_delay=1.0)
        self.looked = []

    def look_first(self, app):
        self.looked.append(app)

    def expect_more(self, words):
        pass

    def hear(self, words):
        pass


@pytest.mark.parametrize(("front", "shared", "expected"), [
    ("Mail", None, ["Mail"]), ("Notes", "Mail", [None]), (None, None, [None]), ('Bad"name', None, ['Bad"name'])])
async def test_an_early_start_names_the_app_in_front_when_the_task_may_see_it(front, shared, expected):
    from openskydive_bridge.protocol import Command
    from openskydive_bridge.scope import EveryApp, OneApp

    agent = Looking()
    session = App(agent=agent).session
    session._foreground = Front(front)
    session._scope = EveryApp() if shared is None else OneApp(shared)
    await session._start(Command("start", {"task": "t1", "text": "In the mail", "mode": "act", "early": True}))
    assert agent.looked == expected
    await session._halt()


async def test_a_typed_start_looks_at_nothing():
    from openskydive_bridge.protocol import Command

    agent = Looking()
    app = App(agent=agent)
    app.session._foreground = Front("Mail")
    await app.session._start(Command("start", {"task": "t1", "text": "Open Newsletters", "mode": "act"}))
    assert agent.looked == []
    await app.session._halt()


# ---- a calculator's operator keys, by name --------------------------------------------------------
KEYPAD = "10 button 1\n11 button Add\n12 button Subtract\n13 button Equals"


@pytest.mark.parametrize(("title", "element"), [("Plus Operation", 11), ("Press +", 11), ("Click minus", 12), ("Equals Operation", 13)])
def test_an_operator_key_is_the_control_its_title_names(title, element):
    from openskydive_bridge.live_brain import _as_titled

    assert _as_titled({"title": title, "at": [600, 550]}, KEYPAD) == {"title": title, "element": element}
    assert _as_titled({"title": title, "element": 10}, KEYPAD)["element"] == element


def test_words_like_add_mean_nothing_special_outside_a_calculator():
    from openskydive_bridge.live_brain import _as_titled

    args = {"title": "Add the second row", "element": 4}
    assert _as_titled(args, "4 checkbox Row 2\n11 button Add") == args
    assert _as_titled(args, KEYPAD) == args  # a sentence, not a key


# ---- a page that draws its controls anew ----------------------------------------------------------
EXPIRED = "ComputerUseError: click [Window 0 / Element 249 / native request]: element reference expired; read its window again"
RETIRED = ("Action [dispatched]: #1 Window 0 / Element 249 / click.\nComputerUseError: click [Window 0 / Element 258 / native "
           "request]: element identity boundary changed: element role=AXCheckBox AX status -25202; the original reference was retired")


@pytest.mark.parametrize("error", [EXPIRED, RETIRED])
def test_a_control_the_app_drew_anew_is_looked_for_with_no_model_call(error):
    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": n, "title": f"Tick {n}"} for n in (249, 258)])],
                [act(2, "click", app=1, element=322, title="Tick the second")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick both rows"}]
    first = hear(b, history).calls[0]
    history += result(first["id"], error)
    look = hear(b, history).calls[0]
    assert b.calls == 1 and look["name"] == "computer_use" and "full=True" in look["args"]["code"]
    history += result(look["id"], "Window 0\nTree: full\n322 checkbox second", png(9, 9))
    assert "element(322)" in hear(b, history).calls[0]["args"]["code"] and b.calls == 2
    assert any(REDRAWN in s[1] and "322 checkbox second" in s[1] for s in sent() if s[0] == "text")


def test_a_model_that_keeps_naming_the_old_number_ends_and_does_not_loop():
    b = gemini([[act(n, "click", app=1, element=249, title="Tick")] for n in range(1, 9)])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick the row"}]
    looks = clicks = 0
    with pytest.raises(GaveUp):
        for _ in range(9):
            code = (call := hear(b, history).calls[0])["args"]["code"]
            looks, clicks = looks + ("full=True" in code), clicks + ("element(249)" in code)
            history += result(call["id"], "Window 0\nTree: full\n249 checkbox x" if "full=True" in code else EXPIRED)
    assert (looks, clicks) == (1, 1)


# ---- the end of the sentence, while a step runs ---------------------------------------------------
PRESS = ("computer_use", {"title": "Open Newsletters", "code": 'computer.app("Mail").press_key("Down")'})
SELECT = ("computer_use", {"title": "Select all", "code": 'computer.app("Mail").press_key("cmd+a")'})


@pytest.mark.parametrize(("whole", "runs"), [("In the mail window, open Newsletters and select all.", True),
                                             ("In the mail window, open Newsletters, no, Inbox.", False)])
async def test_the_step_under_way_goes_on_when_the_sentence_only_ends(needs_computer_use, whole, runs):  # noqa: F811
    connection = Connection(lambda name, inputs: TREE)
    agent, model = agent_with([tool_reply(PRESS, SELECT), text_reply("Done.")], connection)
    agent.expect_more("In the mail window, open Newsletters")

    async def ends_at_the_second_step(title, code):
        if title == "Open Newsletters":
            assert agent.only_adds(whole) is runs
            assert agent.steer(whole)
        return None

    try:
        assert await agent.run(STARTED + "In the mail window, open Newsletters", "s1", lambda kind, data: None,
                               ends_at_the_second_step) == "Done."
    finally:
        await agent.close()
        model.close()
    assert len(run_code(connection)) == (2 if runs else 0)
    told = str(_messages(model.requests[1]))
    assert whole in told and ("has finished speaking" in told) is runs


def test_a_group_goes_on_when_only_the_end_of_the_sentence_came():
    from openskydive_bridge.early_speech import FINISHED

    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": n, "title": f"Tick {n}"} for n in range(1, 7)])],
                [act(2, "finish", answer="Ticked")]])
    history = started("TICK ALL")
    first = hear(b, history).calls[0]
    history += result(first["id"], "Action [dispatched]: #1 Window 0 / Element 1 / click.")
    history.append({"role": "user", "content": "[STEERING] " + FINISHED.format(words="Tick all six rows")})
    second = hear(b, history).calls[0]
    assert b.calls == 1 and "element(5)" in second["args"]["code"]


def test_archive_waits_for_a_scroll_only_where_the_window_scrolls():
    ticks = [{"do": "click", "element": n, "title": f"Tick {n}"} for n in (1, 2)]
    for tree, runs in (("Tree: full\n1 checkbox a\n2 checkbox b", True), ("Tree: full\n1 scroll area\n2 checkbox b", False)):
        b = gemini([[act(1, "steps", app=1, actions=ticks)], [act(2, "click", app=1, element=9, title="Archive selected")],
                    [act(3, "scroll", app=1, direction="down", title="Scroll")]])
        history = [SYSTEM, {"role": "user", "content": preamble_act() + "Archive both"}]
        history += result(hear(b, history).calls[0]["id"], "Action [dispatched]: #1\n" + tree)
        assert ("element(9)" in hear(b, history).calls[0]["args"]["code"]) is runs


def test_a_task_of_usual_length_stays_on_one_connection():
    from openskydive_bridge.one_session import SessionBrain

    assert SessionBrain.reopen_at >= 90_000  # a recorded mail task reached 45,000


CALCULATOR = 'App: "Calculator".\nTree: full\n0 window Calculator\n\t18 button 1\n\t19 button 2 | 21 button Add\n\t25 button Equals'
MAILBOX = ('App: "Mail".\nTree: full\n0 window Mail\n\t39 [ ] Tick box Select all, Minimum: 0 | 40 button (disabled) Archive, Value: ""\n'
           '\t41 button Send\n\t50 button Star\n\t51 button Star\n\t60 text Archive')


def pressed(tree, *names):
    """The code of each call that a press of these names becomes, on an app whose list was read."""
    b = gemini([[act(1, "press", app=1, names=list(names))], [act(2, "finish", answer="Done")]])
    b._keep_tree(1, tree)
    b._labels.saw(tree)
    history, codes = [SYSTEM, {"role": "user", "content": preamble_act() + "Do it"}], []
    while (reply := hear(b, history)).calls:
        codes.append(reply.calls[0]["args"]["code"])
        history += result(reply.calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.")
    return codes


def test_press_finds_each_name_and_reads_before_a_repeat():
    codes = pressed(CALCULATOR, "1", "2", "+", "1", "Equals")
    assert [re.findall(r"element\((\d+)\)", c) for c in codes] == [["18", "19", "21"], ["18", "25"]]
    assert codes[0].rstrip().endswith('app.read(view="tree", window=0)')


def test_press_takes_a_box_and_a_disabled_button_in_one_call():
    assert [re.findall(r"element\((\d+)\)", c) for c in pressed(MAILBOX, "Select all", "Archive")] == [["39", "40"]]


def test_a_press_that_ends_on_a_sending_button_leaves_it_to_a_call_of_its_own():
    code = pressed(MAILBOX, "Select all", "Send")[0]
    assert "element(39)" in code and "element(41)" not in code


def test_a_name_that_two_controls_have_presses_nothing():
    assert not any("element(5" in c for c in pressed(MAILBOX, "Star"))


INBOX = ('App: "Mail".\nTree: full\n0 window Mail\n\t34 button Newsletters 3, Value: ""\n\t\t35 text Newsletters\n'
         '\t39 [ ] Tick box Select all, Minimum: 0 | 40 button (disabled) Archive, Value: "" | 42 text 1-8 of 8\n'
         '\t45 [ ] Tick box Select Garden Notes, Minimum: 0\n\t50 button Star\n\t51 button Star')


@pytest.mark.parametrize(("args", "element"), [
    ({"title": "Open Newsletters label", "at": [62, 408]}, 34),
    ({"title": "Select all newsletters", "at": [248, 281]}, 39),
    ({"title": "Click Select all checkbox", "at": [247, 185]}, 39),
    ({"title": "Archive selected emails", "at": [246, 346]}, 40),
    ({"title": "Select all newsletters", "element": 45, "at": [248, 348]}, 39),  # the box of one row
    ({"title": "Select Garden Notes", "at": [248, 348]}, 45),
    ({"title": "Archive selected emails", "element": 77}, 77),  # its own number stands
    ({"title": "Archive Garden Notes", "at": [900, 348]}, None),  # one row's button, not the bar's
    ({"title": "Star", "at": [10, 10]}, None),
    ({"title": "Draw a point", "at": [10, 10]}, None)])
def test_a_click_goes_to_the_control_its_title_names(args, element):
    from openskydive_bridge.live_brain import _as_titled

    assert _as_titled(args, INBOX).get("element") == element


# ---- a click that changed nothing, a control drawn anew, watch_and_click in one session ------------------------------
def test_done_right_after_a_click_that_changed_nothing_is_sent_back_once():
    from openskydive_bridge.live_brain import MISSED

    same = png(100, 100)
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tap here", at=[500, 500])],
                [act(3, "finish", answer="Archived")], [act(4, "finish", answer="It was done before")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Archive it"}]
    history += result(hear(b, history).calls[0]["id"], "Tree: full\n1 button Other", same)
    history += result(hear(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.\nTree: unchanged", same)
    assert hear(b, history).text == "It was done before"
    assert ("output", "c3", MISSED) in sent()


def test_a_box_drawn_anew_is_found_by_its_name_and_ticked_once_with_no_model_call():
    rows = "Tree: full\n{} [ ] Tick box Select Garden Notes, Minimum: 0\n{} [ ] Tick box Select City News, Minimum: 0"
    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": n, "title": "Tick"} for n in (5, 6)])],
                [act(2, "finish", answer="Ticked")]])
    b._keep_tree(1, rows.format(5, 6))
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick both"}]
    first = hear(b, history).calls[0]
    history += result(first["id"], "Action [dispatched]: #1 Window 0 / Element 5 / click.\n"
                                   "ComputerUseError: click: the original reference was retired")
    look = hear(b, history).calls[0]
    history += result(look["id"], rows.format(15, 16))
    again = hear(b, history).calls[0]
    assert "element(16).click()" in again["args"]["code"] and "element(15)" not in again["args"]["code"] and b.calls == 1


WATCH_TOOL = {"name": "watch_and_click", "description": "Click again and again.", "parameters": {"type": "object", "properties": {
    "app": {"type": "string"}, "target": {"type": "string"}, "region": {"type": "array"}}, "required": ["app", "target"]}}


def test_one_session_is_given_watch_and_click_and_hands_it_on_with_the_name_and_pixels():
    import asyncio as aio

    b = gemini([[act(1, "look", app=2)], [act(2, "watch_and_click", app=2, target="the lit cell", region=[0, 100, 1000, 900])],
                [act(3, "finish", answer="Played")]])
    b._running = {2: ("Grid Game", [])}
    tools = [{"type": "function", "function": {"name": "computer_use", "parameters": {}}},
             {"type": "function", "function": WATCH_TOOL}]
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Play"}]
    history += result(aio.run(b.ask(history, tools)).calls[0]["id"], "Tree: full\n0 window Grid Game", png(1001, 501))
    call = aio.run(b.ask(history, tools)).calls[0]
    assert call["name"] == "watch_and_click"
    assert call["args"] == {"app": "Grid Game", "target": "the lit cell", "region": [0, 50, 1000, 450]}
    given = next(t for t in FakeWire.opened[-1].tools if t["name"] == "watch_and_click")
    assert given["parameters"]["properties"]["app"]["type"] == "integer" and "0-1000" in str(given["parameters"])


async def test_the_whole_sentence_is_asked_with_while_an_answer_that_only_listens_is_still_coming():
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage, UserMessage

    from openskydive_bridge.early_speech import FINISHED, SpokenSoFar
    from openskydive_bridge.opening import Opening, OpeningClient, _listened

    speech, slow, asked = SpokenSoFar("OPEN THE"), asyncio.Event(), []

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            if len(asked) == 1:
                await slow.wait()
                return _listened("x")[0]
            return AssistantMessage(content="ahead")

    client = OpeningClient(Client(), Opening(lambda: True), lambda: speech if speech.open else None, lambda answer: None)
    messages = [UserMessage(content="OPEN THE")]
    first = asyncio.create_task(client.invoke(messages))
    await asyncio.sleep(0)
    speech.finish("Open the label.")
    await _until(lambda: len(asked) == 2)
    slow.set()
    listened = await first
    told = ToolMessage(content=FINISHED.format(words="Open the label."), tool_call_id=listened.tool_calls[0].id)
    assert (await client.invoke([*messages, listened, told])).content == "ahead" and len(asked) == 2


async def test_an_answer_that_acted_is_not_followed_by_the_one_asked_ahead():
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage, UserMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    from openskydive_bridge.early_speech import SpokenSoFar
    from openskydive_bridge.opening import Opening, OpeningClient

    speech, slow, asked = SpokenSoFar("OPEN THE"), asyncio.Event(), []
    click = AssistantMessage(content="", tool_calls=[ToolCall(id="a", type="function", name="computer_use", arguments="{}", index=0)])

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            if len(asked) == 1:
                await slow.wait()
                return click
            return AssistantMessage(content=f"answer {len(asked)}")

    client = OpeningClient(Client(), Opening(lambda: True), lambda: speech if speech.open else None, lambda answer: None)
    first = asyncio.create_task(client.invoke([UserMessage(content="OPEN THE")]))
    await asyncio.sleep(0)
    speech.finish("Open the label.")
    await _until(lambda: len(asked) == 2)
    slow.set()
    acted = await first
    after = [UserMessage(content="OPEN THE"), acted, ToolMessage(content="clicked", tool_call_id="a")]
    assert (await client.invoke(after)).content == "answer 3"


def test_press_finds_a_name_that_only_the_latest_change_lists():
    b = gemini([[act(1, "press", app=1, names=["Select Winter routes", "Archive"])], [act(2, "finish", answer="Done")]])
    b._keep_tree(1, INBOX)
    b._keep_tree(1, 'Tree: diff\n~\t177 [ ] Tick box Select Winter routes, Minimum: 0\n~\t186 [ ] Tick box Select City News')
    code = hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Archive it"}]).calls[0]["args"]["code"]
    assert "element(177)" in code and "element(40)" in code


def test_press_says_which_name_it_did_not_find():
    b = gemini([[act(1, "press", app=1, names=["Star"])], [act(2, "finish", answer="No")]])
    b._keep_tree(1, INBOX)
    hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Star it"}])
    assert any('2 controls in the list have exactly the name "Star"' in str(v) for v in sent())


def test_only_the_newest_listen_is_sent_and_a_clicks_result_is_said_plainly():
    from openjiuwen.core.foundation.llm.schema.message import ToolMessage, UserMessage

    from openskydive_bridge.opening import SENT, _listened, _shorter

    first, last = _listened("A"), _listened("A B")
    click = ToolMessage(content="OUTCOME: unconfirmed - read the surface.\n\nAction [dispatched]: #1", tool_call_id="c")
    kept = _shorter([UserMessage(content="Go"), *first, click, *last])
    assert [m.role for m in kept] == ["user", "tool", "assistant", "tool"] and kept[-1] is last[1]
    assert kept[1].content == f"{SENT}\n\nAction [dispatched]: #1" and "OUTCOME" in click.content


async def test_a_late_answer_is_asked_for_twice_and_the_first_to_come_is_taken(monkeypatch):
    from openskydive_bridge import opening

    monkeypatch.setattr(opening, "LATE_S", 0.02)
    asked = []

    async def ask():
        asked.append(1)
        if len(asked) == 1:
            await asyncio.sleep(60)
        return len(asked)

    assert await asyncio.wait_for(opening._first_of_two(ask), 1) == 2


async def test_an_answer_in_time_is_asked_for_once_and_an_error_is_raised():
    from openskydive_bridge.opening import _first_of_two

    asked = []

    async def fails():
        asked.append(1)
        raise ValueError("no")

    with pytest.raises(ValueError):
        await _first_of_two(fails)
    assert len(asked) == 1


def test_press_finds_a_name_that_the_list_quotes():
    b = gemini([[act(1, "press", app=1, names=["Select Newsletter: winter routes"])], [act(2, "finish", answer="Done")]])
    b._keep_tree(1, 'Tree: full\n\t190 [ ] Tick box "Select Newsletter: winter routes", Minimum: 0\n\t191 button "Archive Newsletter: winter routes", Value: ""')
    assert "element(190)" in hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Tick it"}]).calls[0]["args"]["code"]


# ---- v2 cloud: a control drawn anew, a click that changed nothing ---------------------------------------------------
def step(code, result):
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    call = ToolCall(id="s", type="function", name="computer_use", arguments=json.dumps({"title": "Do it", "code": code}), index=0)
    return [AssistantMessage(content="", tool_calls=[call]), ToolMessage(content=result, tool_call_id="s")]


def cloud(*answers):
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage

    from openskydive_bridge.opening import Opening, OpeningClient

    asked = []

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            return AssistantMessage(content=answers[len(asked) - 1])

    return OpeningClient(Client(), Opening(lambda: False), lambda: None, lambda answer: None), asked


async def test_v2_cloud_reads_the_window_itself_when_a_control_was_drawn_anew():
    client, asked = cloud("unused")
    reply = await client.invoke(step('app = computer.app("Mail")\napp.element(6).click()',
                                     "ComputerUseError: click: the original reference was retired"))
    code = json.loads(reply.tool_calls[0].arguments)["code"]
    assert 'computer.app("Mail")' in code and "full=True" in code
    assert not asked
    assert (await client.invoke(step("app.element(6).click()", "Tree: diff"))).content == "unused"


async def test_v2_cloud_is_asked_once_more_when_it_is_done_after_a_click_at_a_point_that_changed_nothing():
    from openskydive_bridge.opening import MISSED

    client, asked = cloud("Archived", "It was done before", "Archived")
    missed = step('computer.app("Mail").click(at=(5, 5))', "Action [dispatched]: #1\nTree: unchanged")
    assert (await client.invoke(missed)).content == "It was done before" and asked[1][-1].content == MISSED
    assert (await client.invoke(missed)).content == "Archived" and len(asked) == 3  # sent back once in a task


async def test_v2_cloud_is_done_after_a_click_by_number_whatever_the_window_shows():
    client, asked = cloud("Archived")
    assert (await client.invoke(step("app.element(6).click()", "Tree: unchanged"))).content == "Archived" and len(asked) == 1


def test_what_an_earlier_task_tried_does_not_hold_back_the_next():
    b = gemini([[act(1, "finish", answer="Done")]])
    b._banned.add(("x",)), b._objected.append("y")
    hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Open it"}])
    b._forget_tries()
    assert not b._banned and not b._objected


def test_a_name_is_found_without_the_marks_that_the_list_has():
    from openskydive_bridge.live_brain import _as_titled, _pressable

    rows = ('Tree: diff\n~\t177 [ ] Tick box "Select Newsletter: five tools we tried this week", Minimum: 0\n'
            '~\t186 [ ] Tick box "Select Newsletter: winter routes and a new start time", Minimum: 0')
    title = "Select Newsletter five tools we tried this week"
    assert _as_titled({"title": title, "at": [521, 438]}, rows)["element"] == 177 and _pressable(rows, title) == ["177"]
    assert _pressable(CALCULATOR, "+") == [] and _pressable(CALCULATOR, "Equals") == ["25"]
