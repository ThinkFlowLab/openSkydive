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

from openskydive_bridge import code_check, gate, live_brain, live_qwen, typed_text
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
    b = brain([[act(1, "click", app=1, title="Save", element=3)], [act(2, "look", app=1)], live_brain.Reply(text="Clicked Save", input_tokens=10),
               live_brain.Reply(text="Saved", input_tokens=10),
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
    b = brain([live_brain.Reply(calls=[act(1, "apps")], input_tokens=live_brain.QwenWire.reopen_at + 1),
               live_brain.Reply(text="Done: listed apps"), [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    ask(b, history + result("c1", "apps"))
    assert len(FakeWire.opened) == 2
    replies = [[act(i, "look", app=1)] for i in range(1, 9)]
    replies.insert(live_brain.QwenWire.pictures_at + 1, live_brain.Reply(text="note"))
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
    with pytest.raises(ValueError, match="'gemini' is not a brain: set it to 'qwen-omni' or 'gemini-live' or 'qwen4-local', or leave it"):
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
    b._keep_tree(1, f"{long_page(rows)}\n{last}\n\n{LATE_ERROR}", 9)
    stored = asyncio.run(b._stored_tree(1, "Tree: changes"))
    assert stored.count(last.split("\n")[-1]) == 1 and "The window did not answer." not in stored


def test_a_new_connection_is_not_given_the_error_that_followed_an_older_tree():
    for tree in (long_page(), long_page(5), "Tree: full\n0 window Story number 1 of"):
        b = brain([])
        b._keep_tree(1, f"{tree}\n\n{LATE_ERROR}")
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


def test_before_reopening_the_model_writes_a_note_that_the_new_connection_gets():
    pic = png(10, 10)
    b = brain([live_brain.Reply(calls=[act(1, "look", app=1)], input_tokens=live_brain.QwenWire.reopen_at + 1),
               live_brain.Reply(text="Ticked rows 1-6; rows below remain."), [act(2, "apps")]])
    history = [SYSTEM, {"role": "user", "content": preamble_act() + "Tick the unread rows"}]
    ask(b, history)
    assert sent(0)[0] == ("text", "Tick the unread rows")
    ask(b, history + result("c1", "Tree: full\nw", pic))
    old = sent(0)
    assert ("output", "c1", "Tree: full\nw") in old and ("picture", pic) in old and ("text", live_brain.NOTE) in old
    record = sent(1)[0][1]
    assert live_brain.YOUR_NOTE in record and "Ticked rows 1-6" in record and "Give each computer_use" not in record


def test_a_reopened_connection_gets_the_stored_numbered_tree():
    # The driver gives later reads of a window in its session as what changed ("Tree: unchanged": no element numbers).
    # A new connection starts from a record whose last read is such a one: it gets the app's stored whole tree, once.
    pic, other = png(10, 10), png(10, 11)
    whole = 'Window 0: "Calculator"\nTree: full\n38 button 2\n44 button 3'
    unchanged = 'Action [dispatched]: #1 Window 0 / Element 38 / click.\nWindow 0: "Calculator"\nTree: unchanged'
    b = brain([[act(1, "look", app=1)],
               live_brain.Reply(calls=[act(2, "click", app=1, title="2", element=38)],
                                input_tokens=live_brain.QwenWire.reopen_at + 1),
               live_brain.Reply(text="Pressed 2."), [act(3, "click", app=1, title="3", element=44)],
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
def test_a_connection_the_server_closes_or_a_reply_that_never_came_is_opened_again_from_a_record_once(failure):
    pic = png(10, 10)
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
        assert ask(b, history + result("c1", "w", pic)).calls[0]["id"] == "c2"
    finally:
        FakeWire.reply = real
    assert len(FakeWire.opened) == 2
    assert sent(1)[0][1].startswith(live_brain.EARLIER) and ("picture", pic) in sent(1)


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


def test_the_same_click_is_not_made_a_third_time_when_the_window_went_back_each_time():
    plain, ticked = painted((250, 250, 250), 60), painted((0, 200, 0), 60)
    b = brain([[act(1, "look", app=1)], *([act(n, "click", app=1, title="Tick", element=4)] for n in (2, 3, 4)), [act(5, "apps")]])
    history = [SYSTEM, {"role": "user", "content": "Task"}]
    ask(b, history)
    history += result("c1", TICK, plain)
    ask(b, history)
    for call_id in ("c2", "c3"):
        history += result(call_id, DONE + "\nTree: unchanged", ticked)
        reply = unanswered(b, history, plain)
    assert "element(4).click()" not in reply.calls[0]["args"]["code"]  # a look, as the same click was made twice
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


def test_a_second_timeout_in_a_row_is_not_tried_a_third_time():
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
        with pytest.raises(TimeoutError):
            ask(b, history + result("c1", "w", pic))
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
    assert ask(b, history).calls[0]["id"] == "c2"
    assert not any(s[0] == "output" and s[2].startswith("Not run") for s in sent())


def test_when_looks_keep_failing_the_brain_stops_relooking_and_the_model_hears_the_refusal(monkeypatch):
    monkeypatch.setattr(FakeWire, "pictures_at", 99)
    # Fable: with no cap, every input got a relook, the apps and a look, forever. After REACT_MOST relooks in a row
    # with no action of the model's through, the agent's refusal goes to the model, which decides (keys, say).
    pic = png(100, 100)
    b = brain([[act(i, "click", app=2, title=f"New {i}", element=i + 2)] for i in (1, 2, 3, 4)]
              + [[act(5, "key", app=2, title="New", key="cmd+n")]])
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
               [act(2, "click", app=1, title="Press 5", element=3)], [act(3, "finish", answer="ok")]], start=True)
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
    record, _ = live_brain.recap(history, names, args, "All is done.", len(history))
    lines = record.splitlines()
    assert "[user] Sort the list" in record and record.endswith(live_brain.YOUR_NOTE + "\nAll is done.")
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


@pytest.mark.parametrize("memo", ["Sure.", "Okay, so the first", "Steps 0 to 79 are done."])
def test_a_note_stands_where_it_was_written_and_takes_the_place_of_no_step(memo):
    history, names, args = _long_task(100)
    record, _ = live_brain.recap(history, names, args, memo, 161)
    assert record.count("[you: click]") == 100 and record.count("[result]") == 100
    assert record.index('"at": [79, 79]') < record.index(f"{live_brain.YOUR_NOTE}\n{memo}") < record.index('"at": [80, 80]')
    older, _ = live_brain.recap(history, names, args, memo)
    assert live_brain.YOUR_NOTE not in older and older.index(live_brain.OLDER_NOTE) < older.index('"at": [0, 0]')


def test_a_step_of_several_actions_says_where_the_first_pointed_and_how_many_followed():
    items = [{"do": "click", "title": f"Tick the row of customer number {n}", "element": 40 + n} for n in range(3)]
    replies = [[act(1, "steps", app=1, actions=items)], *[[act(n, "look", app=1)] for n in range(2, 40)], ConnectionClosedOK("1000"),
               [act(999, "look", app=1)]]
    FakeWire.opened = []
    b = live_brain.LiveBrain(ENV, wire=lambda: DropsWire(replies), start=False)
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


class DropsWire(FakeWire):
    reopen_at = 100_000

    async def reply(self, timeout):
        if isinstance(self.replies[0], Exception):
            raise self.replies.pop(0)
        return await super().reply(timeout)


@pytest.mark.parametrize("noted_after", [0, 20, 60])
def test_after_a_lost_connection_every_step_is_in_the_record(noted_after):
    replies = []
    for i in range(1, 61):
        step = act(i, "click", app=1, title=f"Step {i}.", element=i)
        replies.append([step])
        if i == noted_after:
            replies[-1] = live_brain.Reply(calls=[step], input_tokens=100_001)
            replies.append(live_brain.Reply(text=f"Steps 1 to {i} are done."))
    replies += [ConnectionClosedOK("1000"), [act(999, "look", app=1)]]
    FakeWire.opened = []
    b = live_brain.LiveBrain(ENV, wire=lambda: DropsWire(replies), start=False)
    history = [{"role": "user", "content": "Send hello to every person"}]
    read = 'Action [dispatched]: #1 Window 0 / click.\nWindow 0: "Chat", App: "Chat"\nTree: full\n' + "\t1 text Row\n" * 30
    for _ in range(61):
        history = history + result(ask(b, history).calls[0]["id"], read)
    record = FakeWire.opened[-1].sent[0][1]
    assert [int(n) for n in re.findall(r'"element": (\d+)', record)] == list(range(1, 61))
    assert (f"{live_brain.YOUR_NOTE}\nSteps 1 to {noted_after} are done." in record) is bool(noted_after)


def test_a_note_of_another_history_is_called_an_older_one():
    b = brain([[act(1, "look", app=1)]])
    history, b._names, b._args = _long_task(100)
    b._memo, b._noted = "Rows are done.", ["another history"] * 50
    ask(b, history)
    record = sent()[0][1]
    assert record.count("[you: click]") == 100 and live_brain.OLDER_NOTE in record


def test_a_note_keeps_its_place_when_a_look_before_it_is_not_in_the_record():
    b = brain([[act(1, "look", app=1)]])
    history, b._names, b._args = _long_task(10)
    history[5:7] = result("c2", "Private.", png(4, 4))
    b._kept_ids = {"c2"}
    b._memo, b._noted = "Four are done.", [live_brain.fingerprint(m) for m in history[:10]]
    ask(b, history)
    record = sent()[0][1]
    assert record.index("Step 3.") < record.index("Four are done.") < record.index("Step 4.") and "Private." not in record


def test_a_long_note_is_kept_and_a_cut_one_shows_it():
    b = brain([live_brain.Reply(text="n" * 2900), live_brain.Reply(text="n" * 4000)])
    b._wire = FakeWire(b._wire_factory().replies)
    asyncio.run(b._write_memo([]))
    assert b._memo == "n" * 2900
    asyncio.run(b._write_memo([]))
    assert len(b._memo) == live_brain.MEMO_KEEP and b._memo.endswith("\u2026")


def test_the_progress_note_asks_for_what_did_not_work():
    from openskydive_bridge.one_session import NOTE_BY_CALL

    assert all("did not work" in note for note in (live_brain.NOTE, NOTE_BY_CALL))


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
CLOSED = live_brain.HAS_CLOSED.format(window=2)
OK = {"do": "click", "element": 7, "title": "Click OK"}
NAME = {"do": "type", "element": 8, "text": "Ann", "title": "Name it"}


class ComputerUseError(Exception):
    pass


def _run_read(window, *errors):
    told, left = [], list(errors)

    class App:
        def read(self, **asked):
            told.append(asked)
            if left and (error := left.pop(0)) is not None:
                raise ComputerUseError(error)

    names = {"app": App(), "ComputerUseError": ComputerUseError, "print": told.append}
    try:
        exec(live_brain._read(window), names)
    except ComputerUseError as error:
        told.append(error)
    return told


@pytest.mark.parametrize("ended", [ENDED, ENDED_TOO])
def test_a_window_that_an_action_closed_is_named_and_the_app_is_read_once_instead(ended):
    first, again = {"view": "both", "window": 2}, {"view": "both", "full": True}
    assert _run_read(2) == [first] and _run_read(2, ended) == [first, CLOSED, again]
    *before, error = _run_read(2, ended, ended)
    assert before == [first, CLOSED, again] and str(error) == ended


@pytest.mark.parametrize("other", [
    "ComputerUseError: the observed application lifetime expired\nEffect: none", ENDED.replace("no longer exists", "changed"),
    "ComputerUseError: window does not belong to this App's confirmed application\nEffect: none"])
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
    b = brain([[act(1, "look", app=1)], live_brain.Reply(calls=[click or act(2, "click", app=1, title="Open it", element=5)], input_tokens=tokens),
               *([live_brain.Reply(text="Opened the page.")] if tokens == FULL else []), *then])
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
def test_the_old_connection_writes_its_note_first_and_never_gets_the_look(read):
    b, history = _grows_after(NEW_PAGE.format("unchanged"), WAIT)
    look = ask(b, history).calls[0]
    old = list(sent(0))
    assert ("text", live_brain.NOTE) in old and [s for s in old if s[0] == "picture"] == [("picture", png(10, 10)), ("picture", png(10, 11))]
    ask(b, history + result(look["id"], read, png(10, 12)))
    assert sent(0) == old and "Opened the page." in _words(1) and "button Buy" not in str(old)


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
               live_brain.Reply(text="A note."), WAIT])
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
               live_brain.Reply(text="A note."), [act(3, "press", app=1, names=["Send"])], [act(4, "wait", app=1, seconds=1)]])
    history = [SYSTEM, {"role": "user", "content": "Go"}]
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", "6000"), png(10, 10))
    history += result(ask(b, history).calls[0]["id"], "Action [dispatched]: #1\nTree: unchanged", png(10, 11))
    history += result(ask(b, history).calls[0]["id"], whole.replace("{}", "25000"), png(10, 12))
    code = ask(b, history).calls[0]["args"]["code"]
    assert "element(25000)" in code and "element(6000)" not in code


def test_a_later_new_connection_that_made_no_look_keeps_the_last_action_s_result():
    b, history = _grows_after(NEW_PAGE.format("unchanged"), live_brain.Reply(calls=[act(3, "click", app=1, title="Buy", element=90)], input_tokens=FULL),
                              live_brain.Reply(text="Bought."), WAIT)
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
        "Window 0 tree partial: observation stopped at the time limit")],
    (_typing("Total"), [SHORT_LIST, CHANGES + "\n+\t\tChildren: 40/5000 read; partial"])])
def test_a_number_that_was_typed_or_that_no_whole_list_lacks_is_to_be_compared_with_the_picture_once(first, shown, words):
    assert _finish_with_a_number(first, *shown, words=words) == ("It is 987654.", 1, 0)


@pytest.mark.parametrize("first, shown", [
    (_typing("Total"), [SHORT_LIST + "\n\tChildren: 0/31 read; partial"]), (_typing("987654"), [LONG_LIST, CHANGES.replace("1235", "97654")]),
    (_typing("Total"), [SHORT_LIST + "\n\tChildren [elements 1–3]: 0/20 read; partial; each read()"]),
    (_typing("Total"), [SHORT_LIST.replace("full", "full (current UI only)")]), (_typing("Total"), [SHORT_LIST.replace("Total", "partial total")]),
    (_typing("Total"), [SHORT_LIST]), (_typing("Total"), [SHORT_LIST, CHANGES]), (_typing("987654"), [SHORT_LIST.replace("1234", "98765")]),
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
    b, history, look = _said_done(DONE_IN_2, then=[live_brain.Reply(text="Half is done", input_tokens=10), [act(9, "finish", answer="Saved")]])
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


def test_text_of_several_lines_is_pasted_as_the_driver_types_one():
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


@pytest.mark.parametrize("platform, key", [("darwin", "cmd+a"), ("win32", "ctrl+a")])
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


def test_the_window_that_the_number_is_of_is_the_one_read_again(on_linux):
    code = live_brain.translate("type", {"app": 1, "title": "Name", "element": 4, "text": "Анна", "replace": True}, None, window=2)["code"]
    assert "window=2, full=True, until_text=" in code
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
    extra = [[act(7, "click", app=1, title="Tock", element=5)], [act(8, "look", app=1)]] if update else []
    last = 7 + len(extra)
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
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{DONE_IN_2}\n{ENDED}", (NAME, OK, THEN), True),
    (f"{DONE_IN_2}\nComputerUseError: click [Element 9]: element 9 is gone\nEffect: none", (OK, THEN), True),
    (f"{DONE_IN_2}\n{ENDED}", (OK, OK), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\nComputerUseError: pressKey [Window 2]: the key was not sent\nEffect: none", (OK, {**NAME, "enter": True}), True),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{DONE_IN_2}\n{READ_FAILED}", (OK, {**NAME, "enter": True}), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{CLOSED}\n{WHOLE}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{CLOSED}\n{ENDED}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\n{READ_FAILED}", (OK, THEN), False),
    (f"{DONE_IN_2}\n{DONE_IN_2}\nComputerUseError: the observed application lifetime expired\nEffect: none", (OK, THEN), False),
    (f"{DONE_IN_2}\n{ENDED}", (OK,), False),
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
    ([_line(4, "key"), _line(4, "paste"), "ComputerUseError: the app went away\nEffect: none"], (_filled(4), _filled(4, "Ann")), True)])
def test_what_was_put_into_a_field_is_counted_by_the_drivers_own_lines(on_linux, said, group, back):
    assert _ends_after(["\n".join(said)], *group) == [live_brain.STOPPED_EARLY] * back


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
    b._keep_tree(1, "Window 0\nTree: full\n" + "\n".join(f"\t{n} text Row {n} of the list" for n in range(100, 3000)) + "\n\t7 button Save")
    here, real = [], live_brain._as_titled
    monkeypatch.setattr(live_brain, "_as_titled", lambda args, tree: here.append(threading.current_thread() is threading.main_thread()) or real(args, tree))
    found = asyncio.run(b._click_args(1, {"app": 1, "title": "Click Save", "right": right}))
    assert found["element"] == 7 and here[-1] is False
