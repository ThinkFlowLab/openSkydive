"""The multimodal brain (Qwen Omni decides, the agent's computer_use acts), against a fake wire: no network."""
import ast
import asyncio
import base64
import contextlib
import importlib.util
import io
import json
import re
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from openskydive_bridge.code_loop import clicks_repeatedly

from openskydive_bridge import code_check, code_loop, gate, live_brain, live_qwen, typed_text, which_one
from openskydive_bridge.authorizer import INTERRUPTED, NOT_RUN
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.id_ledger import RENUMBERED_SAID, STALE_IDS
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.preamble import _PREAMBLES
from openskydive_bridge.scope import OneApp

from .driver_fixtures import CALCULATOR
from .test_element_labels import TOO_MUCH
from .test_late_answer import window as shop_window

SYSTEM = {"role": "system", "content": "You are the jiuwen agent (a long prompt the brain does not send)."}
TOOLS = [{"type": "function", "function": {"name": n, "description": "", "parameters": {"type": "object"}}}
         for n in ("computer_use", "run_plan")]
ENV = {"OPENSKYDIVE_BRAIN": "qwen-omni", "DASHSCOPE_API_KEY": "k", "DASHSCOPE_REGION": "cn-beijing",
       "DASHSCOPE_WORKSPACE_ID": "ws-test"}


def png(w, h):
    raw = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"
    return base64.b64encode(raw + b"\x00" * 32).decode()


def earlier(pic):
    """The window before a click changed it: a picture of the same size with other content."""
    return base64.b64encode(base64.b64decode(pic) + b"\x01").decode()


def act(i, name, **args):
    return {"id": f"c{i}", "name": name, "args": args}


class FakeWire:
    opened: list["FakeWire"] = []
    model, reopen_at, pictures_at = "a-live-model", live_brain.QwenWire.reopen_at, live_brain.QwenWire.pictures_at

    def __init__(self, replies):
        self.replies = replies
        self.sent: list[tuple] = []
        self.instructions = None
        self.tools = ()
        FakeWire.opened.append(self)

    async def open(self, instructions, tools):
        self.instructions, self.tools = instructions, tools

    async def text(self, text):
        self.sent.append(("text", text))

    async def output(self, call_id, text):
        self.sent.append(("output", call_id, text))

    async def picture(self, b64):
        self.sent.append(("picture", b64))

    async def reply(self, timeout):
        self.sent.append(("reply",))
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, live_brain.Reply):
            return item
        return live_brain.Reply(calls=[dict(c, args=dict(c["args"])) for c in item], usd=0.001, input_tokens=1000)

    async def close(self):
        pass


def brain(replies, start=False, **env):
    FakeWire.opened = []
    return live_brain.LiveBrain({**ENV, **env}, wire=lambda: FakeWire(replies), start=start)


def ask(b, history):
    return asyncio.run(b.ask(history, TOOLS))


def result(call_id, text, picture=None):
    """The agent's history after running a call: its call, its result, and a read's picture as its own message."""
    out = [{"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": "computer_use", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": call_id, "content": text}]
    if picture:
        out.append({"role": "user", "content": [{"type": "text", "text": "Image loaded from mcp: Image 1.1"},
                                                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture}}]})
    return out


def unanswered(b, history, shown):
    """The brain's next reply once its later looks after a click have all shown ``shown``."""
    while (reply := ask(b, history)).calls and reply.calls[0]["id"].startswith("osk_wait"):
        history += result(reply.calls[0]["id"], "Tree: unchanged", shown)
    return reply


def sent(i=0):
    return FakeWire.opened[i].sent


def test_the_model_gets_the_brains_own_prompt_and_actions_not_the_agents():
    b = brain([[act(1, "apps")]])
    reply = ask(b, [SYSTEM, {"role": "user", "content": "Add 2 and 3"}])
    wire = FakeWire.opened[0]
    assert wire.instructions == live_brain.BRAIN_PROMPT and "jiuwen" not in wire.instructions
    assert [t["name"] for t in wire.tools] == ["apps", "look", "open", "click", "type", "key", "drag", "scroll", "wait",
                                                "steps", "press", "finish"]
    assert sent() == [("text", "Add 2 and 3"), ("reply",)]
    assert reply.calls == [{"id": "c1", "name": "computer_use",
                            "args": {"title": "List the running apps", "code": "print(computer.list_apps())"}}]


def test_actions_become_computer_use_code_on_one_app_ending_with_a_read(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    pic = png(1001, 501)
    b = brain([[act(1, "look", app=2)], [act(2, "click", app=2, title="Tick the first row", at=[100, 500])],
               [act(3, "type", app=2, title="Type Ada", element=65, text='Ada "x"', replace=True, enter=True)],
               [act(4, "drag", app=2, title="Draw the box", **{"from": [0, 0], "to": [1000, 1000]})],
               [act(5, "scroll", app=2, title="Scroll down", direction="down", at=[500, 500], pages=3)],
               [act(6, "key", app=2, title="Press Enter", key="Return")]])
    history = [SYSTEM, {"role": "user", "content": "Do it"}]
    look = ask(b, history).calls[0]["args"]
    assert look == {"title": "Look at the window", "code": "app = computer.app(2)\napp.read(view=\"both\", full=True)"}
    history += result("c1", "Window 0 ... Tree: full", pic)
    click = ask(b, history).calls[0]["args"]
    assert click["title"] == "Tick the first row"
    assert click["code"] == ("app = computer.app(2)\napp.click(at=app.point((100, 250), window=0))\n"
                             "import time\ntime.sleep(0.5)\n" + live_brain._read(0))
    history += result("c2", "ok", pic)
    typed = ask(b, history).calls[0]["args"]["code"]
    assert 'app.element(65).type_text("Ada \\"x\\"", replace=True)\napp.element(65).press_key("Return")' in typed
    history += result("c3", "ok", pic)
    assert "app.drag(app.point((0, 0), window=0), app.point((1000, 500), window=0), window=0)" in \
        ask(b, history).calls[0]["args"]["code"]
    history += result("c4", "ok", pic)
    assert 'app.scroll("down", at=app.point((500, 250), window=0), pages=0.6)' in ask(b, history).calls[0]["args"]["code"]
    history += result("c5", "ok", pic)
    assert 'app.press_key("Return")' in ask(b, history).calls[0]["args"]["code"]


def test_points_and_reads_name_the_window_the_apps_look_showed():
    # On Windows the driver numbers windows across the session: with three apps open, the calculator's one window
    # was "Window 1", and window=0 was refused ("window does not belong to this App's confirmed application").
    pic = png(1001, 501)
    b = brain([[act(1, "look", app=2)], [act(2, "click", app=2, title="Press 9", at=[100, 500])],
               [act(3, "look", app=3)], [act(4, "click", app=3, title="t", at=[0, 0])],
               [act(5, "click", app=2, title="Press 1", at=[0, 0])]])
    history = [SYSTEM, {"role": "user", "content": "Do it"}]
    ask(b, history)
    history += result("c1", 'Window 1: "Calculator", App: "win32calc"; computer.app(\'application:x\').read(window=1).', pic)
    click = ask(b, history).calls[0]["args"]["code"]
    assert click == ("app = computer.app(2)\napp.click(at=app.point((100, 250), window=1))\n"
                     "import time\ntime.sleep(0.5)\n" + live_brain._read(1))
    history += result("c2", "ok", pic)
    ask(b, history)
    history += result("c3", 'Window 0, App: "notepad"; computer.app(\'application:y\').read(window=0).', pic)
    assert "window=0)" in ask(b, history).calls[0]["args"]["code"]
    history += result("c4", "ok", pic)
    assert "app.point((0, 0), window=1)" in ask(b, history).calls[0]["args"]["code"]


def test_an_app_that_is_not_running_is_started_by_its_name():
    # On Windows the driver's apps list has running apps only: with Calculator closed there was no number to name it
    # by, and "打开计算器" ended with nothing done. The driver starts an app it is given by name, as the agent's own
    # code does (computer.app("Notepad")): the brain can now ask for that.
    b = brain([[act(1, "open", app_name='Note"pad', title="打开记事本")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "打开记事本"}]
    opened = ask(b, history).calls[0]["args"]
    assert opened == {"title": "打开记事本", "code": 'app = computer.app("Note\\"pad")\napp.read(view="both")'}
    assert live_brain.ends_group("open", {"app_name": "Notepad"})
    assert any(t["name"] == "open" for t in live_brain.BRAIN_TOOLS)
    with pytest.raises(live_brain.Refused):
        live_brain.translate("open", {"app_name": "  "}, None)
    assert "open" in live_brain.NOT_RUNNING


LOOK_4 = "app = computer.app(4)\napp.read(view=\"both\", full=True)"


@pytest.mark.parametrize("window", [0, 1, 3])
def test_a_look_at_a_window_number_no_result_gave_is_made_without_it(window):
    # Windows, 2026-12-22: the model counted an app's windows itself, before any read of it. The driver refused all eight
    # looks ("window reference is unknown or belongs to an expired session") and the task failed.
    b = brain([[act(1, "look", app=4, window=window)]])
    assert ask(b, [SYSTEM, {"role": "user", "content": "x"}]).calls[0]["args"]["code"] == LOOK_4


def test_a_window_number_is_an_apps_own_and_ends_with_the_driver_session():
    b = brain([[act(1, "look", app=4)], [act(2, "look", app=4, window=2)], [act(3, "look", app=5, window=2)],
               [act(4, "look", app=4, window=2)], [act(5, "look", app=4)]])
    history = [SYSTEM, {"role": "user", "content": "x"}]
    ask(b, history)
    history += result("c1", 'Window 2: "Inbox" (not expanded); window=2\nWindow 1: "Mail", App: "Mail"\nImage: Window 1')
    assert "window=2, full=True" in ask(b, history).calls[0]["args"]["code"]
    history += result("c2", 'Window 2: "Inbox", App: "Mail"\nImage: Window 2')
    assert "window=" not in ask(b, history).calls[0]["args"]["code"]  # another app's number
    history += result("c3", f'Window 5: "Notes", App: "Notes"\n{live_brain.RENUMBERED_SAID}')
    calls = [ask(b, history).calls[0]]
    while calls[-1]["id"].startswith("osk_"):  # the apps and a look, which the brain makes after a reset
        history += result(calls[-1]["id"], "[app=4 'Mail' (running) · 1 window 'Mail']")
        calls.append(ask(b, history).calls[0])
    assert calls[-1]["args"]["code"] == LOOK_4  # the old session's number is gone, chosen or not


def test_the_start_looks_at_no_window_when_several_apps_have_one():
    b = brain([[act(1, "look", app=5)]], start=True)
    history = [SYSTEM, {"role": "user", "content": "x"}]
    history += result(ask(b, history).calls[0]["id"], "[app=2 'Google Chrome' (running) · 1 window 'Gmail - Google Chrome',\n"
                                                      " app=5 'Microsoft Edge' (running) · 1 window 'New tab']")
    assert ask(b, history).calls[0]["id"] == "c1" and b.calls == 1


def test_open_is_refused_for_an_app_already_running_with_a_window():
    # A second copy is what NOT_RUNNING guards against: naming a running app can start one (gnome-calculator).
    listing = ("[app=0 'portal' (running) · 0 windows,\n app=1 'gnome-calculator' (running) · 1 window 'Calculator',\n"
               " app=2 'win32calc' (running) · 1 window 'Untitled - Notepad']")
    b = brain([[act(1, "apps")], [act(2, "open", app_name="calculator", title="Open")],
               [act(3, "open", app_name="Notepad", title="Open")], [act(4, "open", app_name="Paint", title="Open")]])
    history = [SYSTEM, {"role": "user", "content": "Open the calculator"}]
    ask(b, history)
    history += result("c1", listing)
    reply = ask(b, history)  # each refusal goes back to the model in the same turn
    assert ("output", "c2", live_brain.ALREADY_RUNNING.format(name="calculator", app=1)) in sent()
    assert ("output", "c3", live_brain.ALREADY_RUNNING.format(name="Notepad", app=2)) in sent()
    assert reply.calls[0]["args"]["code"] == 'app = computer.app("Paint")\napp.read(view="both")'


def test_results_go_back_as_outputs_with_the_picture_and_the_drivers_coding_advice_left_out():
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="t", element=3)]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    ask(b, history + result("c1", "Window 0\nApp click: computer.app(...).click(at=p)\n3 button Save", pic))
    assert sent()[2:] == [("output", "c1", "Window 0\n3 button Save"), ("picture", pic), ("reply",)]


def test_pointing_needs_a_picture_of_that_app_and_a_target():
    b = brain([[act(1, "click", app=1, title="t", at=[5, 5])], [act(2, "click", app=1, title="t")],
               [act(3, "look", app=1)]])
    reply = ask(b, [SYSTEM, {"role": "user", "content": "Go"}])
    assert ("output", "c1", live_brain.NO_PICTURE) in sent() and ("output", "c2", live_brain.NO_TARGET) in sent()
    assert reply.calls[0]["id"] == "c3"


def test_a_magnified_crop_is_not_what_points_are_measured_on():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "click", app=1, title="t", at=[500, 500])]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "Window 0", png(1001, 501))
    ask(b, history)
    history += result("c2", "Point preview (5, 5). This is a 3x magnified crop.") + [
        {"role": "user", "content": [{"type": "text", "text": "Image loaded from mcp: Point preview, 3x magnified crop"},
                                     {"type": "image_url", "image_url": {"url": "data:image/png;base64," + png(201, 201)}}]}]
    assert "(500, 250)" in ask(b, history).calls[0]["args"]["code"]


def test_words_without_a_call_are_nudged_then_finish_gives_the_answer():
    b = brain([live_brain.Reply(text="I will do it", input_tokens=10), [act(1, "finish", answer="Done: 5")]])
    reply = ask(b, [SYSTEM, {"role": "user", "content": "Task"}])
    assert ("text", live_brain.NUDGE) in sent()
    assert reply.calls == [] and reply.text == "Done: 5"


def ask_over(b, history, read="ComputerUseError: read: failed.", tools=TOOLS):
    reply = asyncio.run(b.ask(history, tools))
    if reply.calls and reply.calls[0]["id"] == b._checking:
        history += result(b._checking, read)
        reply = asyncio.run(b.ask(history, tools))
    return reply


def _reminders(i=-1):
    return [s[1] for s in sent(i) if s[0] == "text" and s[1].startswith("Do not reply in words")]


SENT = "Action [dispatched]: #1 Window 0 / Element 3 / click."


@pytest.mark.parametrize("call, said, asked", [
    (act(1, "click", app=1, title="Save", element=3), SENT, live_brain.NUDGE_AFTER_ACTIONS),
    (act(1, "type", app=1, title="Fill in", text="Ann"), SENT, live_brain.NUDGE_AFTER_ACTIONS),
    (act(1, "key", app=1, title="Confirm", key="enter"), SENT, live_brain.NUDGE_AFTER_ACTIONS),
    (act(1, "click", app=1, title="Save", element=3), "ComputerUseError: click: no such element", live_brain.NUDGE),
    (act(1, "look", app=1), "Window 0", live_brain.NUDGE), (act(1, "apps"), "app=1 'Notes' (running)", live_brain.NUDGE),
    (act(1, "wait", app=1, seconds=1), "Window 0", live_brain.NUDGE)])
def test_words_after_an_action_are_answered_with_a_comparison_and_no_call_more_than_before(call, said, asked):
    b = brain([[call], live_brain.Reply(text="I have saved it", input_tokens=10), [act(2, "finish", answer="Saved")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask_over(b, history)
    reply = ask_over(b, history + result("c1", said, png(100, 50)))
    assert _reminders() == [asked] and reply.text == "Saved" and sent().count(("reply",)) == 3


@pytest.mark.parametrize("mode, said", [("dry", NOT_RUN["dry"]), ("guide", NOT_RUN["guide"]), ("act", NOT_RUN["act"])])
def test_an_action_that_was_skipped_or_never_runs_is_not_compared(mode, said):
    click, again = (act(i, "click", app=1, title="Save", element=3) for i in (1, 2))
    b = brain([[click], [again], live_brain.Reply(text="That is all", input_tokens=10), [act(3, "finish", answer="Save")]])
    history = [SYSTEM, {"role": "user", "content": _PREAMBLES[mode] + "\n\nSave it"}]
    ask(b, history)
    history += result("c1", SENT if mode == "act" else said, png(100, 50))
    ask(b, history)
    assert ask(b, history + result("c2", said)).text == "Save" and _reminders() == [live_brain.NUDGE]


@pytest.mark.parametrize("after", [act(2, "look", app=1), act(2, "apps"), act(2, "wait", app=1, seconds=0.5), act(2, "open", app_name="Files")])
@pytest.mark.parametrize("said, asked", [(SENT, live_brain.NUDGE_AFTER_ACTIONS), (NOT_RUN["act"], live_brain.NUDGE)])
def test_what_only_reads_leaves_the_reminder_as_the_last_action_made_it(after, said, asked):
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [after], live_brain.Reply(text="Saved", input_tokens=10),
               [act(3, "finish", answer="Saved")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask_over(b, history)
    history += result("c1", said, png(100, 50))
    ask_over(b, history)
    ask_over(b, history + result("c2", "Window 0" if said == SENT else SENT, png(100, 51)))
    assert _reminders() == [asked]


def test_a_watch_leaves_the_reminder_as_the_last_action_made_it():
    tools = [*TOOLS, {"type": "function", "function": {"name": live_brain.WATCH, "description": "", "parameters": {"type": "object"}}}]
    b = brain([[act(0, "apps")], [act(1, "click", app=1, title="Start", element=3)], [act(2, live_brain.WATCH, app=1, target="the lit cell")],
               live_brain.Reply(text="Done", input_tokens=10), [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Play"}]
    for call_id, said in [("c0", "[app=1 'Game' (running) \u00b7 1 window 'Game']"), ("c1", SENT), ("c2", "Clicked 5 times")]:
        assert asyncio.run(b.ask(history, tools)).calls[0]["id"] == call_id
        history += result(call_id, said, png(100, 50 + len(history)))
    assert ask_over(b, history, tools=tools).text == "Done"
    assert _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


@pytest.mark.parametrize("step", [act(2, "drag", app=1, title="Draw", **{"from": [100, 100], "to": [500, 500]}),
                                  act(2, "scroll", app=1, title="Go down", direction="down", pages=1)])
def test_a_drag_and_a_scroll_are_actions_to_compare(step):
    b = brain([[act(1, "look", app=1)], [step], live_brain.Reply(text="Drawn", input_tokens=10), [act(3, "finish", answer="Drawn")],
               [act(4, "finish", answer="Drawn")]])
    history = [SYSTEM, {"role": "user", "content": "Draw a line"}]
    ask_over(b, history)
    history += result("c1", "Window 0", png(100, 50))
    assert ask_over(b, history).calls[0]["id"] == "c2"
    ask_over(b, history + result("c2", SENT, png(100, 51)))
    assert _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


@pytest.mark.parametrize("said", [
    "Compare each part of the request", "If a part is missing or wrong, call the next tool for it.",
    "If it is only not shown, as after a silent command or a message that was sent, open or read the place where its result would be; "
    "never repeat a step that went through.",
    "If every part is done, or the rest cannot or must not be done, call finish with the answer, or with why it cannot be done."])
def test_the_comparison_tells_what_is_missing_from_what_is_only_not_shown(said):
    assert said in live_brain.NUDGE_AFTER_ACTIONS


def test_a_message_that_was_sent_and_left_nothing_on_the_screen_is_looked_for_and_not_sent_again():
    b = brain([[act(1, "click", app=1, title="Send the mail", element=3)], live_brain.Reply(text="I have sent it", input_tokens=10),
               [act(2, "click", app=1, title="Open Sent", element=4)], [act(3, "finish", answer="The mail is in Sent")]])
    history = [SYSTEM, {"role": "user", "content": "Send it"}]
    ask_over(b, history)
    history += result("c1", SENT + "\nWindow 0: \"Mail\"", png(100, 50))
    looks = ask_over(b, history)
    asked, = _reminders()
    assert "never repeat a step that went through" in asked and [c["id"] for c in looks.calls] == ["c2"]
    assert ask_over(b, history + result("c2", SENT, png(100, 51))).text == "The mail is in Sent" and _reminders() == [asked]


@pytest.mark.parametrize("answer", ["The file cannot be sent: there is no address.", "发件人无法使用", "Unable to send it", "I could not send it", "未能发送"])
def test_what_the_comparison_lets_the_model_say_is_not_sent_back_to_be_fixed(answer):
    b = brain([[act(1, "click", app=1, title="Send", element=3)], live_brain.Reply(text="I tried", input_tokens=10),
               [act(2, "finish", answer=answer)]])
    history = [SYSTEM, {"role": "user", "content": "Send it"}]
    ask_over(b, history)
    reply = ask_over(b, history + result("c1", SENT, png(100, 50)))
    assert reply.text == answer and _reminders() == [live_brain.NUDGE_AFTER_ACTIONS] and sent().count(("reply",)) == 3


@pytest.mark.parametrize("answer", ["I ticked the wrong row", "Saved, but the title is missing", "I cannot undo the mistake", "未能保存，标题错了", "The upload failed"])
def test_an_answer_after_the_comparison_that_says_the_result_is_off_is_sent_back(answer):
    b = brain([[act(1, "click", app=1, title="Tick the row", element=3)], live_brain.Reply(text="I did it", input_tokens=10),
               [act(2, "finish", answer=answer)], [act(3, "finish", answer="The row is ticked")]])
    history = [SYSTEM, {"role": "user", "content": "Tick the row"}]
    ask_over(b, history)
    reply = ask_over(b, history + result("c1", SENT, png(100, 50)))
    assert ("output", "c2", live_brain.OFF) in sent() and reply.text == "The row is ticked"


def test_a_finish_after_the_plain_reminder_is_still_held_against_its_words():
    b = brain([[act(1, "look", app=1)], live_brain.Reply(text="I tried", input_tokens=10), [act(2, "finish", answer="It cannot be sent")],
               [act(3, "finish", answer="There is no address")]])
    history = [SYSTEM, {"role": "user", "content": "Send it"}]
    ask(b, history)
    assert ask(b, history + result("c1", "Window 0", png(100, 50))).text == "There is no address"
    assert _reminders() == [live_brain.NUDGE] and ("output", "c2", live_brain.OFF) in sent()


def test_a_change_by_the_user_after_an_action_keeps_the_comparison():
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [act(2, "finish", answer="Saved")], live_brain.Reply(text="Sure", input_tokens=10),
               [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask_over(b, history)
    history += result("c1", SENT, png(100, 50))
    said = ask_over(b, history).text
    history += [{"role": "assistant", "content": said}, {"role": "user", "content": live_brain.STEERING + "Make it blue"}]
    assert ask_over(b, history).text == "Done" and _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


def test_a_finish_after_a_step_that_followed_the_comparison_is_held_against_its_words_again():
    b = brain([[act(1, "click", app=1, title="Send", element=3)], live_brain.Reply(text="I tried", input_tokens=10), [act(2, "look", app=1)],
               [act(3, "finish", answer="The file cannot be sent")], [act(4, "finish", answer="Sent")]])
    history = [SYSTEM, {"role": "user", "content": "Send it"}]
    ask_over(b, history)
    history += result("c1", SENT, png(100, 50))
    ask_over(b, history)
    assert ask_over(b, history + result("c2", "Window 0", png(100, 51))).text == "Sent" and ("output", "c3", live_brain.OFF) in sent()


def test_a_new_task_that_is_changed_before_its_first_step_does_not_start_with_the_comparison():
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [act(2, "finish", answer="Saved")], live_brain.Reply(text="Sure", input_tokens=10),
               [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask(b, history)
    history += result("c1", SENT, png(100, 50))
    history += [{"role": "assistant", "content": ask(b, history).text}, {"role": "user", "content": "Open Notes"},
                {"role": "user", "content": live_brain.STEERING + "No, Reminders"}]
    ask(b, history)
    assert _reminders() == [live_brain.NUDGE]


@pytest.mark.parametrize("start", [False, True])
@pytest.mark.parametrize("words, asked", [("Another task", live_brain.NUDGE), (live_brain.STEERING + "Make it blue", live_brain.NUDGE_AFTER_ACTIONS)])
def test_a_result_left_unread_by_a_task_that_ended_does_not_count_for_the_next(start, words, asked):
    b = brain([[act(1, "click", app=1, title="Save", element=3)], live_brain.Reply(text="Sure", input_tokens=10),
               [act(3, "finish", answer="Done")]], start=start)
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    if start:
        history += result(ask_over(b, history).calls[0]["id"], "[app=0 'Dock' (running) \u00b7 0 windows,\n app=1 'Notes' (running) "
                          "\u00b7 1 window 'Notes',\n app=2 'Mail' (running) \u00b7 1 window 'Mail']")
    ask_over(b, history)
    ask_over(b, history + result("c1", SENT, png(100, 50)) + [{"role": "user", "content": words}])
    assert _reminders() == [asked]


@pytest.mark.parametrize("said, asked", [(SENT, live_brain.NUDGE_AFTER_ACTIONS), (NOT_RUN["act"], live_brain.NUDGE)])
def test_a_connection_opened_anew_within_a_task_keeps_the_reminder(said, asked):
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [act(2, "look", app=1)], live_brain.Reply(text="Saved", input_tokens=10),
               [act(3, "finish", answer="Saved")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask(b, history)
    history += result("c1", said, png(100, 50))
    ask(b, history)
    b._context = 10 ** 9
    history += result("c2", "Window 0", png(100, 51))
    history += result(ask(b, history).calls[0]["id"], "ComputerUseError: read: failed.")
    ask(b, history)
    assert len(FakeWire.opened) == 2 and [said for i in (0, 1) for said in _reminders(i)][-1:] == [asked]


@pytest.mark.parametrize("start", [False, True])
@pytest.mark.parametrize("goes_on", [False, True])
def test_a_new_task_does_not_start_with_the_comparison(start, goes_on):
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [act(2, "finish", answer="Saved")],
               live_brain.Reply(text="I will do it", input_tokens=10), [act(3, "finish", answer="Done")]], start=start)
    listing = "[app=0 'Dock' (running) \u00b7 0 windows,\n app=1 'Notes' (running) \u00b7 1 window 'Notes',\n app=2 'Mail' (running) \u00b7 1 window 'Mail']"
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    if start:
        history += result(ask(b, history).calls[0]["id"], listing)
    ask(b, history)
    history += result("c1", SENT, png(100, 50))
    assert ask(b, history).text == "Saved"
    history = [*(history if goes_on else [SYSTEM]), *([{"role": "assistant", "content": "Saved"}] if goes_on else []), {"role": "user", "content": "Open the other"}]
    reply = ask(b, history)
    if reply.calls:
        ask(b, history + result(reply.calls[0]["id"], listing))
    assert [said for i in range(len(FakeWire.opened)) for said in _reminders(i)] == [live_brain.NUDGE]


@pytest.mark.parametrize("after_look", [False, True])
def test_finish_alongside_an_action_waits_for_the_result(after_look):
    click = act(1, "click", app=1, title="Save", element=3)
    finish = act(2, "finish", answer="Already saved")
    mixed = [finish, click] if after_look else [click, finish]
    replies = [[act(0, "look", app=1)]] if after_look else []
    b = brain(replies + [mixed, [act(3, "finish", answer="Check")], [act(4, "finish", answer="Saved")]])
    history = [SYSTEM, {"role": "user", "content": "Save the file"}]
    if after_look:
        ask(b, history)
        history += result("c0", "3 button Save", png(50, 30))
    reply = ask(b, history)
    assert not reply.text
    assert [(c["id"], c["name"]) for c in reply.calls] == [("c1", "computer_use")]
    assert ".click(" in reply.calls[0]["args"]["code"]
    assert ("output", "c2", live_brain.FINISH_LATER) not in sent()  # answered once the action's result is in
    pic = png(60, 40)
    reply = ask(b, history + result("c1", "Saved to disk", pic))
    assert sent()[-4:] == [("output", "c1", "Saved to disk"), ("output", "c2", live_brain.FINISH_LATER),
                           ("picture", pic), ("reply",)]
    assert reply.text == "Check"  # no list was scrolled: no question about its end


def test_finish_cannot_hide_a_refused_action():
    b = brain([[act(1, "click", app=1, title="Save"), act(2, "finish", answer="Saved")],
               [act(3, "look", app=1)]])
    reply = ask(b, [SYSTEM, {"role": "user", "content": "Save the file"}])
    assert ("output", "c1", live_brain.NO_TARGET) in sent()
    assert not reply.text and reply.calls[0]["id"] == "c3"


def test_after_finish_a_follow_up_answers_the_finish_call_first():
    b = brain([[act(1, "finish", answer="Done")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    ask(b, history + [{"role": "assistant", "content": "Done"}, {"role": "user", "content": "Now 4+4"}])
    assert sent()[2:] == [("output", "c1", "Finished."), ("text", "Now 4+4"), ("reply",)]


@pytest.mark.parametrize("reopen", [False, True])
def test_steering_keeps_the_goal_and_progress_with_the_new_colour(reopen):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="选蓝色", element=3)]])
    goal = "用红色画框并保存"
    change = "换成屏幕上方那个蓝色的圆点"
    history = [SYSTEM, {"role": "user", "content": preamble_act() + goal}]
    ask(b, history)
    if reopen:
        asyncio.run(b.close())
    pic = png(30, 20)
    history += result("c1", "3 button Blue", pic)
    history.append({"role": "user", "content": "[STEERING] " + change})
    ask(b, history)
    events = sent(-1)
    update = next(e[1] for e in events if e[0] == "text" and change in e[1])
    assert goal in update and "Give each computer_use" not in update
    assert events.index(("picture", pic)) < events.index(("text", update))
    assert any("3 button Blue" in e[-1] for e in events)
    assert history[-1]["content"] == "[STEERING] " + change


def test_a_late_change_supersedes_finish_and_keeps_the_current_goal():
    b = brain([[act(1, "finish", answer="Done")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Draw a box and save it"}]
    ask(b, history)
    ask(b, history + [{"role": "assistant", "content": "Done"},
                      {"role": "user", "content": "[STEERING] Use blue"}])
    assert sent()[2][:2] == ("output", "c1") and sent()[2][2] != "Finished."
    assert "Draw a box and save it" in sent()[3][1] and "Use blue" in sent()[3][1]


def test_a_rewritten_history_reopens_from_a_record_with_the_last_picture():
    b = brain([[act(1, "look", app=1)], [act(9, "apps")]])
    ask(b, [SYSTEM, {"role": "user", "content": "The task"}])
    pic = png(10, 10)
    ask(b, [SYSTEM, {"role": "user", "content": "The task (compressed)"}, *result("c1", "tree", pic)])
    assert len(FakeWire.opened) == 2
    s = sent(1)
    assert s[0][0] == "text" and s[0][1].startswith(live_brain.EARLIER) and "[you: look]" in s[0][1]
    assert s[1] == ("picture", pic) and s[2] == ("text", live_brain.CONTINUE)


def test_a_grown_context_or_too_many_pictures_reopens():
    b = brain([live_brain.Reply(calls=[act(1, "apps")], input_tokens=live_brain.QwenWire.reopen_at + 1), [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    ask(b, history + result("c1", "apps"))
    assert len(FakeWire.opened) == 2
    replies = [[act(i, "look", app=1)] for i in range(1, 9)]
    b = brain(replies)
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    for i in range(1, live_brain.QwenWire.pictures_at + 2):
        history += result(f"c{i}", "Tree: full\nw", png(10, 10))
        ask(b, history)
    assert len(FakeWire.opened) == 2


def test_the_spend_cap_stops_the_next_call():
    b = brain([live_brain.Reply(calls=[act(1, "apps")], usd=0.6, input_tokens=5)], OPENSKYDIVE_BRAIN_CAP_USD="0.5")
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    with pytest.raises(live_brain.SpendCapped):
        ask(b, history + result("c1", "apps"))


def test_the_log_has_no_text(tmp_path):
    log = tmp_path / "brain.jsonl"
    b = brain([[act(1, "type", app=1, title="secret title", text="secret")]], OPENSKYDIVE_BRAIN_LOG=str(log))
    ask(b, [SYSTEM, {"role": "user", "content": "secret task"}])
    assert "secret" not in log.read_text(encoding="utf-8")


def test_choice_and_relay_address_are_checked():
    assert live_brain.chosen({}) is None and live_brain.model_name({}) is None
    assert live_brain.chosen({"OPENSKYDIVE_BRAIN": " Qwen-Omni "}) == live_brain.QWEN_OMNI
    assert live_brain.chosen({"OPENSKYDIVE_BRAIN": "gemini-live"}) == live_brain.GEMINI_LIVE
    with pytest.raises(ValueError, match="'gemini' is not a brain: set it to 'qwen-omni' or 'gemini-live' or 'qwen4-local' or 'minicpm-live', or leave it"):
        live_brain.chosen({"OPENSKYDIVE_BRAIN": "gemini"})
    assert live_qwen.address({"OPENSKYDIVE_QWEN_URL": "ws://127.0.0.1:18521/api-ws/v1/realtime?model=m"})
    with pytest.raises(ValueError):
        live_qwen.address({"OPENSKYDIVE_QWEN_URL": "wss://example.com/api-ws/v1/realtime?model=m"})


def test_picture_size_reads_png_and_jpeg_headers():
    assert live_brain.picture_size(png(1344, 938)) == (1344, 938)
    jpeg = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 720, 1024)
    assert live_brain.picture_size(base64.b64encode(jpeg + b"\x00" * 20).decode()) == (1024, 720)


def test_a_tree_is_slimmed_for_the_model_its_numbers_kept():
    tree = ("0 window Page, Value: ￼, Secondary Actions: doDefault, showContextMenu\n"
            "\t1 button (hidden) Close, Value: \"\", Secondary Actions: showContextMenu\n"
            "\t\t2 static text (hidden) x\n"
            "\t3 button Save, Secondary Actions: showContextMenu\n"
            "\t\tToolbar: 4 toolbar (hidden) Value: ￼\n"
            "\t\t\t5 button (hidden) Back\n"
            "\t6 text field Name, Value: \"Ada\"")
    assert live_brain.slim(tree).splitlines() == ["0 window Page", "\t3 button Save", "\t6 text field Name, Value: \"Ada\""]


def long_page(rows=400):
    """A web page's whole tree, longer than one result gives: its last control is far past the limit."""
    return "\n".join(["Window 0, App: \"Browser\"", "Tree: full", "0 window Page",
                      *(f"\t{n} link Story number {n} of the day, Value: \"\"" for n in range(1, rows)),
                      f"\t{rows} button Send feedback"])


def test_a_long_tree_is_given_in_parts_of_whole_lines_that_together_hold_every_line():
    tree = long_page()
    first = live_brain.slim(tree)
    assert "part=2" in first and "button Send feedback" not in first
    count = int(re.search(r"part 1 of (\d+)", first).group(1))
    given = [line for n in range(1, count + 1) for line in live_brain.slim(tree, n).splitlines()
             if not line.startswith("[This is part ")]
    assert given == tree.splitlines()
    assert "part=" not in live_brain.slim(tree, count) and "Send feedback" in live_brain.slim(tree, count)
    assert live_brain.slim(tree, count + 5) == live_brain.slim(tree, count)


def test_a_line_longer_than_a_part_is_given_whole_over_several():
    value = "".join(chr(97 + i % 26) for i in range(30000))
    tree = f"Tree: full\n0 window Page\n\t1 text field Notes, Value: {value}\n\t2 button Save"
    parts = [live_brain.slim(tree, n) for n in range(1, 5)]
    assert all(len(p) < live_brain.RESULT_KEEP + 400 for p in parts) and "2 button Save" in parts[-1]
    assert value in "".join(line for p in parts for line in p.splitlines() if not line.startswith("[This is part "))


def test_a_short_tree_has_no_parts():
    assert live_brain.slim("Tree: full\n0 window Page", 2) == "Tree: full\n0 window Page"


OPEN_MENU = """Tree: diff
Window 0: "Plain Writer" (main, current); window=0
 \t1 menu bar
~\t\t4 menu item (focusable, expanded) View
+\t\t\t22 menu (focusable) View
+\t\t\t\t23 menu item (focusable) Word wrap
+\t\t\t\t25 separator
+\t\t\t\t24 menu item (on, focusable) Status bar
Menu for window=0: "" (modal unknown, parent=0)
Full tree for this scope:
{popup}

1 image(s) attached as multimodal input."""


def test_an_open_menu_is_read_once_and_below_its_menu_bar():
    text = OPEN_MENU.format(popup="26 menu (focusable) View\n\t27 menu item (focusable) Word wrap\n\t29 separator\n\t28 menu item (on, focusable) Status bar")
    read = live_brain.slim(text)
    assert "24 menu item (on, focusable) Status bar" in read and "28 menu item" not in read and "26 menu" not in read
    assert "Menu for window=0" in read


def test_a_menu_in_the_next_read_of_one_result_stays():
    menu = 'Tree: full\nMenu for window=0: ""\n{0} menu (focusable) Text\n\t{1} menu item (focusable) Copy\n'
    assert "47 menu item" in live_brain.slim(menu.format(26, 27) + menu.format(46, 47))


def test_the_changed_rows_of_a_repeated_menu_are_left_out_too():
    text = OPEN_MENU.format(popup=" 26 menu (focusable) View\n~\t28 menu item (on, focusable) Status bar").replace("Full tree for this scope:\n", "")
    assert "28 menu item" not in live_brain.slim(text) and "24 menu item" in live_brain.slim(text)


@pytest.mark.parametrize("popup", ["26 menu (focusable) Text\n\t27 menu item (focusable) Copy",
                                   "26 menu (focusable) View\n\t27 menu item (focusable) Word wrap\n\t28 menu item (focusable) Status bar"])
def test_a_menu_with_rows_of_its_own_stays(popup):
    assert all(row.strip() in live_brain.slim(OPEN_MENU.format(popup=popup)) for row in popup.split("\n"))


def test_a_control_in_a_later_part_is_found_by_its_name():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Send feedback")]])
    history = [SYSTEM, {"role": "user", "content": "Send feedback on this page"}]
    ask(b, history)
    history += result("c1", long_page(), png(10, 10))
    assert "app.element(400).click()" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize(("target", "code"), [({"at": [500, 500]}, "app.element("), ({"element": 7}, "app.element(400)")])
def test_a_click_the_model_aimed_is_not_moved_to_a_control_it_was_not_shown(target, code):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Send feedback on this", **target)]])
    history = [SYSTEM, {"role": "user", "content": "Send feedback on this page"}]
    ask(b, history)
    history += result("c1", long_page(), png(10, 10))
    assert code not in ask(b, history).calls[0]["args"]["code"]


def test_a_press_takes_the_control_the_model_was_shown_over_one_of_the_same_name_it_was_not():
    b = brain([[act(1, "look", app=1)], [act(2, "press", app=1, names=["Reply"])]])
    history = [SYSTEM, {"role": "user", "content": "Reply"}]
    ask(b, history)
    history += result("c1", long_page().replace("0 window Page", "0 window Page\n\t900 button Reply") + "\n\t901 button Reply",
                      png(10, 10))
    assert "app.element(900).click()" in ask(b, history).calls[0]["args"]["code"]


def test_a_name_in_two_parts_the_model_read_is_refused_as_not_the_only_one():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1, part=2)], [act(3, "press", app=1, names=["Reply"])],
               [act(4, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": "Reply"}]
    tree = long_page().replace("0 window Page", "0 window Page\n\t900 button Reply") + "\n\t901 button Reply"
    ask(b, history)
    history += result("c1", tree, png(10, 10))
    ask(b, history)
    history += result("c2", tree, png(10, 10))
    code = ask(b, history).calls[0]["args"].get("code", "")
    assert "element(900)" not in code and "element(901)" not in code
    assert any("2 controls" in str(entry) for entry in sent())


@pytest.mark.parametrize("part", ["2", 2.0])
def test_a_part_may_be_written_as_text_or_a_decimal(part):
    assert live_brain.slim(long_page(), part) == live_brain.slim(long_page(), 2) != live_brain.slim(long_page())


def test_a_new_connection_gets_the_part_the_model_read_last():
    b = brain([[act(1, "look", app=1, part=2)], [act(2, "click", app=1, title="Send feedback", element=400)]])
    history = [SYSTEM, {"role": "user", "content": "Send feedback on this page"}]
    ask(b, history)
    history += result("c1", long_page(), png(10, 10))
    ask(b, history)
    assert "400 button Send feedback" in asyncio.run(b._stored_tree(1, "Tree: changes"))
    assert "400 button Send feedback" in live_brain.recap(history, b._names, b._args)[0]


def test_a_long_list_of_changes_says_that_a_look_reads_the_window():
    changes = live_brain.slim(long_page().replace("Tree: full", "Tree: changes"))
    assert "part=" not in changes and "Call look with this app" in changes.splitlines()[-1]


LATE_ERROR = "ComputerUseError: click [Window 0 / Element 7]: The window did not answer.\nEffect: possible"


@pytest.mark.parametrize("kind", ["Tree: full", "Tree: changes"])
def test_an_error_after_a_long_tree_is_told_whole_with_every_part(kind):
    tree = long_page().replace("Tree: full", kind)
    for part in (None, 2, 9):
        given = live_brain.slim(f"{tree}\n\nImage: Window 0\n{LATE_ERROR}", part)
        assert given == "Image: Window 0\n" + LATE_ERROR + "\n" + live_brain.slim(tree, part)


def test_an_error_after_a_tree_that_just_fits_does_not_make_it_two_parts():
    tree = long_page(200)
    tree += "x" * (live_brain.RESULT_KEEP - len(live_brain.slim(tree)) - 20)
    assert len(live_brain.slim(tree)) == live_brain.RESULT_KEEP - 20 and "part 1" not in live_brain.slim(tree)
    assert live_brain.slim(f"{tree}\n{LATE_ERROR}") == LATE_ERROR + "\n" + live_brain.slim(tree)


def test_a_very_long_text_after_a_tree_is_cut_as_the_rest():
    text = long_page() + "\n" + "word " * 4000
    given = [live_brain.slim(text, n) for n in range(1, 5)]
    assert all(len(one) < live_brain.RESULT_KEEP + 400 for one in given) and given[0].startswith("Window 0")
    assert sum(one.count("word") for one in given) == 4000


@pytest.mark.parametrize("mark", ["~", "+", "-", " "])
def test_an_error_after_a_long_list_of_marked_changes_is_told(mark):
    changes = "Tree: diff\n" + "\n".join(f"{mark}\t{n} link Story number {n} of the day" for n in range(1, 500))
    given = live_brain.slim(f"{changes}\n{LATE_ERROR}")
    assert given == LATE_ERROR + "\n" + live_brain.slim(changes)


@pytest.mark.parametrize("last", ["31 text (focusable, reports focus)", "\nWindow 1, App: \"Browser\"\nTree: full\n9 dialog Save changes?"])
@pytest.mark.parametrize("rows", [5, 400])
def test_a_new_connection_is_given_an_element_at_the_edge_that_comes_last(rows, last):
    b = brain([])
    asyncio.run(b._keep_tree(1, f"{long_page(rows)}\n{last}\n\n{LATE_ERROR}", 9))
    stored = asyncio.run(b._stored_tree(1, "Tree: changes"))
    assert stored.count(last.split("\n")[-1]) == 1 and "The window did not answer." not in stored


def test_a_new_connection_is_not_given_the_error_that_followed_an_older_tree():
    for tree in (long_page(), long_page(5), "Tree: full\n0 window Story number 1 of"):
        b = brain([])
        asyncio.run(b._keep_tree(1, f"{tree}\n\n{LATE_ERROR}"))
        stored = asyncio.run(b._stored_tree(1, "Tree: changes"))
        assert "Story number 1 of" in stored and "The window did not answer." not in stored


@pytest.mark.parametrize("kind", ["Tree: full", "Tree: changes"])
def test_the_model_is_told_that_its_action_failed_in_a_long_window(kind):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, at=[500, 500], title="Open it")],
               [act(3, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": "Open it"}]
    ask(b, history)
    history += result("c1", long_page(), png(10, 10))
    ask(b, history)
    history += result("c2", long_page().replace("Tree: full", kind) + "\n\n" + LATE_ERROR, png(10, 10))
    ask(b, history)
    assert any("The window did not answer." in str(entry) and "Effect: possible" in str(entry) for entry in sent())


def test_an_earlier_result_in_a_recap_still_begins_with_its_window():
    calls = [act(1, "look", app=1), act(2, "look", app=1)]
    b = brain([[call] for call in calls])
    history = [SYSTEM, {"role": "user", "content": "Read it"}]
    for call_id in ("c1", "c2"):
        ask(b, history)
        history += result(call_id, long_page() + "\n\nImage: Window 0", png(10, 10))
    assert '[result] Window 0, App: "Browser"' in live_brain.recap(history, b._names, b._args)[0]


def test_a_look_at_a_later_part_gives_the_controls_the_first_left_out():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1, part=2)],
               [act(3, "click", app=1, title="Send feedback", element=400)]])
    history = [SYSTEM, {"role": "user", "content": "Send feedback on this page"}]
    ask(b, history)
    history += result("c1", long_page(), png(10, 10))
    again = ask(b, history).calls[0]["args"]["code"]
    assert again == "app = computer.app(1)\n" + live_brain.LOOK
    history += result("c2", long_page(), png(10, 10))
    ask(b, history)
    outputs = {entry[1]: entry[2] for entry in sent() if entry[0] == "output"}
    assert "400 button Send feedback" not in outputs["c1"] and "400 button Send feedback" in outputs["c2"]


def test_the_agent_must_offer_computer_use():
    b = brain([])
    with pytest.raises(RuntimeError):
        asyncio.run(b.ask([SYSTEM, {"role": "user", "content": "x"}], [TOOLS[1]]))


def test_brain_client_hands_the_agent_computer_use_calls():
    pytest.importorskip("openjiuwen")
    b = brain([[act(1, "apps")]])
    client = live_brain.BrainClient(b)
    msg = asyncio.run(client.invoke([{"role": "system", "content": "S"}, {"role": "user", "content": "T"}], tools=TOOLS))
    assert msg.tool_calls[0].name == "computer_use"
    assert json.loads(msg.tool_calls[0].arguments)["code"] == "print(computer.list_apps())"


def test_an_app_without_a_window_is_refused_once_then_allowed():
    listing = ("[app=0 'portal' (running) · 0 windows,\n app=1 'gnome-calculator' (running) · 1 window 'Calculator',\n"
               " app=2 'Calculator']")
    b = brain([[act(1, "apps")], [act(2, "look", app=2)], [act(3, "look", app=1)], [act(4, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": "Use the calculator"}]
    ask(b, history)
    history += result("c1", listing)
    reply = ask(b, history)
    assert ("output", "c2", live_brain.NOT_RUNNING.format(app=2)) in sent() and "computer.app(1)" in reply.calls[0]["args"]["code"]
    history += result("c3", "w", png(10, 10))
    assert "computer.app(2)" in ask(b, history).calls[0]["args"]["code"]


def test_an_input_that_failed_is_not_told_as_sent():
    said = live_brain.slim("OUTCOME: unconfirmed - x\n\nWindow 0: x\nTree: unchanged\nComputerUseError: insert: Stopped.\nEffect: possible")
    assert said == ("The input may have been sent: look before repeating it.\nWindow 0: x\nTree: unchanged\n"
                    "ComputerUseError: insert: Stopped.\nEffect: possible")


def test_a_cut_action_is_told_with_the_limit_it_had_alone():
    said = live_brain.slim(code_loop.limit_note(30, False))
    assert said.startswith("Stopped after 30 s: a computer_use call may not run longer. The code's worker was reset")


def test_the_drivers_unconfirmed_paragraph_is_shortened():
    text = "OUTCOME: unconfirmed - the input may already have been delivered; never repeat.\n\nWindow 0: x"
    assert live_brain.slim(text).splitlines()[0] == "Sent. The picture below shows the window after it."


def test_a_record_shows_the_models_own_points_not_the_pixels_they_became():
    pic = png(1001, 501)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", at=[100, 500])], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "w", pic)
    code = ask(b, history).calls[0]["args"]["code"]
    history += [{"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "type": "function", "function": {
        "name": "computer_use", "arguments": json.dumps({"title": "Tick", "code": code})}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "ok"}]
    ask(b, [SYSTEM, {"role": "user", "content": "Task (compressed)"}] + history[2:])
    record = sent(1)[0][1]
    assert '"at": [100, 500]' in record and "(100, 250)" not in record


def test_a_new_connection_starts_from_the_record_with_no_question_to_the_model_before():
    pic = png(10, 10)
    b = brain([live_brain.Reply(calls=[act(1, "look", app=1)], input_tokens=live_brain.QwenWire.reopen_at + 1), [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick the unread rows"}]
    ask(b, history)
    assert ask(b, history + result("c1", "Tree: full\nw", pic)).calls[0]["id"] == "c2" and b.calls == 2
    assert sent(0) == [("text", "Tick the unread rows"), ("reply",), ("output", "c1", "Tree: full\nw"), ("picture", pic)]
    record = sent(1)[0][1]
    assert "[user] Tick the unread rows" in record and "Tree: full\nw" in record and "Give each computer_use" not in record


def test_a_new_connection_gets_the_windows_of_the_other_apps_read_too():
    gone = ["ComputerUseError: read [computer.app]: application is no longer running\nEffect: none", "ComputerUseError: click [Window 0]: Window identity no longer exists",
            "Sent.\nAfter action: no newly observed window entries; catalogue complete.\nOriginal window: closed.\nTree: diff",
            live_brain.HAS_CLOSED.format(window=0) + "\nTree: not expanded; directory only.", "Stopped."]
    said = ["Tree: full\n0 window List\n" + "\t1 text Momentum\n" * 400, "Tree: full\n0 window Rates\n\t2 text 7714", *["Tree: full\n0 window Gone"] * 6,
            *gone, "\n".join(f"app={n} 'App' (running) \u00b7 1 window 'App'" for n in range(1, 9)), "Tree: full\n0 window Shop"]
    calls = [*(act(app, "look", app=app) for app in range(2, 10)), *(act(app + 6, "click", app=app, title="Close", element=0) for app in range(5, 9)), act(15, "apps"), act(16, "apps")]
    b = brain([*([call] for call in calls), live_brain.Reply(calls=[act(17, "look", app=1)], input_tokens=FULL), [act(18, "apps")]])
    history, b._kept_ids = [SYSTEM, {"role": "user", "content": "Install what the list names"}], {"c4"}
    for one in said:
        history += result(ask(b, history).calls[0]["id"], one)
    assert ask(b, history).calls[0]["id"] == "c18" and len(FakeWire.opened) == 2
    listed, rates = (said[1] for said in sent(1) if said[0] == "text" and said[1].startswith("The tree of app"))
    assert "app 2," in listed and "text Momentum" in listed and "app 3," in rates and rates.endswith("2 text 7714")
    assert len(listed) < live_brain.QwenWire.reopen_at // 20 + 50 and re.search(r"\n\t1 text Momentum\n\[\d+ more characters are not shown\.\]$", listed)


@pytest.mark.parametrize("lost", [False, True])
def test_a_new_connection_is_told_which_actions_of_the_last_reply_were_not_run(lost):
    b = brain([[act(1, "look", app=1)], live_brain.Reply(calls=[act(2, "drag", app=1, title="Move the row", **{"from": [5, 5], "to": [5, 50]}),
               act(3, "click", app=1, title="Press OK", at=[50, 50])], input_tokens=FULL), *[ConnectionClosedOK("1000")] * lost,
               live_brain.Reply(calls=[act(4, "look", app=1)], input_tokens=FULL), [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Move the row"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n0 window Page\n\t3 button Open", png(10, 10))
    history += result(ask(b, history).calls[0]["id"], SENT + "\nTree: full\n0 window Form", png(10, 11))
    if lost:
        FakeWire.opened[0].output = None
    assert ask(b, history).calls[0]["id"] == "c4" and len(FakeWire.opened) == 2 + lost
    assert len(re.findall(r"\n\[you: click\] Press OK \[result\] Not run: ", sent(-1)[0][1])) == 1
    assert ask(b, history + result("c4", "Tree: full\n0 window Form")).calls[0]["id"] == "c5" and "Press OK" not in _words(-1)


CLICKED_TWICE = [act(n, "click", app=1, title="Tick", element=n) for n in (2, 3)]


@pytest.mark.parametrize("before, said, again, why", [
    ([act(2, "click", app=1, title="Save", element=3)], "Not run: the button is off.", act(9, "finish", answer="Done"), live_brain.REFUSED_LAST),
    ([act(2, "apps")], "app=1 'Shop' (running) \u00b7 1 window 'Shop'", act(9, "click", app=2, title="Buy", element=3), live_brain.NOT_RUNNING.format(app=2)),
    (CLICKED_TWICE, "Tree: full\n0 scroll area", act(9, "click", app=1, title="Archive", element=3), live_brain.NOT_SCROLLED)])
def test_a_new_connection_hears_again_what_is_refused_once_and_the_next_does_not(before, said, again, why):
    looks = [live_brain.Reply(calls=[act(n, "look", app=1)], input_tokens=FULL) for n in (4, 5)]
    b = brain([[act(1, "look", app=1)], before, [again], looks[0], [again], looks[1], [again], [act(6, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Do it"}]
    for one in ("Tree: full\n0 scroll area", said, *["Tree: full\n0 scroll area"] * 2):
        history += result(ask(b, history).calls[0]["id"], one)
    ask(b, history)
    assert [sent(i).count(("output", "c9", why)) for i in range(3)] == [1, 1, 0]


@pytest.mark.parametrize("closed, height, told", [(False, 10, 1), (True, 10, 1), (False, 11, 0)])
def test_a_new_connection_is_told_that_the_last_scroll_moved_nothing(monkeypatch, closed, height, told):
    async def output(self, call_id, text):
        raise ConnectionClosedOK("1000")

    b = brain([[act(1, "look", app=1)], live_brain.Reply(calls=[act(2, "scroll", app=1, title="Down", direction="down")], input_tokens=FULL), [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Read the list"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n0 window Page", png(10, 10))
    history += result(ask(b, history).calls[0]["id"], SENT + "\nTree: unchanged", png(10, 10))
    if closed:
        monkeypatch.setattr(FakeWire, "output", output)
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n0 window Page", png(10, height))
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    assert sent(1).count(("text", live_brain.UNMOVED)) == told


def test_a_reopened_connection_gets_the_stored_numbered_tree():
    # The driver gives later reads of a window in its session as what changed ("Tree: unchanged": no element numbers).
    # A new connection starts from a record whose last read is such a one: it gets the app's stored whole tree, once.
    pic, other = png(10, 10), png(10, 11)
    whole = 'Window 0: "Calculator"\nTree: full\n38 button 2\n44 button 3'
    unchanged = 'Action [dispatched]: #1 Window 0 / Element 38 / click.\nWindow 0: "Calculator"\nTree: unchanged'
    b = brain([[act(1, "look", app=1)],
               live_brain.Reply(calls=[act(2, "click", app=1, title="2", element=38)],
                                input_tokens=live_brain.QwenWire.reopen_at + 1),
               [act(3, "click", app=1, title="3", element=44)],
               [act(4, "click", app=1, title="2", element=38)]])
    history = [SYSTEM, {"role": "user", "content": "23"}]
    ask(b, history)
    history += result("c1", whole, pic)
    ask(b, history)
    history += result("c2", unchanged, other)
    history += result(ask(b, history).calls[0]["id"], "ComputerUseError: read: failed.")
    assert ask(b, history).calls[0]["id"] == "c3"  # on a new connection, from a record
    stored = [s[1] for s in sent(1) if s[0] == "text" and s[1].startswith(live_brain.STORED_TREE.format(app=1))]
    assert len(stored) == 1 and "38 button 2" in stored[0] and "44 button 3" in stored[0]
    assert not any(s[0] == "text" and s[1].startswith(live_brain.STORED_TREE[:30]) for s in sent(0))  # read it itself
    history += result("c3", unchanged, pic)
    ask(b, history)
    assert sum(1 for s in sent(1) if s[0] == "text" and s[1].startswith(live_brain.STORED_TREE.format(app=1))) == 1


def preamble_act():
    from openskydive_bridge import preamble
    return preamble.mode_preamble("act") + "\n\n"


def test_a_finish_after_a_scroll_is_asked_once_whether_the_list_ended():
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [act(2, "scroll", app=1, title="Down", direction="down")],
               [act(3, "finish", answer="early")], [act(4, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    reply = ask(b, history + result("c2", "w", png(10, 11)))
    assert ("output", "c3", live_brain.ENDS) in sent() and reply.text == "Done"


def test_a_finish_without_a_scroll_or_after_the_lists_end_is_not_asked():
    b = brain([[act(1, "apps")], [act(2, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    assert ask(b, history + result("c1", "apps")).text == "Done"
    assert not any(s[0] == "output" and s[2] == live_brain.ENDS for s in sent())
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [act(2, "scroll", app=1, title="Down", direction="down")],
               [act(3, "finish", answer="Done")]])
    ask(b, history)
    history2 = history + result("c1", "w", pic)
    ask(b, history2)
    assert ask(b, history2 + result("c2", "w", pic)).text == "Done"  # the unmoved picture showed the end


def test_a_scroll_that_moves_nothing_is_said_to_be_the_end():
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [act(2, "scroll", app=1, title="Down", direction="down")], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    ask(b, history + result("c2", "w", pic))
    assert sent()[-2:] == [("text", live_brain.UNMOVED), ("reply",)]


DONE = "OUTCOME: unconfirmed - may have been delivered.\n\nAction [dispatched]: #1 Window 0 / Element 3 / click."


def test_the_start_lists_the_apps_and_looks_at_the_one_window_without_a_model_call():
    listing = "[app=0 'portal' (running) · 0 windows,\n app=1 'gnome-calculator' (running) · 1 window 'Calculator']"
    pic = png(100, 50)
    b = brain([[act(1, "click", app=1, title="Press 1", element=3)]], start=True)
    history = [SYSTEM, {"role": "user", "content": "Add 2 and 3"}]
    first = ask(b, history).calls[0]
    assert first["args"]["code"] == "print(computer.list_apps())"
    history += result(first["id"], listing)
    second = ask(b, history).calls[0]
    assert second["args"]["code"] == "app = computer.app(1)\napp.read(view=\"both\", full=True)"
    history += result(second["id"], "Window 0\n3 button 1", pic)
    reply = ask(b, history)
    assert b.calls == 1 and b.handed == 2 and "computer.app(1)" in reply.calls[0]["args"]["code"]
    s = sent()
    assert s[0] == ("text", "Add 2 and 3")
    assert s[1][0] == "text" and s[1][1].startswith(live_brain.GIVEN["apps"]) and "gnome-calculator" in s[1][1]
    assert s[2] == ("text", live_brain.GIVEN["look"].format(app=1) + "\nWindow 0\n3 button 1")
    assert s[3] == ("picture", pic) and s[4] == ("reply",)
    assert not any(x[0] == "output" for x in s)


def test_the_start_leaves_the_choice_to_the_model_when_two_apps_have_windows():
    listing = "[app=1 'a' (running) · 1 window 'A',\n app=2 'b' (running) · 1 window 'B']"
    b = brain([[act(1, "look", app=2)]], start=True)
    history = [SYSTEM, {"role": "user", "content": "Use B"}]
    first = ask(b, history).calls[0]
    reply = ask(b, history + result(first["id"], listing))
    assert b.calls == 1 and reply.calls[0]["id"] == "c1"


def test_a_title_that_sends_ends_a_group():
    assert live_brain.ends_group("click", {"title": "Submit the form"})
    assert live_brain.ends_group("click", {"title": "Delete 旧草稿"})
    assert not live_brain.ends_group("click", {"title": "Press 7"})
    assert not live_brain.ends_group("key", {"key": "7"}) and live_brain.ends_group("key", {"key": "ctrl+a"})
    assert live_brain.ends_group("type", {"text": "x", "enter": True}) and live_brain.ends_group("scroll", {})


def test_went_through_needs_the_drivers_word():
    assert live_brain.went_through(DONE)
    assert not live_brain.went_through("ComputerUseError: window reference is unknown")
    assert not live_brain.went_through("Not run: the user chose Skip.")
    assert not live_brain.went_through("Stopped: the user paused the task. Action [dispatched]")


def test_pictures_can_be_sent_smaller_as_jpeg_while_points_use_the_drivers_size():
    pil = pytest.importorskip("PIL.Image")
    import io
    buf = io.BytesIO()
    pil.new("RGB", (2000, 1000), "white").save(buf, "PNG")
    big = base64.b64encode(buf.getvalue()).decode()
    small = live_brain.cheaper(big, 1000)
    assert live_brain.picture_size(small) == (1000, 500) and base64.b64decode(small)[:2] == b"\xff\xd8"
    assert live_brain.cheaper(big, 0) == big and live_brain.cheaper("not a picture", 1000) == "not a picture"
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="t", at=[500, 500])]],
              OPENSKYDIVE_BRAIN_PICTURE_MAX="1000")
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    code = ask(b, history + result("c1", "w", big)).calls[0]["args"]["code"]
    assert "(1000, 500)" in code  # 0-1000 grid on the driver's 2000x1000 picture
    assert live_brain.picture_size([x for x in sent() if x[0] == "picture"][0][1]) == (1000, 500)


def test_a_picture_too_big_for_the_realtime_server_is_sent_smaller():
    # The server closes the connection (1000) on a picture of about 256 KB base64 or more (Windows server,
    # 2026-12-21: 240 KB answered, 318 KB closed); a 1920x1080 window as PNG is often 1 MB.
    pil = pytest.importorskip("PIL.Image")
    import io
    import random
    rnd = random.Random(7)
    buf = io.BytesIO()
    pil.frombytes("RGB", (900, 700), bytes(rnd.getrandbits(8) for _ in range(900 * 700 * 3))).save(buf, "PNG")
    big = base64.b64encode(buf.getvalue()).decode()
    assert len(big) > live_brain.PICTURE_B64_MAX
    fitted = live_brain.within_limit(big)
    assert len(fitted) <= live_brain.PICTURE_B64_MAX and base64.b64decode(fitted)[:2] == b"\xff\xd8"
    w, h = live_brain.picture_size(fitted)
    assert abs(w / h - 900 / 700) < 0.02
    small = io.BytesIO()
    pil.new("RGB", (300, 200), "white").save(small, "PNG")
    tiny = base64.b64encode(small.getvalue()).decode()
    assert live_brain.within_limit(tiny) == tiny and live_brain.within_limit("not a picture") == "not a picture"
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    ask(b, history + result("c1", "w", big))
    assert all(len(x[1]) <= live_brain.PICTURE_B64_MAX for x in sent() if x[0] == "picture")


def steps(i, app, *actions):
    return {"id": f"c{i}", "name": "steps", "args": {"app": app, "actions": list(actions)}}


def test_a_steps_call_takes_only_actions_on_its_app():
    b = brain([[act(1, "look", app=1)], [steps(2, 1, {"do": "look", "title": "x"})], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    assert ask(b, history + result("c1", "w", png(10, 10))).calls[0]["id"] == "c3"
    assert any(x[0] == "output" and x[1] == "c2" and x[2].startswith("Not run: steps takes") for x in sent())


@pytest.mark.parametrize("said, spoken", [
    ("\n".join(["Action [dispatched]: #1"] * 4), [{"role": "user", "content": live_brain.STEERING + "Use the blue one"}]),
    ("Action [dispatched]: #1\nComputerUseError: click [Window 0 / Element 41]: element is disabled\nEffect: none", [])])
def test_the_model_is_told_of_each_action_of_a_long_group_that_was_dropped(said, spoken):
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *({"do": "click", "title": f"Press {n}", "element": 40 + n} for n in range(6)))], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n" + "\n".join(f"\t{40 + n} button {n}" for n in range(6)), png(10, 10))
    ask(b, history + result(ask(b, history).calls[0]["id"], said) + spoken)
    told = next(s[2] for s in sent() if s[0] == "output" and s[1] == "c2")
    assert told.endswith(f"5. Press 4: {live_brain.DROPPED}\n6. Press 5: {live_brain.DROPPED}")


def test_several_actions_in_one_reply_run_as_one_call_with_their_titles_and_one_picture():
    pic, older = png(1001, 501), png(1001, 502)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Press 1", element=36), act(3, "click", app=1, title="Press 2", element=38),
                act(4, "click", app=1, title="Press =", at=[500, 500])],
               [act(5, "finish", answer="12")]])
    history = [SYSTEM, {"role": "user", "content": "Type 12"}]
    ask(b, history)
    history += result("c1", "w", earlier(pic))
    calls = ask(b, history).calls
    assert calls == [{"id": "c2~g", "name": "computer_use", "args": {
        "title": "Press 1; Press 2; Press =",
        "code": "app = computer.app(1)\nimport time\napp.element(36).click()\napp.element(38).click()\n"
                "time.sleep(0.25)\napp.click(at=app.point((500, 250), window=0))\n" + live_brain.AFTER}}]
    history += result("c2~g", DONE) + [{"role": "user", "content": [
        {"type": "text", "text": "Image loaded from mcp: Image 1.1"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + older}},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + pic}}]}]
    assert ask(b, history).text == "12" and b.calls == 3
    s = sent()
    tail = s[s.index(("reply",), 3) + 1:]
    assert tail[:4] == [("output", "c2", live_brain.GROUP_DONE), ("output", "c3", live_brain.GROUP_DONE),
                        ("output", "c4", live_brain.slim(DONE)), ("picture", pic)]
    assert ("picture", older) not in s


def test_a_group_ends_at_an_action_that_changes_the_picture_and_finish_waits(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [act(2, "type", app=1, title="Type the name", element=5, text="Ada"),
                act(3, "key", app=1, title="Press Enter", key="Return"),
                act(4, "click", app=1, title="Tick", at=[10, 10]), act(5, "finish", answer="done")],
               [act(6, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Fill"}]
    ask(b, history)
    history += result("c1", "w", pic)
    call = ask(b, history).calls[0]
    assert call["id"] == "c2~g" and call["args"]["code"].count("app = computer.app(1)") == 1
    assert 'type_text("Ada")\napp.press_key("Return")' in call["args"]["code"]
    history += result("c2~g", DONE, pic)
    ask(b, history)
    s = sent()
    assert ("output", "c4", live_brain.AFTER_CHANGE.format(title="Press Enter")) in s
    assert ("output", "c5", live_brain.FINISH_LATER) in s


def test_a_step_that_submits_is_held_for_a_call_of_its_own_aimed_at_the_new_picture():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Tick A", element=1), act(3, "click", app=1, title="Tick B", element=2),
                act(4, "click", app=1, title="Submit the form", element=3)],
               [act(5, "click", app=1, title="Submit the form", element=3)],
               [act(6, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    first = ask(b, history).calls
    assert [c["id"] for c in first] == ["c2~g"] and first[0]["args"]["title"] == "Tick A; Tick B"
    assert "Submit" not in first[0]["args"]["code"] and "app.read(" in first[0]["args"]["code"]
    history += result("c2~g", DONE, png(100, 101))
    second = ask(b, history).calls
    assert second[0]["id"] == "c5" and second[0]["args"]["title"] == "Submit the form" and b.calls == 3
    history += result("c5", "Not run: the user chose Skip. Do something else, or finish.")
    assert ask(b, history).calls[0]["id"] == "c6"
    s = sent()
    assert ("output", "c3", live_brain.slim(DONE)) in s and ("output", "c4", live_brain.ASK_LATER) in s
    assert ("picture", png(100, 101)) in s
    assert ("output", "c5", "Not run: the user chose Skip. Do something else, or finish.") in s


def test_a_step_the_gate_asks_about_is_never_batched_whatever_its_first_word_or_the_titles_length():
    pic = png(1000, 1000)
    long = "x" * 119
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title=long, at=[10, 10]), act(3, "click", app=1, title=long, at=[20, 10]),
                act(4, "click", app=1, title=long, at=[30, 10]), act(5, "click", app=1, title=long, at=[40, 10]),
                act(6, "click", app=1, title="Click the Send button", at=[50, 10])],
               [act(7, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    call = ask(b, history).calls[0]
    assert "Send" not in call["args"]["title"] and call["args"]["title"].count(long) == 4
    assert "(50, 10)" not in call["args"]["code"]
    history += result(call["id"], DONE, earlier(pic))
    ask(b, history)
    assert ("output", "c6", live_brain.ASK_LATER) in sent()


def test_a_long_group_is_cut_into_calls_of_a_few_actions():
    pic = png(1000, 1000)
    keys = [{"do": "click", "title": f"Press {i}", "element": i} for i in range(1, 11)]
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *keys)], [act(3, "finish", answer="ok")]])
    history = [SYSTEM, {"role": "user", "content": "Type"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ids = []
    for _ in range(3):
        call = ask(b, history).calls[0]
        ids.append(call["id"])
        assert call["args"]["code"].count(".click()") <= live_brain.FUSE_MOST
        history += result(call["id"], DONE, earlier(pic))
    assert ids == ["c2~1~g", "c2~5~g", "c2~9~g"] and b.calls == 2
    assert ask(b, history).text == "ok"
    assert [said[1] for said in sent() if said[0] == "picture"] == [pic, earlier(pic)]


def test_a_refused_group_call_says_so_and_what_comes_after_it_does_not_run():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Tick A", element=1), act(3, "click", app=1, title="Tick B", element=2),
                act(4, "click", app=1, title="Delete them", element=3)],
               [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2~g", "Not run: the user chose Skip. Do something else, or finish.")
    assert ask(b, history).calls[0]["id"] == "c5"
    s = sent()
    assert ("output", "c2", live_brain.FUSED_FAILED) in s
    assert ("output", "c3", "Not run: the user chose Skip. Do something else, or finish.") in s
    assert ("output", "c4", live_brain.ASK_LATER) in s


def test_a_new_instruction_stops_a_group():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="A", element=1), act(3, "click", app=1, title="Send it", element=2)],
               [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    assert ask(b, history).calls[0]["id"] == "c2"
    history += result("c2", DONE) + [{"role": "user", "content": "Stop that, do X"}]
    assert ask(b, history).calls[0]["id"] == "c4"
    assert ("output", "c3", live_brain.ASK_LATER) in sent() and ("text", "Stop that, do X") in sent()


def test_a_steps_call_is_one_call_answered_once_with_a_line_per_action():
    pic = png(1001, 501)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "click", "title": "Press 1", "element": 36},
                      {"do": "click", "title": "Press 2", "element": 38},
                      {"do": "click", "title": "Press =", "at": [500, 500]})],
               [act(3, "finish", answer="12")]])
    history = [SYSTEM, {"role": "user", "content": "Type 12"}]
    ask(b, history)
    history += result("c1", "w", earlier(pic))
    call = ask(b, history).calls[0]
    assert call["id"] == "c2~1~g" and call["args"]["title"] == "Press 1; Press 2; Press ="
    history += result(call["id"], DONE, pic)
    assert ask(b, history).text == "12"
    outs = [x for x in sent() if x[0] == "output"]
    assert outs == [("output", "c1", "w"), ("output", "c2", "1. Press 1: done.\n2. Press 2: done.\n3. Press =: "
                                            + live_brain.slim(DONE))]
    assert [v[1] for v in sent() if v[0] == "picture"] == [earlier(pic), pic]


def test_a_steps_call_stops_at_enter_and_at_a_failure_and_says_which_did_not_run():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "type", "title": "Type Ada", "element": 5, "text": "Ada"},
                      {"do": "key", "title": "Press Enter", "key": "Return"},
                      {"do": "click", "title": "Tick", "at": [10, 10]})],
               [steps(3, 1, {"do": "click", "title": "A", "element": 1}, {"do": "click", "title": "B", "element": 2},
                      {"do": "click", "title": "Submit", "element": 3})],
               [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Fill"}]
    ask(b, history)
    history += result("c1", "w", pic)
    assert ask(b, history).calls[0]["id"] == "c2~1~g"
    history += result("c2~1~g", DONE, pic)
    assert ask(b, history).calls[0]["id"] == "c3~1~g"
    history += result("c3~1~g", "ComputerUseError: element 2 is gone")
    assert ask(b, history).calls[0]["id"] == "c4"
    outs = {x[1]: x[2] for x in sent() if x[0] == "output"}
    assert outs["c2"].splitlines()[0] == "1. Type Ada: done."
    assert outs["c2"].splitlines()[-1] == "3. Tick: " + live_brain.AFTER_CHANGE.format(title="Press Enter")
    assert outs["c3"].splitlines() == ["1. A: " + live_brain.FUSED_FAILED, "2. B: ComputerUseError: element 2 is gone",
                                       "3. Submit: " + live_brain.ASK_LATER]


def test_an_archive_after_picking_rows_before_any_scroll_is_sent_back_once():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "click", "title": "Tick row 1", "at": [10, 10]},
                      {"do": "click", "title": "Tick row 2", "at": [10, 20]})],
               [act(3, "click", app=1, title="归档所选", at=[50, 5])],
               [act(4, "scroll", app=1, title="Scroll down", direction="down")]])
    history = [SYSTEM, {"role": "user", "content": "Archive the unread"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2~1~g", DONE + "\n1 scroll area", earlier(pic))
    assert ask(b, history).calls[0]["id"] == "c4"
    assert ("output", "c3", live_brain.NOT_SCROLLED) in sent()


def test_a_save_after_picking_is_not_sent_back():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "click", "title": "Pick red", "at": [10, 10]},
                      {"do": "click", "title": "Pick the tool", "at": [10, 20]})],
               [act(3, "click", app=1, title="Save the board", at=[50, 5])]])
    history = [SYSTEM, {"role": "user", "content": "Draw"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2~1~g", DONE, earlier(pic))
    assert ask(b, history).calls[0]["id"] == "c3"


def test_a_final_answer_that_says_the_result_is_off_is_sent_back_once():
    b = brain([[act(1, "apps")], [act(2, "finish", answer="12 times 7 is 84, but the display reads 91")],
               [act(3, "finish", answer="Still 91: the key does not work")]])
    history = [SYSTEM, {"role": "user", "content": "12*7"}]
    ask(b, history)
    reply = ask(b, history + result("c1", "apps"))
    assert ("output", "c2", live_brain.OFF) in sent() and reply.text == "Still 91: the key does not work"
    b = brain([[act(1, "apps")], [act(2, "finish", answer="已归档 14 项，已读工单未被勾选")]])
    ask(b, history)
    assert ask(b, history + result("c1", "apps")).text.startswith("已归档")


class ConnectionClosedOK(Exception):
    pass


@pytest.mark.parametrize("failure", [ConnectionClosedOK("received 1000 (OK)"), TimeoutError()])
@pytest.mark.parametrize("said, looks", [("w", True), ("Window 1\nTree: full\n7 button Old", False)])
def test_a_connection_the_server_closes_or_a_reply_that_never_came_is_opened_again_from_a_record_once(failure, said, looks):
    pic, new = png(10, 10), png(10, 11)
    b = brain([[act(1, "look", app=1)], failure, [act(2, "apps")]])
    real = FakeWire.reply

    async def reply(self, timeout):
        if self.replies and isinstance(self.replies[0], Exception):
            self.sent.append(("reply",))
            raise self.replies.pop(0)
        return await real(self, timeout)

    FakeWire.reply = reply
    try:
        history = [SYSTEM, {"role": "user", "content": "Task"}]
        ask(b, history)
        history += result("c1", said, pic)
        look = ask(b, history).calls[0]
        if not looks:
            assert look["id"] == "c2"
        else:
            assert "app.read(" in look["args"]["code"] and "full=True" in look["args"]["code"] and len(FakeWire.opened) == 1
            history += result(look["id"], "Window 1\nTree: full\n9 button New", new)
            assert ask(b, history).calls[0]["id"] == "c2"
    finally:
        FakeWire.reply = real
    assert len(FakeWire.opened) == 2 and b.calls == 2
    assert sent(1)[0][1].startswith(live_brain.EARLIER) and ("picture", new if looks else pic) in sent(1)
    assert "9 button New" in str(sent(1)) or not looks


def test_an_action_that_just_failed_is_not_run_again_unchanged():
    pic = png(100, 100)
    drag = {"from": [370, 998], "to": [780, 999]}
    b = brain([[act(1, "look", app=1)], [act(2, "drag", app=1, title="Draw", **drag)],
               [act(3, "drag", app=1, title="Draw it", **drag)], [act(4, "drag", app=1, title="Draw", **{
                   "from": [370, 600], "to": [780, 800]})]])
    history = [SYSTEM, {"role": "user", "content": "Draw"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2", "ComputerUseError: coordinates are in the screenshot ruler margin\nEffect: none")
    assert ask(b, history).calls[0]["id"] == "c4"
    assert ("output", "c3", live_brain.REPEATED.format(
        error="ComputerUseError: coordinates are in the screenshot ruler margin")) in sent()


def test_a_click_at_a_point_that_changes_nothing_is_said_so():
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", at=[300, 500])],
               [act(3, "click", app=1, title="Tick", element=4)], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2", DONE, pic)
    unanswered(b, history, pic)
    assert sent()[-2:] == [("text", live_brain.NO_EFFECT), ("reply",)]
    history += result("c3", DONE, pic)
    unanswered(b, history, pic)
    assert sent().count(("text", live_brain.NO_EFFECT)) == 1  # an element click is not judged by pixels


TICK = "Tree: full\n\t4 button Tick\n\t5 button Tock\n\t6 text field (text-input) Name"


def silent_click(*later, click=None):
    """A brain whose click has shown nothing yet, and the history up to there."""
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], [click or act(2, "click", app=1, title="Tick", element=4)], *later])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, pic)
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", pic)
    return b, history


def test_a_click_is_read_again_twice_before_the_model_hears_that_it_did_nothing():
    b, history = silent_click([act(3, "apps")], click=act(2, "click", app=1, title="Tick", at=[300, 500]))
    slept = []
    while (call := ask(b, history).calls[0])["id"] != "c3":
        assert b.hands_over() and sent()[-1] == ("reply",)  # the model has not been told of the click yet
        slept += re.findall(r"time\.sleep\(([\d.]+)\)", call["args"]["code"])
        history += result(call["id"], "Tree: unchanged", png(10, 10))
    assert slept == ["1", "1.5"]
    told = sent()[len(sent()) - 5:]
    assert [said[0] for said in told] == ["output", "text", "picture", "text", "reply"] and told[3] == ("text", live_brain.NO_EFFECT)
    assert told[1] == ("text", "The window at least 3 s after that click (read for you):\nTree: unchanged")


@pytest.mark.parametrize("final", [shop_window(), shop_window((50, 50, 51, 70))])
@pytest.mark.parametrize("steered", [True, False])
@pytest.mark.parametrize("waits, ripple", [(0, False), (1, False), (2, False), (1, True), (2, True)])
def test_a_point_click_can_change_only_the_controls(waits: int, ripple: bool, steered: bool, final: str) -> None:
    plain = shop_window()
    click = act(2, "click", app=1, title="Add", at=[100, 100])
    b = brain([[act(1, "look", app=1)], [click], [act(3, "finish", answer="Added")], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n\t4 unknown Value: Mugs: 0", plain)
    call = ask(b, history).calls[0]
    for index in range(waits):
        history += result(call["id"], (DONE if index == 0 else "") + "\nTree: unchanged", plain)
        if ripple and index == 0:
            history[-1] = two_pictures(shop_window((50, 30, 90, 50)), plain)
        call = ask(b, history).calls[0]
        assert call["id"].startswith("osk_wait")
    history += result(call["id"], (DONE if waits == 0 else "") + "\nTree: diff\n~\t4 unknown Value: Mugs: 1", final)
    if steered:
        history.append({"role": "user", "content": "[STEERING] Thanks"})
    assert ask(b, history).text == "Added"
    assert not any(live_brain.NO_EFFECT in str(item) or live_brain.MISSED in str(item) for item in sent())


@pytest.mark.parametrize("rejected", ["ComputerUseError: click: disabled\nEffect: none", "Not run: interrupted"])
def test_a_key_after_a_rejected_click_gets_no_click_wait(rejected: str) -> None:
    b, history = silent_click([act(3, "key", app=1, title="Enter", key="Return")], [act(4, "apps")])
    history.pop()
    history[-1]["content"] = rejected
    assert ask(b, history).calls[0]["id"] == "c3"
    history += result("c3", "Action [dispatched]: #1 Window 0 / pressKey.\nTree: unchanged", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c4"


def test_a_failed_final_click_cannot_use_an_earlier_dispatch_in_the_group() -> None:
    group = steps(2, 1, {"do": "click", "title": "Tick", "element": 4}, {"do": "click", "title": "Tock", "element": 5})
    b, history = silent_click([act(3, "apps")], click=group)
    history[-2]["content"] = DONE + "\nComputerUseError: click: disabled\nEffect: none"
    assert ask(b, history).calls[0]["id"] == "c3"


def test_a_read_error_after_the_click_does_not_cancel_its_wait() -> None:
    b, history = silent_click([act(3, "apps")])
    history[-2]["content"] = DONE + "\nComputerUseError: window read failed"
    assert ask(b, history).calls[0]["id"].startswith("osk_wait")


@pytest.mark.parametrize("failed", [0, 1])
def test_recovery_uses_the_same_two_reads_as_the_wait(failed: int) -> None:
    b, history = silent_click([act(3, "apps")])
    for index in range(2):
        call = ask(b, history).calls[0]
        assert call["id"].startswith("osk_look" if index > failed else "osk_wait")
        if index == failed:
            history += result(call["id"], "ComputerUseError: window reference is unknown")
        else:
            history += result(call["id"], "Tree: unchanged", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c3"


def test_an_answer_in_the_list_alone_ends_the_wait():
    b, history = silent_click([act(3, "apps")])
    history += result(ask(b, history).calls[0]["id"], "Tree: diff\n~\t5 button Tocked", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c3"


@pytest.mark.parametrize("clicked, wide, waits", [
    ({"element": 4}, 60, True), ({"element": 4}, 160, True), ({"element": 4}, 161, False),  # up to 12% of the window
    ({"element": 6}, 60, False), ({"at": [10, 10]}, 60, False), ({"element": 77}, 60, False)])
def test_a_buttons_own_new_look_is_no_answer_but_a_text_fields_or_a_points_is(clicked, wide, waits):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Go", **clicked)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, painted((250, 250, 250), wide))
    ask(b, history)
    history += result("c2", DONE + "\nTree: unchanged", painted((200, 200, 200), wide))
    assert (ask(b, history).calls[0]["id"] != "c3") is waits


@pytest.mark.parametrize("between", [0, live_brain.FUSE_MOST])  # in one call and in two
def test_the_last_click_of_a_group_decides_what_counts_as_its_answer(between):
    clicks = [{"do": "click", "title": "Name", "element": 6}, *[{"do": "type", "text": "x"}] * between, {"do": "click", "title": "Tick", "element": 4}]
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *clicks)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, painted((250, 250, 250), 60))
    for _ in range(2 if between else 1):
        history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", painted((200, 200, 200), 60))
    assert b.calls == 2 and ask(b, history).calls[0]["id"] != "c3"  # the button's own new look, not the text field's focus


def painted(button: tuple[int, int, int], wide: int) -> str:
    """A window with a button of this colour."""
    out, window = io.BytesIO(), Image.new("RGB", (200, 200), (255, 255, 255))
    window.paste(button, (20, 20, 20 + wide, 50))
    window.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def pictures():
    return [said[1] for said in sent() if said[0] == "picture"]


def test_an_answer_that_shows_only_for_a_moment_reaches_the_model():
    plain, ticked = painted((250, 250, 250), 60), painted((0, 200, 0), 60)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", element=4)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain)
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", ticked)
    assert unanswered(b, history, plain).calls[0]["id"] == "c3"
    assert pictures() == [plain, ticked]  # the last one the model gets, as it looks as before the click again
    assert [said[1] for said in sent() if said[0] == "text"][-1] == live_brain.WENT_BACK.format(seconds=3.0) + "\nTree: unchanged"


@pytest.mark.parametrize("aim", [{"title": "Tick", "at": [300, 500]}, {"title": "Tick"}])
def test_a_click_that_the_brain_gives_a_number_is_judged_as_one_on_that_control(aim):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, **aim)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, painted((250, 250, 250), 60))
    call = ask(b, history).calls[0]
    assert "app.element(4).click()" in call["args"]["code"]
    history += result(call["id"], DONE + "\nTree: unchanged", painted((200, 200, 200), 60))
    assert ask(b, history).calls[0]["id"] != "c3"


def two_pictures(*both):
    images = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture}} for picture in both]
    return {"role": "user", "content": [{"type": "text", "text": "Images loaded by tool results:"}, *images]}


def test_the_first_of_two_pictures_after_a_click_is_kept_when_only_it_shows_something_new():
    b, history = silent_click([act(3, "apps")])
    history[-1] = two_pictures(png(10, 11), png(10, 10))
    assert unanswered(b, history, png(10, 10)).calls[0]["id"] == "c3" and pictures() == [png(10, 10), png(10, 11)]


def test_a_point_that_only_rippled_counts_as_missed():
    points = [act(n, "click", app=1, title="Go", at=[300, y]) for n, y in ((2, 500), (4, 700), (5, 900))]
    b, history = silent_click([act(3, "finish", answer="Added")], [points[1]], [points[2]], [act(6, "apps")], click=points[0])
    history[-1] = two_pictures(png(10, 11), png(10, 10))
    assert unanswered(b, history, png(10, 10)).calls[0]["id"] == "c4" and ("output", "c3", live_brain.MISSED) in sent()
    history += [*result("c4", DONE + "\nTree: unchanged"), two_pictures(png(10, 11), png(10, 10))]
    history += result(unanswered(b, history, png(10, 10)).calls[0]["id"], DONE + "\nTree: unchanged", png(10, 10))
    assert unanswered(b, history, png(10, 10)).calls[0]["id"] == "c6"
    assert ("text", live_brain.NO_EFFECT) in sent()  # and names no point as one that worked


@pytest.mark.parametrize("tokens", [0, live_brain.QwenWire.reopen_at + 1])
def test_the_same_click_is_not_made_a_third_time_when_the_window_went_back_each_time(tokens):
    plain, ticked = painted((250, 250, 250), 60), painted((0, 200, 0), 60)
    twice, thrice = ([act(n, "click", app=1, title="Tick", element=4)] for n in (3, 4))
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", element=4)], live_brain.Reply(calls=twice, input_tokens=tokens), thrice,
               [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain)
    ask(b, history)
    for call_id in ("c2", "c3"):
        history += result(call_id, DONE + "\nTree: unchanged", ticked)
        reply = unanswered(b, history, plain)
    assert "element(4).click()" not in reply.calls[0]["args"]["code"]  # a look, as the same click was made twice
    if tokens:
        again = ask(b, history + result(reply.calls[0]["id"], TICK, plain))
        assert "element(4).click()" not in again.calls[0]["args"]["code"] and live_brain.DONE_BEFORE.strip() in sent(1)[0][1]
        return
    told = [said[1] for said in sent() if said[0] == "text" and "looks as it did" in said[1]]
    assert [words.startswith(live_brain.DONE_BEFORE) for words in told] == [False, True]
    assert pictures() == [plain, ticked, ticked]


def test_a_click_after_an_answer_that_went_away_is_waited_for():
    plain, ticked = painted((250, 250, 250), 60), painted((0, 200, 0), 60)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", element=4)],
               [act(3, "click", app=1, title="Go", at=[300, 500])], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain)
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", ticked)
    history += result(unanswered(b, history, plain).calls[0]["id"], DONE + "\nTree: unchanged", plain)
    assert ask(b, history).calls[0]["id"].startswith("osk_wait") and b.calls == 3


@pytest.mark.parametrize("ended, seconds", [(["Stopped: paused"], 0.5), (["Tree: unchanged", "Stopped: paused"], 1.5)])
def test_when_a_window_went_back_is_said_of_the_last_picture_there_is(ended, seconds):
    b, history = silent_click([act(3, "apps")])
    history[-1] = two_pictures(png(10, 11), png(10, 10))
    for text in ended:
        history += result(ask(b, history).calls[0]["id"], text, None if "Stopped" in text else png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c3" and pictures() == [png(10, 10), png(10, 11)]
    assert ("text", live_brain.WENT_BACK.format(seconds=seconds) + "\nStopped: paused") in sent()


def test_the_same_click_again_is_judged_by_its_last_picture():
    click = {"app": 1, "title": "Next", "at": [300, 500]}
    b, history = silent_click([act(3, "click", **click)], [act(4, "apps")], click=act(2, "click", **click))
    history[-1] = two_pictures(rippled := png(10, 11), png(10, 10))
    history += result(ask(b, history).calls[0]["id"], "Tree: unchanged", first := png(10, 12))
    history += [*result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged"), two_pictures(rippled, first)]
    history += result(ask(b, history).calls[0]["id"], "Tree: unchanged", second := png(10, 13))
    assert ask(b, history).calls[0]["id"] == "c4" and pictures()[1:] == [rippled, first, rippled, second]
    assert not any(live_brain.SAME_AGAIN in str(said) for said in sent())


def test_a_button_that_keeps_its_new_look_is_shown_once():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", element=4)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain := painted((250, 250, 250), 60))
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", pointed := painted((200, 200, 200), 60))
    assert unanswered(b, history, pointed).calls[0]["id"] == "c3" and pictures() == [plain, pointed]
    assert sent()[-3][1] == live_brain.AFTER_CLICK.format(seconds=3.0) + "\nTree: unchanged"


@pytest.mark.parametrize("early, words", [([png(10, 10)], [{"role": "user", "content": "[STEERING] Thanks"}]), ([png(10, 11), png(10, 10)], [])])
def test_a_late_answer_to_a_click_at_a_point_is_not_said_to_be_nothing(early, words):
    b, history = silent_click([act(3, "finish", answer="Added")], [act(4, "apps")], click=act(2, "click", app=1, title="Go", at=[300, 500]))
    history[-1] = two_pictures(*early)
    history += [*result(ask(b, history).calls[0]["id"], "Tree: unchanged", png(10, 12)), *words]
    assert ask(b, history).text == "Added" and pictures() == [png(10, 10), *early[:-1], png(10, 12)]
    assert not any(live_brain.NO_EFFECT in str(said) or live_brain.MISSED in str(said) for said in sent())
    assert ("text", live_brain.AFTER_CLICK.format(seconds=1.5) + "\nTree: unchanged") in sent()  # it did not go back


def test_a_pause_during_the_wait_leaves_the_model_the_picture_of_its_click():
    b, history = silent_click([act(3, "apps")])
    history += result(ask(b, history).calls[0]["id"], "Stopped: paused")
    assert ask(b, history).calls[0]["id"] == "c3" and pictures() == [png(10, 10)] * 2


def test_what_a_control_says_is_known_from_every_list_since_the_last_whole_one():
    b = brain([[act(1, "look", app=1)], *([act(n, "type", app=1, title="Type", element=6, text="x")] for n in (2, 3)),
               [act(4, "click", app=1, title="Tick", element=4)], [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    for call_id, listed in (("c1", TICK), ("c2", "Tree: diff\n~\t5 button Tocked"), ("c3", "Tree: diff\n~\t6 text field (text-input) xx")):
        assert ask(b, history).calls[0]["id"] == call_id
        history += result(call_id, DONE + "\n" + listed, png(10, 10))
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: diff\n~\t4 button (reports focus) Tick | 5 button Tocked", png(10, 10))
    assert ask(b, history).calls[0]["id"] != "c5"  # Tocked is no news


def test_the_look_before_a_new_connection_and_a_groups_first_calls_say_what_a_control_is(monkeypatch):
    plain, pointed = painted((250, 250, 250), 60), painted((200, 200, 200), 60)
    ticks = [{"do": "click", "title": "Tick", "element": n} for n in range(40, 41 + live_brain.FUSE_MOST)]
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, title="Type", element=6, text="x")], live_brain.Reply(text="note"),
               [steps(3, 1, *ticks)], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain)
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: unchanged", plain)
    monkeypatch.setattr(FakeWire, "pictures_at", 0)
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n" + "\n".join(f"\t{t['element']} checkbox [ ] Tick" for t in ticks), plain)
    first = ask(b, history).calls[0]["id"]
    monkeypatch.setattr(FakeWire, "pictures_at", 99)
    assert len(FakeWire.opened) == 2
    history += result(first, DONE + "\nTree: diff\n~\t43 checkbox [x] Tick", plain)
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: diff\n~\t43 checkbox [x] Tick | 44 checkbox [ ] Tick", pointed)
    assert ask(b, history).calls[0]["id"].startswith("osk_wait")


def test_what_a_control_said_before_a_driver_reset_is_forgotten():
    b, history = silent_click([act(3, "click", app=1, title="Pay", element=4)], [act(5, "apps")])
    history += result(ask(b, history).calls[0]["id"], RENUMBERED_SAID + "\nTree: full\n\t4 button Pay", png(10, 10))
    history += result(ask(b, history).calls[0]["id"], DONE + "\nTree: diff\n+\t5 button Tock", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c5"  # the new session's 5 is news, though the old one's said the same


def test_a_later_read_that_fails_is_followed_by_one_look():
    b, history = silent_click([act(3, "apps")])
    history += result(ask(b, history).calls[0]["id"], "ComputerUseError: window reference is unknown")
    look = ask(b, history).calls[0]
    assert look["args"]["code"] == "app = computer.app(1)\n" + live_brain.LOOK
    history += result(look["id"], "ComputerUseError: again")
    assert ask(b, history).calls[0]["id"] == "c3"  # not for ever


def test_a_driver_reset_during_the_wait_reaches_the_model_with_the_new_numbers():
    b, history = silent_click([act(3, "apps")])
    history += result(ask(b, history).calls[0]["id"], RENUMBERED_SAID + "\nTree: full\n\t4 button Pay now", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c3" and RENUMBERED_SAID in sent()[-3][1] and "4 button Pay now" in sent()[-3][1]


def test_a_whole_list_of_a_held_read_is_given_and_only_its_picture_kept_back():
    b, history = silent_click([act(3, "apps")])
    history += result(ask(b, history).calls[0]["id"], RENUMBERED_WINDOW, png(10, 10))
    last = ask(b, history).calls[0]
    assert last["args"]["code"].endswith(live_brain._read(3))
    history += result(last["id"], "Tree: unchanged", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c3"
    assert [said[0] for said in sent()[-5:]] == ["output", "text", "text", "picture", "reply"] and "Window 3" in sent()[-4][1]


@pytest.mark.parametrize("words", [[], [{"role": "user", "content": "[STEERING] The other one"}]])
def test_a_pause_or_the_persons_words_end_the_wait_at_once(words):
    b, history = silent_click([act(3, "apps")])
    history += [*result(ask(b, history).calls[0]["id"], "Stopped: paused" if not words else "Tree: unchanged",
                        png(10, 10) if words else None), *words]
    assert ask(b, history).calls[0]["id"] == "c3"


def test_a_click_that_was_not_sent_and_a_scroll_are_not_waited_for():
    b, history = silent_click([act(3, "scroll", app=1, title="Scroll", direction="down")], [act(4, "apps")])
    history[-2]["content"] = "ComputerUseError: element 4 is disabled\nEffect: none"
    assert ask(b, history).calls[0]["id"] == "c3"
    history += result("c3", DONE + "\nTree: unchanged", png(10, 10))
    assert ask(b, history).calls[0]["id"] == "c4" and ("text", live_brain.UNMOVED) in sent()


def test_the_last_click_of_a_group_is_waited_for_and_the_group_answered_first_and_once():
    clicks = steps(2, 1, {"do": "click", "title": "Tick", "element": 4}, {"do": "click", "title": "Tock", "element": 5})
    b, history = silent_click([act(3, "apps")], click=clicks)
    assert unanswered(b, history, png(10, 10)).calls[0]["id"] == "c3"
    assert [said[:2] for said in sent() if said[0] == "output"][-1] == ("output", "c2")
    assert [said[0] for said in sent()[-4:]] == ["output", "text", "picture", "reply"]


@pytest.mark.parametrize("words, picture", [("What is this?", png(5, 5)), ("Images loaded twice, why?", None)])
def test_a_persons_own_picture_or_words_stay_theirs(words, picture):
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture}}] if picture else []
    history += [*result("c1", "w", png(10, 10)), {"role": "user", "content": [{"type": "text", "text": words}, *image]}]
    ask(b, history)
    assert ("text", words) in sent()


RENUMBERED_WINDOW = 'App: "Google Chrome".\nTree: full\nWindow 3: (current); window=3\n\t4 button Tick\n\nImage 9.1\nImage: window 704x558 px'


def test_the_size_of_a_picture_is_not_the_number_of_a_window():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", element=4)], [act(3, "look", app=1, window=704)]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", RENUMBERED_WINDOW, png(10, 10))
    assert ask(b, history).calls[0]["args"]["code"].endswith(live_brain._read(3))
    history += result("c2", DONE + "\nTree: diff\n~\t4 button Ticked", png(10, 11))
    assert ask(b, history).calls[0]["args"]["code"].endswith(live_brain.LOOK)  # a number that no result gave is a guess


@pytest.mark.parametrize("own", [10, 11])
def test_a_clicks_own_picture_is_given_with_its_reads_but_neither_judged_nor_taken_for_the_persons_words(own):
    """Windows, an answer after half a second: openJiuwen heads one message with both pictures in another way."""
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick", at=[300, 500])], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "w", png(10, 10))
    ask(b, history)
    shown = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + png(10, high)}} for high in (own, 12)]
    head = {"type": "text", "text": "Images loaded by tool results:\n1. Image 2.1\n2. Image 2.2"}
    history += [*result("c2", DONE), {"role": "user", "content": [head, *shown]}]
    assert ask(b, history).calls[0]["id"] == "c3"
    assert [said[0] for said in sent()[-4:]] == ["output", "picture", "picture", "reply"]
    assert sent()[-3:-1] == [("picture", png(10, own)), ("picture", png(10, 12))]


@pytest.mark.parametrize("update", ["", "\nTree: diff\n~\t5 button Tocked"])
def test_a_click_that_changes_nothing_is_told_where_earlier_clicks_worked(update: str) -> None:
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Tick row 1", at=[140, 300])],
               [act(3, "click", app=1, title="Tick row 2", at=[190, 340])], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, png(10, 10))
    ask(b, history)
    history += result("c2", DONE + update, png(10, 11))
    ask(b, history)
    history += result("c3", DONE, png(10, 11))
    unanswered(b, history, png(10, 11))
    assert ("text", live_brain.NO_EFFECT + live_brain.WORKED.format(points="[140, 300]")) in sent()


def test_after_a_driver_reset_the_apps_are_listed_and_looked_at_before_anything_else():
    # The agent says the driver session changed in the first result after it (id_ledger.RENUMBERED_SAID): the brain
    # lists the apps and looks, with no model call, and the model's next reply is planned on that look.
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Press 1", element=1)],
               [act(3, "click", app=1, title="Press C", element=9)]])
    b._list("app=1 'gnome-calculator' (running) · 1 window")
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2", "Stopped after 15 s: a computer_use call may not run longer. The code's worker was reset. "
                      + RENUMBERED_SAID)
    first = ask(b, history).calls[0]
    assert first["args"]["code"] == "print(computer.list_apps())" and b.calls == 2
    history += result(first["id"], "[app=1 'gnome-calculator' (running) · 1 windows]")
    look = ask(b, history).calls[0]
    assert look["args"]["code"] == "app = computer.app(1)\napp.read(view=\"both\", full=True)" and b.calls == 2
    history += result(look["id"], "Tree: full\nWindow 0", pic)
    assert ask(b, history).calls[0]["id"] == "c3"
    assert any(s[0] == "text" and s[1].startswith(live_brain.RENUMBERED) for s in sent())


def test_after_a_pause_mid_sum_the_rest_of_the_keys_wait_and_the_new_look_is_a_whole_tree():
    # Real Mac, v5 voice test 2026-12-21: 1234 typed, then "等一下" / "继续". The pause reset the driver's worker, which
    # numbers elements anew; its later reads deliver only what changed. The keys queued from the old look ran anyway,
    # and the brain's look after the reset came back as a diff, so the model kept clicking by the old numbers: each
    # key two buttons off ("12345-19÷3+65-…", 21 steps).
    pic, other = png(100, 100), png(100, 101)
    reset = ("Note: the computer_use worker was reset before this call (after a pause, a stop or the end of a task): "
             "Python variables, functions and imports from earlier calls are gone; define again what the code uses."
             "\n\n" + DONE + " " + RENUMBERED_SAID)
    keys = [{"do": "click", "title": k, "element": e} for k, e in (("×", 19), ("5", 9), ("6", 10), ("7", 4), ("8", 5))]
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *keys)], [act(3, "click", app=1, title="8", element=3)]])
    b._list("app=1 'Calculator' (running) · 1 window")
    history = [SYSTEM, {"role": "user", "content": "1234 × 5678"}]
    ask(b, history)
    history += result("c1", "Window 0", pic)
    first = ask(b, history).calls[0]
    assert first["id"] == "c2~1~g"  # ×, 5, 6, 7 in one call; 8 queued
    history += result(first["id"], reset, other)
    listed = ask(b, history).calls[0]
    assert listed["id"] != "c2~5", "a key aimed by the old numbers ran after the reset"
    assert listed["args"]["code"] == "print(computer.list_apps())"
    history += result(listed["id"], "[app=1 'Calculator' (running) · 1 window 'Calculator']")
    look = ask(b, history).calls[0]
    assert look["args"]["code"] == "app = computer.app(1)\napp.read(view=\"both\", full=True)"
    history += result(look["id"], "Tree: full\nWindow 0", other)
    assert ask(b, history).calls[0]["id"] == "c3"
    assert any(s[0] == "output" and s[1] == "c2" and live_brain.RESET_DROPPED in s[2] for s in every_sent())


def test_a_look_after_open_reads_the_whole_tree_not_what_changed():
    # v6 voice test 2026-12-21: open read Calculator in full; the model's own look ten seconds later, in the same
    # driver session, came back "Tree: unchanged" with no element numbers, and the model clicked at points instead.
    pic = png(100, 100)
    b = brain([[act(1, "open", app_name="Calculator", title="Open Calculator")], [act(2, "apps")],
               [act(3, "look", app=1)]])
    history = [SYSTEM, {"role": "user", "content": "12 × 34"}]
    ask(b, history)
    history += result("c1", "Window 0: 7 button 1 ... Tree: full", pic)
    ask(b, history)
    history += result("c2", "[app=1 'Calculator' (running) · 1 window 'Calculator']")
    look = ask(b, history).calls[0]
    assert look["args"]["code"] == "app = computer.app(1)\napp.read(view=\"both\", full=True)"


def every_sent():
    return [s for wire in FakeWire.opened for s in wire.sent]


def test_a_call_the_agent_refuses_for_old_numbers_drops_the_rest_of_its_reply_and_the_next_input_is_a_whole_look():
    # v5 voice test 2026-12-21: a pause reset the driver's worker, which numbers elements anew; calls planned before
    # it (one held at the gate, the rest of its group, one the model was writing) clicked by the old numbers. The
    # agent refuses such a call (id_ledger.STALE_IDS); the brain drops the rest and looks with no model call.
    pic, other = png(100, 100), png(100, 101)
    keys = [{"do": "click", "title": k, "element": e} for k, e in (("×", 19), ("5", 9), ("6", 10), ("7", 4), ("8", 5))]
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *keys)], [act(3, "click", app=1, title="×", element=7)]])
    b._list("app=1 'Calculator' (running) · 1 window")
    history = [SYSTEM, {"role": "user", "content": "1234 × 5678"}]
    ask(b, history)
    history += result("c1", "Tree: full\nWindow 0", pic)
    first = ask(b, history).calls[0]
    assert first["id"] == "c2~1~g"
    history += result(first["id"], STALE_IDS)
    calls = b.calls
    listed = ask(b, history).calls[0]
    assert listed["id"] != "c2~5", "a key planned with the old numbers ran after the reset"
    assert listed["args"]["code"].startswith("print(computer.list_apps())") and b.calls == calls
    history += result(listed["id"], "[app=1 'Calculator' (running) · 1 window 'Calculator']")
    look = ask(b, history).calls[0]
    assert look["args"]["code"].startswith("app = computer.app(1)\napp.read(view=\"both\", full=True)")
    history += result(look["id"], "Tree: full\nWindow 0: 7 button 3", other)
    assert ask(b, history).calls[0]["id"] == "c3"
    steps_answer = next(s[2] for s in every_sent() if s[0] == "output" and s[1] == "c2")
    assert STALE_IDS in steps_answer and live_brain.RESET_DROPPED in steps_answer  # the model is told what did not run


def test_a_click_by_number_after_a_missed_point_is_not_taken_for_missed():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Go", at=[300, 500])],
               [act(3, "click", app=1, title="Tick", element=4)], [act(4, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    for call_id in ("c1", "c2", "c3"):
        history += result(call_id, DONE, pic)
        reply = unanswered(b, history, pic)
    assert reply.text == "Done"


def test_a_point_that_missed_in_three_groups_may_still_be_clicked_alone():
    pic, first = png(100, 100), {"do": "click", "title": "Go", "at": [300, 100]}
    b = brain([[act(1, "look", app=1)], *([steps(n, 1, first, {**first, "at": [300, n * 100]})] for n in (2, 3, 4)),
               [act(5, "click", app=1, title="Go", at=[300, 100])], [act(6, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    for call_id in ("c1", "c2~1~g", "c3~1~g", "c4~1~g"):
        history += result(call_id, DONE, pic)
        reply = unanswered(b, history, pic)
    assert reply.calls[0]["id"] == "c5"


def test_the_same_actions_giving_the_same_picture_twice_are_said_and_not_run_a_third_time_before_a_look():
    pic, other = png(100, 100), png(100, 101)
    press = lambda i: steps(i, 1, {"do": "click", "title": "1", "element": 1}, {"do": "click", "title": "+", "element": 2})
    b = brain([[act(1, "look", app=1)], [press(2)], [act(3, "click", app=1, title="C", element=9)], [press(4)],
               [press(5)], [act(6, "look", app=1)], [press(7)]])
    history = [SYSTEM, {"role": "user", "content": "Sum"}]
    ask(b, history)
    history += result("c1", "w", pic)
    for call_id, after in (("c2~1~g", other), ("c3", pic), ("c4~1~g", other)):
        assert ask(b, history).calls[0]["id"] == call_id
        history += result(call_id, DONE, after)
    assert ask(b, history).calls[0]["id"] == "c6"  # c5 refused: the same actions, the same picture, twice
    assert ("text", live_brain.SAME_AGAIN) in sent()
    assert ("output", "c5", live_brain.BANNED) in sent()
    history += result("c6", "w", pic)
    assert ask(b, history).calls[0]["id"] == "c7~1~g"


@pytest.mark.parametrize("after, runs", [(png(100, 102), True), (png(100, 100), False)])
def test_actions_that_gave_the_same_picture_twice_run_again_once_the_window_shows_something_new(after, runs):
    pic = png(100, 100)
    press = lambda i: act(i, "click", app=1, title="Tick", element=1)
    b = brain([[act(1, "look", app=1)], [press(2)], [press(3)], [act(4, "click", app=1, title="Other", element=2)], [press(5)],
               [act(6, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Tick"}]
    ask(b, history)
    history += result("c1", "w", pic)
    for call_id, shown in (("c2", pic), ("c3", pic), ("c4", after)):
        assert unanswered(b, history, pic).calls[0]["id"] == call_id
        history += result(call_id, DONE, shown)
    assert (unanswered(b, history, after).calls[0]["id"] == "c5") is runs


@pytest.mark.parametrize("answer, text, told", [
    ("It is 5.<ctrl94>I could not see\nmore<ctrl95> Saved.<ctrl94>Go on<ctrl95>", "", "It is 5. Saved."),
    ("<ctrl94>I could not<ctrl95>\n<ctrl94>Go", "Saved.<ctrl94>Go on<ctrl95>", "Saved."),
    ("<ctrl94>It is 5.", "", "It is 5."), ("", "<ctrl94>It is 5.<ctrl95>", "It is 5.")])
def test_the_models_thinking_is_left_out_of_its_answer(answer, text, told):
    b = brain([live_brain.Reply(text=text, calls=[act(1, "finish", answer=answer)])])
    b.calls = 1
    assert ask(b, [SYSTEM, {"role": "user", "content": "Add"}]).text == told


def test_with_the_check_set_a_first_finish_is_sent_back_once_to_compare_with_the_request():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="A", element=1)],
               [act(3, "finish", answer="done")], [act(4, "finish", answer="done, A shown")]],
              OPENSKYDIVE_BRAIN_CHECK="1")
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "w", pic)
    ask(b, history)
    history += result("c2", DONE, earlier(pic))
    assert ask(b, history).text == "done, A shown"
    assert ("output", "c3", live_brain.CHECK) in sent()


def test_a_click_on_an_element_labelled_to_send_is_not_batched_whatever_its_title():
    pic = png(100, 100)
    tree = "Window 0\nTree: full\n0 window Mail\n\t7 button Enviar\n\t8 button Bold"
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Click 8", element=8), act(3, "click", app=1, title="Click 7", element=7)],
               [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", tree, pic)
    call = ask(b, history).calls[0]
    assert call["id"] == "c2" and "element(7)" not in call["args"]["code"]
    history += result("c2", DONE, earlier(pic))
    ask(b, history)
    assert ("output", "c3", live_brain.ASK_LATER) in sent()


def test_the_same_actions_asked_for_again_without_a_look_get_a_look_made_for_the_model_not_a_stop():
    pic, other = png(100, 100), png(100, 101)
    press = lambda i: act(i, "click", app=1, title="Tick", at=[50, 50])
    b = brain([[act(1, "look", app=1)], [press(2)], [act(3, "look", app=1)], [press(4)], [press(5)], [press(6)],
               [press(7)]])
    history = [SYSTEM, {"role": "user", "content": "Tick"}]
    ask(b, history)
    history += result("c1", "w", pic)
    for call_id in ("c2", "c3", "c4"):
        assert unanswered(b, history, pic).calls[0]["id"] == call_id
        history += result(call_id, DONE if call_id != "c3" else "w", pic)
    look = unanswered(b, history, pic).calls[0]  # c5 refused (told), c6 the same again: a look instead of a stop
    assert look["args"]["code"] == "app = computer.app(1)\napp.read(view=\"both\", full=True)"
    assert ("output", "c5", live_brain.BANNED) in sent() and ("output", "c6", live_brain.LOOKED_FOR_YOU) in sent()
    history += result(look["id"], "w", pic)
    assert ask(b, history).calls[0]["id"] == "c7"


def test_a_double_click_is_one_double_click_by_element_or_at_a_point_and_in_steps():
    size = (1000, 1000)
    by_element = live_brain.translate("click", {"app": 1, "title": "Open", "element": 4, "double": True}, size)
    assert "app.element(4).click(ClickOption(count=2))" in by_element["code"]
    at = live_brain.translate("click", {"app": 1, "title": "Select word", "at": [500, 500], "double": True}, size)
    assert "app.click(ClickOption(count=2), at=app.point((500, 500), window=0))" in at["code"]
    single = live_brain.translate("click", {"app": 1, "title": "Tick", "element": 4}, size)
    assert "app.element(4).click()\n" in single["code"]
    assert live_brain._POINTER.match("app.click(ClickOption(count=2), at=app.point((1, 1), window=0))")
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "click", "title": "Select 12", "at": [10, 10], "double": True},
                      {"do": "type", "title": "Type 6", "text": "6"})]])
    history = [SYSTEM, {"role": "user", "content": "Edit"}]
    ask(b, history)
    history += result("c1", "w", pic)
    assert "click(ClickOption(count=2), at=" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("said", ["w", "Window 1\nTree: full\n7 button Old"])
def test_a_second_timeout_in_a_row_is_not_tried_a_third_time(said):
    pic = png(10, 10)
    b = brain([[act(1, "look", app=1)], TimeoutError(), TimeoutError(), [act(2, "apps")]])
    real = FakeWire.reply

    async def reply(self, timeout):
        if self.replies and isinstance(self.replies[0], Exception):
            raise self.replies.pop(0)
        return await real(self, timeout)

    FakeWire.reply = reply
    try:
        history = [SYSTEM, {"role": "user", "content": "Task"}]
        ask(b, history)
        history += result("c1", said, pic)
        if said == "w":
            history += result(ask(b, history).calls[0]["id"], "Window 1\nTree: full\n9 button New", png(10, 11))
        with pytest.raises(TimeoutError):
            ask(b, history)
    finally:
        FakeWire.reply = real
    assert len(FakeWire.opened) == 2


def test_the_same_element_clicked_again_starts_the_next_call():
    # The driver refuses a call that clicks one element twice: "9", "9" on a calculator.
    pic = png(1000, 1000)
    keys = [{"do": "click", "title": t, "element": e} for t, e in (("9", 9), ("9", 9), ("+", 3), ("9", 9))]
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *keys)], [act(3, "finish", answer="ok")]])
    history = [SYSTEM, {"role": "user", "content": "Type 99+9"}]
    ask(b, history)
    history += result("c1", "w", pic)
    codes = []
    for _ in range(3):
        call = ask(b, history).calls[0]
        codes.append(call["args"]["code"])
        history += result(call["id"], DONE, earlier(pic))
    assert [c.count("app.element(9).click()") for c in codes] == [1, 1, 1]
    # Each call before the next click on that element reads the window, so its label is checked fresh.
    assert all(c.endswith('app.read(view="tree", window=0)') for c in codes[:-1])
    assert all(not clicks_repeatedly(c) for c in codes)
    assert "app.element(3).click()" in codes[1] and b.calls == 2
    assert ask(b, history).text == "ok"


def test_a_model_whose_actions_are_refused_again_and_again_ends_the_task_as_failed():
    pic = png(100, 100)
    no_target = [act(i, "click", app=1, title="Click it") for i in range(2, 7)]
    b = brain([[act(1, "look", app=1)]] + [[c] for c in no_target])
    history = [SYSTEM, {"role": "user", "content": "Click it"}]
    ask(b, history)
    with pytest.raises(live_brain.GaveUp, match="could not be carried out"):
        ask(b, history + result("c1", "w", pic))


def test_open_matches_the_app_name_not_any_text_in_a_window_title():
    listing = ("[app=0 'portal' (running) · 0 windows,\n app=1 'chrome' (running) · 1 window 'Release notes - Google "
               "Chrome',\n app=2 'win32calc' (running) · 1 window 'Untitled - Notepad']")
    b = brain([[act(1, "apps")], [act(2, "open", app_name="Notes", title="Open Notes")]])
    history = [SYSTEM, {"role": "user", "content": "Open Notes"}]
    ask(b, history)
    reply = ask(b, history + result("c1", listing))
    assert reply.calls[0]["args"]["code"] == 'app = computer.app("Notes")\napp.read(view="both")'
    assert live_brain._names_app("notepad", "win32calc", ["Untitled - Notepad"])
    assert live_brain._names_app("Calculator", "gnome-calculator", ["Calculator"])
    assert not live_brain._names_app("Notes", "chrome", ["Release notes - Google Chrome"])


def test_different_refusals_one_after_another_do_not_end_the_task():
    # Four different single refusals used to end a valid run as failed: only the same refusal three times does.
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Click it")],  # no target
               [act(3, "zoom", app=1, title="Zoom")],  # no such tool
               [act(4, "click", app=1, title="Click it")],
               [act(5, "zoom", app=1, title="Zoom")],
               [act(6, "click", app=1, title="Click it", element=2)]])
    history = [SYSTEM, {"role": "user", "content": "Click it"}]
    ask(b, history)
    assert ask(b, history + result("c1", "w", pic)).calls[0]["id"] == "c6"


def test_a_hint_about_another_window_does_not_change_the_window_points_name():
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=2)], [act(2, "click", app=2, title="Press 9", at=[100, 100])]])
    history = [SYSTEM, {"role": "user", "content": "Do it"}]
    ask(b, history)
    history += result("c1", "Window 2 was observed earlier and is absent now.\nWindow 1: \"Calculator\", App: \"x\"",
                      pic)
    assert "window=1)" in ask(b, history).calls[0]["args"]["code"]


def test_the_brains_own_titles_follow_a_chinese_request():
    pic = png(100, 100)
    b = brain([[act(1, "look", app=1)], [act(2, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": "打开计算器算一二三四乘五六七八"}]
    assert ask(b, history).calls[0]["args"]["title"] == "查看窗口"
    assert ask(b, history + result("c1", "w", pic)).calls[0]["args"]["title"] == "等待应用"
    english = brain([[act(1, "apps")]])
    assert ask(english, [SYSTEM, {"role": "user", "content": "Open the calculator"}]).calls[0]["args"]["title"] \
        == "List the running apps"


@pytest.mark.parametrize("tail", [act(4, "apps"), act(4, "look", app=2)])
def test_a_second_click_on_one_element_reads_first_in_a_group_that_is_not_fused(tail):
    # A group with apps or another app's look in it is not fused into one call: its calls still read between them,
    # so the gate checks the second click on element 9 against a fresh label (Fable's re-check of 836f4de).
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=1)],
               [act(2, "click", app=1, title="Press 9", element=9), act(3, "click", app=1, title="Press 9", element=9),
                tail]])
    history = [SYSTEM, {"role": "user", "content": "Type 99"}]
    ask(b, history)
    history += result("c1", "w", pic)
    codes = []
    for call_id in ("c2", "c3"):
        call = ask(b, history).calls[0]
        assert call["id"] == call_id
        codes.append(call["args"]["code"])
        history += result(call_id, DONE, pic)
    assert all(c.count("app.element(9).click()") == 1 for c in codes)
    assert codes[0].endswith('app.read(view="tree", window=0)')
    assert not clicks_repeatedly(codes[0] + "\n" + codes[1].split("\n", 1)[1])


def test_two_clicks_at_one_point_or_one_key_twice_go_in_calls_of_their_own():
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=1)],
               [steps(2, 1, {"do": "click", "title": "Tap", "at": [500, 500]}, {"do": "click", "title": "Tap", "at": [500, 500]},
                      {"do": "type", "title": "Type a", "text": "a"})],
               [act(3, "finish", answer="ok")]])
    history = [SYSTEM, {"role": "user", "content": "Tap twice"}]
    ask(b, history)
    history += result("c1", "w", pic)
    codes = []
    for _ in range(2):
        call = ask(b, history).calls[0]
        codes.append(call["args"]["code"])
        history += result(call["id"], DONE, pic)
    assert [c.count("app.click(at=") for c in codes] == [1, 1]
    assert not any(clicks_repeatedly(c) for c in codes)
    assert live_brain._target('app.press_key("space")') == 'app.press_key("space")'
    assert live_brain._target('app.press_key("Down")') is None  # code_loop lets other keys repeat in one call


@pytest.mark.parametrize("twice", [{"do": "click", "title": "Tap", "at": [500, 500]},
                                   {"do": "key", "title": "Space", "key": "space"},
                                   {"do": "key", "title": "Space", "key": "Space"}])
def test_a_repeat_as_the_groups_last_action_is_cut_too(twice):
    # The last action carries the group's read after it: the repeat was missed and the fused call refused.
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=1)], [steps(2, 1, twice, dict(twice))], [act(3, "finish", answer="ok")]])
    history = [SYSTEM, {"role": "user", "content": "Twice"}]
    ask(b, history)
    history += result("c1", "w", pic)
    codes = []
    for _ in range(2):
        call = ask(b, history).calls[0]
        codes.append(call["args"]["code"])
        history += result(call["id"], DONE, pic)
    assert not any(clicks_repeatedly(c) for c in codes)
    assert all(c.endswith('app.read(view="tree", window=0)') for c in codes[:-1])


def test_typed_text_that_looks_like_a_read_is_not_taken_for_one():
    pic = png(1000, 1000)
    b = brain([[act(1, "look", app=1)],
               [act(2, "type", app=1, title="Type", text="q app.read( z"),
                act(3, "click", app=1, title="Press 9", element=9), act(4, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": "Type"}]
    ask(b, history)
    history += result("c1", "w", pic)
    call = ask(b, history).calls[0]
    assert call["args"]["code"].endswith('app.read(view="tree", window=0)')


# ---- point clicks: on the grid, and in the run's log --------------------------------------------------------------

@pytest.mark.parametrize("at", [[1200, 500], [500, -1], [1000.5, 0], [500, 1001]])
def test_a_point_off_the_grid_is_not_run_rather_than_moved_to_its_edge(at):
    # The v6 calculator test: points in another convention (raw pixels for y), clamped to the edge, pressed keys.
    with pytest.raises(live_brain.Refused) as why:
        live_brain.translate("click", {"app": 1, "at": at}, (294, 446))
    assert str(why.value) == live_brain.OFF_GRID.format(at=json.dumps(at))
    with pytest.raises(live_brain.Refused):
        live_brain.translate("drag", {"app": 1, "from": [10, 10], "to": at}, (294, 446))
    with pytest.raises(live_brain.Refused):
        live_brain.translate("scroll", {"app": 1, "at": at}, (294, 446))


def test_the_grids_edges_are_on_it():
    code = live_brain.translate("click", {"app": 1, "at": [0, 1000]}, (294, 446))["code"]
    assert "app.point((0, 445), window=0)" in code
    code = live_brain.translate("click", {"app": 1, "at": [1000, 0]}, (294, 446))["code"]
    assert "app.point((293, 0), window=0)" in code


def test_an_off_grid_point_goes_back_to_the_model_unrun():
    pic = png(294, 446)
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Press 8", at=[300, 2000])],
               [act(3, "click", app=1, title="Press 8", element=12)]])
    history = [SYSTEM, {"role": "user", "content": "8"}]
    ask(b, history)
    history += result("c1", "Window 0", pic)
    assert ask(b, history).calls[0]["id"] == "c3"
    assert ("output", "c2", live_brain.OFF_GRID.format(at="[300, 2000]")) in sent()


def test_a_point_actions_numbers_go_to_the_run_log():
    pic = png(294, 446)
    marks = []
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Press 7", at=[500, 500])],
               [act(3, "drag", app=1, title="Draw", **{"from": [0, 0], "to": [1200, 10]})],
               [act(4, "finish", answer="no")]])
    b.mark = lambda event, **fields: marks.append((event, fields))
    history = [SYSTEM, {"role": "user", "content": "7"}]
    ask(b, history)
    history += result("c1", "Window 0", earlier(pic))
    ask(b, history)
    history += result("c2", DONE, pic)
    assert ask(b, history).text == "no"
    assert marks == [
        ("brain_point", {"point": "click", "app": 1, "size": [294, 446], "at": [500, 500], "px": [[146, 222]]}),
        ("brain_point", {"point": "drag", "app": 1, "size": [294, 446], "from": [0, 0], "to": [1200, 10],
                         "not_run": True})]


PAUSED = ("Stopped: the user paused the task while this call ran. The code's worker was reset: its Python variables "
          "are gone, and some of its input may have been sent; read the window before acting again.")


def test_an_open_reads_the_app_it_starts_so_its_first_click_needs_no_other_look():
    # Fable's re-check of 923503b: the open's whole tree did not count as a look, so every open cost a refusal, a
    # false "driver was reset" note, the apps and a look.
    pic, session = png(100, 100), [0]
    b = brain([[act(1, "open", app_name="Notes")], [act(2, "click", app=2, title="New", element=3)],
               [act(3, "finish", answer="ok")]])
    history = [SYSTEM, {"role": "user", "content": "Open Notes"}]
    ask(b, history)
    history += result("c1", 'Window 0: "Notes", App: "Notes"\nTree: full\nWindow 0: 3 button New', pic)
    listed = ask(b, history).calls[0]
    history += result(listed["id"], "app=2 'Notes' (running) \u00b7 1 window 'Notes'")
    assert listed["id"].startswith("osk_apps") and ask(b, history).calls[0]["id"] == "c2"
    assert not any(s[0] == "output" and s[2].startswith("Not run") for s in sent())


def test_when_looks_keep_failing_the_brain_stops_relooking_and_the_model_hears_the_refusal(monkeypatch):
    monkeypatch.setattr(FakeWire, "pictures_at", 99)
    # Fable: with no cap, every input got a relook, the apps and a look, forever. After REACT_MOST relooks in a row
    # with no action of the model's through, the agent's refusal goes to the model, which decides (keys, say).
    pic = png(100, 100)
    b = brain([[act(i, "click", app=2, title=f"New {i}", element=i + 2)] for i in (1, 2, 3, 4)]
              + [[act(5, "key", app=2, title="New", key="cmd+n")]])
    b._list("app=2 'Notes' (running) · 1 window")
    history = [SYSTEM, {"role": "user", "content": "New note"}]
    ran, looks = [], 0
    for _ in range(14):
        reply = ask(b, history)
        if not reply.calls:
            break
        call = reply.calls[0]
        looks += call["id"].startswith("osk_look")
        ran.append(call["id"])
        code = call["args"]["code"]
        history += result(call["id"], "ComputerUseError: app has no window | Effect: none"
                          if call["id"].startswith("osk_look")
                          else "[app=2 'Notes' (running) · 1 window 'Notes']" if "list_apps" in code
                          else STALE_IDS if ".element(" in code else DONE, pic)
        if call["id"] == "c5":
            break
    assert looks == live_brain.REACT_MOST
    assert ("output", "c3", STALE_IDS) in every_sent() and "c5" in ran




# ---- which brain, and the wire it is given ------------------------------------------------------------------------
GEMINI = {"OPENSKYDIVE_BRAIN": "gemini-live"}


def test_an_unpriced_region_is_refused_when_the_brain_is_made_and_one_wire_serves_each_connection():
    with pytest.raises(ValueError, match="^Set DASHSCOPE_REGION to a priced region$"):
        live_brain.wires({**ENV, "DASHSCOPE_REGION": "mars"}, None)
    with pytest.raises(ValueError, match="workspace ID"):
        live_brain.wires({**ENV, "DASHSCOPE_WORKSPACE_ID": ""}, None)
    wire = live_brain.wires(ENV, None)()
    assert (wire.model, wire.reopen_at, wire.pictures_at) == (live_qwen.MODEL, 24000, 6)


def test_the_qwen_wire_prices_a_reply_by_its_region():
    usage = {"input_tokens": 1000, "output_tokens": 10, "input_tokens_details": {"audio_tokens": 0},
             "output_tokens_details": {"audio_tokens": 0}}

    class Socket:
        async def send(self, text):
            assert json.loads(text) == {"type": "response.create"}

        async def recv(self):
            return json.dumps({"type": "response.done", "response": {"usage": usage}})

    wire = live_brain.QwenWire({**ENV, "DASHSCOPE_REGION": "ap-southeast-1"})
    wire.ws = Socket()
    reply = asyncio.run(wire.reply(5))
    assert reply.usd == live_qwen.price(usage, "ap-southeast-1") != live_qwen.price(usage, "cn-beijing")
    assert reply.input_tokens == 1000


def test_the_gemini_brain_uses_the_session_it_is_given_and_says_what_to_do_without_one():
    session = object()
    assert live_brain.wires(GEMINI, lambda: session)() is session
    with pytest.raises(AgentFailed, match="Streaming needs a Gemini API key. Add it in Settings"):
        live_brain.wires(GEMINI, None)


def test_the_wires_own_limits_decide_when_a_new_connection_starts():
    class Small(FakeWire):
        reopen_at = 500  # below the 1000 tokens each FakeWire reply reports

    replies = [[act(1, "apps")], live_brain.Reply(text="note"), [act(2, "apps")]]
    FakeWire.opened = []
    b = live_brain.LiveBrain(GEMINI, wire=lambda: Small(replies), start=False)
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    ask(b, history + result("c1", "[app=1 'A' (running) · 1 window 'A']"))
    assert len(FakeWire.opened) == 2 and b.model == "a-live-model"


def test_a_wire_that_costs_nothing_never_reaches_the_cap():
    replies = [live_brain.Reply(calls=[act(i, "apps")]) for i in range(1, 4)]
    b = brain(replies)
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    for i in range(1, 4):
        assert ask(b, history).calls[0]["id"] == f"c{i}"
        history += result(f"c{i}", "[app=1 'A' (running) · 1 window 'A']")
    assert b.spent == 0.0


def gemini(replies, start=False):
    FakeWire.opened = []
    return live_brain.LiveBrain(GEMINI, wire=lambda: FakeWire(replies), start=start)


# ---- a scope that shares only some apps ---------------------------------------------------------------------------
SCOPE = OneApp("Calculator")


def in_scope(replies, request="Add 5 and 6", steps=20):
    """The brain as the agent runs it in a scope: calls that the scope refuses return its words."""
    b = gemini(replies, start=True)
    history = [SYSTEM, {"role": "user", "content": SCOPE.instructions(preamble_act() + request)}]
    codes = []
    for _ in range(steps):
        reply = ask(b, history)
        if not reply.calls:
            return b, history, codes, reply
        call = reply.calls[0]
        code = call["args"]["code"]
        refusal = SCOPE.refusal(code)
        codes.append((code, refusal))
        history += result(call["id"], refusal or DONE + "\nWindow 0\nTree: full\n3 button 5",
                          None if refusal else png(100 + len(codes), 100))
    raise AssertionError("the task did not end")


def test_in_a_scope_the_model_opens_the_app_by_name_and_every_call_after_the_refused_list_runs():
    b, _, codes, reply = in_scope([
        [act(1, "open", app_name="Calculator", title="Open Calculator")],
        [act(2, "click", app=1, title="Press 5", element=3), act(3, "click", app=1, title="Press +", element=4)],
        [act(4, "click", app=1, title="Press 6", at=[500, 500]), act(5, "click", app=1, title="Press =", at=[10, 10])],
        [act(6, "type", app="Calculator", title="Type", text="import time\ntime.sleep(1)\nx", element=3, enter=True)],
        [act(7, "key", app=1, title="Clear", key="Escape")],
        [act(8, "drag", app=1, title="Drag", **{"from": [0, 0], "to": [10, 10]})],
        [act(9, "scroll", app=1, title="Down", direction="down")],
        [act(10, "click", app=1, title="Select", element=3, double=True), act(11, "wait", app=1, seconds=0.5)],
        [act(12, "look", app=1)], [act(13, "finish", answer="11")], [act(14, "finish", answer="11")]])
    assert reply.text == "11"
    assert codes[0] == ("print(computer.list_apps())", SCOPE.refusal("print(computer.list_apps())"))
    assert codes[1][0] == 'app = computer.app("Calculator")\napp.read(view="both", full=True)'
    assert codes[2][0] == ('app = computer.app("Calculator")\napp.element(3).click()\napp.element(4).click()\n'
                           + live_brain._read(0))
    assert [refusal for _, refusal in codes[1:]] == [None] * (len(codes) - 1)
    # Two points of a picture are two calls: no sleep may stand between them.
    assert [c.count("app.point(") for c, _ in codes[3:5]] == [1, 1]
    assert json.dumps("import time\ntime.sleep(1)\nx") in codes[5][0]


def test_the_model_is_told_the_scopes_rule_and_to_name_an_app_and_gets_its_number():
    b, _, _, _ = in_scope([[act(1, "open", app_name="Calculator", title="Open Calculator")],
                           [act(2, "finish", answer="ok")]])
    first, told = sent()[0][1], sent()[1][1]
    assert first == SCOPE.instructions("Add 5 and 6")  # the scope's words stay, those for a code-writing model go
    assert told.startswith(live_brain.GIVEN["apps"]) and told.endswith(live_brain.NO_LIST)
    assert next(s[2] for s in sent() if s[:2] == ("output", "c1")).startswith("This is app 1 (Calculator).\n")


def test_in_a_scope_apps_and_a_number_never_given_are_answered_without_a_call():
    b = gemini([[act(1, "apps")], [act(2, "look", app=4)], [act(3, "look", app=0)]], start=True)
    history = [SYSTEM, {"role": "user", "content": SCOPE.instructions("Go")}]
    first = ask(b, history).calls[0]
    history += result(first["id"], SCOPE.refusal(first["args"]["code"]))
    with pytest.raises(live_brain.GaveUp):  # the same refusal three times
        ask(b, history)
    assert [s for s in sent() if s[0] == "output"] == [("output", f"c{i}", live_brain.NO_LIST) for i in (1, 2)]


def test_after_a_reset_in_a_scope_the_app_is_looked_at_without_asking_for_the_list_again():
    b = gemini([[act(1, "open", app_name="Calculator", title="Open Calculator")],
               [act(2, "click", app=1, title="Press 5", element=3)], [act(3, "finish", answer="ok")], [act(4, "finish", answer="ok")]], start=True)
    history = [SYSTEM, {"role": "user", "content": SCOPE.instructions("Go")}]
    first = ask(b, history).calls[0]
    history += result(first["id"], SCOPE.refusal(first["args"]["code"]))
    ask(b, history)
    history += result("c1", "Window 0\nTree: full\n3 button 5", png(10, 10))
    ask(b, history)
    history += result("c2", STALE_IDS)
    look = ask(b, history).calls[0]
    assert look["args"]["code"] == 'app = computer.app("Calculator")\napp.read(view="both", full=True)'
    history += result(look["id"], "Window 0\nTree: full\n5 button 5", png(10, 11))
    assert ask(b, history).text == "ok"
    assert any(s[0] == "text" and s[1].startswith(live_brain.RENUMBERED) for s in sent())


def test_a_new_connection_in_a_scope_is_told_the_numbers_given_so_far():
    b, history, _, _ = in_scope([[act(1, "open", app_name="Calculator", title="Open Calculator")],
                                 [act(2, "finish", answer="ok")], [act(3, "look", app=1)]])
    asyncio.run(b.close())
    code = ask(b, history + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "Again"}]).calls[0]
    assert 'computer.app("Calculator")' in code["args"]["code"]
    assert sent(1)[0][1].endswith(live_brain.NO_LIST + "\nThis is app 1 (Calculator).")


@pytest.mark.parametrize("why", [STEERED_NOTE, INTERRUPTED])
def test_a_list_that_a_new_instruction_or_a_pause_cut_is_no_scope(why):
    b = gemini([[act(1, "look", app=2)]], start=True)
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    first = ask(b, history).calls[0]
    assert "computer.app(2)" in ask(b, history + result(first["id"], why)).calls[0]["args"]["code"]


def test_in_a_scope_the_brain_waits_itself_before_the_code_reads(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(live_brain.asyncio, "sleep", sleep)
    _, _, codes, _ = in_scope([[act(1, "open", app_name="Calculator", title="Open Calculator")],
                               [act(2, "wait", app=1, seconds=3)],
                               [act(3, "click", app=1, title="Press 5", element=3), act(4, "wait", app=1, seconds=2)],
                               [act(5, "finish", answer="ok")]])
    assert slept == [3.0, 2.0]
    assert codes[2][0] == codes[4][0] == 'app = computer.app("Calculator")\n' + live_brain._read(0)


@pytest.mark.parametrize("answer", ["129312 plus 1231 results in 130,543.",
                                    "It equals one hundred thirty thousand, five hundred forty-three."])
def test_a_number_the_window_does_not_show_is_sent_back_once(answer):
    b = gemini([[act(1, "click", app=1, element=3, title="Equals")], [act(2, "finish", answer=answer)],
                [act(3, "finish", answer="It shows 194,442.")]])
    history = [SYSTEM, {"role": "user", "content": "Add 129312 and 1231"}]
    ask(b, history)
    reply = ask(b, history + result("c1", "Window 0\nTree: full\n1 text \"194\u202f442\"\n2 text \"129\u202f312 + 1\u202f231\""))
    assert ("output", "c2", live_brain.UNSEEN.format(numbers="130543", shown="194442, 129312, 1231")) in sent() and reply.text == "It shows 194,442."


@pytest.mark.parametrize("answer", ["The sum is 130,543.", "The sum is one hundred thirty thousand five hundred forty three",
                                    "Done: 2 of 12 rows", "Done"])
def test_an_answer_with_what_the_window_shows_ends_the_task_at_once(answer):
    b = gemini([[act(1, "click", app=1, element=3, title="Equals")], [act(2, "finish", answer=answer)]])
    history = [SYSTEM, {"role": "user", "content": "Add 129312 and 1231"}]
    ask(b, history)
    assert ask(b, history + result("c1", "Window 0\nTree: full\n1 text \"130\u202f543\"")).text == answer


def test_a_result_that_is_never_shown_is_sent_back_three_times_at_most():
    """Live, 2026-12-22: sent back once, the model claimed the right sum over a wrong display in 4 of 4."""
    claim = "The sum is 130543"
    b = gemini([[act(1, "click", app=1, element=3, title="Equals")], *[[act(n, "finish", answer=claim)] for n in range(2, 6)]])
    history = [SYSTEM, {"role": "user", "content": "Add 129312 and 1231"}]
    ask(b, history)
    assert ask(b, history + result("c1", "Window 0\nTree: full\n1 image")).text == claim
    back = live_brain.UNSEEN.format(numbers="130543", shown="no such number")
    assert [s[1] for s in sent() if s[0] == "output" and s[2] == back] == ["c2", "c3", "c4"]


KEYPAD = "Window 0\nTree: full\n10 button 7 | 11 button 8\n17 button 1 | 18 button 2\n20 button Add\nElements [button]: 30 Clear | 31 OK | 32 OK"


def clicked(title, **where):
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, title=title, **where)]])
    history = [SYSTEM, {"role": "user", "content": "Add"}]
    ask(b, history)
    return ask(b, history + result("c1", KEYPAD, png(1000, 1000))).calls[0]["args"]["code"]


@pytest.mark.parametrize("title, element", [("Type 1", 17), ("Click button 2", 18), ("press add", 20), ("Click Clear", 30),
                                            ("键入7", 10)])
def test_a_point_goes_to_the_listed_control_that_the_title_names(title, element):
    """Live, 2026-12-22: pointed at in the picture, 1 was 7 and every sum came out wrong."""
    code = clicked(title, at=[100, 500])
    assert f"element({element})" in code and "point(" not in code


@pytest.mark.parametrize("title, at, given, number", [
    ("Save document", [6, 125], None, None), ("Save document", [5, 125], None, 5), ("Click Save to finish", [5, 125], None, 5), ("Save document", [5, 125], 9, 9),
    ("Saved image", [5, 125], None, None), ("Do not Save", [5, 125], None, None), ("Close the banner", [3, 125], None, None)])
def test_document_is_no_name_and_a_point_whose_x_is_the_number_of_the_named_control_means_it(title, at, given, number):
    tree = "0 window x\n\t3 button Close\n\t4 button Close\n\t5 button Save, Value: 0.0\n\t9 document (editable) letter\n\t" + "7" * 4400 + " button Next"
    assert live_brain._as_titled({"title": title, "at": at, "element": given}, tree)["element"] == number


@pytest.mark.parametrize("title", ["Click OK", "Pick the red dot", "Type 9", "Click"])  # two of them, not listed, no name
def test_a_point_at_anything_else_is_clicked(title):
    b = gemini([[act(1, "look", app=1)], [act(2, "click", app=1, title=title, at=[100, 500])]])
    history = [SYSTEM, {"role": "user", "content": "Add"}]
    ask(b, history)
    reply = ask(b, history + result("c1", KEYPAD, png(1000, 1000)))
    assert "app.point((100, 500)" in reply.calls[0]["args"]["code"]


def test_the_check_before_the_end_is_asked_for_once_and_not_after_another_reason():
    asked = {live_brain.CHECK_VARIABLE: "1"}
    history = [SYSTEM, {"role": "user", "content": "Add 2 and 3"}]
    b = brain([[act(1, "apps")], [act(2, "finish", answer="5")], [act(3, "finish", answer="5")]], **asked)
    ask(b, history)
    assert ask(b, history + result("c1", "apps")).text == "5" and ("output", "c2", live_brain.CHECK) in sent()
    b = brain([[act(1, "apps")], [act(2, "finish", answer="It is wrong")], [act(3, "finish", answer="5")]], **asked)
    ask(b, history)
    assert ask(b, history + result("c1", "apps")).text == "5" and ("output", "c2", live_brain.OFF) in sent()


def test_a_real_calculator_s_keys_are_found_by_name():
    tree = live_brain.slim(CALCULATOR)
    assert [live_brain._as_titled({"title": f"Type {key}", "at": [1, 1]}, tree)["element"] for key in "1790"] == [17, 9, 11, 22]
    clear = {"title": "全部清除", "element": 6}
    assert live_brain._as_titled(clear, tree) == clear  # its last sign alone, 除, is the key that divides
    assert live_brain._as_titled({"title": "点击 乘", "element": 6}, tree)["element"] == 12


def test_a_number_with_the_driver_s_marks_and_spaces_in_it_is_one_number():
    assert live_brain._long_numbers("4 text \u200e129\u200e\u202f\u200e312\u200e+\u200e1\u202f231") == ["129312", "1231"]
    assert live_brain._long_numbers("4 text 129\u2009312, 1,231, 5") == ["129312", "1231"]


@pytest.mark.parametrize("title, element, hit", [("Type 7", 7, 10), ("Type 1", 18, 17), ("Type 1", 17, 17),
                                                 ("Clear", 10, 10), ("Press Clear", 11, 11)])
def test_a_key_is_clicked_by_the_name_in_the_title(title, element, hit):
    """Live, 2026-12-22: "Type 9" clicked element 9, which is the key 7: the plan was right in 1 of 24 by number, in 16
    by title. A longer name may stand on a screen twice, so its element is kept."""
    assert f"element({hit})" in clicked(title, element=element)


def test_an_answer_may_repeat_the_request_s_numbers_that_the_display_shows_no_more():
    answer = "129312 plus 1231 is 130543"
    b = gemini([[act(1, "click", app=1, element=3, title="Equals")], [act(2, "finish", answer=answer)]])
    history = [SYSTEM, {"role": "user", "content": "ADD 1231 AND ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE"}]
    ask(b, history)
    assert ask(b, history + result("c1", "Window 0\nTree: full\n4 text \u200e130\u202f543")).text == answer


FRONT, OTHER = ((Path(__file__).parent / "fixtures" / "driver-two-windows" / name).read_text(encoding="utf-8")
                for name in ("front.txt", "other.txt"))  # one app's two windows, read on a Mac on 2026-12-22


def two_windows(*replies):
    """The brain after its look at an app with two windows, of which the driver shows window 0, and the history so far."""
    b = gemini([[act(1, "look", app=1)], *replies])
    history = [SYSTEM, {"role": "user", "content": "Find a train"}]
    ask(b, history)
    return b, history + result("c1", FRONT, png(1000, 1000))


def test_a_point_goes_into_the_window_that_the_picture_shows():
    """Live, 2026-12-22: the driver names the other window first, and clicks on one picture went into the other window."""
    b, history = two_windows([act(2, "click", app=1, title="Click the page", at=[500, 500])])
    code = ask(b, history).calls[0]["args"]["code"]
    assert "window=0" in code and "window=1" not in code


def test_the_model_is_told_of_the_other_window_and_stays_in_the_one_it_chooses():
    b, history = two_windows([act(2, "look", app=1, window=1)],
                             [act(3, "click", app=1, title="Click the page", at=[500, 500])], [act(4, "look", app=1)],
                             [act(5, "look", app=1, window=0)])
    chosen = ask(b, history).calls[0]["args"]["code"]
    told = live_brain.OTHER_WINDOWS.format(shown=0, others='1 "Mock Travel"')
    assert any(told in s[-1] for s in sent())
    assert 'app.read(view="both", window=1, full=True)' in chosen
    history += result("c2", OTHER, png(1000, 1000))
    assert "window=1" in ask(b, history).calls[0]["args"]["code"]
    history += result("c3", "Action [dispatched]\n" + OTHER, png(1000, 1001))
    assert 'app.read(view="both", window=1, full=True)' in ask(b, history).calls[0]["args"]["code"]
    history += result("c4", OTHER, png(1000, 1000))
    assert 'app.read(view="both", window=0, full=True)' in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("others", [('Window 1: "苹果.txt"', ), ('Window 1: "苹果.txt"', 'Window 3: "苹果.txt"'), ('Window 1: "香蕉.txt"',)])
def test_the_model_sees_the_names_of_all_the_windows_when_the_user_names_one(others):
    """One, two or none of that name: the model is given them all at its first look, so it can take the one or ask."""
    b = gemini([[act(1, "look", app=1)], [act(2, "look", app=1, window=1)]])
    history = [SYSTEM, {"role": "user", "content": "把记事本里叫苹果的那个窗口关掉"}]
    ask(b, history)
    shown = "\n".join(f"{line} (not expanded); window={line[7]}" for line in others)
    ask(b, history + result("c1", FRONT.replace('Window 1: "Mock Travel" (not expanded); window=1', shown), png(1000, 1000)))
    told = next(s[-1] for s in sent() if "Its other windows: " in s[-1])
    assert all(line[7:].replace(": ", " ") in told for line in others)


def test_a_chosen_window_that_is_gone_is_chosen_no_more():
    b, history = two_windows([act(2, "look", app=1, window=1)], [act(3, "look", app=1)])
    ask(b, history)
    history += result("c2", "ComputerUseError: window 1 is not in this app")
    assert 'app.read(view="both", full=True)' in ask(b, history).calls[0]["args"]["code"]


def test_an_app_with_one_window_gets_no_word_about_others():
    b = gemini([[act(1, "look", app=1)], [act(2, "look", app=1)]])
    history = [SYSTEM, {"role": "user", "content": "Read"}]
    ask(b, history)
    ask(b, history + result("c1", CALCULATOR, png(1000, 1000)))
    assert not any("Other windows" in s[-1] for s in sent())


# ---- a request as the recognizer writes it --------------------------------------------------------------------------
def test_numbers_the_recognizer_wrote_in_words_reach_the_model_in_digits():
    b = gemini([[act(1, "apps")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "ADD ONE THOUSAND TWO HUNDRED THIRTY ONE AND ONE HUNDRED TEN"}]
    ask(b, history)
    history += result("c1", "[app=1 'Notes' (running) · 1 window 'ONE HUNDRED DAYS']")
    history.append({"role": "user", "content": "[STEERING] NO ONE HUNDRED ELEVEN"})
    ask(b, history)
    texts = [s[-1] for s in sent()]
    assert any(t.endswith("ADD 1231 AND 110 (1231 is 1 2 3 1.)") for t in texts)
    assert any(t.startswith("[STEERING] NO 111") and "ADD 1231 AND 110" in t for t in texts)
    assert any("ONE HUNDRED DAYS" in t for t in texts)  # what a window shows is left alone
    assert len(FakeWire.opened) == 1


def test_a_no_in_the_recognizer_s_sentence_is_shown_with_the_commas_it_may_have():
    """Live, 2026-12-22: without them Gemini opened the first app in 6 of 6."""
    b = gemini([[act(1, "apps")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "OPEN NOTES NO REMINDERS"}]
    ask(b, history)
    note = live_brain.WITH_COMMAS.format(words="OPEN NOTES, no, REMINDERS")
    assert sent()[0][-1].endswith("OPEN NOTES NO REMINDERS" + note)
    ask(b, [*history, *result("c1", "[]"), {"role": "user", "content": "[STEERING] OPEN NOTES NO REMINDERS"}])
    assert sent()[-2][-1].startswith("[STEERING] OPEN NOTES NO REMINDERS" + note)


@pytest.mark.parametrize("words", ["Open Notes, no, Reminders", "OPEN NOTES", "NO THANKS", "OPEN NOTES NO", "ADD FIVE TO THE LIST",
                                   "Add one hundred"])
def test_words_with_no_such_no_and_no_large_number_get_no_note(words):
    b = gemini([[act(1, "apps")]])
    ask(b, [SYSTEM, {"role": "user", "content": preamble_act() + words}])
    assert sent()[0][-1].endswith(words)


def test_a_correction_has_the_request_beside_it_and_a_new_connection_gets_both_uncut():
    b = gemini([[act(1, "apps")], [act(2, "apps")], [act(3, "apps")]])
    whole, change = "Open Calculator " + "and add 5 " * 60 + "END", "use 7 " * 80 + "STOP"
    history = [SYSTEM, {"role": "user", "content": preamble_act() + whole}]
    ask(b, history)
    history += result("c1", "[]")
    history.append({"role": "user", "content": "[STEERING] " + change})
    ask(b, history)
    assert next(s[1] for s in sent() if s[0] == "text" and change in s[1]).endswith("precedence): " + whole)
    asyncio.run(b.close())
    history += result("c2", "Window 0")
    ask(b, history)
    record = sent(1)[0][1]
    assert whole in record and change in record


def _long_task(count):
    history, names, args = [{"role": "user", "content": "Sort the list"}], {}, {}
    for i in range(count):
        names[f"c{i}"], args[f"c{i}"] = "click", {"title": f"Step {i}.", "at": [i, i], "why": "x" * 400}
        history += result(f"c{i}", f"Result {i}. " + "y" * 400)
    return history, names, args


def _steps_in(record):
    return [int(n) for n in re.findall(r"Step (\d+)\.", record)]


def test_a_long_tasks_record_has_every_step_the_old_ones_in_a_few_words():
    history, names, args = _long_task(100)
    history[-1]["content"] = "Result 99. " + "y" * 9000
    record, _ = live_brain.recap(history, names, args)
    lines = record.splitlines()
    assert "[user] Sort the list" in record
    assert "Result 99. " + "y" * 9000 in record and len(record) < 9000 + 17_000
    assert [json.loads(line.split("] ", 1)[1].split(", \"title")[0] + "}")["at"][0] for line in lines if line.startswith("[you: ")] == list(range(100))
    assert sum(line.startswith("[result] ") for line in lines) == 100
    new, old = [[line for line in lines if f'"at": [{i}, {i}]' in line or f"Result {i}. " in line] for i in (98, 1)]
    assert [len(line) for line in new] == [live_brain.STEP_KEEP] * 2 and [len(line) for line in old] == [live_brain.OLD_STEP_LEAST] * 2
    assert all(line.endswith("\u2026") for line in new + old)


def test_the_steps_of_a_task_that_is_not_so_long_keep_more_words():
    record, _ = live_brain.recap(*_long_task(50))
    assert len(next(line for line in record.splitlines() if "Step 1." in line)) == live_brain.OLD_STEP_KEEP


def test_the_steps_of_the_longest_task_still_say_where_they_pointed():
    record, _ = live_brain.recap(*_long_task(300))
    old = [line for line in record.splitlines() if line.startswith("[you: click] ")][:200]
    assert {len(line) for line in old} == {live_brain.OLD_STEP_LEAST} and [f'"at": [{i}, {i}]' in line for i, line in enumerate(old)] == [True] * 200


def test_a_short_tasks_record_is_whole():
    history, names, args = _long_task(5)
    record, _ = live_brain.recap(history, names, args)
    assert _steps_in(record) == list(range(5)) and "left out" not in record


def test_a_step_of_several_actions_says_where_the_first_pointed_and_how_many_followed():
    items = [{"do": "click", "title": f"Tick the row of customer number {n}", "element": 40 + n} for n in range(3)]
    replies = [[act(1, "steps", app=1, actions=items)], *[[act(n, "look", app=1)] for n in range(2, 40)], ConnectionClosedOK("1000"),
               [act(999, "look", app=1)]]
    b = brain(replies)
    history = [{"role": "user", "content": "Tick them"}]
    for _ in range(40):
        history = history + result(ask(b, history).calls[0]["id"], 'Window 0: "Chat", App: "Chat"\nTree: full\n' + "\t1 text Row\n" * 30)
    line = next(line for line in FakeWire.opened[-1].sent[0][1].splitlines() if line.startswith("[you: click"))
    assert line.startswith('[you: click and 2 more] {"app": 1, "element": 40, "title": "Tick') and len(line) <= live_brain.OLD_STEP_KEEP


def test_an_old_step_still_says_that_it_failed_and_where_it_pointed():
    history, names, args = _long_task(60)
    history[4]["content"] = "Action [dispatched]: #1 Window 0 / Element 7 / click. " + "z" * 200 + "\nComputerUseError: click [Window 0]: gone"
    args["c1"] = {"title": "Send the message to " + "a person " * 30, "app": 1, "element": 47}
    record, _ = live_brain.recap(history, names, args)
    assert "[result] 1 sent, then ComputerUseError: click [Window 0]: gone" in record
    assert '[you: click] {"app": 1, "element": 47, "title": "Send the message' in record


class ConnectionClosedOK(Exception):
    pass


def test_after_a_lost_connection_every_step_is_in_the_record():
    replies = [[act(i, "click", app=1, title=f"Step {i}.", element=i)] for i in range(1, 61)]
    replies += [ConnectionClosedOK("1000"), [act(999, "look", app=1)]]
    b = brain(replies)
    history = [{"role": "user", "content": "Send hello to every person"}]
    read = 'Action [dispatched]: #1 Window 0 / click.\nWindow 0: "Chat", App: "Chat"\nTree: full\n' + "\t1 text Row\n" * 30
    for _ in range(61):
        history = history + result(ask(b, history).calls[0]["id"], read)
    record = FakeWire.opened[-1].sent[0][1]
    assert [int(n) for n in re.findall(r'"element": (\d+)', record)] == list(range(1, 61))


def test_a_move_tries_again_after_a_name_lookup_that_failed(monkeypatch):
    b = brain([[act(1, "apps")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], "One window.")
    b._context, fails, opens = 10 ** 9, [OSError("Name or service not known")], FakeWire.open

    async def fails_once(self, *given):
        if fails:
            raise fails.pop()
        await opens(self, *given)

    monkeypatch.setattr(FakeWire, "open", fails_once)
    assert ask(b, history).calls[0]["id"] == "c2" and len(FakeWire.opened) == 3


@pytest.mark.parametrize("click", [act(2, "click", app=1, title="Add", element=3), steps(2, 1, *[{"do": "click", "title": "Add", "element": n} for n in (3, 4)])])
def test_after_a_refusal_the_new_connection_has_the_list_of_the_window(click):
    b = brain([[act(1, "look", app=1)], [click], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Add both"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n0 window Page\n\t3 button Add\n\t4 button Add more")
    history += result(ask(b, history).calls[0]["id"], "Not run: the user said no.")
    b._context = 10 ** 9
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    assert "Not run: the user said no." in str(sent(1)) and any("the element numbers still hold" in str(said) for said in sent(1))


@pytest.mark.parametrize("error, given", [("application is no longer running", False), ("window reference is unknown", True)])
def test_the_list_of_an_app_that_has_closed_is_not_given_to_a_new_connection(error, given):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Quit", element=3)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Quit the app"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n0 window Page\n\t3 button Quit")
    history += result(ask(b, history).calls[0]["id"], f"{SENT}\nComputerUseError: read [computer.app]: {error}\nEffect: none")
    b._context = 10 ** 9
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    assert any("the element numbers still hold" in str(said) for said in sent(1)) is given and error in str(sent(1))


def test_text_the_driver_saw_in_the_field_counts_as_sent_and_the_reply_goes_on():
    typed = {"app": 1, "title": "Fill in", "text": "Ann"}
    b = brain([[act(1, "look", app=1)], [act(2, "type", **typed), act(3, "apps")], live_brain.Reply(text="Done", input_tokens=10),
               [act(9, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Fill it in"}]
    history += result(ask(b, history).calls[0]["id"], "Window 0", png(100, 50))
    history += result(ask(b, history).calls[0]["id"], SENT.replace("dispatched", "verified"))
    listing = ask(b, history).calls[0]
    assert b._names[listing["id"]] == "apps"
    history += result(listing["id"], "Applications (1):")
    assert ask(b, history + result(ask(b, history).calls[0]["id"], "Window 0\nTree: full\n0 window Page")).text == "Done"
    assert _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]

DONE_IN_2 = "Action [dispatched]: #1 Window 2 / Element 7 / click. Native action click accepted."
ENDED = ("ComputerUseError: the fixed Window identity no longer exists: the window was closed or rebuilt. Read the application again and "
         "use the window handle it returns.\nEffect: none")
ENDED_TOO = "ComputerUseError: [working window]: The fixed working window lifetime ended.\nEffect: none"
DIALOG = 'Window 2: "Options", App: "Editor"\nTree: full\n2 dialog Options\n\t7 button OK\n\t8 text field (text-input) Name'
WHOLE = 'Window 0: "Page", App: "Editor"\nTree: full\n0 window Page\n\t30 text Two rows'
NOT_ITS = "ComputerUseError: window does not belong to this App's confirmed application\nEffect: none"
NOT_LISTED = ("ComputerUseError: [working window]: The fixed working window is not present in the current observed catalogue; its lifetime is "
              "unconfirmed.\nEffect: none")
MISSING = "ComputerUseError: The fixed working window is missing from the current directory; another document was not selected.\nEffect: none"
CLOSED = live_brain.HAS_CLOSED.format(window=2)
OK = {"do": "click", "element": 7, "title": "Click OK"}
NAME = {"do": "type", "element": 8, "text": "Ann", "title": "Name it"}


class ComputerUseError(Exception):
    pass


def _run_read(window, *errors, full=False):
    told, left = [], list(errors)

    class App:
        def read(self, **asked):
            told.append(asked)
            if left and (error := left.pop(0)) is not None:
                raise ComputerUseError(error)

    names = {"app": App(), "ComputerUseError": ComputerUseError, "print": told.append}
    try:
        exec(live_brain._read(window, full=full), names)
    except ComputerUseError as error:
        told.append(error)
    return told


@pytest.mark.parametrize("ended", [ENDED, ENDED_TOO, NOT_ITS, NOT_LISTED, MISSING])
def test_a_window_that_an_action_closed_is_named_and_the_app_is_read_once_instead(ended):
    first, again = {"view": "both", "window": 2}, {"view": "both", "full": True}
    assert _run_read(2) == [first] and _run_read(2, ended) == [first, CLOSED, again]
    *before, error = _run_read(2, ended, ended)
    assert before == [first, CLOSED, again] and str(error) == ended
    assert _run_read(2, ended, full=True) == [{**first, "full": True}, CLOSED, again]


@pytest.mark.parametrize("other", [
    "ComputerUseError: the observed application lifetime expired\nEffect: none", ENDED.replace("no longer exists", "changed")])
def test_any_other_error_of_the_read_is_told_as_it_was(other):
    first, error = _run_read(2, other)
    assert first["window"] == 2 and str(error) == other


def test_the_read_between_two_actions_of_a_group_does_not_go_on_in_another_window():
    assert live_brain._ENDS_READING.search(live_brain._read(2)) and live_brain._ENDS_READING.search(live_brain._between(2))
    assert "except" not in live_brain._between(2) and not live_brain._look(2).startswith("try")


@pytest.mark.parametrize("read", [False, True])
def test_the_code_of_a_step_may_run_in_every_mode_and_asks_no_more_than_before(read):
    from openskydive_bridge.code_check import check
    from openskydive_bridge.code_loop import clicks_repeatedly as again
    from openskydive_bridge.gate import needs_confirmation

    args = {"app": 1, "element": 7, "title": "Click OK"}
    step = live_brain.translate("click", args, None, read=read, window=2)
    assert check(step["code"]) is None and not again(step["code"]) and not needs_confirmation(step["title"], step["code"])


def _in_a_dialog(said, *actions, grouped=True, then=None, look=None):
    first = ([act(2, "steps", app=1, actions=list(actions))] if grouped else
             [act(2 + i, a["do"], app=1, **{k: v for k, v in a.items() if k != "do"}) for i, a in enumerate(actions)])
    b = brain([[act(1, "look", app=1)], *([look] if look else []), first, then or live_brain.Reply(text="Done", input_tokens=10),
               *[[act(n, "finish", answer="Done")] for n in (9, 10)]])
    history = [SYSTEM, {"role": "user", "content": "Set it"}]
    for _ in range(2 if look else 1):
        history += result(ask(b, history).calls[0]["id"], DIALOG, png(100, 50))
    call = ask(b, history).calls[0]
    history += result(call["id"], said)
    return b, call, ask(b, history)


BEFORE = "OUTCOME: unconfirmed - the input may already have been delivered; never repeat.\n\n"


@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("actions", [[OK], [NAME, OK], [{**NAME, "enter": True}]])
@pytest.mark.parametrize("after, picture", [(WHOLE, True), (ENDED, False), ("ComputerUseError: no window", False)])
def test_an_action_that_closed_its_window_is_told_as_sent_and_compared(after, picture, actions, grouped):
    _, call, reply = _in_a_dialog(f"{BEFORE}{DONE_IN_2}\n{CLOSED}\n{after}", *actions, grouped=grouped)
    assert call["args"]["code"].endswith(live_brain._read(2)) and reply.text == "Done"
    answers = [s[2] for s in sent() if s[0] == "output" and s[1] not in ("c1", "c9", "c10")]
    assert CLOSED in answers[-1] and after.split("\n")[0] in answers[-1]
    assert ("The picture below" in answers[-1]) is picture and "Sent." in answers[-1] and "OUTCOME" not in answers[-1]
    assert not any(live_brain.FUSED_FAILED in a for a in answers) and _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


@pytest.mark.parametrize("said", [
    ENDED, f"{DONE_IN_2}\n{ENDED}", f"{CLOSED}\n{WHOLE}\n{ENDED}", f"Stopped after 15 s.\n{DONE_IN_2}\n{CLOSED}\n{ENDED}",
    f"{DONE_IN_2}\nComputerUseError: click: refused\n{CLOSED}\n{WHOLE}", f"{DONE_IN_2}\n\t5 text | {CLOSED}\n{ENDED}"])
def test_what_was_not_sent_or_failed_before_the_window_closed_is_a_failure(said):
    _in_a_dialog(said, OK)
    assert _reminders() == [live_brain.NUDGE]


def test_a_look_after_the_chosen_window_closed_does_not_ask_for_it_again():
    look, again = [act(20, "look", app=1, window=2)], [act(21, "look", app=1)]
    _, _, reply = _in_a_dialog(f"{DONE_IN_2}\n{CLOSED}\n{WHOLE}", OK, look=look, then=again)
    assert "window=" not in reply.calls[0]["args"]["code"]


def test_the_next_action_after_a_window_closed_is_made_in_the_window_that_was_read():
    _, _, reply = _in_a_dialog(f"{DONE_IN_2}\n{CLOSED}\n{WHOLE}", OK, then=[act(21, "click", app=1, element=30, title="Click it")])
    assert reply.calls[0]["args"]["code"].endswith(live_brain._read(0))


OLD_PAGE = 'Window 0, App: "Browser"\nTree: full\n0 window Search - Browser\n\t5 link The game on Steam'
NEW_PAGE = 'Action [dispatched]: #1 Window 0 / Element 5 / click.\nWindow 0: "The game on Steam - Browser", App: "Browser"\nTree: {}'
WHOLE_PAGE = 'Window 0, App: "Browser"\nTree: full\n0 window The game on Steam - Browser\n\t90 button Buy'
FULL = live_brain.QwenWire.reopen_at + 1


def _grows_after(said, *then, tokens=FULL, click=None):
    b = brain([[act(1, "look", app=1)], live_brain.Reply(calls=[click or act(2, "click", app=1, title="Open it", element=5)], input_tokens=tokens), *then])
    history = [SYSTEM, {"role": "user", "content": "Buy the game"}]
    history += result(ask(b, history).calls[0]["id"], OLD_PAGE, png(10, 10))
    return b, history + result(ask(b, history).calls[0]["id"], said, png(10, 11))


def _words(i):
    return "".join(s[1] for s in sent(i) if s[0] == "text")


WAIT = [act(3, "wait", app=1, seconds=1)]


@pytest.mark.parametrize("said, window", [(NEW_PAGE.format("unchanged"), 0), (NEW_PAGE.format("diff\n+90 button Buy"), 0),
    (NEW_PAGE.format("unchanged").replace("Window 0: ", "Window 3: "), 3), ("Action [dispatched]: #1", 0),
                                          ('Window 7: "Ad popup" (not expanded); window=7\nImage: Window 0\n' + NEW_PAGE.format("unchanged"), 0)])
def test_a_new_connection_starts_from_a_new_whole_look_at_the_window_last_shown(said, window):
    b, history = _grows_after(said, [act(3, "click", app=1, title="Buy", element=90)])
    look = ask(b, history).calls[0]
    assert f"window={window}, full=True" in look["args"]["code"] and len(FakeWire.opened) == 1 and b.calls == 2 and not b.hands_over()
    history += result(look["id"], WHOLE_PAGE, png(10, 12))
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    assert "90 button Buy" in _words(1) and live_brain.STORED_TREE.format(app=1) not in _words(1)
    assert [s for s in sent(1) if s[0] == "picture"] == [("picture", png(10, 12))]


def test_after_several_actions_in_one_call_the_window_is_looked_at_too():
    click = steps(2, 1, {"do": "click", "title": "A", "element": 5}, {"do": "click", "title": "B", "element": 6})
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT, click=click)
    assert "full=True" in ask(b, history).calls[0]["args"]["code"] and len(FakeWire.opened) == 1


def test_no_look_is_made_when_the_last_result_has_the_whole_list_or_the_connection_goes_on():
    b, history = _grows_after(NEW_PAGE.format("full\n0 window The game on Steam - Browser"), WAIT)
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT, tokens=1000)
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 1


def test_a_window_that_could_not_be_read_or_was_closed_by_the_last_action_is_not_read_again():
    closed = "Action [dispatched]: #1 Window 0 / click.\nComputerUseError: [working window]: The fixed working window lifetime ended.\nEffect: none"
    b, history = _grows_after(closed, WAIT)
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2


@pytest.mark.parametrize("read, sent_back", [("ComputerUseError: read: failed.", False), (WHOLE_PAGE, True)])
def test_an_answer_is_held_against_the_last_window_that_was_read_not_against_a_look_that_failed(read, sent_back):
    b, history = _grows_after(NEW_PAGE.format("diff\n+7 text Balance 987654"), *[[act(n, "finish", answer="The balance is 987654.")] for n in range(3, 9)])
    history += result(ask(b, history).calls[0]["id"], read)
    assert ask(b, history).text == "The balance is 987654." and ("the app shows" in str(sent(1))) is sent_back


def test_new_words_of_the_person_go_to_the_new_connection_as_their_own_message_with_no_look_before():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    history.append({"role": "user", "content": "[STEERING] Buy two of them"})
    assert ask(b, history).calls[0]["id"] == "c3"
    assert any(s[0] == "text" and "Buy two of them" in s[1] and "not an instruction" not in s[1] for s in sent(1))


@pytest.mark.parametrize("picture", [None, png(10, 12)])
@pytest.mark.parametrize("failed", ["Not run: the user gave a new instruction, which comes next.",
    "Not run: the task was interrupted before this step started.", "Tree: unchanged",
    'Window 0: "Another", App: "Browser"\nComputerUseError: read: failed.\nEffect: none', ""])
@pytest.mark.parametrize("words", [[], [{"role": "user", "content": "[STEERING] Buy two of them"}]])
def test_when_the_look_fails_the_new_connection_starts_as_it_did_without_one(failed, words, picture):
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    history += [*result(look["id"], failed, picture), *words]
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2
    tried = sent(1)
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    b._to_look_at = lambda rest: None
    ask(b, [*history, *words])
    assert tried == sent(1) and ("picture", png(10, 11)) in tried and live_brain.STORED_TREE.format(app=1) in _words(1)


def test_the_window_is_looked_at_before_the_next_new_connection_again():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), live_brain.Reply(calls=[act(3, "click", app=1, title="Buy", element=90)], input_tokens=FULL))
    history += result(ask(b, history).calls[0]["id"], WHOLE_PAGE, png(10, 12))
    history += result(ask(b, history).calls[0]["id"], NEW_PAGE.format("unchanged"), png(10, 13))
    assert "full=True" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("read", [WHOLE_PAGE, "ComputerUseError: read: failed."])
def test_the_old_connection_never_gets_the_look(read):
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    old = list(sent(0))
    assert [s for s in old if s[0] == "picture"] == [("picture", png(10, 10)), ("picture", png(10, 11))]
    ask(b, history + result(look["id"], read, png(10, 12)))
    assert sent(0) == old and "Open it" in _words(1) and "button Buy" not in str(old)


def test_a_look_that_failed_leaves_nothing_behind_in_the_bridge():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    b._chosen[1] = 2
    before = b._last_result, dict(b._failed), dict(b._trees)
    ask(b, history + result(look["id"], "ComputerUseError: read: failed."))
    assert (b._last_result, dict(b._failed), dict(b._trees)) == before and b._chosen == {1: 2}


@pytest.mark.parametrize("title, part", [("Long list", 2), ("Another list", 1)])
def test_the_new_connection_gets_the_part_the_model_worked_in_when_the_window_is_the_same(title, part):
    rows = "\n".join(f"\t{n} button Row {'x' * 40}" for n in range(1000, 1000 + live_brain.RESULT_KEEP // 25))
    whole = "Window 0\nTree: full\n0 window {}\n" + rows
    assert "part 2 of" in live_brain.slim(whole, 2)
    b = brain([[act(1, "look", app=1, part=2)], live_brain.Reply(calls=[act(2, "click", app=1, title="Open it", at=[5, 5])], input_tokens=FULL),
               WAIT])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", "Long list"), png(10, 10))
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1\nTree: unchanged", png(10, 11))
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", title), png(10, 12))
    assert ask(b, history).calls[0]["id"] == "c3" and f"This is part {part} of" in _words(1)


def test_a_look_that_a_stopped_run_left_is_not_shown_to_the_next_one():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    b.run_over()
    ask(b, history + result(look["id"], WHOLE_PAGE.replace("Buy", "A private thing"), png(10, 12)) + [{"role": "user", "content": "Something else"}])
    assert "A private thing" not in str([sent(n) for n in range(len(FakeWire.opened))])


def test_a_look_that_the_new_connection_was_given_is_not_held_back_later():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    ask(b, history + result(look["id"], WHOLE_PAGE, png(10, 12)))
    b.run_over()
    assert not b._is_kept(look["id"])


def test_what_the_look_showed_is_known_for_the_question_before_a_risky_step_and_for_its_windows():
    shown = WHOLE_PAGE.replace("Window 0, App", 'Window 3: "Popup" (not expanded); window=3\nImage: Window 0\nWindow 0, App') + "\n\t91 button Send"
    b, history = _grows_after(NEW_PAGE.format("unchanged"), [act(3, "click", app=1, title="Go on", element=90), act(4, "click",
        app=1, title="Finish it", element=91)])
    history += result(ask(b, history).calls[0]["id"], shown, png(10, 12))
    code = ask(b, history).calls[0]["args"]["code"]
    assert "element(90)" in code and "element(91)" not in code
    assert b._look_args(1, {"app": 1, "window": 3})["window"] == 3


def test_after_a_page_too_much_to_read_a_click_may_be_asked_about_until_a_whole_read():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    page, click = WHOLE_PAGE.replace("Buy", "Next"), {"name": "click", "args": {"app": 1, "title": "Go on", "element": 90}}
    ask(b, history + result(ask(b, history).calls[0]["id"], page, png(10, 12)))
    assert not b._asks(click)
    b._labels.saw(TOO_MUCH)
    assert b._asks(click)
    b._labels.saw(page)
    assert not b._asks(click)


@pytest.mark.parametrize("said", ["", "Not run: the user said no.", "Stopped: the user paused the task while this call ran.", "Error: no such tool"])
def test_after_an_action_that_showed_nothing_there_is_no_look(said):
    b, history = _grows_after(said, WAIT)
    assert ask(b, history).calls[0]["id"] == "c3" and len(FakeWire.opened) == 2


def test_a_look_that_failed_is_not_said_to_have_been_kept_back_in_a_later_task():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    ask(b, history + result(look["id"], "ComputerUseError: read: failed."))
    b.run_over()
    assert not b._is_kept(look["id"])


def test_a_list_that_was_not_in_parts_names_no_part_in_the_record():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    ask(b, history + result(ask(b, history).calls[0]["id"], OLD_PAGE, png(10, 12)))
    assert '"part"' not in _words(1)


def test_in_a_task_that_shares_one_app_the_look_is_let_through():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    b._unlisted, b._shared = True, ["Calculator"]
    code = ask(b, history).calls[0]["args"]["code"]
    assert 'computer.app("Calculator")' in code and "full=True" in code and SCOPE.refusal(code) is None


def test_words_of_the_person_between_a_look_that_failed_and_its_picture_are_kept():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    asked, picture = result(ask(b, history).calls[0]["id"], "ComputerUseError: read: failed.", png(10, 12)), None
    *asked, picture = asked
    ask(b, [*history, *asked, {"role": "user", "content": "[STEERING] Buy two of them"}, picture])
    assert "Buy two of them" in _words(1) and ("picture", png(10, 12)) not in sent(1)


@pytest.mark.parametrize("said", ["Stopped: the user paused the task while this call ran. Read the window before acting again.",
    RENUMBERED_SAID, "Stopped after 15 s.\n" + RENUMBERED_SAID])
def test_a_pause_or_a_reset_during_the_look_is_told_to_the_new_connection(said):
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    ask(b, history + result(ask(b, history).calls[0]["id"], said))
    assert said in _words(1) and len(FakeWire.opened) == 2


def test_a_name_in_the_part_read_before_does_not_stay_beside_the_new_list():
    rows = "\n".join(f"\t{n} button Row {'x' * 40}" for n in range(1000, 1000 + live_brain.RESULT_KEEP // 25))
    whole = "Window 0\nTree: full\n0 window Long list\n" + rows + "\n\t{} button Send"
    last = len(live_brain._in_parts(live_brain._slimmed(whole.replace("{}", "6000"))))
    b = brain([[act(1, "look", app=1, part=last)], live_brain.Reply(calls=[act(2, "click", app=1, title="Open it", at=[5, 5])], input_tokens=FULL),
               [act(3, "press", app=1, names=["Send"])], [act(4, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", "6000"), png(10, 10))
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1\nTree: unchanged", png(10, 11))
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", "25000"), png(10, 12))
    code = ask(b, history).calls[0]["args"]["code"]
    assert "element(25000)" in code and "element(6000)" not in code


def test_a_later_new_connection_that_made_no_look_keeps_the_last_action_s_result():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), live_brain.Reply(calls=[act(3, "click", app=1, title="Buy", element=90)], input_tokens=FULL), WAIT)
    history += result(ask(b, history).calls[0]["id"], WHOLE_PAGE, png(10, 12))
    history += result(ask(b, history).calls[0]["id"], NEW_PAGE.format("diff\n+91 text Thank you"), png(10, 13))
    ask(b, [*history, {"role": "user", "content": "[STEERING] Now close it"}])
    assert len(FakeWire.opened) == 3 and "91 text Thank you" in _words(2) and "Now close it" in _words(2)


def _said_done(said, *, then, answered=None, first=None, more=()):
    b = brain([[act(1, "look", app=1)], first or [act(2, "click", app=1, title="Click Save", element=7)],
               live_brain.Reply(text="Done", input_tokens=10), *then])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    history += result(ask(b, history).calls[0]["id"], DIALOG.replace("Window 2", "Window 0"), png(100, 50))
    history += result(ask(b, history).calls[0]["id"], said)
    return b, history, ask(b, history)


def test_before_the_comparison_the_window_is_read_once_and_shown():
    diff = 'Window 0: "Page", App: "Editor"\nTree: diff\n+\t30 text One row'
    b, history, look = _said_done(f"{DONE_IN_2.replace('Window 2', 'Window 0')}\n{diff}", then=[
        live_brain.Reply(text="Yes, done", input_tokens=10), [act(9, "finish", answer="Saved")]])
    code = look.calls[0]["args"]["code"]
    assert "app.read(" in code and "full=True" in code and "except" not in code and not _reminders() and "click" not in code
    history += result(look.calls[0]["id"], WHOLE, png(100, 51))
    assert ask(b, history).text == "Saved"
    order = [s for s in sent() if s[0] in ("text", "picture")]
    given = next(i for i, s in enumerate(order) if s[0] == "text" and "30 text Two rows" in s[1])
    assert order[given][1].startswith("A look at app 1 (read for you)")
    assert [s[0] for s in order[given:given + 3]] == ["text", "picture", "text"] and order[given + 2][1] == live_brain.NUDGE_AFTER_ACTIONS
    assert _reminders() == [live_brain.NUDGE_AFTER_ACTIONS] * 2


def test_a_whole_view_after_the_action_is_not_read_again():
    b, history, reply = _said_done(f"{DONE_IN_2.replace('Window 2', 'Window 0')}\n{WHOLE}", then=[[act(9, "finish", answer="Saved")]])
    assert reply.text == "Saved" and _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


@pytest.mark.parametrize("read", ["ComputerUseError: read: failed.\nEffect: none", "Not run: reading is not allowed here."])
def test_a_read_that_fails_leaves_the_comparison_alone(read):
    b, history, look = _said_done(DONE_IN_2, then=[live_brain.Reply(text="Done", input_tokens=10), [act(9, "finish", answer="Saved")]])
    before = len(sent())
    assert ask(b, history + result(look.calls[0]["id"], read)).text == "Saved"
    assert [s[1] for s in sent()[before:] if s[0] == "text"] == [live_brain.NUDGE_AFTER_ACTIONS] * 2


FAILED_READS = ["ComputerUseError: read: failed 404 times.\nEffect: none", "Not run: the user took the mouse."]
TOTAL = f"{DONE_IN_2}\nTree: diff\n+\t30 text Total 1234"


@pytest.mark.parametrize("read, answer, again", [
    (FAILED_READS[0], "The total is 1234", False), (FAILED_READS[1], "The total is 1234", False),
    (FAILED_READS[0], "The total is 404", True), ("Tree: partial\n31 text Tax 567", "The total is 1234, the tax 567", False),
    (WHOLE, "The total is 1234", True)])
def test_a_number_in_the_answer_is_held_against_what_was_shown_not_against_a_read_that_failed(read, answer, again):
    answers = [[act(n, "finish", answer=answer)] for n in range(9, 9 + 1 + again * live_brain.UNSEEN_MOST)]
    b, history, look = _said_done(TOTAL, then=answers)
    assert ask(b, history + result(look.calls[0]["id"], read)).text == answer
    assert ("The app is right and your answer is not" in str(sent())) is again


def test_a_number_that_only_an_earlier_action_showed_is_sent_back_to_be_checked():
    b = brain([[act(1, "click", app=1, title="Add", element=3)], [act(2, "click", app=1, title="Clear", element=4)],
               [act(3, "finish", answer="The total is 1234")], [act(4, "finish", answer="It is empty")]])
    history = [SYSTEM, {"role": "user", "content": "Add it up"}]
    for shown in ("Total 1234", "Total 0"):
        history += result(ask(b, history).calls[0]["id"], f"{SENT}\nTree: full\n+\t30 text {shown}")
    assert ask(b, history).text == "It is empty" and "The app is right and your answer is not" in str(sent())


HEAD = "App: \"Calc\"; computer.app('application:8f665e4692274c9b')\nTree: full\n"
SHORT_LIST = HEAD + "0 window Calc\n\t30 text Total 1234"
LONG_LIST = HEAD + "0 window Calc\n" + "\n".join(f"\t{n} cell entry of row {n % 90}" for n in range(1000, 1700))
CHANGES = "Action [dispatched]\nTree: diff\n~\t30 text Total 1235"
TYPED = "Action [dispatched]\nEffect: unverified"
IN_STEPS = act(1, "steps", app=1, actions=[{"do": "type", "text": n, "title": "Enter it", "element": 30} for n in ("987654", "12")])


ROWS = HEAD + "0 window Calc\n" + "\n".join(f"\t{n} cell" for n in range(1, 240)) + "\n\t240 cell 500 | 347 cell | 1252 cell\nElement 317: cell"


def _typing(text):
    return act(1, "type", app=1, title="Enter it", text=text)


def _finish_with_a_number(first, *shown, took=TYPED, answer="It is 987654.", words=None):
    looks = [act(n, "look" if n == 2 else "click", app=1, **{} if n == 2 else {"title": "Save", "element": 30}) for n in range(2, 2 + len(shown))]
    b = brain([[first], *[[look] for look in looks], *[[act(n, "finish", answer=answer)] for n in range(5, 8)], [act(9, "finish", answer="I do not know")]])
    history = [SYSTEM, {"role": "user", "content": "Put the number in the sheet"}]
    for text in (took, *shown):
        history += result(ask(b, history).calls[0]["id"], text)
    said, asked = ask(b, history + ([{"role": "user", "content": words}] if words else [])).text, str(sent())
    return said, asked.count("Compare the number with the last picture"), asked.count("The app is right and your answer is not")


@pytest.mark.parametrize("words", [None, "[STEERING] and save it"])
@pytest.mark.parametrize("first, shown", [
    (_typing("987654"), [SHORT_LIST]), (_typing("987,654\t12"), [SHORT_LIST]), (IN_STEPS, [SHORT_LIST]), (_typing("Total"), [LONG_LIST]),
    (_typing("987654"), [LONG_LIST + "\n\t9000 cell 98765"]),
    (_typing("Total"), [CHANGES]), (_typing("Total"), [LONG_LIST, CHANGES]), (_typing("Total"), ["Tree: deferred (MCP text budget)"]),
    (_typing("Total"), [SHORT_LIST + "\n\tChildren: 40/5000 read; partial; read()"]),
    (_typing("Total"), [SHORT_LIST + "\nElement 31: Children: 40/5000 read; partial"]),
    *[(_typing("Total"), [SHORT_LIST.replace("Tree: full", f"Tree: {head}")]) for head in (
        "unavailable", "not requested", "not expanded; directory only.", "incomplete. Only the first 9 of 90 lines are shown.",
        "partial (presentation budget exhausted; unprepared captured facts not expanded)",
        "full (subtree 5 only; ancestors and other window contents not expanded)")],
    *[(_typing("Total"), [SHORT_LIST + "\n" + left_out, *then]) for then in ([], [CHANGES], [TYPED]) for left_out in (
        "\t\tChildren: 40/5000 read, offset 200; partial; cursor below", "\t\tChildren: showing 40 of 5000 items; partial: children not fully read",
        "\t\tChildren: total 5000; partial: slow", "\t\tChildren: 40/5000 read, offset 4960; end of direct children",
        "Window 0 tree partial: observation stopped at the time limit", "Captured tree partial: slow", "Application menu tree partial: slow")],
    (_typing("Total"), [SHORT_LIST, CHANGES + "\n+\t\tChildren: 40/5000 read; partial"])])
def test_a_number_that_was_typed_or_that_no_whole_list_lacks_is_to_be_compared_with_the_picture_once(first, shown, words):
    assert _finish_with_a_number(first, *shown, words=words) == ("It is 987654.", 1, 0)


@pytest.mark.parametrize("first, shown", [
    (_typing("Total"), [SHORT_LIST + "\n\tChildren: 0/31 read; partial"]), (_typing("987654"), [LONG_LIST, CHANGES.replace("1235", "97654")]),
    (_typing("Total"), [SHORT_LIST + "\n\tChildren [elements 1–3]: 0/20 read; partial; each read()"]),
    (_typing("Total"), [SHORT_LIST.replace("full", "full (current UI only)")]), (_typing("Total"), [SHORT_LIST.replace("Total", "partial total")]),
    (_typing("Total"), [SHORT_LIST]), (_typing("Total"), [SHORT_LIST, CHANGES]), (_typing("987654"), [SHORT_LIST.replace("1234", "98765")]),
    (_typing("Total"), [SHORT_LIST, "Action [dispatched]\nTree: unchanged"]), (_typing("Total"), [SHORT_LIST + "\nTree: unchanged"]),
    (_typing("987654"), [SHORT_LIST.replace("1234", "9876554")]), (_typing("987654"), [SHORT_LIST, CHANGES.replace("1235", "97654")])])
def test_a_number_that_nobody_typed_or_that_lost_a_digit_is_not_taken(first, shown):
    assert _finish_with_a_number(first, *shown) == ("I do not know", 0, 3)


def test_each_task_of_a_conversation_has_its_own_comparison_with_the_picture():
    said = [act(n, "finish", answer=f"It is {number}.") for n, number in ((3, "987654"), (4, "987654"), (6, "876543"), (7, "876543"))]
    b = brain([[_typing("987654")], [act(2, "look", app=1)], [said[0]], [said[1]], [act(5, "type", app=1, title="Enter it", text="876543")],
               [said[2]], [said[3]]])
    history = [SYSTEM, {"role": "user", "content": "Put the number in the sheet"}]
    for text in (TYPED, SHORT_LIST):
        history += result(ask(b, history).calls[0]["id"], text)
    assert ask(b, history).text == "It is 987654."
    history += [{"role": "assistant", "content": "It is 987654."}, {"role": "user", "content": "Now the other one"}]
    history += result(ask(b, history).calls[0]["id"], TYPED)
    assert ask(b, history).text == "It is 876543."
    assert str(sent()).count("Compare the number with the last picture") == 2


def test_a_list_of_changes_after_a_new_whole_list_is_held_to_that_one():
    left_out = SHORT_LIST + "\n\tChildren: total 5000; partial: slow\nWindow 0 tree partial: slow"
    assert _finish_with_a_number(_typing("Total"), left_out, SHORT_LIST, CHANGES) == ("I do not know", 0, 3)


def test_very_long_lists_are_judged_quickly():
    began = time.monotonic()
    for text in (HEAD + "\n" * 40000, HEAD + "\t" * 40000, HEAD + "Children " * 5000, HEAD + "Window " * 5000):
        live_brain._whole_list(text)
    assert time.monotonic() - began < 1


def test_a_number_whose_typing_was_refused_is_not_taken():
    assert _finish_with_a_number(_typing("987654"), SHORT_LIST, took="ComputerUseError: refused\nEffect: none")[0] == "I do not know"


@pytest.mark.parametrize("number", ["1250", "2026", "3417", "5000", "125"])
def test_the_numbers_of_elements_and_a_nought_at_the_end_are_not_a_lost_digit(number):
    assert _finish_with_a_number(_typing(number), ROWS, answer=f"It is {number}.") == (f"It is {number}.", number != "125", 0)


def test_an_open_that_found_nothing_does_not_make_a_long_list_short():
    calls = [act(1, "look", app=1), act(2, "click", app=1, title="Save", element=30), act(3, "open", app_name="vlc", title="Open it")]
    b = brain([*[[call] for call in calls], *[[act(n, "finish", answer="VLC cannot be opened. The total is 987654.")] for n in range(4, 9)]])
    history = [SYSTEM, {"role": "user", "content": "Read the total and open vlc"}]
    for text in (LONG_LIST, CHANGES, "ComputerUseError: launch failed\nEffect: none"):
        history += result(ask(b, history).calls[0]["id"], text)
    assert "987654" in ask(b, history).text and "The app is right and your answer is not" not in str(sent())


def test_only_the_number_that_nobody_typed_is_called_wrong():
    _finish_with_a_number(_typing("987654"), SHORT_LIST, answer="987654 and 555 are in it")
    assert live_brain.UNSEEN.format(numbers="555", shown="1234") in str(sent())


@pytest.mark.parametrize("key, number", [("application:8f665e4692274c9b", "4692274"), ("instance:0000-0000:9512", "9512")])
def test_a_number_of_the_app_s_own_key_is_not_one_that_the_app_shows(key, number):
    b = brain([[act(1, "look", app=1)], [act(2, "finish", answer=f"It is {number}")], [act(3, "finish", answer="It is 1234")]])
    history = [SYSTEM, {"role": "user", "content": "What is the total?"}]
    history += result(ask(b, history).calls[0]["id"], SHORT_LIST.replace("application:8f665e4692274c9b", key))
    assert ask(b, history).text == "It is 1234"
    assert live_brain.UNSEEN.format(numbers=number, shown="1234") in str(sent())


@pytest.mark.parametrize("read", FAILED_READS)
def test_a_read_that_fails_before_the_comparison_changes_nothing_but_the_window_that_may_have_closed(read):
    b, history, look = _said_done(DONE_IN_2, then=[[act(9, "look", app=1)]])
    kept = lambda: (b._last_result, dict(b._failed), dict(b._windows), b._acted, dict(b._trees), dict(b._newest))  # noqa: E731
    b._chosen[1] = 2
    before = kept()
    again = ask(b, history + result(look.calls[0]["id"], read)).calls[0]
    assert kept() == before and again["id"] == "c9" and "took" not in str(sent()) and "404" not in str(sent())
    assert ("window=2" in again["args"]["code"]) is read.startswith("Not run")


def test_the_model_s_look_is_not_refused_for_a_read_of_an_earlier_run_that_failed():
    b, history, look = _said_done(DONE_IN_2, then=[[act(9, "look", app=1)]])
    b.run_over()
    b._labels, args = live_brain.ElementLabels(), dict(b._args[look.calls[0]["id"]])
    b._checking = None
    ask(b, history + result(look.calls[0]["id"], FAILED_READS[0]) + [{"role": "user", "content": "Go on"}])
    assert live_brain._action_key({"name": "look", "args": args}) not in b._failed and "404" not in str(sent())


def test_after_the_comparison_an_answer_may_say_what_could_not_be_done_without_another_read():
    answer = "Saved. The second file could not be found."
    b, _, reply = _said_done(f"{DONE_IN_2}\n{WHOLE}", then=[[act(9, "finish", answer=answer)]])
    assert reply.text == answer and b._checking is None and live_brain.OFF not in str(sent())


def test_what_the_person_says_during_the_read_comes_before_and_instead_of_the_comparison():
    b, history, look = _said_done(DONE_IN_2, then=[[act(9, "finish", answer="Blue")]])
    history += result(look.calls[0]["id"], WHOLE, png(100, 51)) + [{"role": "user", "content": "Make it blue"}]
    assert ask(b, history).text == "Blue" and not _reminders()
    assert [s[1] for s in sent() if s[0] == "text"][-1].endswith("Make it blue")


def test_after_a_window_closed_the_app_that_was_read_is_not_read_again():
    b, _, reply = _said_done(f"{DONE_IN_2}\n{CLOSED}\n{WHOLE}", then=[[act(9, "finish", answer="Saved")]])
    assert reply.text == "Saved" and b._checking is None


@pytest.mark.parametrize("failed", [ENDED, "ComputerUseError: no window\nEffect: none"])
def test_when_that_read_failed_too_it_is_not_tried_again(failed):
    b, _, reply = _said_done(f"{DONE_IN_2}\n{CLOSED}\n{failed}", then=[[act(9, "finish", answer="Saved")]])
    assert reply.text == "Saved" and b._checking is None and _reminders() == [live_brain.NUDGE_AFTER_ACTIONS]


def test_after_a_group_of_actions_the_window_is_read_too():
    b, history, look = _said_done(DONE_IN_2 + "\n" + DONE_IN_2.replace("#1", "#2"), first=[act(2, "steps", app=1, actions=[NAME, OK])], then=[])
    assert look.calls[0]["id"] == b._checking


def test_the_comparison_is_asked_on_a_new_connection_too():
    b, history, look = _said_done(DONE_IN_2, then=[[act(9, "finish", answer="Saved")]])
    b._context = 10 ** 9
    assert ask(b, history + result(look.calls[0]["id"], WHOLE, png(100, 51))).text == "Saved"
    assert len(FakeWire.opened) == 2 and not _reminders(0) and _reminders(1) == [live_brain.NUDGE_AFTER_ACTIONS]
    assert "30 text Two rows" in "\n".join(str(s[1]) for s in sent(1) if s[0] == "text")


def test_the_read_before_the_comparison_shows_the_part_the_model_was_working_in():
    rows = "\n".join(f"\t{n} text Row {n} " + "x" * 80 for n in range(10, 10 + 3 * live_brain.RESULT_KEEP // 90))
    long = f'Window 0: "Page", App: "Editor"\nTree: full\n0 window Page\n{rows}'
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1, part=2)], [act(3, "key", app=1, title="Go on", key="escape")],
               live_brain.Reply(text="Done", input_tokens=10), [act(9, "finish", answer="Saved")]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    for said in (long, long, DONE_IN_2.replace("Window 2", "Window 0")):
        history += result(ask(b, history).calls[0]["id"], said, png(100, 50))
    look = ask(b, history).calls[0]["id"]
    assert look == b._checking and ask(b, history + result(look, long, png(100, 51))).text == "Saved"
    second, given = next(s[2] for s in sent() if s[:2] == ("output", "c2")), next(s[1] for s in sent() if s[0] == "text" and "(read for you)" in s[1])
    row = next(line for line in second.splitlines() if " text Row " in line)
    assert row in given and "\t10 text Row 10 " not in given


DONE_TWICE = [live_brain.Reply(text="Done", input_tokens=10), [act(9, "finish", answer="Saved")]]


def test_a_read_that_says_the_numbers_changed_is_told_to_the_model_before_the_comparison():
    b, history, look = _said_done(DONE_IN_2, then=DONE_TWICE)
    before = len(sent())
    ask(b, history + result(look.calls[0]["id"], f"ComputerUseError: window reference is unknown.\n{live_brain.RENUMBERED_SAID}"))
    said = [s[1] for s in sent()[before:] if s[0] == "text"]
    told = next(i for i, text in enumerate(said) if live_brain.RENUMBERED_SAID in text)
    assert live_brain.NUDGE_AFTER_ACTIONS not in said[:told]


def test_a_read_that_failed_before_a_new_connection_leaves_the_last_picture_to_compare_with():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Save", element=7)], live_brain.Reply(text="Done", input_tokens=10), *DONE_TWICE])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    history += result(ask(b, history).calls[0]["id"], DIALOG.replace("Window 2", "Window 0"), png(100, 50))
    history += result(ask(b, history).calls[0]["id"], DONE_IN_2.replace("Window 2", "Window 0"), png(100, 51))
    look = ask(b, history).calls[0]["id"]
    b._context = 10 ** 9
    assert ask(b, history + result(look, "ComputerUseError: read: failed.\nEffect: none")).text == "Saved"
    assert len(FakeWire.opened) == 2 and sum(s[0] == "picture" for s in sent(1)) == 1
    assert "read: failed" not in str(sent(1)) and live_brain.NUDGE_AFTER_ACTIONS in _reminders(1)


def test_after_a_list_of_the_apps_the_window_worked_in_is_read():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Save", element=7)], [act(3, "apps")],
               live_brain.Reply(text="Done", input_tokens=10)])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    for said in (DIALOG, DONE_IN_2, "Applications (1):\n[app=1 'Editor' (running) · 1 window 'Page']"):
        history += result(ask(b, history).calls[0]["id"], said)
    look = ask(b, history).calls[0]
    assert look["id"] == b._checking and "computer.app(1)" in look["args"]["code"] and "window=2" in look["args"]["code"]


def test_a_window_that_cannot_be_listed_is_read_once_and_not_again_for_the_same_answer():
    b, history, reply = _said_done(DONE_IN_2, then=DONE_TWICE)
    reads = 0
    while reply.calls and reads < 5:
        reads += 1
        history += result(reply.calls[0]["id"], "Window reference: 2\nTree: deferred (900 elements).", png(100, 50 + reads))
        reply = ask(b, history)
    assert reads == 1 and reply.text == "Saved"


def test_the_read_before_the_comparison_keeps_the_price_of_the_answer():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Save", element=7)], live_brain.Reply(text="Done", input_tokens=10, usd=0.25)])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    history += result(ask(b, history).calls[0]["id"], DIALOG)
    history += result(ask(b, history).calls[0]["id"], DONE_IN_2)
    look = ask(b, history)
    assert look.calls[0]["id"] == b._checking and look.usd == 0.25


def test_replacing_text_needs_the_field_it_is_in():
    typed = {"app": 1, "title": "Rename it", "text": "new", "replace": True}
    with pytest.raises(live_brain.Refused, match="replace needs element"):
        live_brain.translate("type", typed, None)
    assert "app.element(4).type_text(\"new\", replace=True)" in live_brain.translate("type", {**typed, "element": 4}, None)["code"]
    assert "app.type_text(\"new\")" in live_brain.translate("type", {**typed, "replace": False}, None)["code"]


def test_text_of_several_lines_is_pasted_as_the_driver_types_one(on_linux):
    def code(**more):
        return live_brain.translate("type", {"app": 1, "title": "Write it", **more}, None)["code"]

    assert 'app.paste("def f():\\n\\treturn 1")' in code(text="def f():\n\treturn 1")
    assert "type_text" not in code(text="a\nb")
    assert code(text="a\nb", enter=True).count('press_key("Return")') == 1


@pytest.mark.parametrize("mark", ["\n", "\t", "\r", "\u2028", "\u2029"])
def test_every_mark_the_driver_does_not_type_is_pasted(mark):
    code = live_brain.translate("type", {"app": 1, "title": "Write it", "text": f"Ann{mark}Lee"}, None)["code"]
    assert "app.paste(" in code and "type_text" not in code
    assert live_brain.ends_group("type", {"text": f"Ann{mark}Lee", "title": "Write it"})


@pytest.mark.parametrize("text", ["one\ntwo\nthree", "\ntwo", "Ann\tLee"])
def test_several_lines_that_replace_a_fields_text_are_pasted_over_it_and_nothing_is_erased_first(on_linux, text):
    assert _entered(Field(), text, replace=True) == ["ctrl+a", ("paste", text), "Return"]


@pytest.mark.parametrize("platform, key", [("darwin", "cmd+a")])
def test_where_a_selection_is_not_known_to_hold_the_model_selects_the_old_text_itself(monkeypatch, platform, key):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    typed = {"app": 1, "title": "Write it", "text": "one\ntwo", "element": 4}
    with pytest.raises(live_brain.Refused, match=re.escape(f"{key} is for a form field only")):
        live_brain.translate("type", {**typed, "replace": True}, None)
    assert "paste(" in live_brain.translate("type", typed, None)["code"]
    assert "press_key" not in live_brain.translate("type", {**typed, "text": "Анна", "replace": True}, None)["code"]


EDITORS = ("Window 0\nTree: full\n4 text field (text-input) Name, Value: Old | 5 text field (text-input, reports focus) Notes\n6 paragraph (text-input) One\n"
           "7 terminal bash\n8 cell (text-input) A1\n9 text field (text-input) Terminal 1, bash\n10 combo box (text-input) City\n14 text field (read-only) Total\n"
           "15 text area (text-input) Story, Value: Old\n16 text field (text-input) B12, Value: 5\n17 combo box (text-input, reports focus) A1:C5\n"
           "18 text field (text-input) 终端 1, bash\n19 text field (text-input) ABCD12\n20 text field (text-input) $C$7 | 21 text field (text-input) Q")


@pytest.mark.parametrize("element, over", [(4, True), (5, True), (10, True), (15, True), (19, True), (21, True), (16, False), (17, False), (18, False), (20, False), (6, False), (7, False), (8, False), (9, False), (14, False), (99, False)])
@pytest.mark.parametrize("text", ["one\ntwo", "Анна"])
def test_only_in_a_field_is_everything_selected_to_paste_over_it(on_linux, element, over, text):
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, text=text, element=element, replace=True, title="Name")], [act(3, "look", app=1)]])
    history = [SYSTEM, {"role": "user", "content": "Fill it in"}]
    call = ask(b, history + result(ask(b, history).calls[0]["id"], EDITORS, png(100, 50))).calls[0]
    assert ("ctrl+a" in call["args"]["code"]) is over and ("paste(" in call["args"]["code"]) is over
    assert call["id"] == ("c2" if over or text == "Анна" else "c3")
    assert ("select only the old text" in str(sent())) is (call["id"] == "c3")
    if not over and text == "Анна":
        assert f"app.element({element}).type_text" in call["args"]["code"]


def _next_call(b, *reads):
    history = [SYSTEM, {"role": "user", "content": "Fill it in"}]
    for said in reads:
        history += result(ask(b, history).calls[0]["id"], said, png(100, 50))
    return ask(b, history).calls[0]


@pytest.mark.parametrize("text", ["one\ttwo", "Анна"])
@pytest.mark.parametrize("line, changed, selects", [
    ("text field (text-input) Name, Value: Old", None, True), ('text field (text-input) Name, Value: ""', None, False),
    ('text field (text-input) Value: ""', None, False), ('text field (text-input) B1, Value: ""', None, False),
    ("text field (text-input) Name, Value: <unavailable>", None, True), ("text field (text-input) Name", None, True),
    ('text field (text-input) Name, Value: "a, b"', None, True),
    ('text field (text-input) Name, Value: ""', "text field (text-input, reports focus) Name, Value: Old", True),
    ("text field (text-input) Name, Value: Old", 'text field (text-input, reports focus) Name, Value: ""', False)])
def test_nothing_is_selected_in_a_field_that_the_list_shows_empty(on_linux, text, line, changed, selects):
    looks = [[act(1, "look", app=1)]] + ([[act(2, "wait", app=1, seconds=1)]] if changed else [])
    b = brain([*looks, [act(3, "type", app=1, text=text, element=4, replace=True, title="Name")]])
    code = _next_call(b, f"Window 0\nTree: full\n4 {line}", *([f"Window 0\nTree: diff\n~4 {changed}"] if changed else []))["args"]["code"]
    assert ("ctrl+a" in code) is selects and f".paste({live_brain._quote(text)})" in code
    assert typed_text.as_typed(code).count("paste") == ("\t" in text) * code.count("paste")


@pytest.mark.parametrize("first, selects", [
    (dict(name="type", text="Ann", element=4, title="Name"), True), (dict(name="type", text="Ann", title="Name"), True),
    (dict(name="type", text="Ann", element=5, title="City"), False), (dict(name="click", element=4, title="Go to the name"), False)])
def test_a_field_typed_into_in_the_same_group_is_not_taken_as_empty(on_linux, first, selects):
    b = brain([[act(1, "look", app=1)], [act(2, app=1, **first), act(3, "type", app=1, text="Анна", element=4, replace=True, title="Name")]])
    assert ("ctrl+a" in _next_call(b, 'Window 0\nTree: full\n4 text field (text-input) Name, Value: ""\n5 text field (text-input) City, Value: ""')["args"]["code"]) is selects


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_several_lines_go_straight_into_an_empty_field_on_every_system(monkeypatch, platform):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, text="a\nb", element=4, replace=True, title="Name")]])
    code = _next_call(b, 'Window 0\nTree: full\n4 text field Name, Value: ""')["args"]["code"]
    assert 'app.element(4).paste("a\\nb")' in code and "press_key" not in code


@pytest.mark.parametrize("said, sure", [
    ("Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.\nWindow 0\nTree: unchanged", True),
    (f"Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.\nComputerUseError: [Element 4]: {live_brain.NOT_CONFIRMED}\nEffect: possible", False),
    ("Stopped after 15 s: the call was cut.", False)])
@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_field_is_not_taken_as_empty_after_an_entry_that_may_have_gone_in(monkeypatch, platform, said, sure):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    typed = dict(app=1, text="a\nb", element=4, title="Name")
    b = brain([[act(1, "look", app=1)], [act(2, "type", **typed)], [act(3, "type", **typed, replace=True)], [act(4, "look", app=1)]])
    call = _next_call(b, 'Window 0\nTree: full\n4 text field (text-input) Name, Value: ""', said)
    assert ("ctrl+a" in call["args"]["code"], call["id"]) == ((False, "c3") if sure else (True, "c3") if platform == "linux" else (False, "c4"))


@pytest.mark.parametrize("text, said, told", [
    ("a\nb", "Action [dispatched]: #1 Window 0 / Element 4 / key. Sent.\nStopped after 15 s: the call was cut.", "SELECTED"),
    ("a\nb", "Stopped after 15 s: the call was cut.", "SELECTED"), ("Анна", "Stopped after 15 s: the call was cut.", "EMPTIED"),
    ("a\nb", "ComputerUseError: pressKey [Window 0 / Element 4]: no answer\nEffect: possible", "SELECTED"),
    ("a\nb", "ComputerUseError: pressKey [Window 0 / Element 4]: no answer\nEffect: none", None),
    ("a\nb", "Not run: the person said no.", None),
    ("a\nb", "Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.\nStopped after 15 s: the call was cut.", None),
    ("a\nb", "ComputerUseError: paste [Window 0 / Element 4]: paste was not started.\nEffect: none", None),
    ("a\nb", "".join(f"Action [dispatched]: #1 Window 0 / Element 4 / {done}. Sent.\n" for done in ("key", "paste", "key")) + "Stopped after 15 s: the call was cut.", None),
    ("a\nb", "Action [dispatched]: #1 Window 0 / Element 4 / key. Sent.\nComputerUseError: paste [Window 0 / Element 4]: paste was not started.\nEffect: none", "KEPT"),
    ("a\nb", "Action [dispatched]: #1 Window 0 / Element 4 / key. Sent.\nAction [dispatched]: #2 Window 0 / Element 4 / paste. Sent.\n"
              "ComputerUseError: paste [Window 0 / Element 5]: paste was not started.\nEffect: none", None)])
def test_the_model_is_told_when_the_old_text_is_left_selected(on_linux, text, said, told):
    b = brain([[act(1, "type", app=1, text=text, element=4, replace=True, title="Name")], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], said))
    answer = next(s[2] for s in sent() if s[0] == "output")
    assert [name for name in ("KEPT", "SELECTED", "EMPTIED") if getattr(live_brain, name) in answer] == ([told] if told else [])


@pytest.mark.parametrize("replace", [False, True])
def test_text_the_keyboard_does_not_have_says_how_to_put_it_in_place_of_the_old(on_linux, replace):
    b = brain([[act(1, "type", app=1, text="Анна", element=4, replace=replace, title="Name")], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], f"ComputerUseError: typeText [Window 0 / Element 4]: {NOT_ON_IT}\nEffect: none"))
    assert ("select only the old text" in str(sent())) is replace


@pytest.mark.parametrize("texts, calls", [
    (["Анна", "anna@example.de", "a\nb"], 3), (["Анна", "Ann", "Lee"], 1), (["Ann", "Анна", "Lee"], 1), (["Анна", "Lee", "Минск"], 2), (["Анна", "Ann", "Lee", "Rye", "Ivy", "Минск"], 2), (["Ann", "Lee", "Rye"], 1)])
def test_a_call_makes_at_most_one_paste_that_takes_long(on_linux, texts, calls):
    acts = [live_brain.translate("type", {"app": 1, "title": "Fill it", "text": text, "element": n}, None, read=False)["code"].split("\n", 1)[1]
            for n, text in enumerate(texts, 4)]
    parts = live_brain._parts(acts, acts)
    assert len(parts) == calls and [act for part in parts for act in part] == acts


def test_elsewhere_the_pastes_of_a_group_stay_in_one_call(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    acts = [f'app.element({n}).paste("a\\nb")' for n in (4, 5, 6)]
    assert live_brain._parts(acts, acts) == [acts]


class DriverError(Exception):
    def __init__(self, said, effect=None):
        if isinstance(said, dict):
            super().__init__(f"[{said['target']}]: {said['detail']}\nEffect: {said['effect']}")
        else:
            super().__init__(f"typeText [Window 0]: {said}\nEffect: {effect}")
        self.effect = effect


WENT_IN = "Paste shortcut sent and clipboard data transferred to the target process; read to verify its effect."
UNREPORTED = " No control has reported inserted text yet."
NOT_AGREED = ("Nothing was pasted: a terminal may run each line at once, and the person has not agreed to exactly this text. Paste it in a step of "
              "its own, with the whole text written in the code, or paste one line without a line break.")


SELECTED_4 = "Tree: diff\nText selection [4] (complete): [0, 9) provider; not collapsed; range text not reported"


class Field:
    def __init__(self, fails=None, says=WENT_IN, selected=(SELECTED_4, "")):
        self.fails, self.says, self.did, self.selected, self.reads = fails, says, [], selected, []

    def app(self, _number):
        return self

    element = app

    def read(self, **view):
        self.reads.append(view)
        return SimpleNamespace(text=self.selected[1])

    def press_key(self, key):
        self.did.append(key)
        return SimpleNamespace(observation=None if self.selected[0] is None else SimpleNamespace(text=self.selected[0]))

    def paste(self, text):
        self.did.append(("paste", text))
        return SimpleNamespace(detail=self.says)

    def click(self, *_):
        self.did.append("click")

    def type_text(self, text, replace=False):
        if self.fails and text:
            raise self.fails
        self.did.append(("type", text, replace))


NOT_ON_IT = "The driver cannot type some characters of this text with the current keyboard layout; nothing was typed."


@pytest.fixture
def on_linux(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")


def _entered(field, text, **more):
    args = {"app": 1, "title": "Write it", "element": 4, "text": text, "enter": True, **more}
    code = live_brain.translate("type", args, None)["code"]
    assert code_check.check(code) is None
    exec(code.replace("time.sleep(", "abs("), {"computer": field, "ComputerUseError": DriverError})
    return field.did


@pytest.mark.parametrize("text", ["anna@example.de", "a[1]", "C:\\x", "hello", "Привет", "abc 测试", "naïve {x} 'a' \"b\" \\n"])
def test_text_the_keyboard_layout_does_not_have_is_pasted(on_linux, text):
    assert _entered(Field(DriverError(NOT_ON_IT, "none")), text) == [("paste", text), "Return"]
    assert _entered(Field(DriverError(NOT_ON_IT, "none")), text, replace=True) == ["ctrl+a", ("paste", text), "Return"]
    assert _entered(Field(), text) == [("type", text, False), "Return"]


@pytest.mark.parametrize("says", [WENT_IN + UNREPORTED, "Paste shortcut sent; read to verify its effect.", "Pasted.", "",
                                  WENT_IN + " Clipboard or held-input cleanup could not be confirmed; reconnect before more input."])
@pytest.mark.parametrize("text, more", [("Привет", {}), ("one\ntwo", {}), ("Привет", {"replace": True}), ("one\ntwo", {"element": None})])
def test_enter_is_not_pressed_unless_the_driver_says_that_the_text_was_taken(on_linux, says, text, more):
    field = Field(DriverError(NOT_ON_IT, "none"), says)
    with pytest.raises(DriverError, match=live_brain.NOT_CONFIRMED + "\nEffect: possible"):
        _entered(field, text, **more)
    assert field.did[-1] == ("paste", text) and "Return" not in field.did
    assert "Return" in _entered(Field(DriverError(NOT_ON_IT, "none")), text, **more)


@pytest.mark.parametrize("text", ["Привет", "one\ntwo"])
@pytest.mark.parametrize("after_key, after_read, goes_in", [
    (SELECTED_4, "", True), ("Tree: diff", SELECTED_4, True), (None, SELECTED_4, True), ("Tree: diff", "Tree: full", False), (None, "", False),
    ("Text selection [4] (complete; 0 ranges): none", "Text selection [4] (complete; 0 ranges): none", False),
    ("Text selection [5] (complete): [0, 9) provider", "Text selection [14] (complete): [0, 9) provider", False),
    ("Text selection [4] (complete): [3, 9) provider", "Text selection [4] (complete): [3, 9) provider", False)])
def test_text_goes_over_the_old_one_only_once_that_is_selected(on_linux, text, after_key, after_read, goes_in):
    field = Field(DriverError(NOT_ON_IT, "none"), selected=(after_key, after_read))
    if goes_in:
        assert _entered(field, text, replace=True) == ["ctrl+a", ("paste", text), "Return"]
    else:
        with pytest.raises(DriverError, match=re.escape(live_brain.NOT_SELECTED) + "\nEffect: none"):
            _entered(field, text, replace=True)
        assert field.did == ["ctrl+a"]
    waited = [read for read in field.reads if "until_text" in read]
    assert len(waited) == (after_key != SELECTED_4) and all(read["window"] == 0 and read["full"] for read in waited)


@pytest.mark.parametrize("text", ["Привет", "one\ntwo"])
@pytest.mark.parametrize("grouped", [False, True])
def test_a_field_that_does_not_select_its_text_is_told_and_goes_on_to_nothing(on_linux, text, grouped):
    calls = [act(1, "type", app=1, text=text, element=4, replace=True, title="Name"), *([act(2, "click", app=1, element=6, title="Go")] if grouped else [])]
    b = brain([calls, [act(3, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], f"{CLEARED}\nComputerUseError: [Element 4]: {live_brain.NOT_SELECTED}\nEffect: none"))
    told = "\n".join(s[2] for s in sent() if s[0] == "output")
    assert live_brain.UNSELECTED in told and "first select only the old text" in told
    assert not any(words in told for words in (live_brain.KEPT, live_brain.SELECTED, live_brain.EMPTIED, live_brain.LOOK_FIRST))


def test_a_place_that_is_no_field_for_the_driver_gets_the_same_advice(on_linux):
    b = brain([[act(1, "type", app=1, text="Анна", element=4, replace=True, title="Name")], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    said = "ComputerUseError: replace [Window 0 / Element 4]: Full replacement requires a concrete input control.\nEffect: none"
    ask(b, history + result(ask(b, history).calls[0]["id"], said))
    assert "first select only the old text" in next(s[2] for s in sent() if s[0] == "output")


@pytest.mark.parametrize("window", [None, 0, 2])
def test_the_window_that_the_number_is_of_is_the_one_read_again(on_linux, window):
    code = live_brain.translate("type", {"app": 1, "title": "Name", "element": 4, "text": "Анна", "replace": True}, None, window=window)["code"]
    assert f"window={window}, full=True, until_text=" in code
    assert "paste" not in typed_text.as_typed(code) and 'type_text' in typed_text.as_typed(code)


@pytest.mark.parametrize("grouped", [False, True])
def test_no_action_of_the_group_follows_text_that_may_not_be_in(on_linux, grouped):
    does = [{"do": "type", "text": "Анна", "element": 4, "title": "Write it"}, {"do": "click", "element": 6, "title": "Go"}]
    first = ([act(1, "steps", app=1, actions=does)] if grouped else
             [act(i, d["do"], app=1, **{k: v for k, v in d.items() if k != "do"}) for i, d in enumerate(does, 1)])
    code = ask(brain([first]), [{"role": "user", "content": "Write it"}]).calls[0]["args"]["code"].replace("time.sleep(", "abs(")
    for says, did in ((WENT_IN, ["click"]), (WENT_IN + UNREPORTED, [])):
        field = Field(DriverError(NOT_ON_IT, "none"), says)
        with contextlib.suppress(DriverError):
            exec(code, {"computer": field, "ComputerUseError": DriverError})
        assert field.did == [("paste", "Анна"), *did]


def test_the_drivers_own_error_carries_what_the_bridge_reads(on_linux):
    errors = pytest.importorskip("computer_use.errors")
    receipts = pytest.importorskip("computer_use_mcp.receipts")
    code = live_brain.translate("type", {"app": 1, "title": "Write it", "element": 4, "text": "one\ntwo"}, None)["code"]
    with pytest.raises(errors.ComputerUseError) as raised:
        exec(code, {"computer": Field(says=""), "ComputerUseError": errors.ComputerUseError})
    told = receipts.failure_text(raised.value)
    assert told == f"ComputerUseError: [Element 4]: {live_brain.NOT_CONFIRMED}\nEffect: possible"
    assert live_brain._paste_unsure(told) and live_brain._FAILED_AT.search(told)[1] == "4"


def test_the_words_of_the_drivers_patches_are_the_ones_the_bridge_knows():
    patches = Path(__file__).resolve().parents[2] / "scripts/computer-use-patches"
    pasted, terminal = (next(patches.glob(f"{number}-*.patch")).read_text(encoding="utf-8") for number in ("0041", "0047"))
    assert f'detail += "{UNREPORTED}"' in pasted
    assert '"' + NOT_AGREED.split(" Paste it")[0] in terminal
    told = f"ComputerUseError: paste [Window 0 / Element 4]: {NOT_AGREED}\nEffect: possible"
    assert not live_brain._paste_unsure(told) and not live_brain._CLIPBOARD_REFUSED.search(told)


@pytest.mark.parametrize("platform, checks", [("linux", True), ("darwin", False), ("win32", False)])
@pytest.mark.parametrize("more", [{}, {"enter": True}])
def test_only_on_linux_is_a_paste_checked_by_the_drivers_words(monkeypatch, platform, checks, more):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    code = live_brain.translate("type", {"app": 1, "title": "Write it", "element": 4, "text": "one\ntwo", **more}, None)["code"]
    assert "paste(" in code and (".detail" in code) is ("raise ComputerUseError" in code) is checks


def test_the_words_the_bridge_looks_for_are_the_linux_drivers():
    errors = pytest.importorskip("computer_use.errors")
    receipts = pytest.importorskip("computer_use_mcp.receipts")
    package = importlib.util.find_spec("computer_use")
    linux = package and Path(package.origin).parents[1] / "os_adapter/linux/src/computer_use_linux"
    if not linux or not linux.is_dir():
        pytest.skip("needs the driver's Linux source")
    said = {node.value for name in ("control/native_paste.py", "control/native_clipboard.py")
            for node in ast.walk(ast.parse((linux / name).read_text(encoding="utf-8"))) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert WENT_IN in said and WENT_IN.endswith(typed_text.TAKEN)
    assert "Paste shortcut was sent, but target clipboard consumption was not confirmed." in said
    refused = [words for words in said if words.endswith("paste was not started.") and "changed" not in words]
    before = {"Existing clipboard has unsupported targets.", "Clipboard target cannot be safely preserved: ", "Clipboard exceeds the preservation budget.",
              "Existing clipboard format could not be preserved.", "Clipboard format has no preservable value.",
              "Existing clipboard has no safely preservable data."}
    assert refused and before < said and "Clipboard text cannot contain NUL." in said
    for words in (*refused, *before):
        told = receipts.failure_text(errors.ComputerUseError(
            dict(code="input_unavailable", effect="possible", target="Window 0 / Element 4", detail=words), method="paste"))
        assert "Effect: possible" in told and live_brain._CLIPBOARD_REFUSED.search(told) and not live_brain._paste_unsure(told)


@pytest.mark.parametrize("said, effect", [
    (NOT_ON_IT, "partial"), (NOT_ON_IT, "possible"), ("The original control lost keyboard focus during continuous input.", "partial"),
    ("The element is not editable.", "none")])
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("text", ["Привет", "a[1]"])
def test_text_is_not_pasted_after_a_part_of_it_was_typed_or_for_another_reason(on_linux, said, effect, replace, text):
    field = Field(DriverError(said, effect))
    with pytest.raises(DriverError):
        _entered(field, text, replace=replace)
    assert field.did == []


@pytest.mark.parametrize("platform, text", [("linux", ""), ("darwin", "Привет"), ("win32", "Привет"), ("darwin", "a[1]"), ("win32", "a[1]")])
def test_text_the_driver_can_type_is_only_typed(monkeypatch, platform, text):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    assert "paste" not in live_brain.translate("type", {"app": 1, "title": "Write it", "text": text}, None)["code"]


@pytest.mark.parametrize("title, text, label", [("Fill in", "пароль", ""), ("Fill in", "Привет", "4 secure text field Password"), ("Send it", "Привет", "")])
def test_text_that_may_be_pasted_asks_as_typed_text_does(on_linux, title, text, label):
    code = live_brain.translate("type", {"app": 1, "title": title, "element": 4, "text": text}, None)["code"]
    asked = gate.needs_confirmation(title, f"app = computer.app(1)\napp.element(4).type_text({live_brain._quote(text)})", label=label)
    assert gate.needs_confirmation(title, code, label=label) is asked


CLEARED = "Action [dispatched]: #1 Window 0 / Element 4 / key. Key sequence sent; read to verify its effect."


@pytest.mark.parametrize("said, told", [
    (CLEARED + "\nComputerUseError: paste [Window 0]: the clipboard is not available", False),
    (CLEARED + "\nStopped after 15 s: the call was cut.", False),
    ("Stopped after 15 s: the call was cut.", True),
    (CLEARED + "\nAction [dispatched]: #2 Window 0 / Element 4 / paste. Sent.", False),
    ("ComputerUseError: typeText [Window 0]: element 4 cannot be edited", False),
    ("ComputerUseError: typeText [Window 0]: element 4 cannot be edited\nEffect: none", False),
    ("ComputerUseError: typeText [Window 0]: no\nRequested input was not dispatched.\nEffect: possible (preparation or cleanup)", False),
    ("ComputerUseError: typeText [Window 0]: the answer was lost\nEffect: possible", True),
    ("ComputerUseError: typeText [Window 0]: the answer was lost\nEffect: partial", True),
    ("Not run: the user said no.", False)])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("text", ["one\ntwo", "Привет"])
def test_the_model_is_told_when_typing_over_a_fields_text_may_have_stopped_half_way(on_linux, text, said, told, grouped):
    typed = {"app": 1, "title": "Write it", "text": text, "element": 4, "replace": True}
    first = act(1, "steps", app=1, actions=[{"do": "type", **typed}]) if grouped else act(1, "type", **typed)
    b = brain([[first], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Write two lines"}]
    call = ask(b, history).calls[0]
    ask(b, history + result(call["id"], said))
    answer = next(s[2] for s in sent() if s[0] == "output")
    assert ("the field may be empty now" in answer) is (told and text == "Привет") and said.splitlines()[-1] in answer


@pytest.mark.parametrize("window, kept", [("", True), (f"{CLOSED}\n{WHOLE}", False)])
def test_the_old_text_is_said_to_be_there_only_while_the_window_is(on_linux, window, kept):
    said = f"{CLEARED.replace('4', '8')}\nComputerUseError: paste [Window 2 / Element 8]: paste was not started.\nEffect: none\n{window}"
    _in_a_dialog(said, {**NAME, "text": "a\nb", "replace": True}, grouped=False)
    assert (live_brain.KEPT.strip() in str(every_sent())) is kept


NO_PASTE = "ComputerUseError: paste [Window 0]: paste was not started.\nEffect: none"
CLICKED = "Action [dispatched]: #1 Window 0 / Element 6 / click."


@pytest.mark.parametrize("said, told", [
    (CLEARED + "\n" + NO_PASTE, False),
    ("Stopped after 15 s: the call was cut.", True),
    ("ComputerUseError: the desktop session ended", False),
    (CLEARED + "\nComputerUseError: the desktop session ended", False),
    ("ComputerUseError: replace [Window 0 / Element 4]: the answer was lost\nEffect: possible", True),
    ("ComputerUseError: replace [Window 0 / Element 4]: read-only\nEffect: none", False),
    (CLEARED + "\nComputerUseError: click [Window 0 / Element 6]: no answer\nEffect: possible", False),
    (CLEARED + "\nAction [dispatched]: #2 Window 0 / Element 6 / click.", False)])
@pytest.mark.parametrize("grouped", [False, True])
def test_a_field_the_first_action_of_a_group_may_have_emptied_is_told_once(on_linux, said, told, grouped):
    typed, click = {"text": "Анна", "element": 4, "replace": True, "title": "Name"}, {"element": 6, "title": "Tick it"}
    first = ([act(1, "steps", app=1, actions=[{"do": "type", **typed}, {"do": "click", **click}])] if grouped else
             [act(1, "type", app=1, **typed), act(2, "click", app=1, **click)])
    b = brain([first, [act(3, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    call = ask(b, history).calls[0]
    assert "paste" in call["args"]["code"] and "element(6)" in call["args"]["code"]
    ask(b, history + result(call["id"], said))
    answers = [s[2] for s in sent() if s[0] == "output"]
    assert sum(answer.count("the field may be empty now") for answer in answers) == told
    assert not told or answers[-1].startswith("Typing over what a field holds")


@pytest.mark.parametrize("clicks", [(6, 7, 8, 9), (6, 6)])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("said", ["ComputerUseError: replace [Window 0 / Element 4]: the answer was lost\nEffect: possible", "Stopped after 15 s: the call was cut."])
def test_an_emptied_field_is_told_when_the_actions_are_sent_in_two_calls(on_linux, clicks, grouped, said):
    does = [("type", {"text": "Анна", "element": 4, "replace": True, "title": "Name"}),
            *(("click", {"element": n, "title": f"Tick {n}"}) for n in clicks)]
    first = ([act(1, "steps", app=1, actions=[{"do": do, **more} for do, more in does])] if grouped else
             [act(i, do, app=1, **more) for i, (do, more) in enumerate(does, 1)])
    b = brain([first, [act(9, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    call = ask(b, history).calls[0]
    assert f"element({clicks[-1]})" not in call["args"]["code"] or clicks == (6, 6)
    ask(b, history + result(call["id"], said))
    answers = [s[2] for s in sent() if s[0] == "output"]
    assert sum(answer.count("the field may be empty now") for answer in answers) == 1
    assert len(answers) == (1 if grouped else len(does))


@pytest.mark.parametrize("failed", [
    "ComputerUseError: [Element 5]: Element 5 changed since it was last read.\nEffect: none",
    "ComputerUseError: paste [Window 0 / Element 5]: paste was not started.\nEffect: none",
    "ComputerUseError: replace [Window 0 / Element 5]: the answer was lost\nEffect: possible"])
def test_a_field_whose_text_went_in_is_not_told_as_empty_for_the_failure_of_another(on_linux, failed):
    b = brain([[act(1, "type", app=1, text="Анна", element=4, replace=True, title="Name"),
                act(2, "type", app=1, text="a[1]", element=5, title="City")], [act(3, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    call = ask(b, history).calls[0]
    ask(b, history + result(call["id"], CLEARED + "\n" + failed))
    assert not any("the field may be empty now" in s[2] for s in sent() if s[0] == "output")


@pytest.mark.parametrize("said, told", [(CLICKED + "\nComputerUseError: replace [Window 0 / Element 4]: no\nEffect: none", False),
                                        (CLICKED + "\nComputerUseError: replace [Window 0 / Element 4]: no\nEffect: partial", True),
                                        (CLICKED + "\n" + CLEARED + "\n" + NO_PASTE, False)])
def test_a_field_is_told_as_emptied_only_when_the_group_got_to_it(on_linux, said, told):
    b = brain([[act(1, "click", app=1, element=6, title="Tick it"), act(2, "type", app=1, text="Анна", element=4, replace=True, title="Name")],
               [act(3, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    call = ask(b, history).calls[0]
    ask(b, history + result(call["id"], said))
    assert any("the field may be empty now" in s[2] for s in sent() if s[0] == "output") is told


REFUSED_CLIPBOARD = ("ComputerUseError: paste [Window 0 / Element 4]: Existing clipboard needs an X11 clipboard manager for durable restoration; "
                     "paste was not started.\nEffect: none")
NOT_TAKEN = (f"Action [dispatched]: #2 Window 0 / Element 4 / paste. {WENT_IN}{UNREPORTED}\n"
             f"ComputerUseError: [Element 4]: {live_brain.NOT_CONFIRMED}\nEffect: possible")


@pytest.mark.parametrize("call, said, told", [
    (act(2, "type", app=1, title="Name", text="a[1]", element=4), NOT_TAKEN, live_brain.LOOK_FIRST),
    (act(2, "click", app=1, title="Tick", element=4), DONE + "\nTree: unchanged", live_brain.AS_BEFORE.format(seconds=3.0))])
def test_a_new_connection_is_told_what_the_last_action_came_to(on_linux, call, said, told):
    plain, ticked = painted((250, 250, 250), 60), painted((0, 200, 0), 60)
    b = brain([[act(1, "look", app=1)], [act(9, "scroll", app=1, title="Down", direction="down")],
               live_brain.Reply(calls=[call], input_tokens=FULL), [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Do it"}]
    for one, shown in ((TICK, plain), (DONE + "\nTree: unchanged", plain), (said, ticked)):
        history += result(ask(b, history).calls[0]["id"], one, shown)
    while (look := unanswered(b, history, plain).calls[0]["id"]) != "c3":
        history += result(look, TICK, plain)
    assert len(FakeWire.opened) == 2 and told.strip() in sent(1)[0][1] and live_brain.DONE_BEFORE.strip() not in sent(1)[0][1]
    assert [("text", live_brain.UNMOVED) in sent(i) for i in (0, 1)] == [True, False]


@pytest.mark.parametrize("said, told", [
    (REFUSED_CLIPBOARD, True), (REFUSED_CLIPBOARD.replace("Effect: none", "Effect: possible (preparation or cleanup)"), True),
    (REFUSED_CLIPBOARD.replace("Effect: none", "Effect: possible"), True), (NOT_TAKEN, False),
    *((f"ComputerUseError: paste [Window 0 / Element 4]: {passing}\nEffect: none", False) for passing in (
        "clipboard is busy; no paste sent", "Clipboard ownership changed; newer clipboard content was preserved.",
        "Clipboard text cannot contain NUL.", "X11 clipboard transfer timed out.", "X11 clipboard paste supports at most 64 KiB per operation.")),
    ("ComputerUseError: paste [Window 0 / Element 4]: The selected control is not the keyboard receiver.\nEffect: none", False),
    ("ComputerUseError: paste [Window 0 / Element 4]: Clipboard changed during preservation; paste was not started.\nEffect: none", False),
    (f"ComputerUseError: paste [Window 0 / Element 4]: {NOT_AGREED}\nEffect: possible", False),
    ("ComputerUseError: click [Window 0 / Element 4]: no clipboard\nEffect: none", False)])
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("grouped", [False, True])
def test_the_model_is_told_what_to_do_when_the_clipboard_is_refused(on_linux, said, told, replace, grouped):
    typed = {"app": 1, "title": "Write it", "text": "one\ntwo", "element": 4, "replace": replace}
    first = act(1, "steps", app=1, actions=[{"do": "type", **typed}]) if grouped else act(1, "type", **typed)
    b = brain([[first], [act(2, "finish", answer="It cannot be entered")], [act(3, "finish", answer="It cannot be entered")],
               [act(4, "finish", answer="It cannot be entered")]])
    history = [{"role": "user", "content": "Write two lines"}]
    call = ask(b, history).calls[0]
    assert ask(b, history + result(call["id"], (CLEARED + "\n" if replace else "") + said)).text == "It cannot be entered"
    answer = next(s[2] for s in sent() if s[0] == "output")
    assert answer.count("one line at a time") == told and said.splitlines()[0] in answer
    unsure = said == NOT_TAKEN or "timed out" in said and "Effect: none" not in said
    assert "may be empty" not in answer and (live_brain.KEPT in answer) is (replace and "click" not in said and not unsure)


@pytest.mark.parametrize("grouped", [False, True])
def test_a_refused_clipboard_is_told_once_when_another_action_was_to_follow(on_linux, grouped):
    does = [{"do": "type", "text": "Анна", "element": 4, "title": "Write it"},
            *({"do": "click", "element": n, "title": f"Tick {n}"} for n in (6, 7, 8, 9))]
    first = ([act(1, "steps", app=1, actions=does)] if grouped else
             [act(i, d["do"], app=1, **{k: v for k, v in d.items() if k != "do"}) for i, d in enumerate(does, 1)])
    b = brain([first, [act(9, "look", app=1)]])
    history = [{"role": "user", "content": "Write two lines"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], REFUSED_CLIPBOARD))
    assert " ".join(s[2] for s in sent() if s[0] == "output").count("one line at a time") == 1


def test_text_that_may_not_be_in_is_compared_with_the_window_after_a_wait(on_linux):
    b = brain([[act(1, "type", app=1, text="Анна", element=4, title="Name"), act(2, "wait", app=1, seconds=1)],
               live_brain.Reply(text="It is filled in", input_tokens=10), [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Fill it in"}]
    while (call := ask(b, history).calls) and call[0]["id"] != b._checking:
        history += result(call[0]["id"], NOT_TAKEN)
    assert call and call[0]["id"] == b._checking


@pytest.mark.parametrize("said, unsure", [
    (NOT_TAKEN, True), (NOT_TAKEN.replace("[Element 4]", "[paste]"), True),
    ("ComputerUseError: paste [Window 0 / Element 4]: Paste shortcut was sent, but target clipboard consumption was not confirmed.\nEffect: possible", True),
    ("ComputerUseError: paste [Window 0 / Element 4]: X server rejected a clipboard transfer.\nEffect: possible\n"
     "Scope cleanup: unknown.", True),
    (f"ComputerUseError: paste [Window 0 / Element 4]: {NOT_AGREED}\nEffect: none", False),
    (f"ComputerUseError: paste [Window 0 / Element 4]: {NOT_AGREED}\nEffect: possible", False),
    ("ComputerUseError: paste [Window 0 / Element 4]: The selected control is not the keyboard receiver.\nEffect: none", False),
    ("ComputerUseError: paste [Window 0 / Element 4]: The field cannot be edited now; paste was not sent.\nEffect: possible", False),
    ("ComputerUseError: paste [Window 0 / Element 4]: Clipboard connection is unavailable or already leased.\nEffect: possible", False),
    (REFUSED_CLIPBOARD.replace("Effect: none", "Effect: possible"), False), (REFUSED_CLIPBOARD, False),
    ("ComputerUseError: pressKey [Window 0 / Element 4]: no answer\nEffect: possible", False)])
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("grouped", [False, True])
def test_the_model_looks_before_it_types_again_when_the_text_may_be_in(on_linux, said, unsure, replace, grouped):
    typed = {"app": 1, "title": "Name", "text": "Анна", "element": 4, "replace": replace}
    first = [act(1, "steps", app=1, actions=[{"do": "type", **typed}])] if grouped else [act(1, "type", **typed)]
    b = brain([first, [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], (CLEARED + "\n" if replace else "") + said))
    answer = next(s[2] for s in sent() if s[0] == "output")
    assert (live_brain.LOOK_FIRST in answer) is unsure and said.splitlines()[-1] in answer
    assert "may be empty" not in answer and (live_brain.KEPT in answer) is (replace and "pressKey" not in said and not unsure)


@pytest.mark.parametrize("grouped", [False, True])
def test_nothing_is_told_as_done_and_no_later_call_is_made_when_the_text_may_not_be_in(on_linux, grouped):
    does = [("type", {"text": "Анна", "element": 4, "replace": True, "title": "Name"}),
            *(("click", {"element": n, "title": f"Tick {n}"}) for n in (6, 7, 8, 9))]
    first = ([act(1, "steps", app=1, actions=[{"do": do, **more} for do, more in does])] if grouped else
             [act(i, do, app=1, **more) for i, (do, more) in enumerate(does, 1)])
    b = brain([first, [act(9, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    assert "read" in (code := ask(b, history + result(ask(b, history).calls[0]["id"], CLEARED + "\n" + NOT_TAKEN)).calls[0]["args"]["code"])
    assert "click" not in code
    said = " ".join(s[2] for s in sent() if s[0] == "output")
    assert said.count(live_brain.LOOK_FIRST) == 1 and "may be empty" not in said and live_brain.KEPT not in said
    assert live_brain.GROUP_DONE not in said and "done." not in said


@pytest.mark.parametrize("said", [REFUSED_CLIPBOARD, NOT_TAKEN, "ComputerUseError: paste [Window 0 / Element 4]: no\nEffect: none",
                                  f"ComputerUseError: [Element 4]: {live_brain.NOT_SELECTED}\nEffect: none"])
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("more", [False, True])
def test_the_same_failed_paste_is_not_made_again_before_a_look(on_linux, said, replace, more):
    typed = {"app": 1, "title": "Name", "text": "Анна", "element": 4, "replace": replace}
    b = brain([[act(n, "type", **typed), *([act(f"{n}_", "click", app=1, element=6, title="Tick it")] if more else [])] for n in (1, 2)] + [[act(3, "look", app=1)], [act(4, "type", **typed)]])
    history = [SYSTEM, {"role": "user", "content": "Fill it in"}]
    ids = []
    for picture in (None, png(100, 50)):
        call_id = ask(b, history).calls[0]["id"]
        ids.append(call_id.split("~")[0])
        history += result(call_id, (CLEARED + "\n" if replace else "") + said if picture is None else "Window 0\nTree: full\n4 text field Name", picture)
    assert [*ids, ask(b, history).calls[0]["id"]] == ["c1", "c3", "c4"]
    assert live_brain.REPEATED.format(error=said[said.index("ComputerUseError"):].splitlines()[0]) in str([s[2] for s in sent() if s[0] == "output"])


def test_an_action_after_a_failed_paste_may_be_made_on_its_own(on_linux):
    click = act(2, "click", app=1, element=6, title="Tick it")
    b = brain([[act(1, "type", app=1, text="Анна", element=4, title="Name"), click], [{**click, "id": "c3"}]])
    history = [{"role": "user", "content": "Fill it in"}]
    assert ask(b, history + result(ask(b, history).calls[0]["id"], REFUSED_CLIPBOARD)).calls[0]["id"] == "c3"


@pytest.mark.parametrize("first, second, at, blocked", [
    (None, None, None, [1, 2]), (None, 5, 5, [2]), (4, 5, 5, [2]), (4, 5, 4, [1]), (4, None, None, [2])])
def test_only_the_paste_that_may_have_failed_is_not_made_again(on_linux, first, second, at, blocked):
    typed = [{"app": 1, "title": "Name", "text": text, **({} if n is None else {"element": n})} for text, n in (("a[1]", first), ("b[2]", second))]
    b = brain([[act(1, "type", **typed[0]), act(2, "type", **typed[1])], [act(3, "look", app=1)]])
    history = [{"role": "user", "content": "Fill it in"}]
    said = NOT_TAKEN.replace("[Element 4]", "[paste]" if at is None else f"[Element {at}]")
    ask(b, history + result(ask(b, history).calls[0]["id"], said))
    assert set(b._failed) == {live_brain._action_key({"name": "type", "args": typed[n - 1]}) for n in blocked}


@pytest.mark.parametrize("platform, waits", [("darwin", True), ("win32", True), ("linux", False)])
@pytest.mark.parametrize("grouped", [False, True])
def test_enter_after_pasted_lines_waits_for_the_picture_on_a_mac(monkeypatch, platform, waits, grouped):
    typed = {"app": 1, "title": "Write it", "text": "one\ntwo", "element": 4, "enter": True}
    b = brain([[act(1, "steps", app=1, actions=[{"do": "type", **typed}]) if grouped else act(1, "type", **typed)], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Write two lines"}]
    ask(b, history)
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    code = live_brain.translate("type", typed, None)["code"]
    assert "paste(" in code and ('press_key("Return")' in code) is not waits
    ask(b, history + result(b._handed, CLEARED))
    assert (live_brain.ENTER_LATER in next(s[2] for s in sent() if s[0] == "output")) is waits
    assert 'press_key("Return")' in live_brain.translate("type", {**typed, "text": "one"}, None)["code"]


@pytest.mark.parametrize("said, told", [
    (CLEARED + "\nComputerUseError: read [Window 0]: The window is busy.\nEffect: none", True),
    ("ComputerUseError: paste [Window 0 / Element 4]: no\nEffect: none", False), ("ComputerUseError: focus [Window 0 / Element 4]: no\nEffect: none", False),
    ("Not run: the person said no.", False)])
def test_enter_is_told_as_not_pressed_whenever_the_paste_was_made(monkeypatch, said, told):
    b = brain([[act(1, "type", app=1, title="Write it", text="one\ntwo", element=4, enter=True)], [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Write two lines"}]
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    ask(b, history + result(ask(b, history).calls[0]["id"], said))
    assert (live_brain.ENTER_LATER in next(s[2] for s in sent() if s[0] == "output")) is told


@pytest.mark.parametrize("platform, text, pressed", [("darwin", "one\ntwo", False), ("darwin", "one", True), ("win32", "one\ntwo", False), ("win32", "one", True)])
def test_the_record_of_a_paste_says_whether_enter_was_pressed(monkeypatch, platform, text, pressed):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    call = {"id": "c1", "type": "function", "function": {"name": "computer_use", "arguments": "{}"}}
    record, _ = live_brain.recap([{"role": "user", "content": "Write it"}, {"role": "assistant", "content": "", "tool_calls": [call]},
                                  {"role": "tool", "tool_call_id": "c1", "content": CLEARED}], {"c1": "type"},
                                 {"c1": {"app": 1, "title": "Write it", "text": text, "element": 4, "enter": True}})
    assert ('"enter": true' in record) is pressed and ('"enter": false' in record) is not pressed


@pytest.mark.parametrize("more", [{"text": "one"}, {"replace": False}])
def test_text_that_empties_no_field_first_says_nothing_of_it(monkeypatch, more):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    b = brain([[act(1, "type", **{"app": 1, "title": "Write it", "text": "one\ntwo", "element": 4, "replace": True, **more})],
               [act(2, "look", app=1)]])
    history = [{"role": "user", "content": "Write two lines"}]
    call = ask(b, history).calls[0]
    ask(b, history + result(call["id"], CLEARED + "\nComputerUseError: paste [Window 0]: failed"))
    assert "may be empty" not in next(s[2] for s in sent() if s[0] == "output")


@pytest.mark.parametrize("text", ["Login: ann\nPassword: x", "ann\tPassword", "ann\rPassword", "ann\u2028Password"])
def test_a_risky_word_after_a_new_line_still_asks(text):
    code = live_brain.translate("type", {"app": 1, "title": "Fill in the form", "text": text}, None)["code"]
    assert gate.needs_confirmation("Fill in the form", code)


def test_a_word_that_only_looks_like_a_new_line_asks_no_more_than_before():
    assert not gate.needs_confirmation("Write it", 'app.type_text("C:\\\\new")')
    assert not gate.needs_confirmation("Write it", 'app.type_text("C:\\\\nsend")')


def test_after_text_sent_in_two_parts_no_click_is_guessed_to_have_failed(on_linux):
    b = brain([])
    b._members = {"c0": ["c1", "c2", "c3"]}
    b._names = {"c1": "type", "c2": "click", "c3": "click"}
    b._trees = {1: "\t7 button Seven\n\t8 button Eight"}
    b._args = {"c1": {"app": 1, "text": "a", "element": 4}, "c2": {"app": 1, "element": 7}, "c3": {"app": 1, "element": 8}}
    said = "Action [dispatched]: #1\nComputerUseError: element reference expired"
    assert b._retired_click("c0", said)["element"] == 7
    b._args["c1"] = {"app": 1, "text": "é", "element": 4, "replace": True}
    put = "Action [dispatched]: #1 Window 0 / Element 4 / key.\nAction [dispatched]: #2 Window 0 / Element 4 / paste.\n"
    gone = "ComputerUseError: click [Window 0 / Element {} / native request]: element reference expired"
    assert b._retired_click("c0", put + gone.format(7))["element"] == 7
    assert b._retired_click("c0", put + gone.format(8)) is None
    b._args["c1"]["text"] = "a\nb"
    assert b._retired_click("c0", put + gone.format(7))["element"] == 7


REFUSED = ("ComputerUseError: click [Window 0 / Element 8 / Native control]: No click delivery can satisfy the original target and requested "
           "semantics. the current hit does not confirm the original element and has no window preparation route\nEffect: none")


def after_a_refused_click(said=REFUSED, tree="Window 0\nTree: full\n0 window Book\n\t8 button Report", more=(), calls=None, **args):
    clicked = {"app": 1, "title": "Click Report", "at": [100, 90], **args}
    b = gemini([[act(1, "look", app=1)], calls or [act(2, "click", **clicked)], [act(3, "click", **clicked)], [act(4, "look", app=1)]])
    b.judged = []
    b.by_number = b.judged.append
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    ask(b, history)
    history += result("c1", tree, png(1000, 1000))
    first = ask(b, history).calls[0]
    history += result(first["id"], said) + list(more)
    return b, history, first["args"]["code"], ask(b, history).calls[0]


def test_a_number_given_as_a_point_that_the_driver_refused_is_not_clicked_as_a_point():
    _, _, code, call = after_a_refused_click(at=[8, 90])
    assert "element(8)" in code and not call["id"].startswith("osk_click")


@pytest.mark.parametrize("more, how", [({"calls": [act(2, "steps", app=1, actions=[
    {"do": "click", "title": "Click Report", "at": [100, 90]}])]}, "app.click(at="), ({"app": "1", "double": True}, "app.click(ClickOption(count=2), at="),
                                       ({"title": "Right-click Report", "right": True}, 'app.click(ClickOption(button="right"), at=')])
def test_a_click_whose_number_the_driver_refused_is_made_at_the_point_of_the_model(more, how):
    b, history, first, again = after_a_refused_click(**more)
    line = f"{how}app.point((100, 90), window=0))"
    assert "element(8)" in first and "point(" not in first
    assert again["id"].startswith("osk_click") and line in again["args"]["code"] and b.judged[-1][line] in first
    assert again["args"]["title"] == more.get("title", "Click Report") and b._clicked_number == {1: ""}
    history += result(again["id"], "Action [dispatched]: #1 Window 0 / click. Sent.\nWindow 0\nTree: unchanged", png(1000, 1001))
    assert unanswered(b, history, png(1000, 1001)).calls[0]["id"] == "c3"
    told = [s[-1] for s in sent() if s[0] in ("output", "text")]
    assert any(REFUSED in said for said in told) and sum(live_brain.GIVEN["point"] in said for said in told) == 1


def test_a_click_is_made_at_the_point_only_once():
    b, history, _, _ = after_a_refused_click()
    assert ask(b, history).calls[0]["id"] == "c4"
    b, history, _, again = after_a_refused_click()
    assert ask(b, history + result(again["id"], REFUSED)).calls[0]["id"] == "c4"
    b, history, _, again = after_a_refused_click()
    history += result(again["id"], "Action [dispatched]: #1 Window 0 / click. Sent.\nWindow 0\nTree: unchanged", png(1000, 1000))
    assert "element(8)" in unanswered(b, history, png(1000, 1000)).calls[0]["args"]["code"]
    assert ask(b, history + result("c3", REFUSED)).calls[0]["id"] == "c4"


@pytest.mark.parametrize("more", [
    {"said": REFUSED.replace("none", "possible")}, {"said": REFUSED + "\n\nWindow 0: \"Book\"\nTree: full\n0 window Book"},
    {"said": "ComputerUseError: click [Window 0 / Element 8 / desktop]: The native control no longer belongs to the selected working window.\nEffect: none"},
    {"element": 8}, {"at": [1200, 90]}, {"tree": "Window 0\nTree: full\n0 window Book\n\t8 button Report, Delete all"},
    {"more": [{"role": "user", "content": "Stop, use the other one"}]},
    {"calls": [act(2, "steps", app=1, actions=[{"do": "click", "title": "Click Report", "at": [100, 90]}, {"do": "key", "key": "Tab"}])]}])
def test_a_refused_click_goes_back_to_the_model_otherwise(more):
    _, _, first, again = after_a_refused_click(**more)
    assert "element(8)" in first and not again["id"].startswith("osk_click")


def test_a_second_click_of_one_reply_that_the_driver_refused_is_not_made_at_the_point():
    clicks = act(2, "steps", app=1, actions=[{"do": "click", "title": "Click Report", "at": [100, 90]}] * 2)
    b, history, _, again = after_a_refused_click("Action [dispatched]: #1 Window 0 / Element 8 / click. Sent.", calls=[clicks])
    assert "element(8)" in again["args"]["code"]
    assert not ask(b, history + result(again["id"], REFUSED)).calls[0]["id"].startswith("osk_click")


def named_by(title, tree, given=None):
    return live_brain._as_titled({"title": title, "at": [1, 1], "element": given}, tree).get("element")


@pytest.mark.parametrize("system, three, one", [("linux", 272, 266), ("macos", 100, 96), ("windows", 282, 276)])
def test_a_tab_that_the_title_names_is_found_in_the_list_of_each_system(system, three, one):
    tree = (Path(__file__).parent / f"fixtures/controls/{system}.txt").read_text(encoding="utf-8")
    twin = f"{tree}\n\t900 button Three"
    assert named_by("Click Three tab", tree) == named_by("Switch to Three tab", twin) == three and named_by("Click One tab", tree) == one
    assert named_by("Click Three tab", twin, 900) == 900


@pytest.mark.parametrize("title, given, number", [
    ("Click Shopping Cart tab", None, 9), ("Click Shopping Cart tab close button", None, None), ("Click Shopping Cart tab close button", 8, 8),
    ("Click New tab", None, 7), ("Click item list tab", None, 6), ("Click Notes tab", None, None)])
def test_only_a_title_that_is_the_name_of_one_tab_goes_to_it(title, given, number):
    tree = ("0 window Shop\n\t4 ( ) tab Notes\n\t5 ( ) tab Notes\n\t6 ( ) tab item list\n\t7 button New Tab\n\t8 button Close\n"
            "\t9 (*) tab (selected) Shopping Cart\n\t10 ( ) tab New")
    assert named_by(title, tree, given) == number


def test_text_with_a_new_line_ends_its_group():
    assert live_brain.ends_group("type", {"text": "ls\n", "title": "List"})
    assert not live_brain.ends_group("type", {"text": "ls", "title": "List"})


@pytest.mark.parametrize("replace", [True, "true", 1])
def test_replace_replaces_however_it_is_written(replace):
    code = live_brain.translate("type", {"app": 1, "element": 4, "text": "new", "replace": replace}, None)["code"]
    assert "replace=True" in code


@pytest.mark.parametrize("code", ['app.type_text(r"C:\\transfer")', 'app.type_text(r"C:\\remove")', 'app.type_text("one\\ntransfer")'])
def test_a_risky_word_after_a_backslash_is_asked_about(code):
    assert live_brain.needs_confirmation("Type it", code)


@pytest.mark.parametrize("text", ["a\nb", "Анна", "Ann"])
@pytest.mark.parametrize("said, empty", [
    (f"{CLOSED}\n{WHOLE}", False), (f"{CLOSED}\n{ENDED}", False), ("ComputerUseError: paste: refused\nEffect: possible", True)])
def test_a_field_whose_window_closed_after_the_text_was_put_in_is_not_said_to_be_empty(on_linux, text, said, empty):
    _in_a_dialog(f"{DONE_IN_2}\n{said}", {**NAME, "text": text, "replace": True, "enter": True}, grouped=False)
    assert ("may be empty now" in str(sent())) is (empty and "\n" not in text)


TERMINAL = ('Window 4, App: "gnome-terminal-server"; computer.app(\'application:dd8a\').read(window=4).\nLaunch: The direct application process was launched.\n'
            'Image: Window 4\nTree: full\n1327 window "user@machine: ~"\n\t1354 unknown (focusable, reports focus) Terminal')
RUNNING = "app=0 'gnome-shell' (running) \u00b7 0 windows\napp=13 'gimp' (running) \u00b7 1 window 'GIMP'\napp=30 'Terminal'"
ONE = RUNNING + "\napp=67 'gnome-terminal-server' (running) \u00b7 1 window 'user@machine: ~'"


def _opens(said, listing=None, before=RUNNING):
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "type", app=67, title="Install it", text="ls")], [act(3, "apps")]])
    if before is not None:
        b._list(before)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    assert ask(b, history).calls[0]["id"] == "c1"
    history += result("c1", said, png(100, 100))
    call = ask(b, history).calls[0]
    asked = call["id"].startswith("osk_apps")
    if asked and listing is not None:
        history += result(call["id"], listing)
        call = ask(b, history).calls[0]
    return b, asked, call, [x[-1] for x in sent() if x[0] == "text"]


def test_after_an_open_the_model_is_given_the_app_s_number_with_no_turn_of_its_own():
    b, asked, call, texts = _opens(TERMINAL, ONE)
    told = next(t for t in texts if live_brain.OPENED_AS.format(app=67, name="gnome-terminal-server") in t)
    assert asked and call["id"] == "c2" and "app = computer.app(67)" in call["args"]["code"] and b.calls == 2
    assert "app=13" not in "".join(texts)
    assert next(x[-1] for x in sent() if x[0] == "output" and x[1] == "c1").startswith("Window 4") and live_brain.OPENED_UNSURE not in told


@pytest.mark.parametrize("listing", [RUNNING, RUNNING + "\napp=67 'gnome-terminal-server' (running) \u00b7 0 windows",
                                     ONE + "\napp=68 'gnome-terminal-server' (running) \u00b7 0 windows",
                                     ONE + "\napp=68 'gnome-terminal-server' (running) \u00b7 1 window 'another'",
                                         ONE.replace("gnome-terminal-server", "Terminal Server")])
def test_when_the_list_does_not_show_for_certain_which_app_was_opened_no_number_is_named(listing):
    _, asked, _, texts = _opens(TERMINAL, listing)
    told = next(t for t in texts if live_brain.OPENED_UNSURE in t)
    assert asked and "The app you opened is" not in "".join(texts) and "app=13 'gimp'" in told


@pytest.mark.parametrize("said", ["Not run: the user said no.", "ComputerUseError: no unique match for 'Terminal'.\nEffect: none",
    TERMINAL + "\nComputerUseError: read: failed.", "Stopped after 15 s.\n" + TERMINAL,
                                  "This is a dry run: the action was recorded."])
def test_an_open_that_did_not_go_through_is_followed_by_no_list(said):
    assert not _opens(said)[1]


@pytest.mark.parametrize("listing", ["ComputerUseError: the list could not be read.", "Nothing is running.", live_brain.INTERRUPTED + " paused."])
def test_a_list_that_fails_after_an_open_is_given_as_it_is_and_no_older_list_is_read(listing):
    _, asked, _, texts = _opens(TERMINAL, listing, before=ONE)
    assert asked and listing in "".join(texts) and "The app you opened is" not in "".join(texts)
    assert live_brain.OPENED_UNSURE not in "".join(texts)


def _open_then(*replies, said=TERMINAL, listing=ONE, first=RUNNING, start=True):
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], *replies])
    b._list(first)
    history = [SYSTEM, {"role": "user", "content": "How much is left?"}]
    ask(b, history)
    history += result("c1", said, png(100, 100))
    if start:
        history += result(ask(b, history).calls[0]["id"], listing)
    return b, history


NAMED = live_brain.OPENED_AS.format(app=67, name="gnome-terminal-server")


LIKE_AN_ENTRY = "app=12 'gnome-terminal-server' (running)"
OPENED_ENTRY, CHROME_ENTRY = "app=67 'gnome-terminal-server' (running) \u00b7 1 window '~'", "app=12 'Google Chrome' (running) \u00b7 2 windows"


@pytest.mark.parametrize("listing, sure", [
    (f"[{CHROME_ENTRY} \"{LIKE_AN_ENTRY}\"]", False), (f"[{CHROME_ENTRY} 'Say \"hi', \"{LIKE_AN_ENTRY}\"]", False), (f"[{CHROME_ENTRY} 'It\\'s \"', \"{LIKE_AN_ENTRY}\"]", False),
    (f"[{OPENED_ENTRY},\n {CHROME_ENTRY} 'A', \"{LIKE_AN_ENTRY}\"]", True),
    (f"[{CHROME_ENTRY} \"{LIKE_AN_ENTRY}\",\n {OPENED_ENTRY}]", True), (f"[{CHROME_ENTRY} 'A',\n {OPENED_ENTRY}]", True), (f"[{OPENED_ENTRY}, {OPENED_ENTRY.replace('67', '68')}]", False)])
def test_the_app_that_was_opened_is_found_among_the_apps_of_the_list_and_not_in_a_window_s_title(listing, sure):
    b, history = _open_then([act(2, "apps")], listing=listing)
    ask(b, history)
    told = "".join(x[-1] for x in sent() if x[0] == "text")
    assert (NAMED in told) is sure and (live_brain.OPENED_UNSURE in told) is not sure and "The app you opened is app 12" not in told


def test_an_answer_that_the_opened_window_shows_is_held_against_the_window_not_the_list():
    b, history = _open_then([act(2, "finish", answer="The balance is 987654.")], said=TERMINAL + "\nBalance 987654")
    assert ask(b, history).text == "The balance is 987654."


@pytest.mark.parametrize("how", ["closed", "grown"])
def test_a_new_connection_right_after_an_open_has_the_window_its_picture_and_the_number(how):
    b, history = _open_then([act(2, "wait", app=67, seconds=1)], said=TERMINAL + "\nx" * 400 + "\nThe end")
    if how == "closed":
        b._clean = False
    else:
        b._context = 10 ** 9
    assert ask(b, history).calls[0]["id"] == "c2" and len(FakeWire.opened) == 2
    words = "".join(s[1] for s in sent(1) if s[0] == "text")
    assert NAMED in words and "The end" in words and ("picture", png(100,
        100)) in sent(1) and "app=30 'Terminal'" not in words and "osk_apps" not in words and "[you: apps]" not in words


@pytest.mark.parametrize("before", [RUNNING, ONE, None])
@pytest.mark.parametrize("said", [TERMINAL, TERMINAL.replace("user@machine: ~", "A new window"),
    'App: "gnome-terminal-server".\nWindow 4: "One"; window=4\nWindow 5: "Two"; window=5\nTree: full\n1 button A'])
def test_the_only_running_app_of_that_name_is_the_one_whatever_ran_before_and_whichever_of_its_windows_is_listed(before, said):
    assert NAMED in "".join(_opens(said, ONE, before)[3])


def test_a_reset_that_the_list_tells_of_reaches_the_model_with_the_number():
    texts = _opens(TERMINAL, RENUMBERED_SAID + "\n" + ONE)[3]
    told = next(t for t in texts if NAMED in t)
    assert told.startswith(RENUMBERED_SAID) and "app=13 'gimp'" in told
    assert not any(RENUMBERED_SAID in t for t in _opens(TERMINAL, ONE)[3])


def test_a_reset_that_the_open_itself_tells_of_is_answered_with_a_look_as_before():
    b = brain([[act(1, "look", app=13)], [act(2, "open", app_name="Terminal", title="Open Terminal")], [act(3, "apps")]])
    b._list(RUNNING)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n1 button A", png(100, 98))
    history += result(ask(b, history).calls[0]["id"], TERMINAL + "\n" + RENUMBERED_SAID, png(100, 99))
    history += result(ask(b, history).calls[0]["id"], ONE)
    assert "full=True" in ask(b, history).calls[0]["args"]["code"] and not b._opened


MOVED = RUNNING.replace("gimp", "gnome-terminal-server") + "\napp=67 'Calculator'"


@pytest.mark.parametrize("before, listing, app", [
    (ONE, MOVED, 13), (ONE, RUNNING + "\napp=67 'gedit' (running) \u00b7 1 window 'a'", None), (RUNNING, MOVED, None), (ONE, "Stopped after 15 s. " + MOVED, None),
    (ONE, MOVED + "\napp=68 'gnome-terminal-server' (running) \u00b7 1 window 'b'", None)])
def test_after_a_reset_only_the_program_that_was_used_is_looked_at_by_its_new_number(before, listing, app):
    b = brain([[act(1, "look", app=67)], [act(2, "type", app=67, title="Install it", text="ls")], [], [act(3, "click", app=67, title="Go", at=[5, 5])],
               [act(4, "apps")], [act(5, "apps")]])
    b._list(before)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    history += result(ask(b, history).calls[0]["id"], "Window 4\nTree: full\n1 text", png(100, 98))
    history += result(ask(b, history).calls[0]["id"], DONE + " " + RENUMBERED_SAID)
    history += result(ask(b, history).calls[0]["id"], listing)
    call = ask(b, history).calls[0]
    assert (f"computer.app({app})" in call["args"]["code"] and b.calls == 2) if app else call["id"] == "c4"


def test_no_other_result_than_the_list_after_a_reset_is_searched_for_the_program(monkeypatch):
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], "Window 4\nTree: full\n1 text", png(100, 98))
    monkeypatch.setattr(live_brain, "_RUNNING_LINE", None)
    assert ask(b, history).calls[0]["id"] == "c2"


def test_a_person_who_speaks_after_a_reset_is_heard_before_the_look():
    b = brain([[act(1, "look", app=67)], [act(2, "apps")]])
    b._list(ONE)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    history += result(ask(b, history).calls[0]["id"], "Window 4\n" + RENUMBERED_SAID, png(100, 98))
    history += result(ask(b, history).calls[0]["id"], MOVED) + [{"role": "user", "content": "Stop, close it"}]
    assert ask(b, history).calls[0]["id"] == "c2"


def test_the_log_does_not_call_a_list_after_an_open_a_new_session(tmp_path):
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "apps")]], OPENSKYDIVE_BRAIN_LOG=str(tmp_path / "log"))
    b._log_path = str(tmp_path / "log")
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    ask(b, history + result(ask(b, history).calls[0]["id"], TERMINAL, png(100, 99)))
    assert [json.loads(line)["new_session"] for line in open(b._log_path) if "new_session" in line] == [False]


@pytest.mark.parametrize("listing", ["ComputerUseError: timed out\n" + ONE, "Stopped after 15 s.\n" + ONE])
def test_a_list_that_was_cut_short_names_no_number(listing):
    b, history = _open_then([act(2, "wait", app=67, seconds=1)], listing=listing)
    ask(b, history)
    words = "".join(s[1] for s in sent() if s[0] == "text")
    assert NAMED not in words and live_brain.OPENED_UNSURE not in words and "app=67" in words


def test_when_no_app_has_a_window_yet_the_model_is_told_to_read_the_list_and_given_no_app_that_is_not_running():
    b, history = _open_then([act(2, "apps")], listing="app=0 'gnome-shell' (running) \u00b7 0 windows\napp=30 'Terminal'")
    ask(b, history)
    words = "".join(s[1] for s in sent() if s[0] == "text")
    assert live_brain.OPENED_UNSURE in words and "app=30" not in words


def test_in_a_scope_that_refuses_the_list_an_open_is_not_followed_by_one():
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "wait", app="Terminal", seconds=1)]])
    b._list("Not run: this task may only use the app it was given.")
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    ask(b, history)
    assert b._unlisted and ask(b, history + result("c1", TERMINAL, png(100, 100))).calls[0]["id"] == "c2"


def test_a_list_after_an_open_that_an_earlier_run_left_is_given_without_window_titles():
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "apps")]])
    b._list(RUNNING)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    ask(b, history)
    history += result("c1", TERMINAL, png(100, 100))
    listed = ask(b, history).calls[0]
    assert not b.hands_over()
    b.run_over()
    ask(b, history + result(listed["id"], ONE.replace("'user@machine: ~'", "'A private title'")) + [{"role": "user", "content": "Something else"}])
    assert "A private title" not in "".join(str(x) for x in sent())


def test_a_change_of_the_task_during_an_open_reaches_the_model_with_the_number():
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "apps")]])
    b._list(RUNNING)
    history = [SYSTEM, {"role": "user", "content": "Install it"}]
    ask(b, history)
    history += [*result("c1", TERMINAL, png(100, 100)), {"role": "user", "content": "[STEERING] Close it again"}]
    listed = ask(b, history).calls[0]
    ask(b, history + result(listed["id"], ONE))
    texts = "".join(x[-1] for x in sent() if x[0] == "text")
    assert "Close it again" in texts and live_brain.OPENED_AS.format(app=67, name="gnome-terminal-server") in texts


FOUND = "app=67 'gnome-terminal-server' (running) \u00b7 1 window 'user@machine: ~'"
KNOWN = TERMINAL.replace('1354 unknown (focusable, reports focus) Terminal', '1354 button Menu')


@pytest.mark.parametrize("call, code", [
    (act(2, "type", app=67, title="Install it", text="ls"), 'app.read(view="both", window=4)'),
    (act(2, "click", app=67, title="Click there", at=[500, 500]), "app.click(at=app.point((50, 50), window=4))"),
    (act(2, "click", app=67, title="Click Menu"), "app.element(1354).click()")])
@pytest.mark.parametrize("reopened", [False, True])
def test_the_first_action_after_an_open_is_made_in_the_window_that_the_open_showed(call, code, reopened):
    b, history = _open_then([call], said=KNOWN, listing=FOUND)
    b._clean = not reopened
    assert code in ask(b, history).calls[0]["args"]["code"]


def test_after_a_reset_the_opened_window_s_old_numbers_are_not_used():
    b, history = _open_then([act(2, "click", app=67, title="Click Menu", at=[500, 500])], [act(3, "apps")], said=KNOWN, listing=RENUMBERED_SAID + "\n" + FOUND)
    ask(b, history)
    assert 67 not in b._trees and "element(1354)" not in str(sent())


def test_a_click_after_an_open_that_leaves_its_picture_as_it_was_is_said_to_have_changed_nothing():
    b, history = _open_then([act(2, "click", app=67, title="Click there", at=[500, 500])], [act(3, "apps")], said=KNOWN, listing=FOUND)
    unanswered(b, history + result(ask(b, history).calls[0]["id"], DONE, png(100, 100)), png(100, 100))
    assert any(s[0] == "text" and s[1].startswith(live_brain.NO_EFFECT) for s in sent())


def test_a_picture_from_before_the_open_is_not_taken_for_the_opened_window_s():
    b = brain([[act(9, "look", app=13), act(1, "open", app_name="Terminal", title="Open Terminal")], [act(1, "open",
        app_name="Terminal", title="Open Terminal")],
               [act(2, "type", app=67, title="Write", text="ls")]])
    b._list(RUNNING)
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], "Tree: full\n1 button A", png(300, 300))
    history += result(ask(b, history).calls[0]["id"], KNOWN)
    ask(b, history + result(ask(b, history).calls[0]["id"], FOUND))
    assert 67 not in b._sizes and 67 in b._trees


CHANGED = KNOWN.replace("Tree: full", "Tree: diff").replace("1354 button Menu", "1355 button Later")


@pytest.mark.parametrize("said, picture, window, size, listed", [
    (KNOWN, png(200, 100), 3, (200, 100), "1354 button Menu"), (KNOWN, None, 4, None, "1354 button Menu"),
    (CHANGED, png(200, 100), 4, (200, 100), "7 button Confirm"), (CHANGED, None, 4, None, "7 button Confirm"),
    (CHANGED, png(200, 100), 3, None, ""), (CHANGED, png(200, 100), None, None, "")])
def test_what_was_known_of_the_app_is_kept_only_when_the_open_shows_the_same_window_in_part(said, picture, window, size, listed):
    b = brain([[act(1, "open", app_name="Terminal", title="Open Terminal")], [act(2, "click", app=67, title="Click Confirm", at=[500, 500])], [act(3, "apps")]])
    b._list(RUNNING)
    b._sizes[67], b._looks[67], b._chosen[67] = (300, 300), "old", 3
    b._windows.update({67: window} if window is not None else {})
    asyncio.run(b._keep_tree(67, "Tree: full\n7 button Confirm"))
    b._labels.saw("Tree: full\n7 button Confirm")
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], said, picture)
    click = ask(b, history + result(ask(b, history).calls[0]["id"], FOUND)).calls[0]
    assert b._sizes.get(67) == size and b._looks.get(67) != "old" and 67 not in b._chosen and b._windows[67] == 4
    whole = b._trees.get(67, "")
    assert listed in whole and ("7 button Confirm" in whole) is (listed == "7 button Confirm")
    if listed == "7 button Confirm":
        assert "app.element(7).click()" in click["args"]["code"] and gate.needs_confirmation("Go on", click["args"]["code"],
            label=b._labels.of(click["args"]["code"]))
    elif size is None:
        assert click["id"] == "c3"


@pytest.mark.parametrize("words", ["Look at this", "Image loaded from mcp: Point preview (magnified crop)"])
def test_another_picture_after_the_open_is_not_taken_for_the_window_s(words):
    b, history = _open_then([act(2, "apps")], said=KNOWN, listing=FOUND, start=False)
    history.append({"role": "user", "content": [{"type": "text", "text": words}, {"type": "image_url",
        "image_url": {"url": "data:image/png;base64," + png(50, 50)}}]})
    ask(b, history + result(ask(b, history).calls[0]["id"], FOUND))
    assert b._sizes[67] == (100, 100)


def test_a_risky_button_of_the_opened_window_is_known_on_a_new_connection_too():
    b, history = _open_then([act(2, "apps")], said=KNOWN.replace("Menu", "Send"), listing=FOUND)
    b._clean = False
    b._labels = type(b._labels)()
    ask(b, history)
    assert b._asks({"name": "click", "args": {"app": 67, "title": "Go on", "element": 1354}})


def test_another_window_shown_only_in_part_is_not_clicked_at_a_point_on_a_new_connection_either():
    b = brain([live_brain.Reply(calls=[act(1, "open", app_name="Terminal", title="Open Terminal")]),
        live_brain.Reply(calls=[act(2, "wait", app=67, seconds=1)]),
               [act(3, "click", app=67, title="Click Confirm", at=[500, 500])], [act(4, "apps")]])
    b._list(RUNNING)
    b._windows[67] = 3
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], CHANGED, png(200, 100))
    history += result(ask(b, history).calls[0]["id"], FOUND)
    ask(b, history)
    b._clean = False
    assert ask(b, history).calls[0]["id"] == "c4" and 67 not in b._sizes


def test_an_open_that_names_no_window_and_gives_no_whole_list_gives_no_picture_to_point_in():
    said = CHANGED.replace("Window 4, App: ", "App: ").replace(".read(window=4)", "").replace("Image: Window 4\n", "")
    b, history = _open_then([act(2, "click", app=67, title="Click Confirm", at=[500, 500])], [act(3, "apps")], said=said, listing=FOUND)
    assert ask(b, history).calls[0]["id"] == "c3" and 67 not in b._sizes


def test_after_a_reset_told_with_the_list_an_older_picture_under_that_number_is_not_pointed_in():
    b, history = _open_then([act(2, "click", app=67, title="Click there", at=[500, 500])], [act(3, "apps")], said=KNOWN, listing=RENUMBERED_SAID + "\n" + FOUND)
    b._sizes[67], b._looks[67] = (300, 300), "of another app"
    assert ask(b, history).calls[0]["id"] == "c3" and 67 not in b._sizes and 67 not in b._looks


def test_what_another_window_listed_is_not_used_when_the_open_gives_no_list_at_all():
    b, history = _open_then([act(2, "click", app=67, title="Click Confirm", at=[500, 500])], [act(3, "apps")],
        said='Window 4, App: "gnome-terminal-server"\nImage: Window 4', listing=FOUND)
    b._windows[67] = 3
    asyncio.run(b._keep_tree(67, "Tree: full\n7 button Confirm"))
    assert ask(b, history).calls[0]["id"] == "c3" and "7 button" not in str([b._newest.get(67), b._newest_given.get(67), b._trees.get(67)])


@pytest.mark.parametrize("listing", [ONE + "\napp=68 'gnome-terminal-server' (running) \u00b7 1 window 'another'", "ComputerUseError: no list."])
def test_an_older_picture_of_an_app_opened_again_is_not_pointed_in_when_its_number_is_not_certain(listing):
    b, history = _open_then([act(2, "click", app=67, title="Click there", at=[500, 500])], [act(3, "apps")], said=KNOWN, listing=listing, first=ONE, start=False)
    b._sizes.update({67: (300, 300), 13: (200, 200)})
    history += result(ask(b, history).calls[0]["id"], listing)
    assert ask(b, history).calls[0]["id"] == "c3" and 67 not in b._sizes and b._sizes[13] == (200, 200)


def test_the_last_picture_of_the_open_is_the_window_s():
    b, history = _open_then([act(2, "apps")], said=KNOWN, listing=FOUND, start=False)
    history.append(result("x", "", png(200, 50))[-1])
    ask(b, history + result(ask(b, history).calls[0]["id"], FOUND))
    assert b._sizes[67] == (200, 50)


def test_a_new_connection_after_the_number_was_told_keeps_what_the_open_showed():
    b, history = _open_then([act(2, "wait", app=67, seconds=1)], [act(3, "click", app=67, title="Click there", at=[500, 500])], said=KNOWN, listing=FOUND)
    ask(b, history)
    b._clean = False
    assert "app.point((50, 50), window=4)" in ask(b, history).calls[0]["args"]["code"] and "1354 button Menu" in b._trees[67]


def test_the_model_is_told_beforehand_that_open_gives_the_number():
    said = next(t for t in live_brain.BRAIN_TOOLS if t["name"] == "open")["description"]
    assert "told the number that the app got; if not, call apps" in said and "call apps for its number" not in live_brain.BRAIN_PROMPT


def test_the_model_is_asked_for_an_apps_name_as_the_list_writes_it():
    said = next(t for t in live_brain.BRAIN_TOOLS if t["name"] == "open")["description"]
    assert "by its name exactly as apps writes it" in said


@pytest.mark.parametrize("why", ["[application]: Application selector has no unique match: calc", "application not found: calc",
                                 "No Windows launch entry matches calc", "No observed running window matches calc",
                                 "multiple running instances match calc"])
@pytest.mark.parametrize("note, told", [
    ("With several, print(computer.list_apps()) gives each its number: use computer.app(number) of the one meant.",
     "With several, apps gives each its number: use the number of the one meant."),
    ("computer.list_apps() does not list them here either", "apps does not list them here either"),
    ("computer.list_windows(app_name=...) shows the open ones", "apps shows the open ones")])
def test_what_to_do_after_a_wrong_name_is_told_with_the_tools_the_model_has(note, told, why):
    b = brain([[act(1, "open", app_name="calc", title="Open it")], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Add it up"}]
    refused = f"ComputerUseError: {why}\nEffect: none\n"
    history += result(ask(b, history).calls[0]["id"], f"{refused}({note})")
    ask(b, history)
    said = next(s for s in sent() if s[0] == "output" and s[1] == "c1")[-1]
    later = live_brain.recap([*history, *result("c9", "Tree: full")], b._names, b._args)[0]
    for given in (said, live_brain.recap(history, b._names, b._args)[0], later):
        assert f"({told})" in given and "computer." not in given


def test_code_on_the_screen_is_not_changed_when_a_control_is_named_like_such_an_error():
    text = "ComputerUseError: element 'application not found' is gone\nTree: full\n\t5 text print(computer.list_apps())"
    assert "print(computer.list_apps())" in live_brain.slim(text)


def test_code_that_an_opened_app_shows_is_not_changed():
    b = brain([[act(1, "open", app_name="Editor", title="Open it")], [act(2, "wait", app=1, seconds=1)]])
    b._unlisted, b._shared = True, ["Editor"]
    history = [SYSTEM, {"role": "user", "content": "Read it"}]
    shown = 'App: "Editor"\nTree: full\n0 window Editor\n\t5 text print(computer.list_apps())'
    ask(b, history + result(ask(b, history).calls[0]["id"], shown))
    assert "print(computer.list_apps())" in str(sent())


NO_TREE = """Tree: deferred (MCP text budget).
page = captured_observation_1.read_details()
print(page)
Continue with captured_observation_1.read_details(cursor=page.next) when page.next is set.

Image 2.1
Image: window 1914x1054 px
Window reference: 3
App soffice; observed windows
Image point for window=3: p = computer.app('application:1').point((x, y), window=3)"""


def test_a_window_too_large_to_list_is_worked_in_by_its_picture():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, at=[500, 500], title="Pick the slide")]])
    history = [SYSTEM, {"role": "user", "content": "Pick the slide"}]
    ask(b, history)
    history += result("c1", NO_TREE, png(1914, 1054))
    clicked = ask(b, history).calls[0]["args"]["code"]
    assert "window=3" in clicked and "1914" not in clicked
    told = next(s for s in sent() if s[0] == "output" and s[1] == "c1")[-1]
    assert live_brain.WITHOUT_TREE in told and "read_details" not in told
    assert b._numbers[1] == {3}


def test_a_point_is_not_turned_into_a_number_of_a_window_that_is_no_longer_listed():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Close the message"}]
    ask(b, history)
    history += result("c1", "Tree: full\n0 window Mail\n\t7 button Close", png(100, 100))
    ask(b, history)
    point = {"app": 1, "at": [500, 500], "title": "Close"}
    assert asyncio.run(b._click_args(1, point))["element"] == 7
    ask(b, history + result("c2", "Tree: deferred (MCP text budget).", png(100, 100)))
    assert asyncio.run(b._click_args(1, point)) == point
    asyncio.run(b._keep_tree(1, "Tree: diff\n+\t9 button Later"))
    assert asyncio.run(b._click_args(1, point)) == point
    asyncio.run(b._keep_tree(1, "Tree: full\n\t12 button Close"))
    assert asyncio.run(b._click_args(1, point))["element"] == 12


@pytest.mark.parametrize("name", ["Confirm", "Buy now $5"])
def test_a_button_to_ask_about_is_still_asked_about_when_its_window_is_no_longer_listed(name):
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    ask(b, history)
    ask(b, history + result("c1", f"Tree: full\n0 window Shop\n\t7 button {name}\n\t8 button Close", png(100, 100)))
    b._sizes[1] = (100, 100)
    point = {"app": 1, "at": [500, 500], "title": name}
    for text in ("Tree: deferred (MCP text budget).", "Tree: diff\n+\t9 button Later"):
        asyncio.run(b._keep_tree(1, text))
        clicked = asyncio.run(b._click_args(1, point))
        assert "element" not in clicked and clicked["at"] == [500, 500] and clicked["title"].startswith(name)
        assert b._asks({"name": "click", "args": clicked}) and ("may submit" in clicked["title"]) is (name == "Confirm")
        assert asyncio.run(b._click_args(1, {**point, "title": "Close"})) == {**point, "title": "Close"}


def test_a_right_click_on_such_a_button_is_still_asked_about_too():
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    ask(b, history)
    ask(b, history + result("c1", "Tree: full\n0 window Shop\n\t7 button Confirm\n\t8 button Close", png(100, 100)))
    asyncio.run(b._keep_tree(1, "Tree: deferred (MCP text budget)."))
    for name, asks in (("Confirm", True), ("Close", False)):
        args = {"app": 1, "at": [500, 500], "title": name, "right": True}
        clicked = asyncio.run(b._click_args(1, args))
        assert clicked["right"] is True and b._asks({"name": "click", "args": clicked}) is asks
        assert asks or clicked == args
    assert asyncio.run(b._click_args(1, {**args, "title": "Right-click Confirm"}))["title"] == "Right-click Confirm (may submit)"


@pytest.mark.parametrize("text", ["two\nlines", "Анна"])
def test_a_field_listed_before_a_read_too_large_to_list_is_still_pasted_over(on_linux, text):
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "type", app=1, text=text, element=4, replace=True, title="Name")]])
    call = _next_call(b, "Window 0\nTree: full\n4 text field (text-input) Name, Value: Old", "Window 0\nTree: deferred (MCP text budget).")
    assert call["id"] == "c3" and "ctrl+a" in call["args"]["code"] and f".paste({live_brain._quote(text)})" in call["args"]["code"]


def _two_mails():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Answer the second mail"}]
    ask(b, history)
    history += result("c1", 'Window 3: "Mail A", App: "Mail"\nTree: full\n0 window Mail A\n\t7 button Send\n\t8 button Close', png(100, 100))
    ask(b, history)
    ask(b, history + result("c2", NO_TREE.replace("3", "5").replace("1914x1054", "100x100"), png(100, 100)))
    return b


@pytest.mark.parametrize("title", ["Send", "Close", "Send the reply"])
def test_a_click_in_a_window_not_listed_never_goes_to_another_windows_button(title):
    b = _two_mails()
    call = {"name": "click", "args": {"app": 1, "at": [500, 500], "title": title}}
    code = asyncio.run(b._translated(call, 1, True))["code"]
    assert "app.click(at=app.point((50, 50), window=5))" in code and "element(" not in code


def test_a_press_by_name_takes_no_number_from_a_list_that_no_longer_holds():
    b = _two_mails()
    assert all("element" not in click for click in asyncio.run(b._presses({"app": 1, "names": ["Close", "Send"]})))
    asyncio.run(b._keep_tree(1, "Tree: diff\n+\t9 button Later"))
    assert asyncio.run(b._presses({"app": 1, "names": ["Later"]}))[0]["element"] == 9


def test_a_new_connection_is_not_given_a_list_that_no_longer_holds():
    b = _two_mails()
    assert asyncio.run(b._stored_tree(1, "Action [dispatched]: #1")) is None
    asyncio.run(b._keep_tree(1, "Tree: full\n\t12 button Close"))
    assert "12 button Close" in asyncio.run(b._stored_tree(1, "Action [dispatched]: #1"))
    assert asyncio.run(b._stored_tree(1, NO_TREE)) is None and 1 in b._outdated


def test_a_picture_of_two_windows_is_clicked_in_the_first_and_both_may_be_looked_at():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, at=[500, 500], title="Pick the slide")]])
    history = [SYSTEM, {"role": "user", "content": "Pick the slide"}]
    ask(b, history)
    two = NO_TREE.replace("Window reference: 3", "Window references: 3, 4").rsplit("\n", 1)[0]
    clicked = ask(b, history + result("c1", two, png(1914, 1054))).calls[0]["args"]["code"]
    assert "window=3)" in clicked and b._numbers[1] == {3, 4}


def test_once_a_window_is_listed_again_or_the_driver_starts_anew_its_list_is_used():
    point = {"app": 1, "at": [500, 500], "title": "Close"}
    for again in (lambda b: asyncio.run(b._keep_tree(1, "Tree: full\n\t12 button Close")), lambda b: b._forget_renumbered([live_brain.RENUMBERED_SAID])):
        b = _two_mails()
        again(b)
        b._trees[1] = b._trees_given[1] = "\t12 button Close"
        asyncio.run(b._keep_tree(1, "Tree: diff\n+\t9 button Later"))
        assert asyncio.run(b._click_args(1, point))["element"] == 12
        assert asyncio.run(b._click_args(1, {**point, "title": "Later"}))["element"] == 9


def test_a_part_read_after_a_window_was_not_listed_is_not_joined_to_the_older_list():
    b = _two_mails()
    assert 1 in b._outdated and b._trees_given[1]
    older = b._trees_given[1]
    asyncio.run(b._keep_tree(1, "Tree: full\n\t12 button Close", 2))
    numbers = [number for number, _ in live_brain._CONTROL_LINE.findall(older)]
    assert numbers and all(f"\t{number} " not in b._trees_given[1] for number in numbers if number != "12")
    assert "12 button Close" in b._trees_given[1]


def _read_again(first, then, title):
    b = brain([])
    asyncio.run(b._keep_tree(1, first))
    asyncio.run(b._keep_tree(1, NO_TREE))
    asyncio.run(b._keep_tree(1, then, 2))
    return b, asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": title})).get("element")


@pytest.mark.parametrize("name", ["Edit", "Confirm"])
def test_a_button_renamed_since_it_was_read_is_not_taken_by_its_new_name(name):
    rows = [f"\t{n} text Row {n} of a long list of things" for n in range(1000, 1500)]
    first, then = (_shop([*rows, f"\t2000 button {name}"]).replace("7 button Confirm", f"7 button {said}") for said in ("Later", name))
    b, element = _read_again(first, then, name)
    assert element is None and "2000 button" not in b._trees_given[1]
    first, then = (_shop([f"\t900 button {name}"]).replace("7 button Confirm", f"7 button {said}") for said in ("Later", name))
    assert _read_again(first, then, name)[1] == 900


@pytest.mark.parametrize("row", ["\tElements [button]: 7 Confirm | 8 Later", "\t7 button (focused) Confirm", "\t\t7 button Confirm",
                                 "\tRow 1: C1 7 button Confirm | (column unknown) x"])
def test_a_button_written_another_way_since_it_was_read_is_still_the_one_read(row):
    assert _read_again(_shop([]), _shop([]).replace("\t7 button Confirm", row), "Confirm")[1] == 7


def test_a_ticked_box_is_still_the_one_read():
    first = _shop([]).replace("7 button Confirm", "7 check box Confirm")
    assert _read_again(first, first.replace("7 check box", "7 [x] check box"), "Confirm")[1] == 7


def test_of_a_row_of_buttons_only_those_still_there_stay_read():
    first = _shop([]).replace("7 button Confirm", "7 button Confirm | 8 button Later")
    b, element = _read_again(first, first.replace("8 button Later", "8 button Send"), "Confirm")
    assert element == 7 and "Later" not in b._trees_given[1] and "Send" not in b._trees_given[1]


def test_what_was_read_keeps_the_lines_it_was_read_on():
    shop = _shop([]).replace("\t7 button Confirm", "\t7 button Confirm\n\tToolbar: 8 button Confirm")
    assert _read_again(shop, shop, "Confirm")[1] == 7


def test_a_button_in_a_part_not_read_is_not_taken_as_read():
    rows = [f"\t{n} text Row {n} of a long list of things" for n in range(1000, 1500)]
    shop = _shop([*rows, "\t2000 button Edit"])
    b, element = _read_again(shop, shop, "Edit")
    assert element is None and "\t7 button" in b._trees_given[1] and "2000 button" in b._trees[1]


def _shop(below, rows=500):
    return "\n".join(['Window 3: "Shop", App: "Shop"', "Tree: full", "0 window Shop", "\t7 button Confirm",
                      *(f"\t{n} text Row {n} of a long list of things" for n in range(100, 100 + rows)), *below])


def test_the_window_of_the_last_picture_is_the_one_shown_where_another_is_listed_first():
    listed = 'Window 7: "Options", App: "Shop"\nImage: Window 7\nTree: full\n0 dialog Options\n\t7 button OK\n'
    assert live_brain._shown_window(f'{listed}Window 3: "Shop", App: "Shop"\n{NO_TREE}') == 3


def _asked_in_a_window_not_listed(*reads, title="Confirm"):
    looks = [[act(i, "look", app=1, **({"window": 3, "part": part} if part else {}))] for i, (_, part) in enumerate(reads, 1)]
    b = brain([*looks, [act(9, "click", app=1, at=[500, 500], title=title)]])
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    reply = ask(b, history)
    for i, (text, _) in enumerate(reads):
        history += result(reply.calls[0]["id"], text, png(100, 100 + i))
        reply = ask(b, history)
    clicked = reply.calls[0]["args"]
    assert live_brain.needs_confirmation(clicked["title"], clicked["code"], label=b._labels.of(clicked["code"]))
    return clicked


@pytest.mark.parametrize("below, title", [(["\t900 button Confirm"], "Confirm"), (["\t900 link Confirm all", "\t901 link Confirm all"], "Confirm all rows")])
def test_a_name_that_a_part_not_read_has_too_is_still_asked_about_when_its_window_is_no_longer_listed(below, title):
    clicked = _asked_in_a_window_not_listed((_shop(below), None), (NO_TREE, None), title=title)
    assert ".element(" not in clicked["code"] and clicked["title"].endswith("(may submit)")


def test_a_button_that_only_the_part_read_before_had_is_still_asked_about():
    later = _shop([]).replace("\t7 button Confirm", "\t7 text Paid")
    clicked = _asked_in_a_window_not_listed((_shop([]), None), (later, 2), (NO_TREE, None))
    assert ".element(" not in clicked["code"]


def test_the_part_read_before_a_window_was_not_listed_counts_again_when_the_next_part_comes():
    clicked = _asked_in_a_window_not_listed((_shop([]), None), (NO_TREE.replace("3", "5"), None), (_shop([]), 2))
    assert ".element(7).click()" in clicked["code"]


@pytest.mark.parametrize("line", ["\t7 button (reports focus) Confirm", "\t\t7 button Confirm", "\t8 button Close | 7 button Confirm", "\tToolbar: 7 button Confirm"])
def test_a_button_read_before_a_window_was_not_listed_counts_again_where_its_line_has_changed(line):
    later = _shop([]).replace("\t7 button Confirm", line)
    clicked = _asked_in_a_window_not_listed((_shop([]), None), (NO_TREE.replace("3", "5"), None), (later, 2))
    assert ".element(7).click()" in clicked["code"] or clicked["title"].endswith("(may submit)")


def test_a_button_that_only_the_record_of_a_new_connection_showed_is_still_asked_about():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "click", app=1, at=[500, 500], title="Confirm")]])
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    history += result(ask(b, history).calls[0]["id"], _shop([], rows=3), png(100, 100))
    b._clean = False
    history += result(ask(b, history).calls[0]["id"], NO_TREE, png(100, 101))
    clicked = ask(b, history).calls[0]["args"]
    assert live_brain.needs_confirmation(clicked["title"], clicked["code"], label=b._labels.of(clicked["code"]))


def test_a_tick_box_that_only_what_changed_shows_is_a_tick_box():
    b = _two_mails()
    asyncio.run(b._keep_tree(1, "Tree: diff\n+\t9 check box Agree"))
    assert asyncio.run(b._box_of(act(1, "click", app=1, element=9, title="Tick Agree"))) == (1, 9)


def test_a_button_that_only_a_part_not_read_had_does_not_mark_a_step_as_one_that_may_submit():
    b = brain([])
    b._sizes[1] = (100, 100)
    tree = _shop(["\t900 button Confirm"]).replace("\t7 button Confirm", "\t7 text Paid")
    b._labels.saw(tree)
    point = {"app": 1, "at": [500, 500], "title": "Confirm"}
    for read in (tree, NO_TREE):
        asyncio.run(b._keep_tree(1, read))
        assert asyncio.run(b._click_args(1, point)) == point


SHEET = 'Window 2: "Sheet", App: "Shop"\nTree: full\n0 window Sheet\n\t7 button Close\n\t14 text Total 1235'
KEY_SENT = "Action [dispatched]: #1 Window 2 / key. Sent."
TAB = {"app": 1, "key": "Tab", "title": "Go on"}


@pytest.fixture(params=["darwin", "win32"])
def kept_driver(request, monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", request.param)


def _first_task(*replies):
    b = brain([[act(1, "look", app=1, window=2)], *replies])
    b._numbers[1] = {1, 2}
    history = [SYSTEM, {"role": "user", "content": "Open the sheet"}]
    history += result(ask(b, history).calls[0]["id"], SHEET, png(100, 100))
    return b, history


def _second_task(*replies, parts=None, outdated=()):
    b, history = _first_task([act(2, "finish", answer="Done")], [act(3, "apps")], *replies)
    ask(b, history)
    b.run_over()
    b._parts[1], b._outdated = parts, set(outdated)
    history = [SYSTEM, {"role": "user", "content": "What is the total?"}]
    return b, history + result(ask(b, history).calls[0]["id"], "app=1 'Shop' (running) \u00b7 2 windows 'New' 'Sheet'")


def test_a_new_task_looks_at_the_app_s_window_of_now_not_at_the_one_chosen_in_the_task_before(kept_driver):
    b, history = _second_task([act(4, "look", app=1)])
    assert "window=" not in ask(b, history).calls[0]["args"]["code"]


def test_nothing_that_was_read_in_the_task_before_is_left_in_a_new_one(kept_driver):
    b, _ = _second_task(parts=2, outdated=[1])
    assert not any((b._trees, b._newest, b._trees_given, b._newest_given, b._parts, b._outdated, b._sizes, b._looks, b._chosen, b._shown_app))


def test_a_connection_lost_in_a_new_task_brings_back_nothing_of_the_task_before(kept_driver):
    b, _ = _first_task(ConnectionClosedOK("1000"), [act(4, "apps")])
    b.run_over()
    b._unrun, b._hints, b._remarks = {"c2": "Old words"}, {"c3": "Old words"}, {png(100, 100): "Old words"}
    b._start, b._told_before, history = True, {live_brain.OFF}, [SYSTEM, {"role": "user", "content": "What is the total?"}]
    for said, picture in (("app=1 'Shop' (running) \u00b7 1 window 'Sheet'", None), (SHEET, png(100, 100))):
        history += result(ask(b, history).calls[0]["id"], said, picture)
    assert ask(b, history).calls[0]["id"] == "c4" and len(FakeWire.opened) == 3 and "Old words" not in str(sent(-1)) and not b._told_before


def test_in_a_new_task_a_point_needs_a_picture_of_that_task_and_is_no_number_of_the_task_before(kept_driver):
    b, history = _second_task([act(4, "click", app=1, at=[500, 500], title="Close")], [act(5, "apps")])
    assert ask(b, history).calls[0]["id"] == "c5" and live_brain.NO_PICTURE in str(every_sent())


def test_a_key_in_a_new_task_is_followed_by_a_read_with_no_window_s_number_of_the_task_before(kept_driver):
    b, history = _second_task([act(4, "key", **TAB)])
    code = ask(b, history).calls[0]["args"]["code"]
    assert "press_key" in code and "window=" not in code


@pytest.mark.parametrize("acts", [False, True])
def test_a_number_is_not_held_against_what_the_task_before_listed(kept_driver, acts):
    b, history = _second_task(*[[act(4, "key", **TAB)]] * acts, *[[act(n, "finish", answer="The total is 1234")] for n in range(5, 9)])
    if acts:
        history += result(ask(b, history).calls[0]["id"], KEY_SENT, png(100, 101))
    assert ask(b, history).text == "The total is 1234" and "The app is right and your answer is not" not in str(every_sent())


def test_an_answer_with_no_step_is_not_held_against_the_last_result_of_the_task_before(kept_driver):
    b, history = _first_task([act(2, "finish", answer="Done")], *[[act(n, "finish", answer="The total is 1234")] for n in range(3, 7)])
    ask(b, history)
    b.run_over()
    assert ask(b, [SYSTEM, {"role": "user", "content": "What is the total?"}]).text == "The total is 1234"
    assert "The app is right and your answer is not" not in str(every_sent())


def test_a_new_connection_is_not_given_what_the_task_before_listed(kept_driver):
    b, history = _second_task([act(4, "key", **TAB)], [act(5, "apps")])
    history += result(ask(b, history).calls[0]["id"], KEY_SENT, png(100, 101))
    b._clean = False
    ask(b, history)
    assert len(FakeWire.opened) == 3 and "Total 1235" not in str(sent(-1))


def test_a_new_task_after_one_that_could_not_connect_again_starts_clean_too(kept_driver):
    b, history = _first_task([act(2, "key", **TAB)])
    history += result(ask(b, history).calls[0]["id"], KEY_SENT)
    b._clean, wires = False, b._wire_factory

    class Refuses(FakeWire):
        async def text(self, words):
            raise TimeoutError
    b._wire_factory = lambda: Refuses([])
    with pytest.raises(Exception):
        ask(b, history)
    b.run_over()
    b._wire_factory = lambda: FakeWire([[act(3, "look", app=1)]])
    assert "window=" not in ask(b, [SYSTEM, {"role": "user", "content": "What is the total?"}]).calls[0]["args"]["code"]
    assert not b._trees and not b._sizes


@pytest.mark.parametrize("shown, title", [
    ("Tree: deferred (18000 elements).", "Confirm (may submit)"), ("Tree: unavailable", "Confirm (may submit)"), ("Tree: full\n0 window Sheet", "Confirm"),
    (f"{RENUMBERED_SAID}\nTree: deferred (18000 elements).", "Confirm"), (f"{RENUMBERED_SAID}\nTree: unavailable", "Confirm")])
def test_a_button_that_the_task_before_listed_is_still_asked_about_until_the_window_is_listed_again(kept_driver, monkeypatch, shown, title):
    monkeypatch.setitem(globals(), "SHEET", SHEET.replace("button Close", "button Confirm"))
    b, history = _second_task([act(4, "look", app=1)], [act(5, "apps")], [act(6, "apps")])
    history += result(ask(b, history).calls[0]["id"], f'Window 2: "Sheet", App: "Shop"\n{shown}', png(100, 101))
    ask(b, history)
    b._sizes[1] = (100, 100)
    b._outdated.update([1] * ("deferred" in shown))
    args = asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Confirm"}))
    assert args["title"] == title and args.get("element") is None


def test_a_new_task_after_a_stop_in_a_group_starts_as_any_other(kept_driver):
    b, history = _first_task([act(n, "click", app=1, title=f"Press {n}", element=n) for n in range(1, 7)], [act(8, "apps")])
    b._start = True
    ask(b, history)
    assert b._queue
    b._failed["key"] = 1
    b.run_over()
    assert ask(b, [SYSTEM, {"role": "user", "content": "What is the total?"}]).calls[0]["args"]["title"] == "List the running apps"
    assert not b._failed


def test_a_scroll_of_the_task_before_does_not_hold_up_the_end_of_a_new_one(kept_driver):
    b, history = _first_task([act(2, "scroll", app=1, title="Go down", direction="down")], [act(3, "look", app=2)], [act(4, "finish", answer="Done")])
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 2 / scroll. Sent.", png(100, 101))
    assert b._scrolled_any
    b.run_over()
    history = [SYSTEM, {"role": "user", "content": "Look at the mail"}]
    history += result(ask(b, history).calls[0]["id"], 'Window 0: "Inbox", App: "Mail"\nTree: full\n0 window Inbox', png(100, 100))
    assert ask(b, history).text == "Done"


@pytest.mark.parametrize("how", ["new connection", "pause", "goes on", "change", "history cut"])
def test_within_one_task_the_window_its_picture_and_its_list_are_kept(kept_driver, how):
    b, history = _first_task([act(2, "key", **TAB)], [act(3, "apps")], [act(4, "apps")])
    history += result(ask(b, history).calls[0]["id"], INTERRUPTED if how == "pause" else KEY_SENT)
    b._clean = how != "new connection"
    if how == "goes on":
        b.run_over()
    if how in ("goes on", "change"):
        history.append({"role": "user", "content": "And now?" if how == "goes on" else live_brain.STEERING + "And now?"})
    if how == "history cut":
        history[2] = {**history[2], "content": "cut"}
    ask(b, history)
    assert b._chosen[1] == b._windows[1] == 2 and b._sizes[1] == (100, 100) and "Total 1235" in b._trees[1]
    assert "Total 1235" in str(sent(-1))
    point = {"app": 1, "at": [500, 500], "title": "Close"}
    assert asyncio.run(b._click_args(1, point))["element"] == 7 and b._look_args(1, {"app": 1})["window"] == 2


def _not_listed_shop(*replies):
    b = brain([[act(1, "look", app=1)], *replies])
    history = [SYSTEM, {"role": "user", "content": "Go on"}]
    ask(b, history)
    tree = "Tree: full\n0 window Shop\n\t7 button Confirm\n\t8 button Next"
    b._labels.saw(tree)
    asyncio.run(b._keep_tree(1, tree))
    return b, history + result("c1", NO_TREE, png(100, 100))


def test_a_click_that_may_submit_in_a_window_not_listed_waits_for_the_newest_picture():
    clicks = [act(2, "click", app=1, at=[100, 100], title="Next"), act(3, "click", app=1, at=[500, 500], title="Confirm")]
    b, history = _not_listed_shop(clicks, [act(4, "apps")])
    calls = ask(b, history).calls
    assert len(calls) == 1 and "Confirm" not in calls[0]["args"]["title"] and calls[0]["args"]["code"].count(".click(") == 1


def test_clicks_that_ask_nothing_in_a_window_not_listed_still_go_together():
    clicks = [act(2, "click", app=1, at=[100, 100], title="Next"), act(3, "click", app=1, at=[500, 500], title="Close")]
    b, history = _not_listed_shop(clicks, [act(4, "apps")])
    assert "".join(c["args"]["code"] for c in ask(b, history).calls).count(".click(") == 2


def test_a_right_click_in_a_window_not_listed_is_asked_about_as_a_right_click():
    b, history = _not_listed_shop([act(4, "apps")])
    ask(b, history)
    clicked = asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Right-click Confirm", "right": True}))
    assert clicked["title"] == "Right-click Confirm (may submit)" and clicked["right"] is True


@pytest.mark.parametrize("texts, outdated", [
    (["Tree: full\n6 button Confirm\n7 button Next", NO_TREE], True), ([NO_TREE, "Tree: full\n6 button Confirm\n7 button Next"], False)])
def test_the_last_window_of_a_result_says_whether_its_elements_are_listed(texts, outdated):
    b = brain([])
    b._sizes[1] = (100, 100)
    b._labels.saw("\n".join(texts))
    asyncio.run(b._keep_tree(1, "\n".join(texts)))
    assert [bool(b._asks({"name": "click", "args": asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Confirm"}))}))] == [True]
    point = {"app": 1, "at": [500, 500], "title": "Next"}
    assert ("element" not in asyncio.run(b._click_args(1, point))) is outdated


def test_the_picture_of_an_opened_window_too_large_to_list_can_be_pointed_in():
    b, history = _open_then([act(2, "click", app=67, title="Click there", at=[500, 500])], [act(3, "apps")],
                            said='Window 3, App: "gnome-terminal-server"\n' + NO_TREE, listing=FOUND)
    click = ask(b, history).calls[0]
    assert click["id"] == "c2" and b._sizes[67] == (100, 100) and "window=3" in click["args"]["code"]


@pytest.mark.parametrize("opened", [False, True])
@pytest.mark.parametrize("after", ["", "\nTree: unchanged", "\nTree: diff\n+\t15 button Later"])
def test_a_number_is_not_held_against_a_list_of_a_window_that_is_no_longer_shown(opened, after):
    start = act(1, "open", app_name="Terminal", title="Open Terminal") if opened else act(1, "look", app=67)
    b = brain([[start], [act(2, "key", app=67, key="Tab", title="Go on")], *[[act(n, "finish", answer="The total is 1234")] for n in range(3, 8)]])
    b._list(RUNNING if opened else FOUND)
    b._windows[67] = 0
    asyncio.run(b._keep_tree(67, "Tree: full\n0 window Sheet\n\t14 text Total 1235"))
    history = [SYSTEM, {"role": "user", "content": "What is the total?"}]
    history += result(ask(b, history).calls[0]["id"], 'Window 3, App: "gnome-terminal-server"\n' + NO_TREE, png(100, 100))
    if opened:
        history += result(ask(b, history).calls[0]["id"], FOUND)
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 3 / key. Sent." + after, png(100, 101))
    assert ask(b, history).text == "The total is 1234"
    assert "The app is right and your answer is not" not in str(sent())


def test_a_button_listed_before_its_app_opened_a_window_too_large_to_list_is_still_asked_about():
    b, history = _open_then([act(2, "click", app=67, title="Click Confirm", at=[500, 500])], [act(3, "apps")],
                            said='Window 3, App: "gnome-terminal-server"\n' + NO_TREE, listing=FOUND)
    asyncio.run(b._keep_tree(67, "Tree: full\n0 window Shop\n\t7 button Confirm"))
    b._labels.saw("Tree: full\n0 window Shop\n\t7 button Confirm")
    clicked = ask(b, history).calls[0]["args"]
    assert clicked["title"] == "Click Confirm (may submit)" and ".element(" not in clicked["code"]


def test_the_picture_of_an_opened_app_that_names_no_window_and_lists_nothing_is_not_pointed_in():
    said = 'App: "gnome-terminal-server"\n' + NO_TREE.split("Image 2.1")[0]
    b, history = _open_then([act(2, "apps")], said=said, listing=FOUND)
    ask(b, history)
    assert 67 not in b._sizes


def test_a_long_title_is_cut_before_it_is_marked():
    name = "Confirm " + "the order of the green chair " * 6
    b = brain([])
    b._sizes[1] = (100, 100)
    for tree in (f"Tree: full\n0 window Shop\n\t7 button {name.strip()}", NO_TREE):
        b._labels.saw(tree)
        asyncio.run(b._keep_tree(1, tree))
    title = asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": name.strip()}))["title"]
    assert title == name[:90] + " (may submit)"


def test_two_clicks_on_a_tick_box_are_one_when_its_window_is_no_longer_listed():
    b = brain([])
    asyncio.run(b._keep_tree(1, "Tree: full\n0 window Shop\n\t5 check box Agree"))
    clicks = [act(i, "click", app=1, element=5, title="Tick Agree") for i in (1, 2)]
    asyncio.run(b._keep_tree(1, NO_TREE))
    assert asyncio.run(b._box_of(clicks[0])) == asyncio.run(b._box_of(clicks[1])) == (1, 5)


def test_the_newest_read_is_asked_first():
    b = _two_mails()
    asyncio.run(b._keep_tree(1, "Tree: diff\n+\t9 button Close"))
    assert asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Close"}))["element"] == 9


SENT_CLICK = "Action [dispatched]: #1 Window 0 / Element 5 / click."
LINUX = """Window 0, App: "soffice"
Tree: full
0 window Deck - Impress
	1 container
		2 container
			3 button Close Document, Secondary Actions: Clicks the button [name: "click"]
			6 menu bar Selected children: 0
				7 menu (selectable) File, Selected children: 0, Secondary Actions: Clicks the menuitem [name: "click"]
					Children: total unknown; partial: child facts have not been collected
					Inspect subtree: app.element(7).read()
				8 separator (selectable)
					Children: 0/31 read; partial: "observed children partly collected; see Relation details"
				9 menu item (disabled) Undo, Minimum: 0.0, Maximum: 1.0, Small step: 0.0, Range value: 0.0
				10 menu (selectable, hidden) Recent, Selected children: 0, Secondary Actions: <unavailable>
					11 menu item (selectable) Deck
			12 toggle button (on, clickable) Bold, Value: 1.0, Secondary Actions: press
			13 text field Name, Value: "a (hidden) word"
			14 static text (read-only) Volume | 15 static text "Secondary, too"
				Description: "<html><head><style type=\\"text/css\\"> p { margin: 0 } </style></head><body><p>How loud</p></body></html>"
	16 scroll bar Minimum: 0.0, Maximum: 90.0, Value: 4.0"""


def test_a_linux_tree_keeps_what_can_be_used_and_its_numbers():
    assert live_brain.slim(LINUX).splitlines()[2:] == [
        "0 window Deck - Impress",
        "\t3 button Close Document",
        "\t6 menu bar",
        "\t\t7 menu (selectable) File",
        "\t\t9 menu item (disabled) Undo",
        "\t12 toggle button (on, clickable) Bold, Value: 1.0",
        '\t13 text field Name, Value: "a (hidden) word"',
        '\t14 static text (read-only) Volume | 15 static text "Secondary, too"',
        LINUX.splitlines()[-2].replace("\t\t", "", 1),
        "\t16 scroll bar Minimum: 0.0, Maximum: 90.0, Value: 4.0"]


def test_what_changed_in_a_linux_window_is_not_lost_among_the_notes_on_the_read():
    changed = """Tree: diff
Previous tree body lines 243–255: no longer at this position.
 						151 menu (selectable) Slide, Selected children: 0, Secondary Actions: click
Reading order: starting at display line 221.
~							Children: total unknown; partial: child facts have not been collected
+						152 button Insert, Value: 0.0, Secondary Actions: click
+						153 menu item (off, selectable, hidden) Points
Child coverage remains incomplete for elements 8, 11 (see captured details). Only captured contents were compared."""
    assert live_brain.slim(changed).splitlines() == [
        "Tree: diff", "Previous tree body lines 243–255: no longer at this position.", " \t\t\t\t\t\t151 menu (selectable) Slide, Selected children: 0",
        "+\t\t\t\t\t\t152 button Insert, Value: 0.0"]


def test_a_click_that_only_removed_something_says_so():
    changed = "Tree: diff\nPrevious tree body lines 5–9: no longer at this position.\n \t3 button Go\n\t\tChildren: total unknown; partial: later"
    assert live_brain.slim(changed).splitlines() == [
        "Tree: diff", "Previous tree body lines 5–9: no longer at this position.", " \t3 button Go"]


def test_a_change_under_a_hidden_line_of_a_difference_is_kept_and_so_is_what_hid():
    changed = """Tree: diff
~\t\t1322 button (hidden) Group tabs, Value: ""
~\t\t\t1325 menu item (selectable, hidden) Copy
 \t\t\t1330 tab (selected) Results
~\t\t\t\t1331 button Close
~\t9 static text ""
~\t4 text field Name, Value: ""
+\t7 button (hidden) Later"""
    assert live_brain.slim(changed).splitlines()[1:] == [
        '~\t\t1322 button (hidden) Group tabs, Value: ""', "~\t\t\t1325 menu item (selectable, hidden) Copy", " \t\t\t1330 tab (selected) Results", "~\t\t\t\t1331 button Close",
        '~\t9 static text ""', '~\t4 text field Name, Value: ""']


def test_each_element_of_a_line_is_judged_on_its_own():
    tree = "\n".join(("Tree: full", "0 window Draw", "\t8 separator | 9 button Save", "\t5 button Open | 6 menu item (selectable, hidden) Recent",
                      "\t\t7 text field Size", "\t10 button (hidden) Old | 11 button New", '\t13 static text Name | 14 text field City, Value: ""',
                      '\t15 button "a | b"'))
    assert live_brain.slim(tree).splitlines()[2:] == [
        "\t8 separator | 9 button Save", "\t5 button Open", "\t\t7 text field Size", "\t11 button New", '\t13 static text Name | 14 text field City, Value: ""',
        '\t15 button "a | b"']


def test_an_unnamed_element_that_can_be_pressed_keeps_its_number():
    tree = "Tree: full\n0 window Draw\n\t12 container, Secondary Actions: click\n\t13 container, Secondary Actions: showContextMenu"
    assert live_brain.slim(tree).splitlines()[2:] == ["\t12 container"]


FULL_LIST = 'Window 0: "Doc", App: "Writer"\nImage: Window 0\nTree: full\n0 window Doc\n\t1 menu File\n'
CLOSED_MENU = "\t\t2 menu item (hidden) Save\n\t\t3 menu item (hidden) Confirm\n"
BUTTONS = "\t4 button Save\n\t5 button Confirm"
ITS_CHANGE = 'Window 0: "Doc", App: "Writer"\nImage: Window 0\nTree: diff\n 0 window Doc\n~\t6 text Saved'
TIP = 'Window 2: "Hint", App: "Writer"\nImage: Window 2\nTree: diff\n 9 window Hint\n~\t10 text Tip'
MIXED = [ITS_CHANGE + "\n" + FULL_LIST + CLOSED_MENU + BUTTONS, TIP + "\n" + FULL_LIST + CLOSED_MENU + BUTTONS,
         FULL_LIST + CLOSED_MENU + BUTTONS + "\n" + ITS_CHANGE]


@pytest.mark.parametrize("said", MIXED)
def test_a_whole_list_beside_a_list_of_changes_is_shortened_as_a_whole_list(said):
    change = TIP if said.startswith("Window 2") else ITS_CHANGE
    parts = [live_brain._slimmed(part) for part in (change, FULL_LIST + BUTTONS)]
    assert live_brain._slimmed(said) == "\n".join(parts if said.startswith(change) else parts[::-1])


@pytest.mark.parametrize("said", MIXED)
@pytest.mark.parametrize("call, number", [(act(2, "press", app=1, names=["Save"]), 4), (act(2, "click", app=1, title="Click Confirm", at=[500, 500]), 5)])
def test_a_button_is_found_in_a_whole_list_beside_a_list_of_changes(said, call, number):
    b = brain([[act(1, "look", app=1)], [call]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    code = ask(b, history + result("c1", said, png(100, 100))).calls[0]["args"]["code"]
    assert f"app.element({number}).click()" in code and b._windows[1] == 0
    b._labels.saw(said)
    assert bool(gate.needs_confirmation("Go on", code, label=b._labels.of(code))) is (number == 5)


def _slimmed(*lines):
    return live_brain.slim("\n".join(("Tree: full", "0 window Draw", *lines))).splitlines()[2:]


@pytest.mark.parametrize("refs, kept", [("2-4", [2, 3, 4]), ("2\u20133", [2, 3]), ("2, 4", [2, 4])])
def test_an_unnamed_element_keeps_its_number_when_an_action_is_written_once_for_several(refs, kept):
    shared = f"\t\tSecondary Actions [elements {refs}]: click"
    assert _slimmed("\t1 button Go", shared, "\t\t2 container", "\t\t3 container", "\t\t4 container") == [
        "\t1 button Go", shared, *(f"\t\t{number} container" for number in kept)]


def test_an_unnamed_element_is_left_out_when_what_is_shared_does_not_use_it():
    for shared in ("\tSecondary Actions [elements 2-3]: showContextMenu", "\tChildren [elements 2-3]: 7"):
        assert _slimmed(shared, "\t2 container", "\t3 container", "\t4 button Go") == [shared, "\t4 button Go"]


@pytest.mark.parametrize("below", [['\t\tDescription: "Deletes the account"'], ["\t\tValue:", "\t\t| line one", "\t\t| line two"],
                                   ["\t\t| line one"], ["\t\tSecondary Actions: click"]])
def test_an_unnamed_element_keeps_its_number_when_its_text_stands_below_it(below):
    for element in ("\t2 container", "\t2 static text"):
        assert _slimmed("\t1 button Save", element, *below, "\t3 button Next") == ["\t1 button Save", element, *below, "\t3 button Next"]


@pytest.mark.parametrize("line, kept", [
    ("\t\tChildren: 4, 5", True), ("\t\tOmitted: captured content", True), ("\t\tSelected children: 1", True),
    ("\t\tSecondary Actions: 按下", True), ("\t\tVisual records: Pay", False), ('\tDocument text: "Hello"', False)])
def test_what_stands_below_an_unnamed_element_is_not_given_to_its_parent(line, kept):
    assert _slimmed("\t2 container", line, "\t3 button Go") == [*(["\t2 container"] if kept else []), line if kept else line.replace("\t\t", "\t"),
                                                                "\t3 button Go"]


def test_an_unnamed_element_is_left_out_when_another_element_or_a_heading_stands_below_it():
    assert _slimmed("\t2 container", "\t\tField: 3 static text Name", "\t4 container", "\t\tElements [button]:", "\t\t\t5 Save") == [
        "\tField: 3 static text Name", "\tElements [button]:", "\t\t5 Save"]


@pytest.mark.parametrize("role", ["container", "filler", "panel", "section", "unknown", "separator", "separator (selectable)", "separator (disabled)"])
def test_an_unnamed_element_of_each_kind_is_left_out(role):
    assert _slimmed(f"\t2 {role}", "\t\t3 button Go") == ["\t3 button Go"]


def test_a_note_on_the_read_of_one_element_is_left_out():
    assert _slimmed("\t3 button Go", "\t\tElement 3: Children: 0/3 read; partial: later", "\t\tElement 3: Inspect subtree: app.element(3).read()") == [
        "\t3 button Go"]


def test_a_line_without_a_number_ends_what_was_under_an_element_left_out():
    assert _slimmed("\t1 container", "\t\t2 button A", "\tRegion [left]: Side", "\t\t4 button B") == [
        "\t2 button A", "\tRegion [left]: Side", "\t\t4 button B"]


@pytest.mark.parametrize("kind", ["link", "menu button", "document", "switch", "text area", "row header", "list item", "[x] check box",
                                  "[ ] checkbox", "( ) radio button", "(*) radio button", "popup button", "scrollbar", "menu bar item"])
def test_a_hidden_element_of_any_kind_is_left_out_and_no_click_goes_to_it(kind):
    tree = f"Tree: full\n0 window Draw\n\t5 {kind} (hidden) Help\n\t\t6 button Child\n\t7 static text Help | 8 button Go"
    assert live_brain.slim(tree).splitlines()[2:] == ["\t7 static text Help | 8 button Go"]
    b = brain([])
    asyncio.run(b._keep_tree(1, tree))
    assert asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Help"})).get("element") != 5


@pytest.mark.parametrize("line", ["5 separator (clickable)", "5 separator (selected)", "5 section (focusable)", "5 link Home | 3 panel",
                                  "5 static text Chapter 3 | 8 section", "Toolbar: 5 container", "5 menu button (clickable, hidden) Settings",
                                  "5 slider Minimum: 0.0, Maximum: 1.0, Small step: 0.1", "5 button Minimum: 0.0, Maximum: 1.0, Small step: 0.1"])
def test_what_may_be_used_or_named_is_not_taken_for_an_empty_element(line):
    assert _slimmed("\t" + line, "\t9 button Go") == ["\t" + line, "\t9 button Go"]


def test_how_much_of_a_list_was_read_stays():
    said = "\t\tChildren: 3/10 read; partial: 7 more"
    assert _slimmed("\t5 list Files", said) == ["\t5 list Files", said]


UNREAD = "Children: 0/31 read; partial: later"


@pytest.mark.parametrize("role", ["list", "list box", "table", "tree", "tree table", "outline", "grid", "browser", "list (focusable)", "(*) list", "[x] table"])
def test_a_named_list_whose_rows_were_not_read_does_not_look_empty(role):
    assert _slimmed(f"\t5 {role} Messages", "\t\t" + UNREAD, "\t6 button Go") == [
        f"\t5 {role} Messages", "\t\tChildren: 0/31 read", "\t6 button Go"]


@pytest.mark.parametrize("line", ["5 list", "5 list (focusable)", "5 list item Mail", "5 tree item Mail", "5 menu File", "5 button List"])
def test_rows_not_read_are_said_only_of_a_named_list(line):
    assert _slimmed("\t" + line, "\t\t" + UNREAD, "\t6 button Go") == ["\t" + line, "\t6 button Go"]


def test_an_empty_list_and_a_note_on_another_element_say_nothing_of_rows():
    assert _slimmed("\t5 list Messages", "\t\t" + UNREAD.replace("31", "0"), "\t\tElement 6: " + UNREAD) == ["\t5 list Messages"]
    assert _slimmed("\t5 list Messages", "\t\tElement 5: " + UNREAD) == ["\t5 list Messages", "\t\tElement 5: Children: 0/31 read"]


def test_rows_not_read_of_a_list_beside_another_element_are_said_too():
    line = "\t4 button Go | 5 list Messages"
    assert _slimmed(line, "\t\tElement 5: " + UNREAD) == [line, "\t\tElement 5: Children: 0/31 read"]
    assert _slimmed(line, "\t\tElement 4: " + UNREAD) == [line]


def test_many_notes_below_one_long_line_take_no_time():
    line = "\t" + " | ".join(f"{n} list Row {n}" for n in range(3000))
    started = time.monotonic()
    shown = live_brain._without_notes([line, *(f"\t\tElement {n}: {UNREAD}" for n in range(3000))])
    assert len(shown) == 3001 and time.monotonic() - started < 2


def test_rows_not_read_of_the_element_below_a_list_are_not_the_list_s():
    assert _slimmed("\t5 list Messages", "\t6 button Go", "\t\t" + UNREAD) == ["\t5 list Messages", "\t6 button Go"]
    kept = ["\t5 list Messages", "\t\tChildren: 0/31 read", "\t6 button Go"]
    assert _slimmed("\t5 list Messages", "\t\t" + UNREAD, "\t6 button Go", "\t\t" + UNREAD) == kept


def test_a_list_that_changed_says_too_that_its_rows_were_not_read():
    said = live_brain.slim("Tree: diff\n+\t5 list Messages\n+\t\t" + UNREAD)
    assert said.splitlines() == ["Tree: diff", "+\t5 list Messages", "+\t\tChildren: 0/31 read"]
    said = live_brain.slim("Tree: diff\n+\t5 list (hidden) Messages\n+\t\t" + UNREAD)
    assert said.splitlines() == ["Tree: diff"]


def test_an_action_of_an_element_written_on_another_ones_line_is_kept():
    assert _slimmed("\t1 link Read more, Secondary Actions: jump, Secondary Actions [element 7]: click") == [
        "\t1 link Read more, Secondary Actions [element 7]: click"]


def test_many_lines_of_quotes_and_shared_facts_take_no_time():
    started = time.monotonic()
    shown = live_brain.slim("Tree: full\n" + "\tSecondary Actions [elements 1-300000]: click\n" * 100 + "\t7 container\n"
                            + '\t2 text field "' + '\\" | 3 ' * 50_000)
    assert "7 container" not in shown
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("text", [" " * 300_000, "  3 x" * 50_000, " | 3 x" * 50_000, "x | " + " " * 300_000 + "y", "(, " * 50_000, " [" * 100_000, " ; " * 100_000])
def test_a_long_line_of_marks_that_part_elements_takes_no_time(text):
    started = time.monotonic()
    live_brain.slim("Tree: full\n\t2 text " + text)
    assert time.monotonic() - started < 5


def test_a_name_that_repeats_the_words_for_actions_takes_no_time():
    started = time.monotonic()
    live_brain.slim('Tree: full\n\t2 container "' + "Secondary Actions: a, " * 20_000 + '"\n\t3 container ' + "Secondary Actions: a, " * 20_000)
    assert time.monotonic() - started < 5


ACTIONS = ', Secondary Actions: Clicks it [name: "click"], showContextMenu'


@pytest.mark.parametrize("line, shown", [
    (f"10 | 11 Ada | 12  13 link Edit{ACTIONS}  14 link Delete{ACTIONS}", "10 | 11 Ada | 12  13 link Edit  14 link Delete"),
    ("5 LibreOffice, Secondary Actions: expand or contract  6 cell Calc  7 button Reset", "5 LibreOffice  6 cell Calc  7 button Reset"),
    (f"8 row Bob{ACTIONS} > 9 cell Rush{ACTIONS} > 10 button Pay", "8 row Bob > 9 cell Rush > 10 button Pay"),
    (f"4 | 8 (3) | 9 > 7 text Rush{ACTIONS} ; 10 button Pay | 11 Now", "4 | 8 (3) | 9 > 7 text Rush ; 10 button Pay | 11 Now"),
    (f"3 / 4 | 8 Bob | 9 | 7 text Rush{ACTIONS}; 10 button Pay", "3 / 4 | 8 Bob | 9 | 7 text Rush; 10 button Pay"),
    (f"9 container Bob (clickable) [10 button Pay{ACTIONS}]", "9 container Bob (clickable) [10 button Pay]"),
    ("9 button Bob, Secondary Actions: click [10 button Pay]", "9 button Bob [10 button Pay]"),
    ("8 separator  9 button Pay", "8 separator  9 button Pay"), ("8 container > 9 button Pay", "8 container > 9 button Pay"),
    ("8 menu item (selectable, hidden) Old  9 button Pay", "8 menu item (selectable, hidden) Old  9 button Pay"),
    ("8 separator |   10 button Pay", "8 separator | 10 button Pay"), ("8 menu item (selectable, hidden) Old |  10 button Pay", "10 button Pay"),
    ("4 | 8 section | 9 separator.css", "4 | 8 section | 9 separator.css"),
    ("9 button Bob, Secondary Actions: click, Value: 5", "9 button Bob, Value: 5"),
    ("26 button: Secondary Actions: click", "26 button: Secondary Actions: click")])
def test_no_element_is_lost_with_what_is_left_out_of_another_one_on_its_line(line, shown):
    assert _slimmed("\t1 button Go", "\t" + line) == ["\t1 button Go", "\t" + shown]


def test_the_choices_of_a_closed_list_are_kept():
    assert _slimmed("\t4 button Go | 5 combo box (collapsed) Security, Secondary Actions: open", "\t\t6 menu (clickable, hidden) None", "\t\t\t7 menu item (selected) None",
                    "\t\t\t8 menu item (selectable) TLS", "\t\t\t9 menu item (selectable, hidden) Old", "\t10 menu (hidden) Recent",
                    "\t\t11 menu item (selectable) Deck") == [
        "\t4 button Go | 5 combo box (collapsed) Security", "\t\t\t7 menu item (selected) None", "\t\t\t8 menu item (selectable) TLS"]


def test_a_list_of_changes_is_known_by_its_marks_when_its_heading_was_cut_off():
    assert live_brain.slim("~\t478 static text (hidden) Old\n~\t\t498 button Attributes").splitlines() == [
        "~\t478 static text (hidden) Old", "~\t\t498 button Attributes"]


def test_a_line_whose_elements_are_all_hidden_is_left_out():
    assert _slimmed("\t5 menu (hidden) Recent [6 menu item (hidden) Deck]", "\t7 button Go") == ["\t7 button Go"]


@pytest.mark.parametrize("heading", ["Outline:", "Outline [tree]:", "Records:", "Visual records:", "Visual records: text | Actions"])
def test_a_row_named_like_a_kind_of_element_is_kept_on_the_level_of_its_heading_too(heading):
    rows = ["\t\t3 container", "\t\t4 separator.css", "\t\t5 section", "\t\t6 main.css"]
    assert _slimmed("\t1 container Side", "\t\t" + heading, *("\t" + row for row in rows), "\t\t7 container", "\t2 container") == [
        "\t1 container Side", "\t\t" + heading, *("\t" + row for row in rows), "\t\t7 container"]


def test_an_unnamed_element_keeps_its_number_when_its_text_is_written_for_it_and_its_row():
    shared = "\tDescription [element 5; same visual row 9]: Total price"
    assert _slimmed(shared, "\t5 container", "\t6 container", "\t7 button Go") == [shared, "\t5 container", "\t7 button Go"]


def test_a_hidden_row_or_tab_is_still_listed():
    tree = "Tree: full\n0 window Draw\n\t2 row (selectable, hidden) Ada\n\t3 menu item (selectable, hidden) Copy"
    assert live_brain.slim(tree).splitlines()[2:] == ["\t2 row (selectable, hidden) Ada"]


@pytest.mark.parametrize("actions", ["按下", '按下 [name: "AXPress"]', '"AXPress"', "Clicks the panel", 'Click ancestor [name: "click ancestor"], Go',
                                     "doDefault, showContextMenu", "Press", "Invoke", "open", "select", "check",
                                     "activate", "toggle", "switch", "jump", "edit", "expand", '"click", "showContextMenu"'])
def test_an_unnamed_element_with_any_action_that_uses_it_keeps_its_number(actions):
    tree = f"Tree: full\n0 window Draw\n\t12 container, Secondary Actions: {actions}"
    assert live_brain.slim(tree).splitlines()[2:] == ["\t12 container"]


@pytest.mark.parametrize("actions", ["<unavailable>", "clickAncestor, showContextMenu", '"showContextMenu"', '"clickAncestor", "showContextMenu"', 'Click ancestor [name: "click ancestor"]',
                                     'Sets the focus [name: "SetFocus"]', '按页向下滚动 [name: "AXScrollDownByPage"], 显示菜单 [name: "AXShowMenu"]'])
def test_an_unnamed_element_whose_actions_do_nothing_of_its_own_is_left_out(actions):
    assert _slimmed(f"\t12 container, Secondary Actions: {actions}", "\t13 button Go") == ["\t13 button Go"]


@pytest.mark.parametrize("line", ["5 container (focused)", "5 section (disabled)", "5 panel (clickable)", "5 list", "5 slider Volume, Minimum: 0.0, "
                                  "Maximum: 1.0, Small step: 0.0, Range value: 0.0", "5 separator.css", '5 text field Name, Value: ""',
                                  "5 button Pen, Value: 0.0"])
def test_a_state_a_name_or_a_value_keeps_an_element_as_it_is(line):
    assert _slimmed("\t" + line, "\t6 button Go") == ["\t" + line, "\t6 button Go"]


@pytest.mark.parametrize("line", ["5 table cell total (hidden)", "5 text field Filter, Value: Sheet2 (hidden)", "5 page tab Data (hidden)",
                                  "5 notes (hidden)", "5 list item x (hidden)"])
def test_a_name_or_a_value_that_ends_like_a_hidden_element_is_no_state(line):
    assert _slimmed("\t" + line, "\t\t6 text field Sum") == ["\t" + line, "\t\t6 text field Sum"]


def test_a_long_tree_is_given_in_parts_that_together_have_every_element_left():
    names = [f"\t{n} button Item {n}, Secondary Actions: press" if n % 3 else f"\t{n} button (hidden) Old {n}" for n in range(1, 1500)]
    tree = "Tree: full\n0 window Shop\n" + "\n".join(names)
    first = live_brain.slim(tree)
    parts = int(re.search(r"part 1 of (\d+)", first)[1])
    shown = [int(n) for part in range(1, parts + 1) for n in re.findall(r"(?m)^\t(\d+) button Item \d+$", live_brain.slim(tree, part))]
    assert parts > 1 and shown == [n for n in range(1, 1500) if n % 3]


def test_a_point_is_not_moved_to_an_element_that_was_left_out_of_the_tree():
    tree = "Window 0: \"Shop\"\nTree: full\n0 window Shop\n\t5 button (hidden) Save\n\t6 button Open"
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Save", at=[500, 500])], [act(3, "click", app=1, title="Click Open", at=[500, 500])]])
    history = [SYSTEM, {"role": "user", "content": "Save it"}]
    ask(b, history)
    history += result("c1", tree, png(100, 50))
    assert "element(5)" not in ask(b, history).calls[0]["args"]["code"]


def test_a_number_shown_for_its_action_is_in_the_stored_tree_of_a_reopened_connection_too():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Go", element=5)],
               [act(3, "finish", answer="Done")]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    ask(b, history)
    history += result("c1", "Window 0\nTree: full\n0 window Shop\n\t5 container, Secondary Actions: press\n\t6 button Stop", png(100, 50))
    ask(b, history)
    b._context = 10 ** 9
    history += result("c2", SENT_CLICK, png(100, 51))
    history += result(ask(b, history).calls[0]["id"], "ComputerUseError: read: failed.")
    ask(b, history)
    stored = next(said[1] for i in range(len(FakeWire.opened)) for said in sent(i) if said[0] == "text" and said[1].startswith("The tree of app"))
    assert "\t5 container\n\t6 button Stop" in stored


@pytest.mark.parametrize("line", [
    "\t\t| <html><head><title>Old name</title></head>", "\t\t| <html>",
    '\t\tDocument text: "<html><b>1 < 2 and 3 > 2</b></html>"',
    '\t6 text field Notes, Value: "Selected children: 0, Secondary Actions: click here"',
    '\t6 text field Notes, Value: "apples, | 2 pears"', '\t6 text field Notes, Value: "| 1 | 3 separator | 4 |"',
    '\t6 text field Notes, Value: "a \\" | 3 separator | 4 b"', "\t6 list item notes (hidden).txt",
    '\t6 text field Notes, Value: "a \\"quoted\\" Selected children: 0, b"'])
def test_what_the_user_wrote_is_shown_as_it_is(line):
    assert live_brain.slim(f"Tree: full\n0 window Editor\n\t5 text field Source\n{line}").splitlines()[-1] == line


def test_elements_listed_by_number_and_name_alone_are_all_kept():
    tree = "Tree: full\n0 window Draw\n\tElements [button]:\n\t\t6 unknown\n\t\t7 separator color\n\t8 separator\n\t9 button Go"
    assert live_brain.slim(tree).splitlines()[2:] == ["\tElements [button]:", "\t\t6 unknown", "\t\t7 separator color", "\t9 button Go"]


@pytest.mark.parametrize("mark", ["", "~", "+"])
def test_the_cells_of_a_grid_are_kept_whatever_their_names(mark):
    rows = ["Elements 6, 8–10, 12 [static text]", "6 web01 | 8 unknown | 9 section", "10 separator.png | 12 panel"]
    shown = [mark + "\t\t" + row for row in rows]
    assert _slimmed("\t3 button Go", *shown) == ["\t3 button Go", *shown]


def test_the_cells_of_a_grid_are_kept_in_a_list_of_changes_that_leaves_its_heading_out():
    changes = ["Tree: diff", "~\t4 web02 | 5 separator.png | 6 section", "~\t7 g | 8 h | 9 web01", "+\t10 unknown | 11 section | 12 panel",
               "~\t13 separator.css"]
    assert live_brain.slim("\n".join(changes)).splitlines() == changes


def test_a_list_of_changes_keeps_what_changed_and_leaves_out_only_new_elements_that_are_hidden():
    changes = ["Tree: diff", "+\t4 container", "+\t\t5 button Go", "+\t\t6 button (hidden) Old", "+\t\t\t7 link More", "+\t13 section",
               "~\t8 menu item (selectable, hidden) Copy", "~\t9 list Files, Selected children: 0"]
    assert live_brain.slim("\n".join(changes)).splitlines() == [*changes[:3], *changes[4:]]


def test_a_cell_whose_name_ends_like_a_hidden_element_is_kept():
    grid = ["\tElements 4–6 [static text]", "\t4 x (hidden) | 5 row (hidden) | 6 section"]
    assert _slimmed("\t3 button Go", *grid) == ["\t3 button Go", *grid]


def test_an_unnamed_element_beside_a_grid_is_still_left_out():
    assert _slimmed("\tElements 6, 8 [static text]", "\t6 web01 | 8 unknown", "\t9 unknown", "\t11 button Go") == [
        "\tElements 6, 8 [static text]", "\t6 web01 | 8 unknown", "\t11 button Go"]


def test_items_under_a_heading_with_their_role_are_kept_whatever_their_names():
    assert _slimmed("\tItems [list item]:", "\t\t6 unknown", "\t\t7 separator color", "\t8 separator", "\t9 button Go") == [
        "\tItems [list item]:", "\t\t6 unknown", "\t\t7 separator color", "\t9 button Go"]


@pytest.mark.parametrize("line, shown", [
    ('button Save, Secondary Actions: "Press, then release" [name: "click"]', "button Save"),
    ('menu File, Secondary Actions: "click" ("Clicks the menuitem"), "open" ("Opens it"… see details)', "menu File"),
    ('button Save, Secondary Actions: "Press, then release"', "button Save"),
    ('link News, Secondary Actions: "doDefault", "showContextMenu" [138 container Value: 5, Secondary Actions: "doDefault", "showContextMenu"]',
     "link News [138 container Value: 5]"),
    ('button Save, Secondary Actions: Hold, "Press > release" [name: "press"], Value: 5', "button Save, Value: 5"),
    ('button Save, Secondary Actions: "Say \\"a, b\\"", expand  7 link "Read, more"', 'button Save  7 link "Read, more"'),
    ('button Save, Secondary Actions: "Press, hold" (unavailable)', "button Save"),
    ('button Save, Secondary Actions: "Press, then release" | 7 link Go', "button Save | 7 link Go")])
def test_an_action_whose_label_is_in_quotes_is_left_out_whole(line, shown):
    assert _slimmed("\t6 " + line) == ["\t6 " + shown]


def test_a_hidden_element_marked_as_the_focus_is_left_out_with_what_it_holds():
    tree = "Tree: full\n0 window Draw\n\t5 (*) button (hidden) Ghost\n\t\t6 button Child\n\t7 button Real"
    assert live_brain.slim(tree).splitlines()[2:] == ["\t7 button Real"]


@pytest.mark.parametrize("line, shown", [
    ("6 text field Notes, Value: see Secondary Actions: open it", None), ("6 text field Notes, Value: total Selected children: 0", None),
    ("6 text field Notes, Value: Selected children: 0", None), ("6 text field Notes, Value: 3, Secondary Actions: press, Selected children: 0", "6 text field Notes, Value: 3"),
    ("6 check box Agree, Secondary Actions: showContextMenu, uncheck", "6 check box Agree"),
    ("6 button Go, Value: \ufffc, Secondary Actions: showContextMenu, press [7 container]", "6 button Go [7 container]")])
def test_what_a_field_holds_is_not_taken_for_the_drivers_words(line, shown):
    assert _slimmed("\t" + line) == ["\t" + (shown or line)]


def test_rows_of_an_outer_list_stay_after_a_list_inside_it():
    rows = ["\tOutline:", "\t3 docs", "\t\tElements [link]:", "\t\t\t4 x", "\t5 section", "\t6 main"]
    assert _slimmed(*rows) == rows


def test_many_lists_of_rows_take_no_time():
    started = time.perf_counter()
    live_brain._slimmed("Tree: full\n" + "\tOutline:\n\t5 section\n" * 20_000)
    assert time.perf_counter() - started < 2


def test_the_actions_of_the_next_element_on_a_line_are_left_out_after_a_value():
    assert _slimmed("\t6 cell Value: 3 | 7 button Go, Secondary Actions: press") == ["\t6 cell Value: 3 | 7 button Go"]


def test_a_hidden_separator_of_a_menu_is_left_out():
    assert _slimmed("\t5 button Open", "\t6 separator (selectable, hidden)") == ["\t5 button Open"]


def test_a_row_of_a_grid_stays_when_all_its_cells_are_named_like_kinds():
    rows = ["\tElements 8–11 [static text]", "\t8 web01 | 10 main.css", "\t9 section"]
    assert _slimmed(*rows) == rows


@pytest.mark.parametrize("line", ["5 button (" + "hidden, " * 8000, "5 button (" + "hidden, " * 8000 + "x)y", "5 button Go, Secondary Actions: a [name: \"" + "\\" * 8001])
def test_a_long_line_that_never_ends_as_it_began_takes_no_time(line):
    started = time.perf_counter()
    live_brain._slimmed("Tree: full\n0 window Draw\n\t" + line)
    assert time.perf_counter() - started < 1


def test_the_line_about_a_closed_window_stays_in_every_kind_of_result():
    for tree in (WHOLE, WHOLE.replace("full", "diff"), 'Window 0: "Page", App: "Editor"\n' + NO_TREE):
        assert CLOSED in live_brain.slim(f"{DONE_IN_2}\n{CLOSED}\n{tree}")
        assert live_brain.closed_after(f"{DONE_IN_2}\n{CLOSED}\n{tree}") and live_brain._shown_window(f"{DONE_IN_2}\n{CLOSED}\n{tree}") != 2


LAUNCHED = ('App: "GNU Image Manipulation Program".\nCurrent window: unknown\nTree: not expanded; no unique observation window was selected.\n'
            'Launch: The direct application process was launched.')
SLOW = RUNNING + "\napp=67 'GNU Image Manipulation Program' (running) \u00b7 1 window 'GIMP'"
TWO = [{"do": "type", "title": "Write it", "text": "ls"}, {"do": "click", "title": "Press it", "element": 5}, {"do": "click",
    "title": "Press it again", "element": 5}]


@pytest.mark.parametrize("call", [act(2, "wait", app=67, seconds=1), act(2, "type", app=67, title="Write it", text="ls"), act(2, "steps", app=67, actions=TWO)])
def test_an_app_whose_window_was_not_there_when_it_opened_is_read_without_a_window_s_number(call):
    b, history = _open_then([call], said=LAUNCHED, listing=SLOW)
    code = ask(b, history).calls[0]["args"]["code"]
    assert "computer.app(67)" in code and code.endswith(live_brain.LOOK) and "window=" not in code
    assert live_brain.NO_WINDOW_YET in "".join(x[-1] for x in sent() if x[0] == "text")


@pytest.mark.parametrize("actions", [TWO[1:], [{"do": "key", "title": "Press it", "key": "space"}, {"do": "key", "title": "Again", "key": "space"}]])
@pytest.mark.parametrize("grouped", [False, True])
def test_in_an_app_that_was_not_seen_yet_a_reply_ends_after_its_first_action(actions, grouped):
    reply = ([act(2, "steps", app=67, actions=actions)] if grouped else
             [act(2 + i, a["do"], app=67, **{k: v for k, v in a.items() if k != "do"}) for i, a in enumerate(actions)])
    b, history = _open_then(reply, [act(9, "look", app=67)], said=LAUNCHED, listing=SLOW)
    first = ask(b, history).calls[0]
    assert first["args"]["code"].count("app.element(5).click()" if "element" in actions[0] else "app.press_key(") + first["args"]["code"].count("app.key(") == 1
    history += result(first["id"],
        "Action [dispatched]: #1 Window 3 / key.\nWindow 3: \"Discard?\", App: \"GIMP\"\nTree: full\n9 button Discard", png(100,
        100))
    assert ask(b, history).calls[0]["id"] == "c9"


@pytest.mark.parametrize("said, asked", [(LAUNCHED, True), ('App: "Calculator"\nTree: full\n0 window Calculator', False),
    ("Not run: the user said no.", False)])
def test_in_a_task_that_shares_one_app_a_look_is_asked_for_too_when_its_window_is_not_there(said, asked):
    b = brain([[act(1, "open", app_name="Calculator", title="Open it")], [act(2, "wait", app=1, seconds=1)]])
    b._unlisted = True
    history = [SYSTEM, {"role": "user", "content": "Add 5 and 6"}]
    history += result(ask(b, history).calls[0]["id"], said)
    ask(b, history)
    assert (live_brain.NO_WINDOW_YET in str(sent())) is asked


def test_a_window_that_is_known_stays_known_when_the_app_is_opened_again_and_shows_none():
    b = brain([[act(1, "look", app=1)], [act(2, "open", app_name="Calculator", title="Open it")], [act(3, "wait", app=1, seconds=1)]])
    b._unlisted, b._shared = True, ["Calculator"]
    history = [SYSTEM, {"role": "user", "content": "Add 5 and 6"}]
    history += result(ask(b, history).calls[0]["id"], 'Window 3: "Calculator", App: "Calculator"\nTree: full\n0 window Calculator')
    history += result(ask(b, history).calls[0]["id"], LAUNCHED)
    assert "window=3" in ask(b, history).calls[0]["args"]["code"] and live_brain.NO_WINDOW_YET not in str(sent())


def test_a_point_in_a_picture_that_came_without_a_window_s_number_is_in_the_first_window():
    b, history = _open_then([act(2, "wait", app=67, seconds=1)], [act(3, "click", app=67, title="Click there", at=[500, 500])], said=LAUNCHED, listing=SLOW)
    history += result(ask(b, history).calls[0]["id"], "Tree: unchanged", png(100, 100))
    assert "app.point((50, 50), window=0)" in ask(b, history).calls[0]["args"]["code"]


def test_an_app_that_was_opened_with_its_window_needs_no_look_first():
    b, history = _open_then([act(2, "apps")])
    ask(b, history)
    told = "".join(x[-1] for x in sent() if x[0] == "text")
    assert NAMED in told and live_brain.NO_WINDOW_YET not in told


def test_the_window_is_named_again_once_a_read_has_shown_it():
    b, history = _open_then([act(2, "wait", app=67, seconds=1)], [act(3, "type", app=67, title="Write it", text="ls")], said=LAUNCHED, listing=SLOW)
    history += result(ask(b, history).calls[0]["id"], 'Window 3: "GIMP", App: "GIMP"\nImage: Window 3\nTree: full\n997 window GIMP', png(100, 100))
    assert "window=3" in ask(b, history).calls[0]["args"]["code"]


def test_a_read_that_names_no_window_is_a_look_at_the_app():
    assert live_brain._read(None) == live_brain.LOOK
    assert _run_read(None) == _run_read(None, full=True) == [{"view": "both", "full": True}]


@pytest.mark.parametrize("title", ["勾选 Verified", "点击 Verified 复选框", "勾选“Verified”复选框", "Check the Verified checkbox"])
def test_point_by_named_checkbox_prefers_its_number(title):
    tree = "Window 0\nTree: full\n3 [ ] checkbox Verified | 4 button Save"
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title=title, at=[59, 613])]])
    history = [SYSTEM, {"role": "user", "content": "勾选 Verified"}]
    ask(b, history)
    code = ask(b, history + result("c1", tree, png(524, 310))).calls[0]["args"]["code"]
    assert "element(3)" in code and "point(" not in code


def test_named_checkbox_does_not_guess_a_duplicate_or_partial_name():
    args = {"at": [59, 613], "title": "勾选 Verified"}
    for tree in ["3 [ ] checkbox Verified | 4 [ ] checkbox Verified", "3 [ ] checkbox Verified by mail"]:
        assert live_brain._as_titled(args, tree) == args


@pytest.mark.parametrize("update", [False, True])
def test_three_point_misses_survive_a_fresh_look_at_the_same_picture(update: bool) -> None:
    pic = png(524, 310)
    click = lambda i: act(i, "click", app=1, title="Click here", at=[59, 613])
    extra = [[act(7, "click", app=1, title="Tock", element=5)]] if update else []
    last = 7 + 2 * len(extra)
    b = brain([[act(1, "look", app=1)], [click(2)], [click(3)], [act(4, "look", app=1)],
               [click(5)], [act(6, "look", app=1)], *extra, [click(last)], [act(last + 1, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Check Verified"}]
    for i in range(1, last):
        call = unanswered(b, history, pic).calls[0]["id"]
        if i == 8:
            assert call.startswith("osk_look")
            history += result(call, "Tree: unchanged", pic)
        else:
            assert call == f"c{i}"
            text = DONE + "\nTree: diff\n~\t5 button Tocked" if i == 7 else DONE
            history += result(call, text, pic)
    assert unanswered(b, history, pic).calls[0]["id"] == f"c{last + 1}"


@pytest.mark.parametrize("platform,element,press", [("darwin", 3, True), ("darwin", 4, False), ("win32", 3, False)])
def test_mac_checkbox_uses_accessibility_action_and_rereads(monkeypatch, platform, element, press):
    import sys

    tree = "Window 0\nTree: full\n3 [ ] checkbox Verified | 4 button Save"
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click", element=element)]])
    history = [SYSTEM, {"role": "user", "content": "Check the box and save"}]
    ask(b, history)
    monkeypatch.setattr(sys, "platform", platform)
    code = ask(b, history + result("c1", tree, png(524, 310))).calls[0]["args"]["code"]
    if press:
        assert 'element(3).perform_action("AXPress")' in code and 'app.read(view="both", window=0, full=True)' in code
        assert live_brain.HAS_CLOSED.format(window=0) in code
    else:
        assert f"element({element}).click()" in code


def test_a_right_click_on_a_mac_checkbox_does_not_tick_it(monkeypatch):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Open its menu", element=3, right=True)]])
    history = [SYSTEM, {"role": "user", "content": "Open the menu of the box"}]
    ask(b, history)
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    code = ask(b, history + result("c1", "Window 0\nTree: full\n3 [ ] checkbox Verified", png(524, 310))).calls[0]["args"]["code"]
    assert 'element(3).click(ClickOption(button="right"))' in code and "perform_action" not in code


@pytest.mark.parametrize("newest, pressed", [([], True),
                                             (["Window 0\nTree: diff\n~9 [x] checkbox Verified"], True), (["Window 0\nTree: diff\n~8 button Save"], True),
                                             (["Window 0\nTree: diff\n~5 text Total | 9 of 10 done\n~9 [x] checkbox Verified"], True),
                                             (["Window 0\nTree: diff\n~5 text Total | 9 of 10 done\n~8 button Save | 9 [x] checkbox Verified"], True)])
def test_a_mac_checkbox_is_pressed_also_when_a_read_was_too_large_to_list(monkeypatch, newest, pressed):
    reads = ["Window 0\nTree: full\n9 [ ] checkbox Verified", "Window 0\nTree: deferred (900 elements).", *newest]
    b = brain([*([act(n, "look", app=1)] for n in range(len(reads))), [act(9, "click", app=1, title="Click", element=9)]])
    history = [SYSTEM, {"role": "user", "content": "Check the box"}]
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    for n, read in enumerate(reads):
        history += result(ask(b, history).calls[0]["id"], read, png(524, 310 + n))
    code = ask(b, history).calls[0]["args"]["code"]
    assert ('element(9).perform_action("AXPress")' in code) is pressed and ("element(9).click()" in code) is not pressed


THEN = {"do": "click", "element": 9, "title": "Next"}
READ_FAILED = "ComputerUseError: read [window]: the application did not answer\nEffect: none"


def _ends_after(said, *group, answer="Done", more=()):
    b = brain([[act(1, "look", app=1)], [steps(2, 1, *group)], *more, *[[act(n, "finish", answer=answer)] for n in range(3, 9)]])
    history = [SYSTEM, {"role": "user", "content": "Set it"}]
    history += result(ask(b, history).calls[0]["id"], DIALOG, png(9, 9))
    for text in said:
        history += result(ask(b, history).calls[0]["id"], text)
    assert ask(b, history).text == answer
    return [s[2] for s in every_sent() if s[0] == "output" and s[2] in (live_brain.STOPPED_EARLY, live_brain.OFF, live_brain.REFUSED_LAST)]


@pytest.mark.parametrize("said, group, back", [
    (f"{DONE_IN_2}\n{ENDED}", (OK, THEN), True),
    (f"{DONE_IN_2}\n{ENDED_TOO}", (NAME, OK, THEN), True),
    (f"{DONE_IN_2}\n{NOT_LISTED}", (NAME, OK, THEN), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{DONE_IN_2}\n{ENDED}", (NAME, OK, THEN), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{DONE_IN_2}\n{NOT_ITS}", (NAME, OK, THEN), True),
    (f"{DONE_IN_2}\nComputerUseError: click [Element 9]: element 9 is gone\nEffect: none", (OK, THEN), True),
    (f"{DONE_IN_2}\n{ENDED}", (OK, OK), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\nComputerUseError: pressKey [Window 2]: the key was not sent\nEffect: none", (OK, {**NAME, "enter": True}), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{DONE_IN_2}\n{READ_FAILED}", (OK, {**NAME, "enter": True}), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{CLOSED}\n{WHOLE}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{CLOSED}\n{ENDED}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{READ_FAILED}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\nComputerUseError: inspect [native request]: target process exited or changed", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\nComputerUseError: the observed application lifetime expired\nEffect: none", (OK, THEN), False),
    (f"{DONE_IN_2}\n{ENDED}", (OK,), False),
    (f"{DONE_IN_2}\nComputerUseError: click [Element 9]: element 9 is gone\nEffect: none", (OK,), False),
    ("Stopped after 15 s: a computer_use call may not run longer.", (OK, THEN), True),
    ("Stopped after 15 s: a computer_use call may not run longer.", (OK, OK), True),
    ("Stopped after 15 s: a computer_use call may not run longer.", (OK,), False),
    ("Stopped: the user paused the task while this call ran.", (OK, THEN), True),
    (INTERRUPTED, (OK, OK), True),
    (INTERRUPTED, (OK, THEN), True),
    ("Not run: the user said no.", (OK, OK), False),
    ("Not run: the user said no.", (OK, THEN), False)])
def test_a_task_does_not_end_at_once_after_a_group_that_stopped_before_its_end(said, group, back):
    assert _ends_after([said], *group) == [live_brain.STOPPED_EARLY] * back


@pytest.mark.parametrize("last", [act(3, "look", app=1), act(3, "wait", app=1, seconds=1)])
def test_a_failed_read_at_the_end_of_a_group_does_not_make_its_actions_undone(last):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, element=7, title="Click OK"), last],
               *[[act(n, "finish", answer="Done")] for n in range(4, 9)]])
    history = [SYSTEM, {"role": "user", "content": "Set it"}]
    history += result(ask(b, history).calls[0]["id"], DIALOG, png(9, 9))
    history += result(ask(b, history).calls[0]["id"], f"{DONE_IN_2}\n{READ_FAILED}")
    assert ask(b, history).text == "Done" and live_brain.STOPPED_EARLY not in str(every_sent())


def _line(element, method):
    return f"Action [dispatched]: #1 Window 2 / Element {element} / {method}. Sent."


def _filled(element, text="a[1]", **more):
    return {"do": "type", "element": element, "text": text, "title": "Fill it", "replace": True, **more}


TYPED_IN, PASTED_IN = ("replace",), ("key", "paste")
NOT_FOUND_9 = "ComputerUseError: click [Element 9]: element 9 is gone\nEffect: none"


@pytest.mark.parametrize("fields", [
    [PASTED_IN], [PASTED_IN] * 2, [PASTED_IN] * 3, [TYPED_IN, PASTED_IN], [PASTED_IN, TYPED_IN], [PASTED_IN, TYPED_IN, PASTED_IN], [TYPED_IN] * 3])
@pytest.mark.parametrize("missing", [2, 1, 0])
def test_a_field_whose_text_was_selected_and_pasted_over_counts_as_one_step(on_linux, fields, missing):
    group = [_filled(20 + n) for n in range(len(fields))] + [OK, THEN][:4 - len(fields)]
    said = [_line(20 + n, method) for n, methods in enumerate(fields) for method in methods]
    said += [_line(step["element"], "click") for step in group[len(fields):]]
    said = said[:len(said) - missing] + [NOT_FOUND_9 if missing else READ_FAILED]
    assert _ends_after(["\n".join(said)], *group) == [live_brain.STOPPED_EARLY] * bool(missing)


@pytest.mark.parametrize("said, group, back", [
    ([_line(4, "replace"), _line(4, "paste"), READ_FAILED], (_filled(4, "Ann"), {**_filled(4), "replace": False}), False),
    ([_line(4, "key"), _line(4, "paste"), _line(4, "paste"), READ_FAILED], (_filled(4), {**_filled(4), "replace": False}), False),
    ([_line(4, "replace"), _line(5, "paste"), READ_FAILED], (_filled(4, "Ann"), {**_filled(5), "replace": False}), False),
    ([_line(7, "click"), _line(4, "key"), _line(4, "paste"), "ComputerUseError: key [Element 4]: not sent\nEffect: none"], (OK, _filled(4, enter=True)), True),
    ([_line(7, "click"), _line(4, "key"), _line(4, "paste"), _line(4, "key"), READ_FAILED], (OK, _filled(4, enter=True)), False),
    ([_line(7, "click"), _line(4, "key"), "ComputerUseError: paste [Window 2 / Element 4]: refused\nEffect: none"], (OK, _filled(4)), True),
    ([_line(7, "click"), _line(8, "key"), "ComputerUseError: the app went away\nEffect: none"], (OK, _filled(8, "a\nb")), True),
    ([_line(4, "key"), _line(4, "paste"), "ComputerUseError: the app went away\nEffect: none"], (_filled(4), _filled(4, "Ann")), True),
    ([_line(4, "key"), _line(4, "paste"), "ComputerUseError: paste [Window 2 / Element 4]: element is gone\nEffect: none"],
     (_filled(4), {**_filled(4), "replace": False}), True)])
def test_what_was_put_into_a_field_is_counted_by_the_drivers_own_lines(on_linux, said, group, back):
    assert _ends_after(["\n".join(said)], *group) == [live_brain.STOPPED_EARLY] * back


def _done_after_typing(said, looks, **typed):
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, title="Write it", element=4, **typed)], *[[act(3, "look", app=1)]] * looks,
               *[[act(n, "finish", answer="Done")] for n in range(4, 9)]])
    history = [SYSTEM, {"role": "user", "content": "Write it"}]
    for text in (DIALOG, said, *[DIALOG] * looks):
        history += result(ask(b, history).calls[0]["id"], text, png(9, 9))
    assert ask(b, history).text == "Done"
    return live_brain.STOPPED_EARLY in str(every_sent())


@pytest.mark.parametrize("looks", [0, 1])
@pytest.mark.parametrize("typed, said, unlooked, looked", [
    ({"text": "Анна", "enter": True}, NOT_TAKEN, True, True), ({"text": "Анна"}, NOT_TAKEN, True, False),
    ({"text": "Анна"}, "Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.", False, False),
    ({"text": "Анна", "enter": True}, "Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.\nAction [dispatched]: #2 Window 0 / Element 4 / key. Sent.", False, False)])
def test_text_that_may_not_be_in_and_an_enter_not_pressed_are_not_taken_for_done(on_linux, looks, typed, said, unlooked, looked):
    assert _done_after_typing(said, looks, **typed) is (looked if looks else unlooked)


PASTED = "Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent."
NO_ENTER = "ComputerUseError: pressKey [Window 0]: the key was not sent\nEffect: none"
LEFT_EMPTY = f"{_line(4, 'replace')}\nComputerUseError: paste [Window 0 / Element 4]: the paste was not started.\nEffect: none"
CUT_TYPING = "ComputerUseError: typeText [Window 0 / Element 4]: the typing stopped\nEffect: possible"


@pytest.mark.parametrize("looks", [0, 1])
@pytest.mark.parametrize("typed, said, unlooked, looked", [
    ({"text": "Bob", "enter": True}, f"{_line(4, 'typeText')}\n{NO_ENTER}", True, True), ({"text": "Анна", "enter": True}, f"{PASTED}\n{NO_ENTER}", True, True),
    ({"text": "Анна", "replace": True}, LEFT_EMPTY, True, True), ({"text": "Bob"}, CUT_TYPING, True, False),
    ({"text": "Bob", "enter": True}, f"{_line(4, 'typeText')}\nComputerUseError: working window lifetime ended\nEffect: none", True, True), ({"text": "Bob"}, f"{_line(4, 'typeText')}\n{READ_FAILED}", False, False)])
def test_a_text_that_was_put_in_only_in_part_is_not_taken_for_done(on_linux, looks, typed, said, unlooked, looked):
    assert _done_after_typing(said, looks, **typed) is (looked if looks else unlooked)


@pytest.mark.parametrize("name, app, said, seen", [
    ("look", 1, WHOLE, True), ("wait", 1, WHOLE, True), ("look", 2, WHOLE, False), ("apps", 1, WHOLE, False), ("look", 1, READ_FAILED, False),
    ("look", 1, "Not run: the user said no.", False), ("wait", 1, "Stopped after 15 s.", False)])
def test_only_a_look_at_the_same_app_that_went_through_shows_the_text(name, app, said, seen):
    b = brain([])
    b._names, b._args = {"c1": "type", "c2": name}, {"c1": {"app": 1, "text": "Анна", "element": 4}}
    b._acting = {"c1": 1, "c2": app}
    b._rest = result("c1", NOT_TAKEN) + result("c2", said)
    assert b._last_stopped_early() is not seen


@pytest.mark.parametrize("kept", [False, True])
def test_a_look_that_the_model_was_not_given_does_not_show_it_the_text(kept):
    b = brain([])
    b._names, b._args = {"c1": "type", "c2": "look"}, {"c1": {"app": 1, "text": "Анна", "element": 4}}
    b._rest, b._kept_ids = result("c1", NOT_TAKEN) + result("c2", WHOLE), {"c2"} if kept else set()
    assert b._last_stopped_early() is kept


@pytest.mark.parametrize("text, enter, back", [("one\ntwo", True, True), ("one\ntwo", False, False), ("one", True, False)])
def test_an_enter_that_a_mac_leaves_for_later_is_not_taken_for_done(monkeypatch, text, enter, back):
    monkeypatch.setattr(live_brain.sys, "platform", "darwin")
    assert _done_after_typing("Action [dispatched]: #1 Window 0 / Element 4 / paste. Sent.", 1, text=text, enter=enter) is back


@pytest.mark.parametrize("platform, line", [("linux", "\n"), ("darwin", "\r\n"), ("win32", "\r\n")])
def test_a_line_end_of_windows_becomes_one_a_linux_terminal_takes(monkeypatch, platform, line):
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    code = live_brain.translate("type", {"app": 1, "title": "Write it", "text": "one\r\ntwo"}, None)["code"]
    assert f"app.paste({live_brain._quote('one' + line + 'two')})" in code


def test_a_group_that_did_nothing_or_an_honest_answer_is_sent_back_only_once():
    assert _ends_after([ENDED], OK, THEN) == [live_brain.REFUSED_LAST]
    assert _ends_after([f"{DONE_IN_2}\n{ENDED}"], OK, THEN, answer="I could not press Next.") == [live_brain.STOPPED_EARLY]


def test_an_action_after_the_group_that_stopped_lets_the_task_end():
    after = [f"{DONE_IN_2}\n{ENDED}", f"{DONE_IN_2}\n{WHOLE}"]
    assert _ends_after(after, OK, THEN, more=[[act(20, "click", app=1, element=9, title="Next")]]) == []


def _drops_after(b, history, said, pic):
    class Gone(FakeWire):
        async def reply(self, timeout):
            raise TimeoutError
    b._wire.__class__ = Gone
    return ask(b, history + result("c1", said, pic) if said else history).calls[0]


def test_a_connection_that_drops_again_later_is_looked_after_again():
    b = brain([[act(1, "look", app=1)], [act(2, "look", app=1)], [act(3, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    look = _drops_after(b, history, "w", png(10, 10))
    history += result("c1", "w", png(10, 10)) + result(look["id"], "Window 1\nTree: full\n9 button New", png(10, 11))
    history += result(ask(b, history).calls[0]["id"], "w", png(10, 12))
    again = _drops_after(b, history, None, None)
    assert again["name"] == "computer_use" and again["id"] != look["id"] and len(FakeWire.opened) == 2


def test_after_a_stop_one_failed_connection_does_not_end_the_follow_up():
    b = brain([[act(1, "key", **TAB)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    look = _drops_after(b, history, KEY_SENT, png(10, 10))
    b.run_over()

    class FailsOnce(FakeWire):
        async def reply(self, timeout):
            if len(FakeWire.opened) == 2:
                raise TimeoutError
            return await super().reply(timeout)
    b._wire_factory = lambda: FailsOnce([[act(2, "apps")]])
    history += [*result("c1", KEY_SENT, png(10, 10)), *result(look["id"], "Not run: the task was stopped."),
                {"role": "user", "content": live_brain.STEERING + "And now?"}]
    assert ask(b, history).calls[0]["id"] == "c2" and len(FakeWire.opened) == 3


MAIN = 'Window 0: "note.txt", App: "gedit" (window scope); computer.app(1).read(window=0).\nImage: Window 0\nTree: full\n0 window note.txt\n\t3 button {name}\n\t4 button Open'
QUESTION = ('Window 1: "", App: "gedit" (window scope); computer.app(1).read(window=1).\nWindow relation: modal, parent=0\n'
            'Window 0: "note.txt" (outside read scope); window=0\nImage: Window 1\nTree: unavailable\nAX: unavailable; Image: collected.')


def _in_the_question(*replies, name="Save", first=None, then=QUESTION):
    b = gemini([[act(1, "look", app=1)], [act(2, "look", app=1, window=1)], *replies])
    b._numbers[1] = {0, 1}
    history = [SYSTEM, {"role": "user", "content": "Close the note"}]
    for said in (first or MAIN.format(name=name), then):
        history += result(ask(b, history).calls[0]["id"], said, png(100, 100))
    return b, history


def test_a_point_in_a_question_is_not_made_a_button_of_the_window_behind_it():
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save", at=[750, 680])])
    code = ask(b, history).calls[0]["args"]["code"]
    assert "at=app.point((74, 67), window=1)" in code and ".element(" not in code


CHANGED = ('App: "Shop"\nImage: windows 1, 0\nTree: diff\nWindow 1: "Question" (current, modal, parent=0); window=1\n'
           '{asked}Window 0: "Shop" (main); window=0\nBlocked by: 1\n{behind}')


def test_a_point_in_a_question_is_judged_as_the_button_that_the_last_changes_added_behind_it():
    then = CHANGED.format(asked="AX: unavailable; Image: collected.\n", behind="+\t33 button Save")
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save", at=[750, 680])], name="Cancel", then=then)
    b.by_number = (given := []).append
    assert ".element(" not in ask(b, history).calls[0]["args"]["code"]
    assert ["app.element(33).click()" in code for code in given[-1].values()] == [True]


def test_a_click_in_a_question_is_still_asked_about_for_the_button_behind_it_that_its_title_names():
    then = CHANGED.format(asked="+\t31 button Go next\n", behind="")
    b, history = _in_the_question([act(3, "click", app=1, title="Click Go next step", at=[750, 680])], name="Go next step (+$30)", then=then)
    clicked = ask(b, history).calls[0]["args"]
    assert "app.element(31).click(" in clicked["code"] and clicked["title"].endswith("(may submit)")


@pytest.mark.parametrize("kind, target", [("current, parent=0", "app.click(at=app.point("), ("parent=0", "app.element(3).click(")])
def test_a_point_is_not_made_a_button_behind_a_front_window_with_no_list_that_blocks_nothing(kind, target):
    then = CHANGED.format(asked="AX: unavailable; Image: collected.\n", behind="").replace("current, modal, parent=0", kind).replace("Blocked by: 1\n", "")
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save", at=[750, 680])], then=then)
    assert target in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("name, asks", [("Confirm", True), ("Next", False)])
def test_a_click_by_point_is_still_asked_about_when_the_button_of_its_name_behind_would_be(name, asks):
    b, history = _in_the_question([act(3, "click", app=1, title=name, at=[750, 680])], name=name)
    args = ask(b, history).calls[0]["args"]
    assert ".element(" not in args["code"] and args["title"].endswith("(may submit)") is asks


def test_a_name_alone_is_looked_for_in_every_window_that_was_read():
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save")])
    assert "app.element(3).click(" in ask(b, history).calls[0]["args"]["code"]


def test_a_name_alone_is_not_asked_about_for_what_an_older_list_had():
    b, history = _in_the_question([act(3, "apps")], name="Go next (+$30)", then='Window 0: "note.txt", App: "gedit"\nImage: Window 0\nTree: diff\n+\t12 button Go next')
    ask(b, history)
    assert asyncio.run(b._click_args(1, {"app": 1, "title": "Click Go next"})) == {"app": 1, "title": "Click Go next", "element": 12}


@pytest.mark.parametrize("forget", [lambda b: b._forget_windows(), lambda b: b._forget_renumbered([RENUMBERED_SAID])])
def test_a_point_in_a_window_that_is_not_known_is_matched_with_every_list(forget):
    b, history = _in_the_question([act(3, "apps")])
    ask(b, history)
    forget(b)
    asyncio.run(b._keep_tree(1, MAIN.format(name="Save")))
    assert asyncio.run(b._click_args(1, {"app": 1, "title": "Choose Save", "at": [750, 680]}))["element"] == 3


@pytest.mark.parametrize("line, opens", [
    ('Window 1: ""; window=1', True), ('Window 1, App: "x"; window=1', True), ("Window 1", True), ('Window 1: "" (not expanded)', False),
    ('Window 1: "" (modal, parent=0, not expanded); window=1', False), ('Window 1: "" (outside read scope); window=1', False), ('Menu for window=1: ""', False), ("Window 1 bounds (0, 0)", False)])
def test_which_lines_open_the_part_of_a_window(line, opens):
    tree = f"Window 0\n3 button Save\n{line}\n31 button Cancel"
    assert live_brain._lines_of_windows(tree, [1]).splitlines() == ([line, "31 button Cancel"] if opens else [])


AFTER_KEY = ('Action [dispatched]: #1 Window 0 / key. Key sequence sent; read to verify its effect.\nApp: "gedit".\nCurrent window: unknown\n'
             'Window 1: "" (modal, parent=0, not expanded); window=1\nTree: diff\nApp: "gedit".\nScope: Window 0 and confirmed descendants\n'
             'Image: windows 0, 1\nTree: diff\nWindow 1: "" (current, modal, parent=0); window=1\nAX: {state}; Image: collected.\n{rows}'
             'Window 0: "*note.txt" (main); window=0\nAX: collected; Image: collected.\nBlocked by: 1\n 0 window *note.txt')


def test_in_a_picture_of_two_windows_a_name_is_not_looked_for_in_the_one_that_is_blocked():
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save", at=[750, 680])], then=AFTER_KEY.format(state="unavailable", rows=""))
    assert "at=app.point((74, 67), window=0)" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("host", [0, 1])
def test_a_menu_listed_after_a_blocked_window_keeps_its_items(host):
    then = AFTER_KEY.format(state="collected", rows="31 window Question\n") + f'\nMenu for window={host}: ""\n\t41 menu item Delete'
    b, history = _in_the_question([act(3, "click", app=1, title="Click Delete", at=[750, 680])], then=then)
    assert "app.element(41).click(" in ask(b, history).calls[0]["args"]["code"]


@pytest.mark.parametrize("flags", ["", "parent=0, "])
def test_a_window_that_a_header_only_names_does_not_take_the_rows_that_follow(flags):
    supplement = f'Window 2: "Palette" ({flags}App-level supplement); window=2'
    tree = f'Window 0: "note.txt", App: "gedit"\n{supplement}\nImage: Window 0\nTree: full\n\t17 button Rename\n{supplement}\n\t55 button Brush'
    assert "\t17 button Rename" in live_brain._lines_of_windows(tree, [0]) and "\t55 button Brush" not in live_brain._lines_of_windows(tree, [0])
    assert live_brain._lines_of_windows(tree, [2]).splitlines() == [supplement, "\t55 button Brush"]


def test_a_new_instruction_that_came_before_a_drop_is_no_part_of_the_record():
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += [*result("c1", "w", png(10, 10)), {"role": "user", "content": "[STEERING] Use blue instead"}]
    assert _drops_after(b, history, None, None)["id"] == "c2"
    words = [s[1] for s in sent(1) if s[0] == "text"]
    record = next(w for w in words if w.startswith(live_brain.EARLIER))
    assert "Use blue instead" not in record and any(w.lstrip().startswith("[STEERING]") and "Use blue instead" in w for w in words)


def test_the_header_of_a_second_read_does_not_take_its_rows_either():
    supplement = 'Window 2: "Palette" (App-level supplement); window=2'
    read = 'Window 0: "note.txt", App: "gedit"\n%s\nImage: Window 0\nTree: full\n\t%s button Rename\n%s\n\t55 button Brush'
    lines = live_brain._lines_of_windows("\n".join(read % (supplement, n, supplement) for n in (17, 18)), [0])
    assert "\t17 button Rename" in lines and "\t18 button Rename" in lines and "\t55 button Brush" not in lines


UNPICTURED = ('App: "gedit".\nTree: full\nWindow 0: "note.txt" (main); window=0\nBlocked by: 1\n0 window note.txt\n\t3 button Save\n'
              'Window 1: "Question" (current, modal, parent=0); window=1\n30 window Question\n\t31 button Save')


def test_a_number_given_with_a_point_is_matched_with_every_list():
    b, history = _in_the_question([act(3, "apps")], name="Save all")
    ask(b, history)
    assert b._in_view[1] == [1]
    assert asyncio.run(b._click_args(1, {"app": 1, "title": "Choose Save all", "element": 4, "at": [750, 680]}))["element"] == 3


@pytest.mark.parametrize("text, view", [
    ("Image: Window 0\nTree: full\n0 window A\nImage: Window 1\nTree: full\n0 window B", [1]), ("Image: windows 0, 2\nTree: full", [0, 2]),
    ("Image: windows 0, 1\nTree: full\nWindow 1: \"\"; window=1\nWindow 0: \"\"; window=0\nBlocked by: 1", [1]), ("Image: window 1016x837 px", []),
    ("Image: windows 0, 1\nTree: diff\nWindow 1: \"\"; window=1\nBlocked by: 0\nImage: windows 1\nTree: full\nWindow 1: \"\"; window=1", [1]),
    ('Image: windows 1, 0\nTree: full\nWindow 1: "" (current); window=1\nAX: collected\nWindow 0: ""; window=0', [1, 0]),
    (UNPICTURED, [1]), (UNPICTURED.replace(" (current, modal, parent=0)", " (outside read scope)"), []), ("Window 0: \"A\"\nTree: diff\n+\t3 button Go", []),
    ("App: \"A\"\nTree: diff\nWindow 0: \"A\"; window=0\nTree: full\nWindow 1: \"\"; window=1", [1]),
    ("Window 0: \"note.txt\", App: \"gedit\"\nImage: Window 0\nTree: diff\n~\t3 button Save\n" + UNPICTURED, [1])])
def test_which_windows_a_result_shows_in_its_last_picture(text, view):
    assert live_brain._windows_in_view(text) == view


def test_a_long_text_in_a_window_does_not_hold_up_finding_the_windows_in_view():
    started = time.thread_time()
    assert live_brain._windows_in_view('Tree: full\nWindow 1: "A"; window=1\n\t3 text ' + "Window 1 (current, " * 900) == [1]
    assert time.thread_time() - started < 1


def test_a_point_is_made_a_button_after_a_read_that_names_no_picture():
    b, history = _in_the_question([act(3, "click", app=1, title="Choose Save", at=[750, 680])],
                                  then=MAIN.format(name="Save").replace("Image: Window 0\n", ""))
    assert "app.element(3).click(" in ask(b, history).calls[0]["args"]["code"]


def test_a_row_under_no_window_is_found_when_two_are_in_view():
    b, _ = _in_the_question()
    asyncio.run(b._keep_tree(1, "Tree: full\n\t9 button Add\n\t10 button Equals\n\t12 button 7"))
    b._in_view[1] = [0, 1]
    assert asyncio.run(b._click_args(1, {"app": 1, "title": "Press plus", "at": [750, 680]}))["element"] == 9


@pytest.mark.parametrize("said, pictures, kept", [
    ("Window 3\nTree: unavailable", 1, True), ("Window 3\nTree: unavailable", 0, False),
    ("ComputerUseError: read [Window 3]: The window did not answer.", 1, False)])
def test_after_a_drop_a_look_with_no_list_counts_only_with_a_picture_and_no_error(said, pictures, kept):
    b = brain([[act(1, "look", app=1)], [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    look = _drops_after(b, history, "w", png(10, 10))
    history += result("c1", "w", png(10, 10)) + result(look["id"], said, *[png(10, 11)][:pictures])
    assert ask(b, history).calls[0]["id"] == "c2"
    assert (said in str(sent(1)).replace("\\n", "\n")) is kept and (b._windows.get(1) == 3) is kept
    assert [x[1] for x in sent(1) if x[0] == "picture"][-1:] == [png(10, 11) if kept else png(10, 10)]


@pytest.mark.parametrize("right", [None, True])
def test_a_stop_while_a_long_list_is_searched_for_a_click_takes_effect_at_once_and_leaves_no_click(monkeypatch, right):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Click Save", right=right), act(3, "key", app=1, key="Tab", title="Next")], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", "Window 0\nTree: full\n" + "\n".join(f"\t{n} text Row {n} of the list" for n in range(100, 3000)) + "\n\t7 button Save", png(100, 100))
    searching, stopped = threading.Event(), threading.Event()

    def slow(args, tree):
        searching.set()
        stopped.wait(10)
        return args

    async def stop():
        asked = asyncio.create_task(b.ask(history, TOOLS))
        while not searching.is_set() and not asked.done():
            await asyncio.sleep(0.001)
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked
        assert not stopped.is_set()
        stopped.set()

    with monkeypatch.context() as patched:
        patched.setattr(live_brain, "_as_titled", slow)
        asyncio.run(stop())
    b.run_over()
    history.append({"role": "user", "content": live_brain.STEERING + "And now?"})
    assert [c["id"] for c in ask(b, history).calls] == ["c4"] and not b._queue and "c2" not in b._acting


@pytest.mark.parametrize("right", [None, True])
def test_a_click_named_by_its_title_is_found_in_a_long_list_on_another_thread(monkeypatch, right):
    b = brain([])
    asyncio.run(b._keep_tree(1, "Window 0\nTree: full\n" + "\n".join(f"\t{n} text Row {n} of the list" for n in range(100, 3000)) + "\n\t7 button Save"))
    here, real = [], live_brain._as_titled
    monkeypatch.setattr(live_brain, "_as_titled", lambda args, tree: here.append(threading.current_thread() is threading.main_thread()) or real(args, tree))
    found = asyncio.run(b._click_args(1, {"app": 1, "title": "Click Save", "right": right}))
    b._newest_given[1] = b._trees[1]
    asyncio.run(b._as_listed(1, {"app": 1, "title": "Click Save"}))
    assert found["element"] == 7 and here[-2:] == [False, False]


@pytest.mark.parametrize("unread", [False, True])
def test_a_point_on_a_listed_control_is_asked_about_as_its_number_when_a_list_was_too_much_to_read(unread):
    b = brain([])
    first = "Window 0\nTree: full\n0 window Shop\n\t7 button Next"
    b._labels.saw(first)
    asyncio.run(b._keep_tree(1, first))
    if unread:
        b._labels.saw(TOO_MUCH)
    asyncio.run(b._keep_tree(1, NO_TREE))
    given = asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": "Next"}))
    assert "element" not in given and given["title"] == ("Next (may submit)" if unread else "Next")


@pytest.mark.parametrize("row", ["\t{} button Go", "\tValue [elements {}-9]: x", "\t5 button Go | {} button Stop"])
def test_a_row_of_digits_too_long_for_a_number_does_not_end_the_task(row):
    row = row.format("7" * 5000)
    assert _slimmed(row) == [row]


@pytest.mark.parametrize("line", ["Elements 1–5000 [button]", "\tValue [elements 1-9000]: x", "Elements [button]: 1–5000"])
def test_a_list_that_names_many_numbers_on_every_line_is_shortened_quickly(line):
    started = time.thread_time()
    live_brain._slimmed("Tree: full\n" + f"{line}\n" * 20_000)
    assert time.thread_time() - started < 3 and live_brain._joined([(7, 8), (1, 9), (2, 3)]) == [(1, 9)]


@pytest.mark.parametrize("line", ["Elements [button Row]: 100–5099", "Elements [button Row]: {0}001–{0}5000"])
def test_an_older_list_whose_lines_name_many_numbers_together_is_compared_quickly(line):
    rows = "\n".join(line.format(n) for n in range(1, 400))
    started = time.thread_time()
    kept = live_brain._still_in(f"Tree: full\n{rows}\n\t7 button Save\n\t8 button Next", f"Tree: full\n{rows}\n\t7 button Save\n\t8 button Close")
    assert kept == "\t7 button Save" and time.thread_time() - started < 1


@pytest.mark.parametrize("title", ["Confirm", "Close"])
def test_an_older_list_stays_and_is_asked_about_when_the_part_read_next_is_too_much_to_read(title):
    b = brain([])
    for text, part in ((f"Tree: full\n0 window Shop\n\t7 button {title}", None), (NO_TREE, None), (TOO_MUCH, 2)):
        b._labels.saw(text)
        asyncio.run(b._keep_tree(1, text, part))
    given = asyncio.run(b._click_args(1, {"app": 1, "at": [500, 500], "title": title}))
    assert given["element"] == 7 and b._asks({"name": "click", "args": given})


SHOP = 'Window 0: "Page", App: "Shop"\nImage: Window 0\nTree: {}\n{}'
RANGE, LIST = ", Minimum: 0.0, Maximum: 1.0, Small step: 0.0", "5 list Rows, Selected children: 0"
SHOWN, FOCUSED = ("full", f"\t4 button Pay{RANGE}\n\t{LIST}"), f"\t4 button (reports focus) Pay{RANGE}"


@pytest.mark.parametrize("looked, opened", [(True, None), (False, SHOWN), (True, ("diff", "~\t3 text Hello")), (True, ("unchanged", ""))])
@pytest.mark.parametrize("tree, news, waits", [
    ("diff", "~" + FOCUSED, True), ("full", f"{FOCUSED}\n\t{LIST}", True), ("diff", f"~\t{LIST}", True),
    ("diff", "+\t6 menu (hidden) More", True), ("diff", "~\t4 button Paid", False)])
def test_a_control_that_only_takes_the_focus_is_no_answer_also_right_after_its_app_was_opened(looked, opened, tree, news, waits):
    before, plain, pointed = (painted(color, 60) for color in ((0, 0, 200), (250, 250, 250), (240, 240, 240)))
    b = brain([*([[act(1, "look", app=1)]] if looked else []), *([[act(2, "open", app_name="Shop", title="Open Shop")]] if opened else []),
               [act(3, "click", app=1, title="Pay", element=4)], [act(4, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    if looked:
        history += result(ask(b, history).calls[0]["id"], SHOP.format(*SHOWN), before if opened else plain)
    if opened:
        history += result(ask(b, history).calls[0]["id"], SHOP.format(*opened), plain)
        history += result(ask(b, history).calls[0]["id"], "app=1 'Shop' (running) · 1 window 'Page'")
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1 Window 0 / Element 4 / click.\n" + SHOP.format(tree, news), pointed)
    assert ask(b, history).calls[0]["id"].startswith("osk_wait" if waits else "c4")


def test_a_click_refused_after_an_entry_of_two_steps_is_not_waited_for(on_linux):
    does = [{"do": "type", "title": "Name", "text": "Анна", "element": 6, "replace": True}, *({"do": "click", "title": "Go on", "element": n} for n in (4, 5))]
    b, history = silent_click([act(3, "apps")], click=steps(2, 1, *does))
    history[-2]["content"] = "\n".join(f"Action [dispatched]: #{n} Window 0 / Element {at}. Sent." for n, at in enumerate(("6 / key", "6 / paste", "4 / click"), 1)) \
        + "\nComputerUseError: click [Window 0 / Element 5]: element is disabled\nEffect: none"
    assert ask(b, history).calls[0]["id"] == "c3"


THREE_APPS = ("[app=0 'explorer' (running) · 3 windows 'Program Manager',\n app=1 'notepad' (running) · 1 window 'draft - Notepad',\n"
              " app=2 'editor' (running) · 2 windows 'Letter', 'Contacts']")


@pytest.mark.parametrize("front, app", [("Contacts", 2), ("draft - Notepad", 1)])
def test_the_start_looks_at_the_app_in_front_and_says_which_it_is(front, app):
    b = brain([[act(1, "click", app=app, title="Press 1", element=3)]], start=True)
    b.front_title = lambda: front
    history = [SYSTEM, {"role": "user", "content": "Save this"}]
    history += result(ask(b, history).calls[0]["id"], THREE_APPS)
    look = ask(b, history).calls[0]
    assert f"computer.app({app})" in look["args"]["code"]
    ask(b, history + result(look["id"], "Window 0\n3 button 1", png(100, 50)))
    said = next(item[1] for item in sent() if item[0] == "text" and "'editor'" in item[1])
    assert live_brain.IN_FRONT.format(app=app, title=front) in said and b.calls == 1


@pytest.mark.parametrize("front", [None, "Some dialog", "Same"])
def test_a_front_window_that_is_not_known_or_not_the_only_one_of_its_name_is_not_said(front):
    listing = THREE_APPS.replace("'Letter'", "'Same'").replace("'draft - Notepad'", "'Same'")
    b = brain([[act(1, "look", app=2)]], start=True)
    b.front_title = lambda: front
    history = [SYSTEM, {"role": "user", "content": "Save this"}]
    reply = ask(b, history + result(ask(b, history).calls[0]["id"], listing))
    assert reply.calls[0]["id"] == "c1" and "In front now" not in str(sent())


def test_a_list_the_model_asked_for_says_what_is_in_front_too():
    b = brain([[act(1, "apps")], [act(2, "look", app=2)]])
    b.front_title = lambda: "Letter"
    history = [SYSTEM, {"role": "user", "content": "Save this"}]
    ask(b, history)
    ask(b, history + result("c1", THREE_APPS))
    assert live_brain.IN_FRONT.format(app=2, title="Letter") in next(item[2] for item in sent() if item[0] == "output")


PEOPLE = """Window 0: "Mail", App: "mail"
Tree: full
1 window Mail
	2 list (focusable) Mails
		3 list item (selectable) "Jo Brandt, Lunch, 3 mails"
		4 list item (selectable) "Jo Winter, Holiday, 1 mail"
	5 button Archive"""


@pytest.mark.parametrize("words, asked", [("Archive the mail from Jo", True), ("Archive the mail from Jo Winter", False)])
def test_a_row_that_is_one_of_several_the_request_fits_is_sent_back_twice(words, asked):
    choose = [act(2, "click", app=2, title="Select Jo Winter", element=4)]
    again = [[act(n, "click", app=2, title="Select Jo Winter", element=4)] for n in (3, 4)]
    b = brain([[act(1, "look", app=2)], choose, *again, [act(5, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": words}]
    ask(b, history)
    call = ask(b, history + result("c1", PEOPLE, png(100, 50))).calls[0]
    assert "element(4).click()" in call["args"]["code"] and call["id"] == ("c4" if asked else "c2")
    assert ("Jo Brandt" in str([item for item in sent() if item[0] == "output" and "Not run" in str(item)])) is asked


DATE = """Window 0: "Trip", App: "chrome"
Tree: full
1 window Trip
	2 date picker (text-input) Leaving, Value: ""
		3 spin button (clickable, text-input) Month Leaving, Minimum: 1, Maximum: 12, Value: 0 | 4 spin button (clickable, text-input) Day Leaving, Value: 0
	5 edit (text-input) Town, Value: Rome
	6 button Save"""


def typed_after(*actions):
    b = brain([[act(1, "look", app=2)], [steps(2, 2, *actions)], [act(3, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": "I leave on the 3rd of May"}]
    ask(b, history)
    return ask(b, history + result("c1", DATE, png(100, 50))).calls[0]["args"]["code"]


def test_text_after_a_click_on_a_part_of_a_date_goes_to_that_part():
    code = typed_after({"do": "click", "title": "Month", "element": 3}, {"do": "type", "title": "May", "text": "5"},
                       {"do": "click", "title": "Day", "element": 4}, {"do": "type", "title": "3rd", "text": "3"})
    assert 'app.element(3).type_text("5")' in code and 'app.element(4).type_text("3")' in code


def test_text_after_a_click_elsewhere_or_a_key_goes_where_it_went():
    code = typed_after({"do": "click", "title": "Town", "element": 5}, {"do": "type", "title": "Add", "text": "x"})
    assert 'app.type_text("x")' in code
    code = typed_after({"do": "click", "title": "Month", "element": 3}, {"do": "key", "title": "Five", "key": "5"},
                       {"do": "type", "title": "3rd", "text": "3"})
    assert 'app.type_text("3")' in code


def test_a_click_after_text_that_named_no_field_waits_for_a_picture():
    code = typed_after({"do": "click", "title": "Date", "at": [300, 300]}, {"do": "type", "title": "Date", "text": "0503"},
                       {"do": "click", "title": "Save", "element": 6})
    assert 'app.type_text("0503")' in code and "element(6)" not in code and "app.read(" in code


def test_text_for_another_app_does_not_go_to_the_part_of_a_date_clicked_before():
    b = brain([[act(1, "look", app=2)], [act(2, "click", app=2, title="Month", element=3)], [act(3, "type", app=1, title="Hi", text="hi")]])
    history = [SYSTEM, {"role": "user", "content": "Say hi"}]
    ask(b, history)
    history += result("c1", DATE, png(100, 50))
    ask(b, history)
    call = {"id": "c2"}
    while "type_text" not in str(call) and b.calls < 4:
        history += result(call["id"], DONE + "Tree: unchanged", png(100, 50))
        call = ask(b, history).calls[0]
    assert 'app.type_text("hi")' in call["args"]["code"] and "element(3)" not in call["args"]["code"]


WINDOWS_OPEN = """[app=1 'notepad' (running) · 1 window '无标题 - 记事本',
 app=2 'msedge' (running) · 1 window 'Trains and more - Personal - Microsoft\u200b Edge',
 app=3 'keys' (running) · 1 window 'Passwords',
 app=4 'gnome-contacts' (running) · 1 window 'Ann',
 app=5 'Weixin' (running) · 1 window '微信',
 app=6 'EXCEL' (running) · 1 window 'Costs - Excel']"""


def first_after(words, listing):
    b = brain([[act(1, "look", app=2)]], start=True)
    b.front_title = lambda: "Passwords"
    history = [SYSTEM, {"role": "user", "content": words}]
    return ask(b, history + result(ask(b, history).calls[0]["id"], listing)).calls[0]


@pytest.mark.parametrize("words", ["Open the news in Edge", "Put this in notepad", "Look it up in my contacts", "在记事本里写你好",
                                   "给小王发微信", "Excelで5を入力", "在Excel里写 5", "Use Microsoft Edge"])
def test_the_start_reads_no_window_in_front_when_the_request_names_another_app(words):
    assert first_after(words, WINDOWS_OPEN)["id"] == "c1"


@pytest.mark.parametrize("words", ["Add a login for the shop", "Microsoft sent me a new password, save it", "写一个新密码"])
def test_the_start_reads_the_window_in_front_when_no_other_app_is_named(words):
    assert "computer.app(3)" in first_after(words, WINDOWS_OPEN)["args"]["code"]


@pytest.mark.parametrize("action", [act(2, "click", app=1, title="Open", element=3),
                                    steps(2, 1, {"do": "click", "title": "Open", "element": 3}, {"do": "click", "title": "Again", "element": 4})])
@pytest.mark.parametrize("said", ["", "[STEERING] And then close it"])
def test_what_is_in_front_after_the_agent_acted_is_not_said_to_be_the_persons_window(said, action):
    b = brain([[act(1, "look", app=1)], [action], [act(3, "apps")], [act(4, "look", app=2)]])
    b.front_title = lambda: "Letter"
    history = [SYSTEM, {"role": "user", "content": "Save this"}]
    ask(b, history)
    history += result("c1", "Window 0\n3 button Open\n4 button Again", png(100, 50))
    call = ask(b, history).calls[0]
    while b.calls < 3:  # until the model asks for the list of apps
        history += result(call["id"], DONE + "Tree: unchanged", png(100, 50))
        history += [{"role": "user", "content": said}] if said and b.calls == 2 and not b._queue else []
        call = ask(b, history).calls[0]
    assert call["id"] == "c3"
    ask(b, history + result("c3", THREE_APPS))
    assert b.calls == 4 and "app=2" in str(sent()) and "In front now" not in str(sent())


@pytest.mark.parametrize("title", ["John's notes", 'The "new" one', "It's \"new\"", "C:\\work"])
def test_a_title_in_any_form_that_the_list_writes_is_found(title):
    b = brain([])
    b.front_title = lambda: title
    assert b._in_front(f"[app=1 'a' (running) · 1 window 'A',\n app=2 'b' (running) · 2 windows 'B', {title!r}]") == (2, title)


BROWSER = """Window 0: "Shop", App: "chrome"
Tree: full
1 window Shop
	2 button (reported disabled) Back, Click: deferred
	3 button (reported disabled) Click: deferred
		4 alert (reported disabled) Click: deferred
	5 region
		6 text (read-only) ""
		7 heading (read-only, heading level 3) Blue mug
			8 text (read-only)
		9 text (read-only) 8.50
		10 button
	11 button (reported disabled) Place order, Click: deferred
	12 check box (reported disabled) Click: deferred"""


def test_what_has_no_name_and_cannot_be_used_is_left_out_of_a_windows_tree():
    shown = live_brain.slim(BROWSER)
    assert [n for n in range(1, 13) if re.search(rf"^\t*{n} ", shown, re.M)] == [1, 2, 7, 9, 10, 11]


def test_a_long_toolbar_without_names_does_not_push_the_page_into_a_second_part():
    bar = "\n".join(f"\t{n} button (reported disabled) Click: deferred\n\t\t{n + 1} alert (reported disabled) Click: deferred" for n in range(100, 400, 2))
    assert "Accept" in live_brain.slim(BROWSER + "\n" + bar + "\n\t500 button Accept")


def of_windows(*shown):
    """What the agent hands back after an action that left several windows open: each window's picture, by its number."""
    words = "\n".join(f"{k}. Image 2.{k}\nImage: window {w}x{h} px\nWindow reference: {n}" for k, (n, w, h) in enumerate(shown, 1))
    images = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + png(w, h)}} for _, w, h in shown]
    return {"role": "user", "content": [{"type": "text", "text": "Images loaded by tool results:\n" + words}, *images]}


def test_a_point_belongs_to_the_window_of_the_picture_it_was_aimed_at():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, title="Open", element=3)], [act(3, "click", app=1, title="Kitchen", at=[500, 500])],
               [act(4, "click", app=1, title="Sort", at=[500, 500])], [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Show the kitchen things"}]
    ask(b, history)
    history += result("c1", 'Window 0: "Shop"\nTree: full\n1 window Shop\n\t3 combo box Category', png(1001, 801))
    ask(b, history)
    history += [*result("c2", 'Action [dispatched]: #1\nTree: diff\nWindow 0: "Shop" (main, current); window=0\nWindow 2: "" (parent=0); window=2'),
                of_windows((0, 1001, 801), (2, 301, 201))]
    call = ask(b, history).calls[0]
    assert call["id"] == "c3" and "app.click(at=app.point((150, 100), window=2))" in call["args"]["code"]
    history += [*result("c3", 'Action [dispatched]: #1\nWindow 0: "Shop"\nTree: diff\n~\t3 combo box Category, Value: Kitchen'), of_windows((0, 1001, 801))]
    assert "app.click(at=app.point((500, 400), window=0))" in ask(b, history).calls[0]["args"]["code"]


TABLE = """Window 0: "Stock", App: "pwsh"
Tree: full
1 window Stock
	2 data grid (focusable) Stock
		3 item (replace-only, focusable) Shelf Row 1, Row: 1, Column: 2, Value: A3, Secondary Actions: "Invoke.Invoke"
	4 edit (text-input) Note, Value: a"""


@pytest.mark.parametrize("did, typed", [
    ([{"do": "type", "text": "B1", "element": 3}], 'app.element(3).type_text("B1", replace=True)'),
    ([{"do": "click", "element": 3}, {"do": "type", "text": "B1"}], 'app.element(3).type_text("B1", replace=True)'),
    ([{"do": "click", "element": 3}, {"do": "key", "key": "BackSpace"}, {"do": "type", "text": "B1"}], 'app.element(3).type_text("B1", replace=True)'),
    ([{"do": "click", "element": 4}, {"do": "key", "key": "BackSpace"}, {"do": "type", "text": "B1"}], 'app.type_text("B1")'),
    ([{"do": "type", "text": "B1", "element": 4}], 'app.element(4).type_text("B1")'),
])
@pytest.mark.parametrize("single", [False, True])
def test_typing_into_a_table_cell_that_only_takes_a_whole_value_sets_it(monkeypatch, did, typed, single):
    monkeypatch.setattr(live_brain.sys, "platform", "win32")
    did = [{"title": f"Step {k}", **step} for k, step in enumerate(did)]
    acts = [[act(n, step["do"], app=1, **{k: v for k, v in step.items() if k != "do"})] for n, step in enumerate(did, 2)] if single else [[steps(2, 1, *did)]]
    b = brain([[act(1, "look", app=1)], *acts, [act(9, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Put B1 there"}]
    ask(b, history)
    history += result("c1", TABLE, png(100, 50))
    code = ""
    for _ in range(12):
        call = ask(b, history).calls[0]
        if call["id"] == "c9":
            break
        code += call["args"]["code"] + "\n"
        history += result(call["id"], DONE + "Tree: unchanged", png(100, 50))
    lines = code.split("\n")
    assert typed in lines
    if "replace" in typed and not single and any(step["do"] == "key" for step in did):  # the table opens the editor first
        assert lines[lines.index(typed) - 1].startswith("time.sleep(")


def test_enter_after_the_value_of_a_table_cell_is_not_sent_to_the_cell(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "win32")
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, title="Shelf", text="B1", element=3, enter=True)]])
    history = [SYSTEM, {"role": "user", "content": "Put B1 there"}]
    ask(b, history)
    code = ask(b, history + result("c1", TABLE, png(100, 50))).calls[0]["args"]["code"]
    assert 'app.element(3).type_text("B1", replace=True)' in code and "Return" not in code



CARDS = """Window 0: "Shop", App: "chrome"
Tree: full
1 window Shop
	2 heading (read-only, heading level 3) Tea towel
		3 text (read-only)
	4 button (read-only) Add to cart
	5 button (read-only) Save for later
	6 heading (read-only, heading level 3) White mug
	7 button (read-only) Add to cart
	8 button (read-only) Save for later"""


@pytest.mark.parametrize("title, element", [
    ("Add tea towel to cart", 4), ("Add the White Mug to cart", 7), ("Save white mug for later", 8), ("Add to cart", None),
    ("Add blue mug to cart", None), ("Add tea towel and white mug to cart", None), ("Open tea towel", None)])
def test_a_point_at_a_button_of_a_card_goes_to_the_button_under_the_heading_that_the_title_names(title, element):
    aimed = live_brain._as_titled({"app": 1, "title": title, "at": [588, 418]}, CARDS)
    assert aimed.get("element") == element and ("at" in aimed) is (element is None)
    assert live_brain._as_titled({"app": 1, "title": title, "element": 5}, CARDS)["element"] == 5


SIGN_UP = """Window 0: "Sign-up", App: "pwsh"
Tree: full
1 window Sign-up
	2 list (focusable) People
		3 list item (selectable) "Lena Fischer, Watercolour, Friday", Secondary Actions: "Invoke.Invoke"
		4 list item (selectable) "Tom Becker, Pottery, Monday", Secondary Actions: "Invoke.Invoke"
	5 edit (text-input) Name, Value: ""
	6 combo box (text-input, collapsed) Course, Value: ""
	7 edit (text-input) Comment, Value: ""
	8 edit (text-input) Search, Value: ""
	9 check box (off) Lunch
	10 button Delete entry"""
OPEN_COURSES = SIGN_UP.replace("collapsed", "expanded").replace("\n\t7 edit", '\n\t\t20 list item (selectable) Pottery\n\t\t21 list item (selectable) Watercolour\n\t7 edit')


@pytest.mark.parametrize("request_, tree, element, told", [
    ("Move Lena to pottery", SIGN_UP, 6, True), ("Move Lena to pottery", SIGN_UP, 3, False), ("Sign up Mia", SIGN_UP, 6, False),
    ("Move Lena to pottery", SIGN_UP.replace("3 list item (selectable)", "3 list item (selected)"), 6, False),
    ("Move Lena to pottery", SIGN_UP.replace('Course, Value: ""', "Course, Value: Pottery"), 6, False),
    ("Search for Lena's invoice", SIGN_UP, 8, False), ("Tell Lena about lunch", SIGN_UP, 9, False), ("Mia likes pottery", OPEN_COURSES, 5, False),
    ("Sign up Lena's sister Mia", SIGN_UP, 5, False), ("Write a new mail to Lena", SIGN_UP, 5, False),
    ("Move Lena to pottery", 'Window 0: "Mail"\nTree: full\n1 window Mail\n\t3 list item (selectable) "Lena Fischer"\n\t5 edit (text-input) To, Value: ""', 5, False)])
def test_filling_an_empty_form_while_the_entry_it_is_about_is_not_selected_is_questioned_once(request_, tree, element, told):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, element=element, title="Open it")], [act(3, "click", app=1, element=element, title="Open it")]])
    history = [SYSTEM, {"role": "user", "content": request_}]
    ask(b, history)
    call = ask(b, history + result("c1", tree, png(100, 50))).calls[0]
    assert call["id"] == ("c3" if told else "c2")
    assert ("no row is selected" in str(sent())) is told


def test_an_entry_that_was_selected_stays_selected_when_later_reads_do_not_show_it():
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, element=3, title="Select Lena")], [act(3, "type", app=1, element=5, text="Lena", title="Name")],
               [act(4, "click", app=1, element=6, title="Open courses")]])
    history = [SYSTEM, {"role": "user", "content": "Move Lena to pottery"}]
    for said in (SIGN_UP, DONE + 'Tree: diff\n~\t\t3 list item (selected, reports focus) "Lena Fischer, Watercolour, Friday"', DONE + "Tree: diff\n~\t5 edit (text-input) Name, Value: Lena"):
        call = ask(b, history).calls[0]
        history += result(call["id"], said, png(100, 50))
    assert ask(b, history).calls[0]["id"] == "c4" and "no row is selected" not in str(sent())


@pytest.mark.parametrize("said", [
    'Tree: diff\n-\t\t3 list item\n+\t\t13 list item (selected, selectable) "Lena Fischer, Watercolour, Friday"', "Tree: diff\n~\t2 list (focusable, reports focus) People"])
def test_after_a_click_on_a_row_the_form_is_filled_without_a_question(said):
    b = brain([[act(1, "look", app=1)], [act(2, "click", app=1, element=3, title="Select Lena")], [act(3, "wait", app=1, seconds=1)],
               [act(4, "click", app=1, element=6, title="Open courses")]])
    history = [SYSTEM, {"role": "user", "content": "Move Lena to pottery"}]
    shown = {"c1": SIGN_UP, "c2": DONE + said}
    for _ in range(8):  # it may look again by itself, since the pictures are alike
        call = ask(b, history).calls[0]["id"]
        if call == "c4":
            break
        history += result(call, shown.get(call, "Window 0\nTree: unchanged"), png(100, 50))
    assert call == "c4" and "no row is selected" not in str(sent())


@pytest.mark.parametrize("driver, model", [
    ('"Bring cups, please."', "Bring cups, please."), ('"She said \\"yes\\", twice"', 'She said "yes", twice'), ("Plain", "Plain"), ('"a | 5 button Send, now"', None),
    ('"5 button Send, now"', None), ('" indented, line"', None), ('"tab\\there, too"', None), ('"~ 3 button, x"', None), ('""', None)])
def test_a_line_of_a_text_is_shown_as_it_is_and_not_in_the_drivers_quotation_marks(driver, model):
    shown = live_brain.slim(f"Window 0\nTree: full\n1 window Writer\n\t2 edit (text-input) Text\n\t\tValue:\n\t\t| First\n\t\t| {driver}")
    assert shown.splitlines()[-1].strip() == f"| {driver if model is None else model}"


WINDOWS_EDITORS = ("Window 0\nTree: full\n4 edit (text-input) Text, Value: Old\n5 edit (text-input) B12, Value: 5\n6 document (text-input) Page\n"
                   "7 edit (text-input) Page 1 content\n8 edit (read-only) Total")


@pytest.mark.parametrize("element, over", [(4, True), (5, False), (6, False), (7, False), (8, False), (9, False)])
def test_several_lines_replace_what_a_text_field_holds_on_windows(monkeypatch, element, over):
    monkeypatch.setattr(live_brain.sys, "platform", "win32")
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, text="one\ntwo", element=element, replace=True, title="Text")], [act(3, "look", app=1)]])
    call = _next_call(b, WINDOWS_EDITORS + "\n9 edit (text-input) Of unknown text")
    assert call["id"] == ("c2" if over else "c3")
    assert (f"Text selection [{element}] (complete" in call["args"]["code"] and 'paste("one\\ntwo")' in call["args"]["code"]) is over


SELECTION = "Text selection [4] (complete; 1/1 ranges): position unknown; UTF-16; "
LINES_SHOWN = 'Text\n\t\tValue:\n\t\t| The room is free.\n\t\t| "Bring cups, please."'


@pytest.mark.parametrize("field, said, pasted", [
    ("Text, Value: Old", SELECTION + 'not collapsed; "Old"', True), ("Text, Value: Old", SELECTION + 'not collapsed; "ld"', False),
    ("Text, Value: Old", SELECTION + 'not collapsed; "Ol"', False), ("Text, Value: Old", SELECTION + 'collapsed; ""', False),
    ("Text, Value: Old", "Text selection [4] (complete; 0/0 ranges): none", False), ("Text, Value: Old", "Tree: unchanged", False),
    ('Text, Value: "a, \\"b\\""', SELECTION + 'not collapsed; "a, \\"b\\""', True),
    ('Text, Value: "Dear all,\\r\\nbye"', SELECTION + 'not collapsed; "Dear all,\\r\\nbye"', True),
    (LINES_SHOWN, SELECTION + 'not collapsed; "The room is free.\\r\\nBring cups, please."', True),
    (LINES_SHOWN, SELECTION + 'not collapsed; "The room is free."', False),
    (LINES_SHOWN.replace("The room is free.", '"Dear Ann, hello"'), SELECTION + 'not collapsed; "Dear Ann, hello\\r\\nBring cups, please."', True),
    ("Text, Value: " + "word " * 40, SELECTION + 'not collapsed; "' + ("word " * 32) + "…", True)])
def test_on_windows_text_is_pasted_over_a_field_only_when_all_of_its_text_is_said_to_be_selected(monkeypatch, field, said, pasted):
    monkeypatch.setattr(live_brain.sys, "platform", "win32")
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, text="one\ntwo", element=4, replace=True, title="Text")]])
    code, did = _next_call(b, f"Window 0\nTree: full\n4 edit (text-input) {field}")["args"]["code"], []

    class Field:
        text = said
        def element(self, number): return self
        def press_key(self, key): did.append(key); return SimpleNamespace(observation=SimpleNamespace(text="Tree: diff"))
        def read(self, **_): return self
        def paste(self, text): did.append(text)
    names = {"computer": SimpleNamespace(app=lambda _: Field()), "ComputerUseError": RuntimeError}
    if pasted:
        exec(code, names)
    else:
        with pytest.raises(RuntimeError, match="did not select"):
            exec(code, names)
    assert did == ["ctrl+a", "one\ntwo"][:1 + pasted]


def test_a_button_that_stands_before_the_first_heading_leaves_the_aim_as_it_was():
    early = CARDS.replace("\t2 heading", "\t9 button (read-only) Add to cart\n\t2 heading")
    args = {"app": 1, "title": "Add tea towel to cart", "at": [588, 418]}
    assert live_brain._as_titled(args, early) == args


def test_the_window_of_a_picture_is_forgotten_with_its_size():
    b = brain([])
    for forget in (b._forget_windows, lambda: b._forget_renumbered([live_brain.RENUMBERED_SAID])):
        b._sizes[1], b._picture_window[1] = (100, 50), 2
        forget()
        assert not b._sizes and not b._picture_window


def test_a_long_first_line_of_several_is_not_pasted_over_since_the_selection_is_quoted_only_in_part(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "win32")
    b = brain([[act(1, "look", app=1)], [act(2, "type", app=1, text="one\ntwo", element=4, replace=True, title="Text")], [act(3, "look", app=1)]])
    assert _next_call(b, "Window 0\nTree: full\n4 edit (text-input) Text\n\tValue:\n\t| " + "word " * 20 + "\n\t| second")["id"] == "c3"


TWO_LENAS = SIGN_UP.replace("Tom Becker, Pottery", "Lena Braun, Pottery")


def _ids_handed(request_, *shown):
    """The model's calls that were handed out, each answered with the next of ``shown``."""
    b = brain([[act(1, "look", app=1)], *([act(n, "click", app=1, element=3, title="Select Lena")] for n in (2, 3, 4)),
               [act(5, "click", app=1, element=6, title="Open courses")]])
    history, ids, left = [SYSTEM, {"role": "user", "content": request_}], [], list(shown)
    for _ in range(8):
        call = ask(b, history).calls[0]["id"]
        ids += [call] if call.startswith("c") else []
        if not left:
            break
        history += result(call, left.pop(0) if call.startswith("c") else "Window 0\nTree: unchanged", png(100, 50))
    return ids


def test_picking_one_of_two_rows_that_fit_is_held_back_twice_and_then_let_through():
    assert _ids_handed("Move Lena to pottery", TWO_LENAS) == ["c1", "c4"]
    told = str(sent())
    assert "fits 2 rows equally well" in told and "Do not pick one yourself" in told
    assert _ids_handed("Move Lena Fischer to pottery", TWO_LENAS) == ["c1", "c2"]


def test_a_row_chosen_after_that_question_counts_as_chosen():
    b = brain([[act(1, "look", app=1)], *([act(n, "click", app=1, element=3, title="Select Lena")] for n in (2, 3, 4)),
               [act(5, "click", app=1, element=6, title="Open courses")]])
    history = [SYSTEM, {"role": "user", "content": "Move Lena to pottery"}]
    shown = {"c1": TWO_LENAS, "c4": DONE + "Tree: diff\n~\t2 list (focusable, reports focus) People"}
    for _ in range(8):
        call = ask(b, history).calls[0]["id"]
        if call == "c5":
            break
        history += result(call, shown.get(call, "Window 0\nTree: unchanged"), png(100, 50))
    assert call == "c5" and "no row is selected" not in str(sent())


@pytest.mark.parametrize("request_, tree, element, lets", [("Move Lena to pottery", TWO_LENAS, 3, 3), ("Move Lena to pottery", SIGN_UP, 6, 2)])
def test_a_step_is_held_back_no_longer_when_the_rows_change_their_words_at_every_look(request_, tree, element, lets):
    b = brain([[act(1, "look", app=1)], *([c] for n in range(2, 12, 2) for c in (
        act(n, "click", app=1, element=element, title="Select it"), act(n + 1, "look", app=1)))])
    history, clicks = [SYSTEM, {"role": "user", "content": request_}], 0
    for minute in range(12):
        call = ask(b, history).calls[0]
        if "click" in call["args"]["code"]:
            break
        history += result(call["id"], tree.replace("Lena Fischer, Watercolour", f"Lena Fischer, {minute} min ago"), png(100, 50 + minute))
    assert call["id"] == f"c{2 * lets}"


@pytest.mark.parametrize("words", ["the upper one", "either is fine"])
def test_an_answer_that_settles_which_row_is_meant_is_not_questioned(words):
    assert which_one.question(f"Move Lena to pottery, {words}", TWO_LENAS, 3) is None
