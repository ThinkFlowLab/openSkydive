"""How a live brain finds a control by its name and what it does by itself, before a model call and after one."""

import asyncio
import re
import time

import pytest

from openskydive_bridge import live_brain, restart
from openskydive_bridge.authorizer import MENU_CLOSES, NOT_RUN
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.id_ledger import RENUMBERED_SAID
from openskydive_bridge.live_brain import KEPT_BACK, NOT_SCROLLED, REDRAWN, REFUSED_LAST, TICKED_ONCE, GaveUp
from openskydive_bridge.real_agent import CHECK_FAILED

from .test_live_brain import SCOPE, SYSTEM, FakeWire, act, ask, gemini, png, preamble_act, result, sent

MAIL = "Mock Mail"
TREE = 'App: "Mail".\nTree: full\n0 window Mail\n\t34 button Newsletters'


# ---- v2 one session: the brain hands the start's reads out itself --------------------------------
def started(words):
    return [SYSTEM, {"role": "user", "content": preamble_act() + words}]


REFUSED_LIST = "Not run: this test shares only Mail."
LISTED = "[app=1 'Notes' (running) · 0 windows]\n[app=2 'Mail' (running) · 1 window 'Mock Mail']"


def test_the_brain_looks_at_the_one_app_with_a_window_with_no_model_call():
    b = gemini([[act(1, "click", app=2, element=34, title="Open Newsletters")]], start=True)
    history = started("In the Mail window open Newsletters")
    history += result(ask(b, history).calls[0]["id"], LISTED)
    look = ask(b, history).calls[0]
    code = look["args"]["code"]
    assert look["name"] == "computer_use" and "computer.app(2)" in code and "full=True" in code and b.calls == 0
    pic = png(10, 10)
    history += result(look["id"], TREE, pic)
    click = ask(b, history).calls[0]
    assert b.calls == 1 and "element(34)" in click["args"]["code"] and "computer.app(2)" in click["args"]["code"]
    texts = [s[1] for s in sent() if s[0] == "text"]
    assert any("34 button Newsletters" in t for t in texts) and any("open Newsletters" in t for t in texts)
    assert ("picture", pic) in sent()


def stopped(*replies, listing=LISTED, tree=TREE):
    """A brain whose task was stopped as the start's reads came back, so that the model was told of neither."""
    b, pic = gemini([*replies], start=True), png(10, 10)
    history = started("In the Mail window open the first label")
    history += result(ask(b, history).calls[0]["id"], listing)
    history += result(ask(b, history).calls[0]["id"], tree, pic)
    b.run_over()
    return b, history, pic


def told(connection=0):
    return str(sent(connection))


@pytest.mark.parametrize("reopened", [False, True])
def test_the_window_that_a_stopped_task_read_is_not_sent_with_the_next_request(reopened):
    b, history, pic = stopped([act(1, "look", app=2)], [act(2, "finish", answer="Four")])
    history.append({"role": "user", "content": preamble_act() + "What is two plus two?"})
    history += result(ask(b, history).calls[0]["id"], "ok")
    if reopened:  # the record that a new connection starts from
        asyncio.run(b.close())
    assert ask(b, history).text == "Four" and len(FakeWire.opened) == 1 + reopened
    assert KEPT_BACK.format(app=2) in told() and "'Mail' (running) · 1 window" in told()
    for connection in range(1 + reopened):
        assert "Newsletters" not in told(connection) and pic not in told(connection) and MAIL not in told(connection)


def test_every_task_has_its_opening_not_only_the_first():
    b = gemini([[act(1, "finish", answer="Archived")], [act(2, "finish", answer="Sorted")]], start=True)
    for words in ("Archive the mail", "Sort the mail"):
        history, names = started(words), []
        while (reply := ask(b, history)).calls:
            names.append(reply.calls[0]["args"]["title"])
            history += result(reply.calls[0]["id"], {"List the running apps": LISTED, "Look at the window": TREE}[names[-1]])
        assert names == ["List the running apps", "Look at the window"], words
    assert b.calls == 2


def test_the_model_is_asked_at_once_when_no_app_may_be_looked_at():
    b = gemini([[act(1, "finish", answer="Done")]], start=True)
    history = started("Open Newsletters")
    history += result(ask(b, history).calls[0]["id"], REFUSED_LIST)
    assert ask(b, history).text == "Done" and b.calls == 1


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
    first = ask(b, history).calls[0]
    history += result(first["id"], error)
    look = ask(b, history).calls[0]
    assert b.calls == 1 and look["name"] == "computer_use" and "full=True" in look["args"]["code"]
    history += result(look["id"], "Window 0\nTree: full\n322 checkbox second", png(9, 9))
    assert "element(322)" in ask(b, history).calls[0]["args"]["code"] and b.calls == 2
    assert any(REDRAWN in s[1] and "322 checkbox second" in s[1] for s in sent() if s[0] == "text")


def test_a_model_that_keeps_naming_the_old_number_ends_and_does_not_loop():
    b = gemini([[act(n, "click", app=1, element=249, title="Tick")] for n in range(1, 9)])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick the row"}]
    looks = clicks = 0
    with pytest.raises(GaveUp):
        for _ in range(9):
            code = (call := ask(b, history).calls[0])["args"]["code"]
            looks, clicks = looks + ("osk_look" in call["id"]), clicks + ("element(249)" in code)
            history += result(call["id"], "Window 0\nTree: full\n249 checkbox x" if "osk_look" in call["id"] else EXPIRED)
    assert (looks, clicks) == (1, 1)


def test_archive_waits_for_a_scroll_only_where_the_window_scrolls():
    ticks = [{"do": "click", "element": n, "title": f"Tick {n}"} for n in (1, 2)]
    for tree, runs in (("Tree: full\n1 checkbox a\n2 checkbox b", True), ("Tree: full\n1 scroll area\n2 checkbox b", False)):
        b = gemini([[act(1, "steps", app=1, actions=ticks)], [act(2, "click", app=1, element=9, title="Archive selected")],
                    [act(3, "scroll", app=1, direction="down", title="Scroll")]])
        history = [SYSTEM, {"role": "user", "content": preamble_act() + "Archive both"}]
        history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1\n" + tree)
        assert ("element(9)" in ask(b, history).calls[0]["args"]["code"]) is runs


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
    while (reply := ask(b, history)).calls:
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
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n1 button Other", same)
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.\nTree: unchanged", same)
    assert ask(b, history).text == "It was done before"
    assert ("output", "c3", MISSED) in sent()


def test_a_box_drawn_anew_is_found_by_its_name_and_ticked_once_with_no_model_call():
    rows = "Tree: full\n{} [ ] Tick box Select Garden Notes, Minimum: 0\n{} [ ] Tick box Select City News, Minimum: 0"
    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": n, "title": "Tick"} for n in (5, 6)])],
                [act(2, "finish", answer="Ticked")]])
    b._keep_tree(1, rows.format(5, 6))
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick both"}]
    first = ask(b, history).calls[0]
    history += result(first["id"], "Action [dispatched]: #1 Window 0 / Element 5 / click.\n"
                                   "ComputerUseError: click: the original reference was retired")
    look = ask(b, history).calls[0]
    history += result(look["id"], rows.format(15, 16))
    again = ask(b, history).calls[0]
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


def test_press_finds_a_name_that_only_the_latest_change_lists():
    b = gemini([[act(1, "press", app=1, names=["Select Winter routes", "Archive"])], [act(2, "finish", answer="Done")]])
    b._keep_tree(1, INBOX)
    b._keep_tree(1, 'Tree: diff\n~\t177 [ ] Tick box Select Winter routes, Minimum: 0\n~\t186 [ ] Tick box Select City News')
    code = ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Archive it"}]).calls[0]["args"]["code"]
    assert "element(177)" in code and "element(40)" in code


def test_press_says_which_name_it_did_not_find():
    b = gemini([[act(1, "press", app=1, names=["Star"])], [act(2, "finish", answer="No")]])
    b._keep_tree(1, INBOX)
    ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Star it"}])
    assert any('2 controls in the list have exactly the name "Star"' in str(v) for v in sent())


def test_press_finds_a_name_that_the_list_quotes():
    b = gemini([[act(1, "press", app=1, names=["Select Newsletter: winter routes"])], [act(2, "finish", answer="Done")]])
    b._keep_tree(1, 'Tree: full\n\t190 [ ] Tick box "Select Newsletter: winter routes", Minimum: 0\n\t191 button "Archive Newsletter: winter routes", Value: ""')
    assert "element(190)" in ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Tick it"}]).calls[0]["args"]["code"]


def test_what_an_earlier_task_tried_does_not_hold_back_the_next():
    b = gemini([[act(1, "finish", answer="Done")]])
    b._banned.add(("x",)), b._objected.append("y")
    ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Open it"}])
    b._forget_tries()
    assert not b._banned and not b._objected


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
    return b, ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "Archive all"}]).calls[0]["args"]["code"]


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
    while (reply := ask(b, history)).calls:
        pressed += reply.calls[0]["args"]["code"].count("element(18)")
        history += result(reply.calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.")
    assert pressed == 2


def test_two_boxes_are_both_ticked():
    _, code = ticks(act(1, "click", app=1, title="Select all", element=39), act(2, "click", app=1, title="Select Garden Notes", element=45))
    assert re.findall(r"element\((\d+)\)", code) == ["39", "45"]


# ---- what a stopped task read and the model was not told of --------------------------------------------------------
def test_a_title_with_a_bracket_in_it_stays_here_too():
    b, history, _ = stopped([act(1, "finish", answer="Four")], listing="[app=2 'Mail' (running) · 1 window '[EXTERNAL] Salary of Bob']")
    history.append({"role": "user", "content": preamble_act() + "What is two plus two?"})
    ask(b, history)
    assert "'Mail' (running) · 1 window" in told() and "Salary" not in told()


def test_an_answer_is_not_corrected_with_numbers_of_a_window_that_is_kept_back():
    # A first answer comes before the number: the first reply of a conversation is never held against a window.
    b, history, _ = stopped([act(1, "finish", answer="Four")], *[[act(n, "finish", answer="It is 123456.")] for n in range(2, 8)],
                            tree=TREE + "\n\t35 text Balance 987654")
    history.append({"role": "user", "content": preamble_act() + "What is two plus two?"})
    assert ask(b, history).text == "Four"
    history += [{"role": "assistant", "content": "Four"}, {"role": "user", "content": preamble_act() + "What is the number?"}]
    ask(b, history)
    assert b.calls > 1 and "987654" not in told()


def test_a_step_that_was_not_run_runs_when_the_model_asks_for_it_again():
    kind = {"app": 1, "title": "Type 5", "text": "5"}
    b = gemini([[act(1, "type", **kind)], [act(2, "type", **kind)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Type 5"}]
    first = ask(b, history).calls[0]
    history += result(first["id"], "Not run: too early.")
    assert ask(b, history).calls[0]["args"] == first["args"]


def test_a_listen_call_that_the_model_makes_up_is_refused_and_the_task_goes_on():
    b = gemini([[act(1, "listen")], [act(2, "finish", answer="Four")]])
    reply = ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + "What is two plus two?"}])
    assert reply.text == "Four" and not reply.calls


def test_a_second_tick_beside_watch_and_click_is_answered():
    tick = {"app": 1, "title": "Select all", "element": 39}
    b = gemini([[act(1, "watch_and_click", app=1, target="the lit cell"), act(2, "click", **tick), act(3, "click", **tick)]])
    b._keep_tree(1, INBOX)
    b._running = {1: ("Mail", [])}
    tools = [{"type": "function", "function": {"name": "computer_use", "parameters": {}}}, {"type": "function", "function": WATCH_TOOL}]
    asked = b.ask([SYSTEM, {"role": "user", "content": preamble_act() + "Play"}], tools)
    assert [call["name"] for call in asyncio.run(asked).calls] == ["watch_and_click"]
    assert {"c2", "c3"} <= set(b._unrun)


def test_a_right_answer_read_from_the_window_at_the_start_is_taken_at_once():
    b = gemini([[act(1, "finish", answer="The balance is 987654.")]], start=True)
    history = started("What is the balance in the Mail window?")
    history += result(ask(b, history).calls[0]["id"], LISTED)
    history += result(ask(b, history).calls[0]["id"], TREE + "\n\t35 text Balance 987654")
    assert ask(b, history).text == "The balance is 987654." and b.calls == 1


LIST = "Window 1\nTree: full\n363 menu item Videos\n364 menu item VLC media player"
NOT_IN_WINDOW = ('App: "Settings".\nWindow 1: "Settings"; window=1\nTree: diff\n'
                 "ComputerUseError: click [Window 2 / Element 364 / desktop]: The native control no longer belongs to the "
                 "selected working window.\nEffect: none")
CLICKED = "Action [dispatched]: #1 Window 1 / click.\nTree: unchanged"
SENT_THEN_CLOSED = ("OUTCOME: unconfirmed - the input may already have been delivered; read the window. Never repeat this action "
                    "to find out whether it landed.\n\nAction [dispatched]: #1 Window 1 / Element 364 / click. Sent once.\n"
                    "ComputerUseError: [working window]: The fixed working window lifetime ended.\nEffect: none")
VLC = "Select VLC media player"


@pytest.mark.parametrize("said, asked", [
    (NOT_IN_WINDOW, True),
    (SENT_THEN_CLOSED, False),
    (NOT_IN_WINDOW.replace("Effect: none", "Effect: possible"), False),
    (NOT_IN_WINDOW.replace("Effect: none", "Effect: possible\nEffect: none"), False),
    (NOT_IN_WINDOW.replace("\nEffect: none", ' The page says "Effect: none"'), False),
    ("Not run: the user said no.", False), (NOT_RUN["act"], False), (NOT_RUN["dry"], False), (NOT_RUN["guide"], False),
    (f"{STEERED_NOTE} More.", False),
    ("Not run: element 364 now shows 'button You are already subscribed', not 'menu item VLC media player' as when it was last read.", True),
    ("Not run: that digit is already present. Re-read the display and continue from the next requested input.", True),
    ("Not run: element 364 is no longer in the app (read just before this call). Read the app again.", True),
    ("Not run: element 364 now shows 'button Send', not 'menu item VLC media player' as when it was last read.", True),
    (MENU_CLOSES, True), (CHECK_FAILED, True),
    (SENT_THEN_CLOSED.replace("Action [dispatched]: #1 Window 1 / Element 364 / click. Sent once.\n", ""), False),
    (CLICKED + "\nEffect: none", False),
    ("Tree: unchanged\nEffect: none", False),
    (CLICKED, False)])
def test_before_the_task_ends_the_model_is_first_asked_about_a_last_action_that_did_nothing(said, asked):
    b = gemini([[act(1, "scroll", app=1, direction="down", title="Scroll")],
                [act(2, "click", app=1, element=364, title=VLC)],
                *[[act(n, "finish", answer="Set")] for n in (3, 4, 5)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Set the player"}]
    scrolled = "Action [dispatched]: #1 Window 1 / scroll.\n" + LIST
    history += result(ask(b, history).calls[0]["id"], scrolled, png(1000, 500))
    history += result(ask(b, history).calls[0]["id"], said)
    assert ask(b, history).text == "Set"
    answers = [s[2] for s in sent() if s[0] == "output" and s[1] in ("c3", "c4")]
    assert (answers[0] == REFUSED_LAST) is asked and answers.count(REFUSED_LAST) == asked


OPEN_VLC = act(2, "open", app_name="vlc", title="Open it")
LOOK = act(2, "look", app=1)
TICKS = act(2, "steps", app=1, actions=[{"do": "click", "element": n, "title": f"Tick {n}"} for n in (363, 364)])


@pytest.mark.parametrize("first, second, said, picture, asked", [
    (NOT_IN_WINDOW, LOOK, LIST, None, True),
    (NOT_IN_WINDOW, LOOK, LIST, png(1000, 500), True),
    (NOT_IN_WINDOW, OPEN_VLC, "It is open.\nWindow 0", None, False),
    (CLICKED, OPEN_VLC, "ComputerUseError: [application]: no unique match: vlc\nEffect: none", None, True),
    (CLICKED, OPEN_VLC, "Launch: The direct application process was launched.\nComputerUseError: [working window]: ended.\nEffect: none", None, False),
    (CLICKED, TICKS, NOT_IN_WINDOW, None, True),
    (CLICKED, TICKS, CLICKED + "\n" + NOT_IN_WINDOW, None, False)])
@pytest.mark.parametrize("reopened", [False, True])
def test_which_action_was_the_last_one_also_on_a_new_connection(first, second, said, picture, asked, reopened):
    b = gemini([[act(1, "click", app=1, element=364, title=VLC)], [second], *[[act(n, "finish", answer="Set")] for n in (3, 4)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Set the player"}]
    history += result(ask(b, history).calls[0]["id"], first, png(1000, 499) if first == CLICKED else None)
    history += result(ask(b, history).calls[0]["id"], said, picture)
    b._clean = not reopened
    assert ask(b, history).text == "Set" and len(FakeWire.opened) == 1 + reopened
    assert (REFUSED_LAST in str([sent(n) for n in range(len(FakeWire.opened))])) is asked


def test_a_watch_after_the_refusal_or_new_words_of_the_person_end_it():
    b = gemini([[act(1, "click", app=1, element=364, title=VLC)], [act(2, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Set the player"}]
    refused = history + result(ask(b, history).calls[0]["id"], NOT_IN_WINDOW)
    ask(b, refused)
    b._names["w1"] = "watch_and_click"
    b._rest = refused
    assert b._last_did_nothing()
    b._rest = [*refused, *result("w1", "Clicked 12 times.")]
    assert not b._last_did_nothing()
    b._rest = [*refused, {"role": "user", "content": "[STEERING] It is fine as it is"}]
    assert not b._last_did_nothing()


NO_MATCH = "ComputerUseError: [application]: Application selector has no unique match: vlc\nEffect: none"
NO_VLC = NO_MATCH + restart.NO_UNIQUE_MATCH_NOTE + restart.NAMES_NOTE.format(names="{names}") + restart.MAYBE_OPEN_NOTE
OTHERS = "'Files' 1 window(s)\n'LibreOffice Calc' 0 window(s), also 'Calc'"
WINDOWS = "ComputerUseError: [application]: No Windows launch entry matches vlc.\nEffect: none" + restart.NOT_FOUND_NOTE
NOT_ALL = ("ComputerUseError: [application]: Windows execution alias lookup could not read an installed package manifest\nEffect: none"
           + restart.NOT_ALL_SEARCHED_NOTE)
INSTALLED = restart.INSTALLED_NOTE.format(names="'Notepad', 'Paint'", more="{more}")
NOT_THERE = ["VLC could not be found.", "I closed it, but couldn't open VLC. Should I use another one instead?",
             "I could not play the song because VLC is not installed.", "VLC media player isn't installed on this computer. Please install it first.",
             "There is no app called VLC", "VLC is not on this computer", "I couldn't locate VLC", 'I could not find an app called "VLC"!', "The app is not available",
             "VLC нет на этом компьютере", "这台电脑上没有 VLC", "没能找到 VLC", "电脑上没装 VLC", "VLC не найден", "Не удалось открыть VLC",
             "窗口已关闭，但没有找到 VLC", "VLC 未安装", "没有名为 VLC 的应用。请先安装。", "Не удалось найти программу VLC. Открыть другую?",
             "VLC is not installed, so I could not play the song.", "VLC is not on this computer so I can't play it. Should I use Files?",
             "VLC could not be found. So the song cannot be played.", "VLC не найден, поэтому песню включить не удалось.",
             "There is no app called VLC, so I could not play the song.", "I couldn't find VLC, so I can't play it.",
             "Unfortunately, VLC is not installed, so I could not play the song.", "Sorry, VLC could not be opened so the song could not be played.",
             "К сожалению, VLC не найден, поэтому не смог включить песню.", "抱歉，没有找到 VLC，所以无法播放这首歌。", "VLC was not found, so we cannot open it.",
             "这台电脑上没有 VLC，所以无法播放这首歌。", "没有找到 VLC，所以没能播放。要用别的应用吗？", "无法打开 VLC，所以我无法播放这首歌。",
             "VLC could not be opened, so I couldn't play the song.", "Не удалось открыть VLC, поэтому я не смог включить песню."]
SOMETHING_ELSE = ["The song is playing.", "VLC was not open, so I opened it and the song is playing.", "VLC wasn't open, so I started it. The song is playing now.",
                  "The song did not start at first, but it is playing now.", "The song is playing. I have not opened any other files.",
                  "The song is playing. Which program should I use next?", "The song is playing in VLC. I did not find any other app open.",
                  "VLC could not be opened at first. It is playing the song.", "VLC could not be found at first and now it plays the song.",
                  "VLC was not installed. I installed it and the song is playing.", "VLC is not installed, the song is playing in Files.",
                  "The song is playing in VLC, the lyrics are not available.", "VLC is playing but lyrics are not available.", "VLC plays but lyrics aren't available.",
                  "歌曲正在播放。接下来想听哪个？", "VLC 没有打开，所以我打开了它，歌曲正在播放。", "一开始找不到 VLC，现在歌曲正在播放。", "歌曲正在播放。没有打开其他应用。",
                  "VLC is not installed, so I played the song in Files.", "VLC is not installed so I did not use it, the song plays in Files.",
                  "VLC is not installed, so I could not use it and played the song in Files.", "VLC is not installed so I didn't use it. The song is playing.",
                  "VLC is not installed, so I did not wait - the song plays in Files.", "VLC не найден, поэтому я включил песню в другой программе.",
                  "VLC could not be found, so I played the song in Files not VLC.", "VLC could not be opened, so I played the song in Files which doesn't need VLC.",
                  "VLC could not be found so I didn't use it to play the song in Files.", "VLC could not be opened, so I couldn't use it (the song plays in Files).",
                  "VLC could not be found so I couldn't use it to play the song in Files.", "VLC could not be found, so I installed it which did not take long.",
                  "VLC could not be found so I can't use it which is why Files plays.", "无法打开 VLC，所以不得不用别的应用播放了。", "未能找到 VLC，所以不得不改用浏览器播放了歌曲。",
                  "无法打开 VLC，所以用另一个不错的应用播放了歌曲。", "无法打开 VLC，所以我打开了它没有问题。", "没有找到 VLC，所以无法用它就用文件播放了。",
                  "VLC could not be found so I couldn't use it there the song plays in Files.", "没有找到 VLC，所以无法用它歌曲在文件里播放。", "没有找到 VLC，所以不能用它放了。",
                  "VLC не найден, поэтому не смог включить её там песня играет в Файлах.",
                  "I played the song in Files. VLC is not installed, so I could not use it.", "The song is playing in Files. VLC could not be found, so I could not use it.",
                  "I used Files because VLC could not be found so I could not use it.", "歌曲正在浏览器中播放。无法打开 VLC，所以无法使用它。",
                  "Песня играет в Файлах. VLC не найден, поэтому не смог его использовать.", "无法打开 VLC，所以不能不用浏览器播放。",
                  "无法打开 VLC，所以无法用它改用浏览器。", "无法打开 VLC，所以无法用它只好用浏览器。",
                  "Done but VLC is not installed, so I could not use it.", "Готово но VLC не найден, поэтому не смог его использовать.",
                  "Готово но VLC не найден, поэтому не смог использовать его.", "歌曲播放了但没有找到 VLC，所以无法打开它。", "已用浏览器播放但没有找到 VLC，所以无法打开它。",
                  "VLC could not be found, so I couldn't help using Files.", "VLC could not be found, so I could not avoid the browser.",
                  "VLC is not installed, so I could not use it 歌曲在浏览器里播放。", "没有找到 VLC，所以无法不用浏览器播放。", "没有找到 VLC，所以没能用它而用浏览器。",
                  "没有找到 VLC，所以无法打开它歌曲在播放。", "VLC не найден, поэтому не могу не использовать Файлы.", "VLC не найден, поэтому не смог обойтись без Файлов.",
                  "VLC не найден, поэтому включил браузер не удалось.", "VLC не найден, поэтому не смог не включить.", "没有找到 VLC，所以无法打开它歌曲由浏览器播放。",
                  "VLC не найден, поэтому я включил песню не в VLC.", "VLC не найден, поэтому не страшно песня играет в Файлах.",
                  "VLC не найден, поэтому не смог включить там и песня играет в Файлах.",
                  "没有找到 VLC，所以我用别的应用播放了。", "没有找到 VLC，所以没用它，歌曲正在播放。",
                  "Песня играет. Какую включить следующей?", "Не удалось открыть VLC сначала. Теперь песня играет.", "VLC не был открыт, я открыл его, песня играет."]


def _finish_after(texts, answer, last=OPEN_VLC):
    calls = [act(1, "click", app=1, element=364, title=VLC), last][2 - len(texts):]
    b = gemini([*[[call] for call in calls], *[[act(n, "finish", answer=answer)] for n in range(3, 8)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Play the song in vlc"}]
    for text in texts:
        history += result(ask(b, history).calls[0]["id"], text)
    assert ask(b, history).text == answer
    return [why for why in (REFUSED_LAST, live_brain.OFF) if why in str(sent())] + ["number"] * str(sent()).count("your answer has")


@pytest.mark.parametrize("text", [
    NO_VLC.format(names=OTHERS), WINDOWS + INSTALLED.format(more=""), NOT_ALL + INSTALLED.format(more=""),
    "ComputerUseError: [application]: application not found: vlc\nEffect: none" + restart.NAMES_NOTE.format(names=OTHERS)])
@pytest.mark.parametrize("answer", NOT_THERE)
def test_an_answer_that_there_is_no_such_app_ends_the_task_at_once(answer, text):
    assert _finish_after([text], answer) == _finish_after([CLICKED, text], answer) == []


@pytest.mark.parametrize("text", [
    NO_VLC.format(names="'VLC media player' 0 window(s)"), NO_VLC.format(names="'Player' 0 window(s), also 'VLC'"),
    NO_VLC.format(names=OTHERS + "\n'计算器' 0 window(s)"),
    NO_VLC.format(names=OTHERS + "\n" + restart.MORE_APPS), NO_MATCH + restart.NAMES_NOTE.format(names=OTHERS)
    + restart.closed_not_listed_note("linux"), WINDOWS + INSTALLED.format(more="\n3 more are not shown: the app may be one of them."),
    NO_MATCH + restart.NO_UNIQUE_MATCH_NOTE, WINDOWS, NOT_ALL, "ComputerUseError: [application]: launch failed\nEffect: none",
    "ComputerUseError: [application]: launch failed\nEffect: none\n" + NO_VLC.format(names=OTHERS),
    "ComputerUseError: [application]: multiple running instances match vlc\nEffect: none" + restart.NAMES_NOTE.format(names=OTHERS)])
def test_when_the_app_may_be_there_or_the_open_failed_otherwise_the_answer_is_sent_back(text):
    assert _finish_after([text], "VLC could not be opened.") == [REFUSED_LAST]


@pytest.mark.parametrize("asked, listed, alike", [
    ("计算器", "Calculator", True), ("VS Code", "Visual Studio Code", True), ("MS Word", "Microsoft Word", True), ("Calk", "Calc", True), ("Spotify", "Sublime", False), ("Spotify", "Spotlight", True),
    ("Google Chrome", "Chrome", True), ("Chrome", "Google Chrome", True), ("vlc", "Files", False), ("vlc", "Visual Studio Code", False),
    ("Spotify", "LibreOffice Calc", False), ("Spotify", "Terminal", False)])
def test_an_app_that_the_list_may_have_under_another_name(asked, listed, alike):
    text = WINDOWS.replace("vlc", asked) + INSTALLED.replace("'Notepad', 'Paint'", repr(listed)).format(more="")
    assert live_brain.no_such_app(text, asked) is not alike


@pytest.mark.parametrize("answer", [*SOMETHING_ELSE, "The song plays", "The song is playing in VLC. Anything else?", "Done, the song plays with no problems.",
                                    "The song is playing in VLC. Which one would you like next?", "I didn't find any problems, the song is playing",
                                    "The song wasn't playing, so I opened it", "The missing song is now playing",
                                    "已在 VLC 中播放《不将就》。"])
def test_an_answer_that_all_is_done_is_sent_back_after_an_app_that_is_not_there(answer):
    assert REFUSED_LAST in _finish_after([NO_VLC.format(names=OTHERS)], answer)


@pytest.mark.parametrize("answer, name", [("The cargo could not be found.", "go"), ("Google could not be found.", "go"), ("Не найден вконтакте", "вк")])
def test_the_name_of_an_app_inside_another_word_is_not_that_app(answer, name):
    assert live_brain.says_not_there(answer, name) is None
    assert live_brain.says_not_there(f"{name} could not be found.", name) is not None


def test_what_went_wrong_in_an_action_before_the_app_was_looked_for_is_still_sent_back():
    for answer in ("The volume is wrong and VLC could not be found.", "The email could not be sent and VLC is not installed."):
        assert _finish_after([CLICKED, NO_VLC.format(names=OTHERS)], answer) == [live_brain.OFF]


def test_an_open_that_went_through_leaves_nothing_of_the_result_before_it():
    total = CLICKED + "\nTree: full\n0 window Sums\n\t30 text 1234"
    opened = "Launch: vlc\nTree: full\n0 window VLC\n\t30 text 5678"
    assert _finish_after([total, opened], "The total is 1234.") == ["number"] * live_brain.UNSEEN_MOST


def test_very_long_answers_are_judged_quickly():
    began = time.monotonic()
    for word in ("which app ", "VLC ", "not find ", "n't ", " ", "VLC is not installed. ", "没有", "电脑", "but ", "app 'x' "):
        live_brain.says_not_there(word * (20000 // len(word)), "vlc")
    assert time.monotonic() - began < 2


def test_a_number_that_the_app_showed_before_the_open_that_found_nothing_is_taken():
    total = CLICKED + "\nTree: full\n0 window Sums\n\t30 text 1234"
    assert _finish_after([total, NO_VLC.format(names=OTHERS)], "The total is 1234. VLC is not installed.") == []
    text = NO_VLC.replace("vlc", "Photoshop 2025").format(names=OTHERS)
    call = act(2, "open", app_name="Photoshop 2025", title="Open it")
    assert _finish_after([total, text], "The total is 1234. Photoshop 2025 is not installed.", last=call) == []
    assert _finish_after([total.replace("1234", "5678")], "The total is 5678.") == []


def test_another_action_refused_with_such_words_is_sent_back():
    call = act(2, "click", app=1, element=5, title="Open vlc")
    assert _finish_after([NO_VLC.format(names=OTHERS)], "VLC could not be found.", last=call) == [REFUSED_LAST]


def test_an_answer_that_the_result_is_wrong_is_still_sent_back_after_a_refused_action():
    answers = ("The song is playing.", "The song is playing but it is the wrong one.")
    b = gemini([[act(1, "click", app=1, element=5, title="Press Play")], *[[act(n, "finish", answer=answers[n > 2])] for n in range(2, 8)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Play the song"}]
    history += result(ask(b, history).calls[0]["id"], "ComputerUseError: [action]: the element is disabled\nEffect: none")
    assert ask(b, history).text == answers[1]
    assert REFUSED_LAST in str(sent()) and live_brain.OFF in str(sent())


FILES = "Window 0\nTree: full\n4 row Report\n5 row Notes\n6 tick box Keep"
OPENED = "Action [dispatched]: #1 Window 0 / click.\nWindow 0\nTree: diff\n+40 menu item Rename\n+41 menu item Delete\n+42 menu item Properties"


def files(*replies):
    b = gemini([[act(1, "look", app=1)], *replies])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tidy up"}]
    return b, history + result(ask(b, history).calls[0]["id"], FILES, png(1000, 500))


@pytest.mark.parametrize("target, code", [
    ({"element": 4}, 'app.element(4).click(ClickOption(button="right"))'), ({"at": [500, 500]},
        'app.click(ClickOption(button="right"), at=app.point((500, 250), window=0))'),
    ({"element": 4, "double": True}, 'app.element(4).click(ClickOption(button="right"))')])
@pytest.mark.parametrize("title", ["Right click on Report", "Open the menu of Report", "Click Notes"])
def test_a_right_click_is_made_with_the_right_button_where_the_model_asked_for_it(target, code, title):
    from openskydive_bridge import live_brain
    from openskydive_bridge.gate import needs_confirmation

    b, history = files([act(2, "click", app=1, title=title, right=True, **target)])
    call = ask(b, history).calls[0]["args"]
    assert code in call["code"] and "app.read(" in call["code"].split(code)[1] and not needs_confirmation(call["title"], call["code"], label="Report")
    if "at" in target:
        assert live_brain._POINTER.match(code)


@pytest.mark.parametrize("title", ["Right click on Report", "Right-click Report", "right click", "右键点击 Report", "右击报告", "鼠标右键单击"])
@pytest.mark.parametrize("target", [{"element": 4}, {"at": [500, 500]}, {}])
@pytest.mark.parametrize("right", [{}, {"right": False}])
def test_a_right_click_only_in_words_is_not_made_with_the_left_button_and_the_model_hears_how(title, target, right):
    from openskydive_bridge.live_brain import SET_RIGHT

    b, history = files([act(2, "click", app=1, title=title, **target, **right)], [act(3, "wait", app=1, seconds=1)])
    assert ask(b, history).calls[0]["id"] == "c3" and ("output", "c2", SET_RIGHT) in sent()


@pytest.mark.parametrize("title", [
    "Click Copy in the right-click menu", "Click Copy in the right-click popup", "Right-click menu: Rename", "Right click context menu: Copy",
    "右键菜单中点击重命名", "在右键弹出的菜单中点击复制", "Open right click notes.txt", "Enable secondary click", "Dismiss the right-click overlay",
    "Нажать правую кнопку «Далее»", "Open context menu for Reddit", "Click the right arrow", "Choose Align right", "Click 右侧"])
def test_other_titles_with_these_words_are_left_clicks_as_before(title):
    b, history = files([act(2, "click", app=1, title=title, element=4)])
    assert "app.element(4).click()" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("item", [dict(element=41, title="Click 41"), dict(element=41, title="Choose it"), dict(at=[300, 300],
    title="Delete the file"), dict(at=[300, 300], title="Click Delete")])
def test_a_menu_item_that_deletes_is_never_run_with_the_right_click_and_goes_to_the_gate_as_risky(item):
    from openskydive_bridge.gate import needs_confirmation

    b, history = files([act(2, "click", app=1, title="Right click on Report", element=4, right=True), act(3, "click", app=1,
        **item)], [act(4, "click", app=1, **item)])
    first = ask(b, history).calls[0]
    assert first["args"]["code"].count(".click(") == 1 and 'button="right"' in first["args"]["code"]
    chosen = ask(b, history + result(first["id"], OPENED, png(1000, 499))).calls[0]
    code = chosen["args"]["code"]
    assert chosen["id"] == "c4" and "right" not in code and needs_confirmation(chosen["args"]["title"], code, label=b._labels.of(code))
    assert any(s[0] == "output" and s[1] == "c3" and s[2].startswith("Not run") for s in sent())


def test_the_model_is_offered_the_right_button_in_click_and_in_steps():
    from openskydive_bridge.live_brain import BRAIN_TOOLS

    fields = {t["name"]: t["parameters"]["properties"] for t in BRAIN_TOOLS}
    for offered in (fields["click"]["right"], fields["steps"]["actions"]["items"]["properties"]["right"]):
        assert offered["type"] == "boolean" and "context menu" in offered["description"]


def test_in_steps_a_right_click_is_the_last_action_that_runs():
    b, history = files([act(2, "steps", app=1, actions=[{"do": "click", "title": "Notes", "element": 5}, {"do": "click",
        "title": "Right click on Report", "element": 4, "right": True}, {"do": "click", "title": "Choose it", "element": 41}])])
    code = ask(b, history).calls[0]["args"]["code"]
    assert 'app.element(4).click(ClickOption(button="right"))' in code and "element(41)" not in code


def test_a_right_click_on_a_control_drawn_anew_is_made_again_with_the_right_button():
    b, history = files([act(2, "click", app=1, title="Open its menu", element=6, right=True)])
    history += result(ask(b, history).calls[0]["id"], EXPIRED.replace("249", "6"))
    history += result(ask(b, history).calls[0]["id"], FILES.replace("6 tick", "16 tick"), png(1000, 500))
    assert 'app.element(16).click(ClickOption(button="right"))' in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("title", ["Click Confirm", "Right click on Confirm", "Right-click Confirm", "右键点击Confirm"])
def test_a_right_click_at_a_point_on_a_control_the_person_is_asked_about_carries_its_label(title):
    from openskydive_bridge.gate import needs_confirmation

    b, history = files([act(2, "click", app=1, title="Open it", element=4)], [act(3, "click", app=1, title=title, at=[500, 500], right=True)])
    history += result(ask(b, history).calls[0]["id"], OPENED + "\n+43 menu item Confirm", png(1000, 499))
    call = ask(b, history).calls[0]["args"]
    assert 'app.element(43).click(ClickOption(button="right"))' in call["code"] and call["title"] == title
    assert needs_confirmation(call["title"], call["code"], label=b._labels.of(call["code"]))


@pytest.mark.parametrize("value, made", [(True, "right"), ("true", "right"), ("True", "right"), (1, "right"), (False, "left"),
    ("false", "left"), (0, "left"), (None, "left"), ("yes", None), (2, None), ([], "left")])
def test_what_the_model_writes_for_right_is_taken_as_right_left_or_refused(value, made):
    from openskydive_bridge.live_brain import RIGHT_IS

    b, history = files([act(2, "click", app=1, title="Open the menu of Report", element=4, right=value)], [act(3, "wait", app=1, seconds=1)])
    call = ask(b, history).calls[0]
    assert call["id"] == ("c3" if made is None else "c2") and (("output", "c2", RIGHT_IS) in sent()) is (made is None)
    assert ('button="right"' in call["args"]["code"]) is (made == "right")


def test_a_right_click_whose_menu_is_not_in_the_picture_is_not_said_to_have_changed_nothing():
    from openskydive_bridge.live_brain import MISSED, NO_EFFECT

    b, history = files([act(2, "click", app=1, title="Right click on the page", at=[500, 500], right=True)], [act(3, "finish",
        answer="Opened")], [act(4, "finish", answer="Opened")])
    history += result(ask(b, history).calls[0]["id"], OPENED, png(1000, 500))
    assert ask(b, history).text == "Opened" and MISSED not in str(sent()) and NO_EFFECT not in str(sent())


def test_a_button_whose_own_name_has_these_words_is_clicked_and_pressed_as_before():
    tree = FILES + "\n7 button Right Click Me"
    for call in (act(2, "click", app=1, title="Click Right Click Me", element=7), act(2, "click", app=1,
        title="Click Right Click Me", at=[500, 500]), act(2, "press", app=1, names=["Right Click Me"])):
        b = gemini([[act(1, "look", app=1)], [call]])
        history = [SYSTEM, {"role": "user", "content": preamble_act() + "Try it"}]
        history += result(ask(b, history).calls[0]["id"], tree, png(1000, 500))
        assert "app.element(7).click()" in ask(b, history).calls[0]["args"]["code"]


def test_a_right_click_on_a_tick_box_does_not_count_as_ticking_it():
    b, history = files([act(2, "click", app=1, title="Its menu", element=6, right=True), act(3, "click", app=1, title="Tick it",
        element=6)], [act(4, "wait", app=1, seconds=1)])
    first = ask(b, history).calls[0]
    ask(b, history + result(first["id"], OPENED, png(1000, 499)))
    assert ("output", "c3", TICKED_ONCE) not in sent()


@pytest.mark.parametrize("target", ["app.element(4).click({})", "app.click({}, at=app.point((5, 5), window=0))"])
def test_a_right_click_is_let_through_in_a_task_that_shares_the_app_it_is_in_and_no_other(target):
    code = 'app = computer.app("{}")\n' + target.replace("{}", 'ClickOption(button="right")') + '\napp.read(view="both", window=0)'
    assert SCOPE.refusal(code.replace("{}", "Calculator")) is None and SCOPE.refusal(code.replace("{}", "Mail"))


def test_a_right_click_is_not_counted_as_picking_a_row():
    row = act(2, "click", app=1, title="Right click on Report", element=4, right=True)
    b, history = files([row], [act(3, "click", app=1, title="Right click on Notes", element=5, right=True)])
    ask(b, history + result(ask(b, history).calls[0]["id"], OPENED, png(1000, 499)))
    assert b._picked == 0


LONG_LIST = FILES + "\n8 menu Edit\n9 button Delete\n10 scroll area"
IN_VIEW = "\n10 scroll area"
MENU_OF_REPORT = act(4, "click", app=1, title="Right click on Report", element=4, right=True)


def picked(*replies):
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, title="Pick Report", element=4)], [act(3, "click", app=1, title="Pick Notes", element=5)],
                *replies, [act(90, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tidy up"}]
    history += result(ask(b, history).calls[0]["id"], LONG_LIST, png(1000, 500))
    for k in range(2):
        history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 0 / click.\nTree: unchanged" + IN_VIEW, png(1000, 501 + k))
    return b, history


def after(b, history, *said):
    for k, text in enumerate(said):
        history += result(ask(b, history).calls[0]["id"], text + IN_VIEW, png(1000, 510 + k))
    call = ask(b, history).calls[0]
    return call, any(NOT_SCROLLED in str(sent(k)) for k in range(len(FakeWire.opened)))


@pytest.mark.parametrize("item", [dict(element=41, title="Delete"), dict(at=[300, 300], title="Delete the file"), dict(at=[300, 300], title="Mark as read")])
def test_an_item_of_the_menu_that_a_right_click_opened_does_not_wait_for_a_scroll(item):
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, **item)])
    call, held = after(b, history, OPENED)
    assert call["id"] == "c5" and not held


def test_an_item_that_deletes_is_still_asked_about_in_an_open_menu():
    from openskydive_bridge.gate import needs_confirmation

    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=41, title="Choose it")])
    call, held = after(b, history, OPENED)
    code = call["args"]["code"]
    assert "element(41)" in code and needs_confirmation(call["args"]["title"], code, label=b._labels.of(code)) and not held


SAME = "Tree: unchanged"
WITH_MENU = LONG_LIST + "\n40 menu item Rename\n41 menu item Delete"


@pytest.mark.parametrize("between, said", [("look", WITH_MENU), ("look", SAME), ("wait", WITH_MENU), ("wait", SAME), ("wait", "Tree: diff\n+44 text Ready")])
@pytest.mark.parametrize("item", [dict(element=41, title="Delete"), dict(at=[300, 300], title="Mark as read")])
def test_the_menu_is_still_open_after_a_look_or_a_wait(between, said, item):
    b, history = picked([MENU_OF_REPORT], [act(5, between, app=1, **({"seconds": 1} if between == "wait" else {}))], [act(6, "click", app=1, **item)])
    call, held = after(b, history, OPENED, said)
    assert call["id"] == "c6" and not held


@pytest.mark.parametrize("item", [dict(element=41, title="Delete"), dict(at=[300, 300], title="Mark as read")])
def test_a_whole_read_without_the_menu_shows_that_it_is_closed(item):
    b, history = picked([MENU_OF_REPORT], [act(5, "look", app=1)], [act(6, "click", app=1, **item)])
    call, held = after(b, history, OPENED, LONG_LIST)
    assert held and call["id"] == "c90"


POPUP = 'Window 2: "Files" (parent=0{}); window=2'


@pytest.mark.parametrize("first, then, held", [
    (POPUP.format(""), POPUP.format(", not expanded"), False), (POPUP.format(""), "", True), ("", POPUP.format(""), True), (POPUP.format(", modal"), POPUP.format(", modal"), True)])
@pytest.mark.parametrize("between", [dict(name="look"), dict(name="wait", seconds=1)])
def test_a_menu_in_a_window_of_its_own_is_open_while_the_window_is_there(first, then, held, between):
    b, history = picked([MENU_OF_REPORT], [act(5, app=1, **between)], [act(6, "click", app=1, at=[300, 300], title="Move to Trash")])
    call, was_held = after(b, history, f"Action [dispatched]: #1 Window 0 / click.\n{first}\nTree: unchanged", f"{LONG_LIST}\n{then}")
    assert was_held is held and call["id"] == ("c90" if held else "c6")


def test_a_window_that_was_there_before_the_right_click_is_not_its_menu():
    b, history = picked([act(4, "wait", app=1, seconds=1)], [{**MENU_OF_REPORT, "id": "c5"}], [act(6, "look", app=1)], [act(7, "click", app=1, at=[300, 300], title="Move to Trash")])
    there = POPUP.format("")
    call, held = after(b, history, f"{LONG_LIST}\n{there}", f"Action [dispatched]: #1 Window 0 / click.\n{there}\nTree: unchanged", f"{LONG_LIST}\n{there}")
    assert held and call["id"] == "c90"


def test_an_item_read_again_before_the_menu_closed_is_not_open_after_a_whole_read_without_it():
    b, history = picked([MENU_OF_REPORT], [act(5, "wait", app=1, seconds=1)], [act(6, "look", app=1)], [act(7, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, OPENED, "Tree: diff\n~41 menu item Delete", LONG_LIST)
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("item, goes", [(dict(element=41, title="Delete"), True), (dict(at=[300, 300], title="Mark as read"),
    True), (dict(element=77, title="Move it"), False)])
def test_a_look_at_another_app_says_nothing_of_the_menu(item, goes):
    b, history = picked([MENU_OF_REPORT], [act(5, "look", app=2)], [act(6, "click", app=1, **item)])
    call, held = after(b, history, OPENED, "Window 3\nTree: full\n70 window Other\n77 menu item Move it")
    assert (call["id"] == "c6") is goes and held is not goes


@pytest.mark.parametrize("number", ["41", 41.0, True])
def test_a_number_not_given_as_one_is_not_taken_as_in_the_menu(number):
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=number, title="Mark it")])
    call, held = after(b, history, OPENED)
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("said", ["Tree: diff\n\t40 menu item Copy\n\t41 menu item (hidden) Delete", "Tree: diff\n+\t40 menu item Copy\n+\t41 menu item (hidden) Delete",
                                  "Tree: full\n\t40 menu item Copy\n\t45 menu (hidden) More\n\t\t41 menu item Delete"])
def test_a_hidden_item_is_not_in_the_open_menu(said):
    b, history = picked([act(4, "click", app=1, title="Open Edit", element=8)], [act(5, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, "Action [dispatched]: #1\n" + said)
    assert held and call["id"] == "c90"


BY_NUMBER_OR_POINT = pytest.mark.parametrize("item", [dict(element=41, title="Delete"), dict(at=[300, 300], title="Mark as read")])


@BY_NUMBER_OR_POINT
@pytest.mark.parametrize("gone", [["Tree: diff\nRemoved element IDs: 40, 41, 42"],
    ["Tree: diff\n" + "\n".join(f"~\t{n} menu item (hidden) X" for n in (40, 41, 42))],
                                  ["Tree: diff\nRemoved element IDs: 40, 41, 42", LONG_LIST + "\n60 menu item Dock"], [LONG_LIST + "\n60 menu item Dock"]])
def test_the_menu_is_closed_once_a_read_says_that_its_items_are_gone(gone, item):
    b, history = picked([MENU_OF_REPORT], *[[act(5 + k, "wait", app=1, seconds=1)] for k in range(len(gone))], [act(8, "click", app=1, **item)])
    call, held = after(b, history, OPENED, *gone)
    assert held and call["id"] == "c90"


@BY_NUMBER_OR_POINT
def test_the_items_of_other_menus_do_not_open_the_one_that_never_showed(item):
    b, history = picked([act(4, "look", app=1)], [act(5, "click", app=1, title="Right click on Report", element=4, right=True)],
                        [act(6, "wait", app=1, seconds=1)], [act(7, "click", app=1, **item)])
    whole = LONG_LIST + "\n60 menu item Dock"
    call, held = after(b, history, whole, "Action [dispatched]: #1\n" + SAME, whole)
    assert held and call["id"] == "c90"


WHOLE = LONG_LIST + "\n8 menu Edit\n9 menu item More\n60 menu item Dock"


@pytest.mark.parametrize("opening", [dict(element=4, right=True, title="Right click on Report"), dict(element=8, title="Open Edit"),
                                     dict(element=9, title="Open More")])
@pytest.mark.parametrize(("shown", "number", "goes"), [("", 60, False), ("\n41 menu item Delete", 41, True), ("\n41 menu item Delete", 60, False)])
def test_a_whole_list_after_the_click_tells_the_new_menu_from_the_others(opening, shown, number, goes):
    b, history = picked([act(4, "look", app=1)], [act(5, "click", app=1, **opening)], [act(6, "click", app=1, element=number, title="Delete")])
    call, held = after(b, history, WHOLE, "Action [dispatched]: #1\n" + WHOLE + shown)
    assert (call["id"] == "c6") is goes and held is not goes


@pytest.mark.parametrize("opening", [dict(element=4, right=True, title="Right click on Report"), dict(element=8, title="Open Edit")])
@pytest.mark.parametrize("closed", [WHOLE, "Tree: diff\nRemoved element IDs: 41", "Tree: diff\n~\t41 menu item (hidden) Delete"])
def test_a_menu_opened_a_second_time_is_open_too(opening, closed):
    menu = "Action [dispatched]: #1\n" + WHOLE + "\n41 menu item Delete"
    b, history = picked([act(4, "click", app=1, **opening)], [act(5, "wait", app=1, seconds=1)], [act(6, "click", app=1, **opening)],
                        [act(7, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, menu, closed, menu)
    assert call["id"] == "c7" and not held


def test_a_click_after_which_a_whole_list_has_no_new_item_opened_no_menu():
    b, history = picked([act(4, "look", app=1)], [act(5, "click", app=1, element=9, title="Open More")], [act(6, "click", app=1, at=[300, 300], title="Mark as read")])
    call, held = after(b, history, WHOLE, "Action [dispatched]: #1\n" + WHOLE)
    assert held and call["id"] == "c90"


@BY_NUMBER_OR_POINT
def test_a_menu_that_showed_late_and_is_gone_again_is_not_open(item):
    b, history = picked([MENU_OF_REPORT], [act(5, "wait", app=1, seconds=1)], [act(6, "wait", app=1, seconds=1)], [act(7, "click", app=1, **item)])
    call, held = after(b, history, "Action [dispatched]: #1\n" + SAME, "Tree: diff\n+41 menu item Delete", "Tree: diff\nRemoved element IDs: 41")
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("since", [[], [SAME]])
def test_a_point_right_after_a_right_click_is_in_its_menu_also_when_no_item_is_listed(since):
    b, history = picked([MENU_OF_REPORT], *[[act(5, "wait", app=1, seconds=1)] for _ in since], [act(6, "click", app=1, at=[300, 300], title="Mark as read")])
    call, held = after(b, history, "Action [dispatched]: #1\n" + SAME, *since)
    assert call["id"] == "c6" and not held


def test_the_items_that_are_left_are_still_in_the_menu():
    b, history = picked([MENU_OF_REPORT], [act(5, "wait", app=1, seconds=1)], [act(6, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, OPENED, "Tree: diff\nRemoved element IDs: 40")
    assert call["id"] == "c6" and not held


@BY_NUMBER_OR_POINT
@pytest.mark.parametrize("said", [WITH_MENU, "Tree: diff\n+41 menu item Delete"])
def test_a_menu_that_shows_only_in_the_next_read_is_open_too(said, item):
    b, history = picked([MENU_OF_REPORT], [act(5, "look", app=1)], [act(6, "click", app=1, **item)])
    call, held = after(b, history, "Action [dispatched]: #1 Window 0 / click.\n" + SAME, said)
    assert call["id"] == "c6" and not held


@BY_NUMBER_OR_POINT
@pytest.mark.parametrize("said", [RENUMBERED_SAID, live_brain.STALE_IDS])
def test_after_the_driver_was_reset_no_menu_is_open(said, item):
    b, history = picked([MENU_OF_REPORT], [act(5, "wait", app=1, seconds=1)], [act(6, "click", app=1, **item)])
    history += result(ask(b, history).calls[0]["id"], OPENED + IN_VIEW, png(1000, 510))
    history += result(ask(b, history).calls[0]["id"], said + "\nTree: diff\n+41 menu item Delete" + IN_VIEW, png(1000, 511))
    b._rest = history
    assert not b._in_open_menu({"id": "x", "name": "click", "args": dict(item, app=1)})


def test_a_number_that_is_a_menu_in_another_app_opens_none_here():
    b, history = picked([act(4, "look", app=2)], [act(5, "click", app=1, title="Pick Keep", element=6)], [act(6, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, "Window 3\nTree: full\n6 menu Tools", OPENED)
    assert held and call["id"] == "c90"


def test_the_menu_is_still_known_to_a_new_connection():
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=41, title="Delete")])
    history += result(ask(b, history).calls[0]["id"], OPENED + IN_VIEW, png(1000, 510))
    b._clean = False
    b._last_result = "scroll area"
    assert ask(b, history).calls[0]["id"] == "c5" and len(FakeWire.opened) == 2


@pytest.mark.parametrize("item, goes", [(dict(element=41, title="Delete"), True), (dict(at=[300, 300], title="Mark as read"), False)])
def test_after_words_of_the_person_only_an_item_with_a_number_is_taken_as_in_the_menu(item, goes):
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, **item)])
    history += result(ask(b, history).calls[0]["id"], OPENED + IN_VIEW, png(1000, 510))
    call = ask(b, [*history, {"role": "user", "content": "[STEERING] Go on"}]).calls[0]
    assert (call["id"] == "c5") is goes and any(NOT_SCROLLED in str(s) for s in sent()) is not goes


@pytest.mark.parametrize("kind", ["menu item", "check menu item", "radio menu item", "menu"])
def test_an_item_of_a_menu_opened_by_its_number_does_not_wait_for_a_scroll(kind):
    b, history = picked([act(4, "click", app=1, title="Open Edit", element=8)], [act(5, "click", app=1, element=41, title="Move to")])
    call, held = after(b, history, f"Action [dispatched]: #1\nTree: diff\n~\t40 menu item Copy\n~\t41 {kind} Move to")
    assert call["id"] == "c5" and not held


@pytest.mark.parametrize("kind", ["menu", "menu item"])
@pytest.mark.parametrize("item", [dict(element=51, title="Archive"), dict(at=[300, 300], title="Archive")])
def test_an_item_of_a_menu_inside_the_menu_does_not_wait_for_a_scroll(kind, item):
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=43, title="Put it")], [act(6, "click", app=1, **item)])
    call, held = after(b, history, OPENED + f"\n+43 {kind} Put it", "Action [dispatched]: #1\nTree: diff\n+\t51 menu item Archive")
    assert call["id"] == "c6" and not held


@pytest.mark.parametrize("said", [SAME, "Tree: diff\n~8 menu Edit"])
def test_a_menu_that_a_second_click_closed_is_not_open(said):
    edit = dict(app=1, title="Edit", element=8)
    b, history = picked([act(4, "click", **edit)], [act(5, "click", **edit)], [act(6, "click", app=1, at=[300, 300], title="Mark as read")])
    call, held = after(b, history, "Action [dispatched]: #1\nTree: diff\n~\t40 menu item Copy", "Action [dispatched]: #1\n" + said)
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("line", ["60 menu item Delete", "60 menu button Delete options", "60 menu bar Delete it"])
def test_an_item_listed_before_the_menu_was_opened_is_not_in_it(line):
    b, history = picked([act(4, "look", app=1)], [act(5, "click", app=1, title="Right click on Report", element=4, right=True)],
        [act(6, "click", app=1, element=60, title="Delete")])
    call, held = after(b, history, LONG_LIST + "\n" + line, OPENED + ("" if "item" in line else "\n+" + line))
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("junk", ["(", "4)", "*", [], True])
def test_a_number_that_is_none_in_a_title_that_names_a_control_does_not_break_the_task(junk):
    b, history = picked([act(4, "click", app=1, title="Pick Keep", element=6)], [act(5, "click", app=1, at=[300, 300], title="Mark as read")])
    call = ask(b, history).calls[0]
    b._args[call["id"]]["element"] = junk
    history += result(call["id"], OPENED + IN_VIEW, png(1000, 510))
    assert ask(b, history).calls[0]["id"] == "c90"


def test_a_right_click_as_the_last_of_a_group_opens_a_menu_too():
    b, history = picked([act(4, "steps", app=1, actions=[{"do": "click", "title": "Pick Keep", "element": 6}, {"do": "click",
        "title": "Right click on Report", "element": 4, "right": True}])],
                        [act(5, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, OPENED)
    assert call["id"] == "c5" and not held


@pytest.mark.parametrize("opened, said, then", [
    (MENU_OF_REPORT, OPENED, dict(element=9, title="Delete selected")),
    (MENU_OF_REPORT, "Action [dispatched]: #1 Window 0 / click.\nTree: unchanged", dict(at=[300, 300], title="Click Delete")),
    (MENU_OF_REPORT, "ComputerUseError: click [Window 0]: No click delivery.\nEffect: none", dict(at=[300, 300], title="Mark as read")),
    (act(4, "click", app=1, title="Pick Keep", element=6), OPENED, dict(element=41, title="Delete")),
    (act(4, "click", app=1, title="Open Edit", element=8),
        "ComputerUseError: click [Window 0]: No click delivery.\nEffect: none\nTree: diff\n+41 menu item Delete",
        dict(element=41, title="Delete")),
    (act(4, "click", app=1, title="Pick a row", at=[100, 100]), OPENED, dict(element=41, title="Delete")),
    (act(4, "key", app=1, title="Close it", key="Escape"), OPENED, dict(element=41, title="Delete")),
    (act(4, "click", app=2, title="Right click on Report", at=[100, 100], right=True), OPENED, dict(at=[300, 300], title="Mark as read"))])
def test_a_step_on_the_picked_rows_waits_for_a_scroll_where_no_menu_is_open_or_it_is_not_in_the_menu(opened, said, then):
    b, history = picked([opened], [act(5, "click", app=1, **then)])
    b._sizes[2] = (1000, 500)
    call, held = after(b, history, said)
    assert held and call["id"] == "c90"


def test_the_menu_is_gone_once_something_else_was_clicked():
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=5, title="Pick Notes")], [act(6, "click", app=1, element=41, title="Delete")])
    call, held = after(b, history, OPENED, "Action [dispatched]: #1\nTree: unchanged")
    assert held and call["id"] == "c90"


def test_the_menu_is_gone_once_an_item_of_it_was_chosen():
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=40, title="Rename")], [act(6, "click", app=1, at=[300, 300], title="Mark as read")])
    call, held = after(b, history, OPENED, "Action [dispatched]: #1\nTree: diff\n~40 menu item Rename\n~41 menu item Delete")
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("then", [act(5, "key", app=1, key="Delete", title="Delete selected"), act(5, "drag", app=1,
    title="Move the selected rows", start=[100, 100], end=[300, 300])])
def test_a_key_or_a_drag_after_a_right_click_still_waits_for_a_scroll(then):
    b, history = picked([MENU_OF_REPORT], [then])
    call, held = after(b, history, OPENED)
    assert held and call["id"] == "c90"


def test_only_the_first_action_of_a_reply_is_in_the_menu():
    b, history = picked([MENU_OF_REPORT], [act(5, "steps", app=1, actions=[{"do": "click", "title": "Pick Notes", "element": 5},
        {"do": "click", "title": "Move to", "element": 40}])])
    call, held = after(b, history, OPENED)
    assert held and call["id"] == "c90"


def test_the_scroll_is_still_asked_for_once_after_a_step_in_a_menu():
    b, history = picked([MENU_OF_REPORT], [act(5, "click", app=1, element=41, title="Delete")], [act(6, "click", app=1, element=9, title="Delete selected")])
    call, held = after(b, history, OPENED, "Action [dispatched]: #1\nTree: unchanged")
    assert held and call["id"] == "c90"


@pytest.mark.parametrize("numbers, done, back", [((5, 6), 0, True), ((5, 6), 1, False), ((5, 6, 5), 0, True), ((5, 6, 5), 1, True), ((5,), 0, False)])
@pytest.mark.parametrize("clicked, refused", [(CLICKED, False), (NOT_IN_WINDOW, True)])
def test_the_steps_after_a_control_drawn_anew_are_not_taken_for_done(numbers, done, back, clicked, refused):
    rows = "Tree: full\n{} [ ] Tick box Select Garden Notes, Minimum: 0\n{} [ ] Tick box Select City News, Minimum: 0"
    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": n, "title": "Tick"} for n in numbers])],
                *[[act(n, "finish", answer="Ticked")] for n in range(2, 7)]])
    b._keep_tree(1, rows.format(5, 6))
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick both"}]
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 0 / Element 5 / click.\n" * done
                      + "ComputerUseError: click: the original reference was retired")
    history += result(ask(b, history).calls[0]["id"], rows.format(15, 16))
    history += result(ask(b, history).calls[0]["id"], clicked)
    assert ask(b, history).text == "Ticked"
    assert [why for why in (REFUSED_LAST, live_brain.STOPPED_EARLY) if why in str(sent())] == [
        REFUSED_LAST] * refused + [live_brain.STOPPED_EARLY] * (back and not refused)


def test_the_steps_that_a_new_driver_session_dropped_are_not_taken_for_done():
    b = gemini([[act(1, "steps", app=1, actions=[{"do": "click", "element": 5, "title": "Tick"}] * 2)],
                *[[act(n, "finish", answer="Ticked")] for n in range(2, 7)]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick both"}]
    history += result(ask(b, history).calls[0]["id"], CLICKED + "\n" + RENUMBERED_SAID)
    history += result(ask(b, history).calls[0]["id"], "Applications (1):\n[app=1 'Notes' (running)]")
    history += result(ask(b, history).calls[0]["id"], "Window 0\nTree: full\n5 [x] checkbox Row")
    assert ask(b, history).text == "Ticked" and live_brain.STOPPED_EARLY in str(sent())


APP_GONE = ("Pointer sequence sent; read to verify its effect.\nApp: \"gedit\".\nCurrent window: unknown\nTree: not expanded; no unique observation window was "
            "selected.\nComputerUseError: inspect [application:a7e5]: The observed running application is no longer in the directory.\nEffect: none")


@pytest.mark.parametrize("said, told", [
    (f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}", True),
    (f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}".replace("application is no longer in the directory", "the selected window's application is no longer running"), True),
    (f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}".replace("The observed running application is no longer in the directory", "The target process exited").replace("inspect [", "read ["), True),
    (APP_GONE, False), (f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}".replace("inspect [", "click ["), False),
    (f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}".replace("The observed running application is no longer in the directory", "The window did not answer"), False)])
def test_the_model_is_told_that_the_app_closed_after_its_action_and_not_an_error(said, told):
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, element=7, title="Close it")], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Close the editor"}]
    history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n7 button Close", png(100, 100))
    history += result(ask(b, history).calls[0]["id"], said)
    b._chosen[1] = 1
    ask(b, history)
    assert (1 in b._chosen) is not told
    answer = next(s[2] for s in sent() if s[0] == "output" and s[1] == "c2")
    assert (answer == live_brain.APP_CLOSED) is told and ("ComputerUseError" in answer) is not told


@pytest.mark.parametrize("ran", [1, 2])
def test_a_group_that_closed_the_app_too_early_is_not_told_as_done(ran):
    b = gemini([[act(1, "look", app=1)], [act(2, "steps", app=1, actions=[{"do": "click", "element": n, "title": f"Press {n}"} for n in (7, 8)])],
                *[[act(n, "finish", answer="Done")] for n in (3, 4, 5)]])
    history = [SYSTEM, {"role": "user", "content": "Close the editor"}]
    history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n7 button Next\n8 button Close", png(100, 100))
    call = ask(b, history).calls[0]
    sent_lines = "\n".join(f"Action [dispatched]: #{n} Window 1 / Element {n + 6} / click. Sent." for n in range(1, ran + 1))
    history += result(call["id"], f"{sent_lines}\n{APP_GONE}")
    assert ask(b, history).text == "Done"
    answers = str([s for s in sent() if s[0] == "output"])
    assert (live_brain.FUSED_FAILED[:60] in answers) is (ran == 1)
    assert (live_brain.APP_CLOSED in answers) is (ran == 2) and (live_brain.STOPPED_EARLY[:60] in answers) is (ran == 1)


def test_after_the_app_closed_done_is_taken_with_no_look_at_it():
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, element=7, title="Close it")], [act(3, "finish", answer="Closed")]])
    history = [SYSTEM, {"role": "user", "content": "Close the editor"}]
    history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n7 button Close", png(100, 100))
    history += result(ask(b, history).calls[0]["id"], f"Action [dispatched]: #1 Window 1 / click. {APP_GONE}")
    assert ask(b, history).text == "Closed"


def test_a_field_replaced_as_the_app_closed_is_not_said_to_be_empty():
    b = gemini([[act(1, "look", app=1)], [act(2, "type", app=1, element=7, text="exit", replace=True, enter=True, title="Type exit")], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Leave the shell"}]
    history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n7 text field Command", png(100, 100))
    call = ask(b, history).calls[0]
    history += result(call["id"], f"Action [dispatched]: #1 Window 1 / Element 7 / paste. Sent.\nAction [dispatched]: #2 Window 1 / Element 7 / key. {APP_GONE}")
    ask(b, history)
    assert next(s[2] for s in sent() if s[0] == "output" and s[1] == "c2") == live_brain.APP_CLOSED


def test_a_look_at_an_app_that_has_closed_is_not_said_to_be_sent():
    b = gemini([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Look at the editor"}]
    history += result(ask(b, history).calls[0]["id"], APP_GONE)
    ask(b, history)
    assert "no longer in the directory" in next(s[2] for s in sent() if s[0] == "output" and s[1] == "c1")


@pytest.mark.parametrize("said", ["Not run: the requested expression and result are already displayed. Read the result and finish.",
                                  "Not run: the checkbox already has the requested state. Do not toggle it again."])
def test_done_is_taken_when_the_step_was_not_run_because_it_was_done_already(said):
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, element=7, title="Tick it")], [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Tick the box"}]
    history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n7 check box Agree", png(100, 100))
    history += result(ask(b, history).calls[0]["id"], said)
    assert ask(b, history).text == "Done"
