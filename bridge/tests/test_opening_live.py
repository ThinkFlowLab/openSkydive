"""What a live brain does before its first model call, how it finds a control by its name, and v2 cloud's second question."""

import asyncio
import json
import re
from importlib.util import find_spec

import pytest

from openskydive_bridge.id_ledger import RENUMBERED_SAID
from openskydive_bridge.early_speech import FINISHED, SPEAKING, STARTED, SpokenSoFar
from openskydive_bridge.live_brain import KEPT_BACK, REDRAWN, TICKED_ONCE, GaveUp
from openskydive_bridge.opening import Opening, OpeningClient

from .test_jiuwen_agent import _until
from .test_live_brain import SYSTEM, FakeWire, act, gemini, png, preamble_act, result, sent
from .test_live_brain_early import hear, listened

MAIL = "Mock Mail"
needs_openjiuwen = pytest.mark.skipif(find_spec("openjiuwen") is None, reason="needs openJiuwen's message classes")
TREE = 'App: "Mail".\nTree: full\n0 window Mail\n\t34 button Newsletters'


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
    history += listened(listen[0]["id"], FINISHED.format(words="IN THE MAIL WINDOW OPEN NEWSLETTERS"))
    click = hear(b, history).calls[0]
    assert b.calls == 1 and "element(34)" in click["args"]["code"] and handle in click["args"]["code"]
    texts = [s[1] for s in sent() if s[0] == "text"]
    assert any("34 button Newsletters" in t for t in texts) and any("OPEN NEWSLETTERS" in t for t in texts)
    assert ("picture", pic) in sent()


def opened(*replies):
    """A brain in an early task of three words, its opening done: the front window read, and more words heard."""
    b, pic = gemini([*replies], start=True), png(10, 10)
    b.front = lambda: "Mail"
    history = started("IN THE MAIL")
    history += result(hear(b, history).calls[0]["id"], LISTED)
    history += result(hear(b, history).calls[0]["id"], TREE, pic)
    history += listened(hear(b, history).calls[0]["id"], SPEAKING.format(words="IN THE MAIL WINDOW OPEN THE"))
    return b, history, pic


def told(connection=0):
    return str(sent(connection))


def test_the_window_in_front_stays_here_until_the_person_has_asked_for_something():
    b, history, pic = opened([act(1, "listen")], [act(2, "click", app=2, element=34, title="Open Newsletters")])
    assert hear(b, history).calls[0]["name"] == "listen"
    assert KEPT_BACK.format(app=2) in told() and "Newsletters" not in told() and pic not in told()
    assert "'Mail' (running)" in told() and MAIL not in told()  # the apps by name, their windows without titles
    history += listened("c1", FINISHED.format(words="IN THE MAIL WINDOW OPEN THE FIRST LABEL"))
    assert "element(34)" in hear(b, history).calls[0]["args"]["code"]
    assert "34 button Newsletters" in told() and ("picture", pic) in sent()


def test_a_brain_that_read_the_window_itself_does_not_get_the_old_look():
    b, history, pic = opened([act(1, "look", app=2)], [act(2, "listen")], [act(3, "finish", answer="Done")])
    history += result(hear(b, history).calls[0]["id"], "Tree: full\n35 button Newer", png(12, 12))
    hear(b, history)
    history += listened("c2", FINISHED.format(words="IN THE MAIL WINDOW OPEN THE FIRST LABEL"))
    hear(b, history)
    assert "35 button Newer" in told() and "34 button Newsletters" not in told() and pic not in told()


@pytest.mark.parametrize("after", ["same words", "another request"])
def test_a_new_connection_is_not_told_of_a_window_that_was_kept_back(after):
    b, history, pic = opened([act(1, "listen")], [act(2, "listen")])
    hear(b, history)
    asyncio.run(b.close())
    if after != "same words":
        b.run_over()  # words for somebody else
    if after == "same words":
        history += listened("c1", SPEAKING.format(words="IN THE MAIL WINDOW OPEN THE OTHER"))
    else:
        history.append({"role": "user", "content": preamble_act() + "Open Notes"})
    hear(b, history)
    assert len(FakeWire.opened) == 2
    assert "Newsletters" not in told(1) and pic not in told(1) and MAIL not in told(1)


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


def test_a_group_goes_on_when_only_the_end_of_the_sentence_came():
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


def under_way(speaking):
    """The opening of a task that started early, with nothing left to make."""
    opening = Opening(speaking)
    opening.look_first(None)
    opening.take()
    return opening


def heard(words):
    """A listen call of the model's and its answer, the whole sentence."""
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    call = ToolCall(id=f"heard {words}", type="function", name="listen", arguments="{}", index=0)
    return [AssistantMessage(content="", tool_calls=[call]),
            ToolMessage(content=FINISHED.format(words=words), tool_call_id=call.id)]


@needs_openjiuwen
async def test_the_whole_sentence_is_asked_with_while_an_answer_that_only_listens_is_still_coming():
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage, UserMessage

    speech, slow, asked = SpokenSoFar("OPEN THE"), asyncio.Event(), []

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            if len(asked) == 1:
                await slow.wait()
                return heard("x")[0]
            return AssistantMessage(content="ahead")

    client = OpeningClient(Client(), under_way(lambda: speech.open), lambda: speech if speech.open else None, lambda answer: None, twice=True)
    messages = [UserMessage(content="OPEN THE")]
    first = asyncio.create_task(client.invoke(messages))
    await asyncio.sleep(0)
    speech.finish("Open the label.")
    await _until(lambda: len(asked) == 2)
    assert "has finished speaking" in asked[1][-1].content and not any(getattr(m, "tool_calls", None) for m in asked[1])
    slow.set()
    listened = await first
    told = ToolMessage(content=FINISHED.format(words="Open the label."), tool_call_id=listened.tool_calls[0].id)
    assert (await client.invoke([*messages, listened, told])).content == "ahead" and len(asked) == 2


@needs_openjiuwen
async def test_an_answer_that_acted_is_not_followed_by_the_one_asked_ahead():
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage, UserMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    speech, slow, asked = SpokenSoFar("OPEN THE"), asyncio.Event(), []
    click = AssistantMessage(content="", tool_calls=[ToolCall(id="a", type="function", name="computer_use", arguments="{}", index=0)])

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            if len(asked) == 1:
                await slow.wait()
                return click
            return AssistantMessage(content=f"answer {len(asked)}")

    client = OpeningClient(Client(), under_way(lambda: speech.open), lambda: speech if speech.open else None, lambda answer: None, twice=True)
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


@needs_openjiuwen
def test_only_the_newest_listen_is_sent_and_a_clicks_result_is_said_plainly():
    from openjiuwen.core.foundation.llm.schema.message import ToolMessage, UserMessage

    from openskydive_bridge.opening import SENT, _shorter

    first, last = heard("A"), heard("A B")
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

    asked = []

    class Client:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            return AssistantMessage(content=answers[len(asked) - 1])

    return OpeningClient(Client(), under_way(lambda: False), lambda: None, lambda answer: None, twice=True), asked


@needs_openjiuwen
async def test_v2_cloud_reads_the_window_itself_when_a_control_was_drawn_anew():
    from openjiuwen.core.foundation.llm.schema.message import ToolMessage

    client, asked = cloud("unused", "unused")
    reply = await client.invoke(step('app = computer.app("Mail")\napp.element(6).click()',
                                     "ComputerUseError: click: the original reference was retired"))
    code = json.loads(reply.tool_calls[0].arguments)["code"]
    assert 'computer.app("Mail")' in code and "full=True" in code
    assert not asked
    after = [*step("app.element(6).click()", "ComputerUseError: click: the original reference was retired"), reply,
             ToolMessage(content="Tree: full\n7 box", tool_call_id=reply.tool_calls[0].id)]
    assert (await client.invoke(after)).content == "unused"
    assert "7 box" in asked[0][-1].content and asked[0][-1].role == "user" and reply not in asked[0]
    assert (await client.invoke(step("app.element(6).click()", "Tree: diff"))).content == "unused"


@needs_openjiuwen
async def test_v2_cloud_is_asked_once_more_when_it_is_done_after_a_click_at_a_point_that_changed_nothing():
    from openskydive_bridge.opening import MISSED

    client, asked = cloud("Archived", "It was done before", "Archived")
    missed = step('computer.app("Mail").click(at=(5, 5))', "Action [dispatched]: #1\nTree: unchanged")
    assert (await client.invoke(missed)).content == "It was done before" and asked[1][-1].content == MISSED
    assert (await client.invoke(missed)).content == "Archived" and len(asked) == 3  # sent back once in a task


@needs_openjiuwen
async def test_v2_cloud_is_done_after_a_click_by_number_whatever_the_window_shows():
    client, asked = cloud("Archived")
    assert (await client.invoke(step("app.element(6).click()", "Tree: unchanged"))).content == "Archived" and len(asked) == 1


def test_what_an_earlier_task_tried_does_not_hold_back_the_next():
    b = gemini([[act(1, "finish", answer="Done")]])
    b._banned.add(("x",)), b._objected.append("y")
    hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Open it"}])
    b._forget_tries()
    assert not b._banned and not b._objected


@needs_openjiuwen
async def test_a_typed_task_is_asked_once_however_late_the_answer_is(monkeypatch):
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, UserMessage

    from openskydive_bridge import opening

    monkeypatch.setattr(opening, "LATE_S", 0.01)
    asked = []

    class Slow:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            await asyncio.sleep(0.05)
            return AssistantMessage(content="Done")

    client = OpeningClient(Slow(), Opening(lambda: False), lambda: None, lambda answer: None, twice=True)
    assert (await client.invoke([UserMessage(content="Open it")])).content == "Done" and len(asked) == 1


def test_a_name_is_found_without_the_marks_that_the_list_has():
    from openskydive_bridge.live_brain import _as_titled, _pressable

    rows = ('Tree: diff\n~\t177 [ ] Tick box "Select Newsletter: five tools we tried this week", Minimum: 0\n'
            '~\t186 [ ] Tick box "Select Newsletter: winter routes and a new start time", Minimum: 0')
    title = "Select Newsletter five tools we tried this week"
    assert _as_titled({"title": title, "at": [521, 438]}, rows)["element"] == 177 and _pressable(rows, title) == ["177"]
    assert _pressable(CALCULATOR, "+") == [] and _pressable(CALCULATOR, "Equals") == ["25"]


def ticks(*calls):
    """The code that a reply of these clicks becomes, on the mail list."""
    b = gemini([list(calls)])
    b._keep_tree(1, INBOX)
    b._labels.saw(INBOX)
    return b, hear(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Archive all"}]).calls[0]["args"]["code"]


@pytest.mark.parametrize("again", [{"title": "Select all newsletters", "at": [248, 340]}, {"title": "Select all", "element": 39}])
def test_a_box_that_one_reply_ticks_twice_is_ticked_once(again):
    """Live, 2026-12-22: Gemini sent the call twice under two ids, and the second one took the ticks off again."""
    b, code = ticks(act(1, "click", app=1, title="Select all newsletters", at=[248, 340]), act(2, "click", app=1, **again),
                    act(3, "click", app=1, title="Archive selected", element=40))
    assert re.findall(r"element\((\d+)\)", code) == ["39", "40"]
    assert b._unrun["c2"] == TICKED_ONCE


def test_a_key_that_one_reply_presses_twice_is_pressed_twice():
    b = gemini([[act(n, "click", app=1, title="Press 1", element=18) for n in (1, 2)], [act(3, "finish", answer="11")]])
    b._keep_tree(1, CALCULATOR)
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Press 1 twice"}]
    pressed = 0
    while (reply := hear(b, history)).calls:
        pressed += reply.calls[0]["args"]["code"].count("element(18)")
        history += result(reply.calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.")
    assert pressed == 2


def test_two_boxes_are_both_ticked():
    _, code = ticks(act(1, "click", app=1, title="Select all", element=39), act(2, "click", app=1, title="Select Garden Notes", element=45))
    assert re.findall(r"element\((\d+)\)", code) == ["39", "45"]


# ---- what was kept back, once its sentence is over ------------------------------------------------------------------
@pytest.mark.parametrize("asked_before", [True, False])
def test_the_window_of_words_for_somebody_else_is_not_sent_with_the_next_request(asked_before):
    b, history, pic = opened([act(1, "listen")], [act(2, "finish", answer="Four")])
    if asked_before:
        hear(b, history)
    b.run_over()
    history.append({"role": "user", "content": preamble_act() + "What is two plus two?"})
    hear(b, history)
    assert "Newsletters" not in told() and pic not in told() and MAIL not in told()


def test_a_title_with_a_bracket_in_it_stays_here_too():
    b = gemini([[act(1, "listen")]], start=True)
    b.front = lambda: "Mail"
    history = started("IN THE MAIL")
    history += result(hear(b, history).calls[0]["id"], "[app=2 'Mail' (running) · 1 window '[EXTERNAL] Salary of Bob']")
    history += result(hear(b, history).calls[0]["id"], TREE)
    history += listened(hear(b, history).calls[0]["id"], SPEAKING.format(words="IN THE MAIL WINDOW"))
    hear(b, history)
    assert "'Mail' (running) · 1 window" in told() and "Salary" not in told()


def test_a_look_made_after_a_driver_reset_stays_here_while_the_person_speaks():
    b, history, _ = opened([act(1, "open", app_name="Calc", title="Open Calc")], [act(2, "listen")],
                           [act(3, "finish", answer="Done")])
    history += result(hear(b, history).calls[0]["id"], RENUMBERED_SAID + "\nWindow 0\nTree: full\n1 button x")
    while (call := hear(b, history).calls[0])["name"] != "listen":
        history += result(call["id"], LISTED if "list_apps" in call["args"]["code"] else TREE)
    assert "Newsletters" not in told()
    history += listened(call["id"], FINISHED.format(words="IN THE MAIL WINDOW OPEN THE FIRST LABEL"))
    hear(b, history)
    assert "34 button Newsletters" in told()


def asked_about_mail(opening, speaking_words):
    """The conversation of a run whose opening read Mail while the person spoke."""
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage, UserMessage

    from openskydive_bridge.opening import _reply

    opening.look_first("Mail")
    calls = opening.take()
    assert opening.keeps(calls[0][2]["code"], TREE, lambda: None)
    return [UserMessage(content=speaking_words), _reply(AssistantMessage, calls),
            ToolMessage(content=TREE, tool_call_id=calls[0][0]), ToolMessage(content="more", tool_call_id=calls[1][0])]


@needs_openjiuwen
def test_v2_cloud_does_not_send_that_window_with_the_question_asked_ahead_in_the_next_run():
    from openjiuwen.core.foundation.llm.schema.message import UserMessage

    opening = Opening(lambda: True)
    messages = asked_about_mail(opening, "MUM I WILL")
    assert "34 button" not in str(opening.told(messages)) and "34 button" in str(opening.told_ahead(messages, "MUM"))
    opening.over()
    opening.look_first(None)
    opening.take()
    messages.append(UserMessage(content="OPEN NOTES AND"))
    assert "34 button" not in str(opening.told_ahead(messages, "OPEN NOTES AND WRITE"))


@needs_openjiuwen
async def test_the_question_asked_ahead_ends_with_the_run():
    from openjiuwen.core.foundation.llm.schema.message import UserMessage

    speech, slow, ended = SpokenSoFar("OPEN"), asyncio.Event(), []

    class Client:
        asked = 0

        async def invoke(self, messages, **kwargs):
            self.asked += 1
            if self.asked == 1:
                await slow.wait()
                return heard("x")[0]
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                ended.append(True)
                raise

    client = OpeningClient(Client(), under_way(lambda: speech.open), lambda: speech if speech.open else None,
                           lambda answer: None, twice=False)
    first = asyncio.create_task(client.invoke([UserMessage(content="OPEN")]))
    await asyncio.sleep(0)
    speech.finish("OPEN IT")
    await asyncio.sleep(0.02)
    slow.set()
    await first
    client.drop_ahead()
    await asyncio.sleep(0.02)
    assert ended == [True]


@needs_openjiuwen
@pytest.mark.parametrize(("twice", "requests"), [(True, 2), (False, 1)])
async def test_a_late_answer_is_asked_for_again_only_where_another_host_may_be_sooner(monkeypatch, twice, requests):
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, UserMessage

    from openskydive_bridge import opening

    monkeypatch.setattr(opening, "LATE_S", 0.01)
    asked = []

    class Slow:
        async def invoke(self, messages, **kwargs):
            asked.append(messages)
            await asyncio.sleep(0.05)
            return AssistantMessage(content="Done")

    client = OpeningClient(Slow(), under_way(lambda: False), lambda: None, lambda answer: None, twice=twice)
    await client.invoke([UserMessage(content="Open it")])
    assert len(asked) == requests


def test_an_answer_is_not_corrected_with_numbers_of_a_window_that_is_kept_back():
    b, history, _ = opened([act(1, "open", app_name="Calc", title="Open Calc")], [act(2, "finish", answer="It is 123456.")],
                           [act(3, "listen")], [act(4, "listen")])
    history += result(hear(b, history).calls[0]["id"], RENUMBERED_SAID + "\nWindow 0\nTree: full\n1 button x")
    kept = TREE + "\n\t35 text Balance 987654"
    for _ in range(4):
        reply = hear(b, history)
        if not reply.calls or reply.calls[0]["name"] == "listen":
            break
        call = reply.calls[0]
        history += result(call["id"], LISTED if "list_apps" in call["args"]["code"] else kept)
    assert "987654" not in told()


def test_words_heard_by_the_brain_s_own_listen_stay_in_a_later_record():
    b, history, _ = opened([act(1, "listen")], [act(2, "finish", answer="Done")])
    listen = history[-1]["tool_call_id"]
    b._own_given.discard(listen)
    b.run_over()
    assert listen not in b._kept_ids | b._untitled


def test_a_second_tick_beside_watch_and_click_is_answered():
    tick = {"app": 1, "title": "Select all", "element": 39}
    b = gemini([[act(1, "watch_and_click", app=1, target="the lit cell"), act(2, "click", **tick), act(3, "click", **tick)]])
    b._keep_tree(1, INBOX)
    b._running = {1: ("Mail", [])}
    tools = [{"type": "function", "function": {"name": "computer_use", "parameters": {}}}, {"type": "function", "function": WATCH_TOOL}]
    asked = b.ask([SYSTEM, {"role": "user", "content": preamble_act() + "Play"}], tools)
    assert [call["name"] for call in asyncio.run(asked).calls] == ["watch_and_click"]
    assert {"c2", "c3"} <= set(b._unrun)


def test_a_right_answer_read_from_the_window_in_front_is_taken_at_once():
    b, history, _ = opened([act(1, "listen")], [act(2, "finish", answer="The balance is 987654.")])
    hear(b, history)
    call_id, app, _, pictures = b._kept
    b._kept = call_id, app, TREE + "\n\t35 text Balance 987654", pictures
    history += listened("c1", FINISHED.format(words="WHAT IS THE BALANCE IN THE MAIL"))
    assert hear(b, history).text == "The balance is 987654." and b.calls == 2
