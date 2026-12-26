"""A task that ended as usual keeps the driver, with its connection and its numbers, for the next one. What must not go on to
that task is dropped; what makes it safe to go on using the numbers is kept with them."""

import asyncio
import re
from types import SimpleNamespace

import pytest

from openskydive_bridge.authorizer import WRITE_THE_NUMBER
from openskydive_bridge.code_check import KNOWN
from openskydive_bridge.code_loop import CLEARED_SAID, NAMES_GONE_SAID, Worker
from openskydive_bridge.id_ledger import STALE_IDS, IdLedger
from openskydive_bridge.kept_names import StoredStep
from openskydive_bridge.real_agent import RealAgent, screen
from openskydive_bridge.scope import EveryApp

from .test_code_loop import tool_output
from .test_session import Overlay

MAIL = 'computer.app("Mail")'
TREE = {5: "button Reply", 12: "button Send", 13: "button Delete", 14: "button Pay now", 15: "button Next page"}


class MailDriver:
    """The driver with one app. It answers reads, notes clicks, and like the driver drops what it is told to forget."""

    def __init__(self):
        self.shows, self.clicked, self.forgot, self.resets, self.reads = dict(TREE), [], [], 0, []
        self.forgets, self.app = True, "Mail"
        self.whole = False  # the model was given the window whole

    def tree(self, only=None):
        lines = "\n".join(f"\t{n} {words}" for n, words in self.shows.items() if only in (None, n))
        return f'Window 0, App: "{self.app}"\nTree: full\n{lines}'

    async def call(self, name, inputs):
        code = inputs["code"]
        if ".click()" in code:
            self.clicked.append(code)
            return SimpleNamespace(success=True, data={"content": "Clicked."}, error=None)
        text = f'Window 0, App: "{self.app}"\nTree: unchanged' if self.whole and "full=True" not in code else self.tree()
        self.whole = True
        return SimpleNamespace(success=True, data={"content": text}, error=None)

    async def connection_call(self, name, inputs):
        if name == "computer_use_reset":
            self.resets, self.whole = self.resets + 1, False
            return SimpleNamespace(isError=False)
        if "_forget" in inputs:
            self.forgot.append(inputs["_forget"])
            if self.forgets and "shown" in inputs["_forget"]:
                self.whole = False
            return SimpleNamespace(isError=not self.forgets)
        self.reads.append(inputs["code"])
        number = re.search(r"\.element\((\d+)\)\.read", inputs["code"])
        text = self.tree(int(number[1])) if number else self.tree()
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])


class MailAgent(RealAgent):
    """RealAgent's own run, whose model writes the given calls, one list for each task."""

    def __init__(self, driver, *tasks):
        super().__init__({})
        self.driver, self.tasks, self.notes, self.results, self.queries = driver, list(tasks), [], [], []
        toolkit = SimpleNamespace(call=driver.call, connection=SimpleNamespace(call=driver.connection_call))
        self._refresh_apps(toolkit)
        self._agent = SimpleNamespace(invoke=lambda inputs: self._invoke(toolkit, inputs))

    async def _invoke(self, toolkit, inputs):
        self.queries.append(inputs["query"])
        for code in self.tasks.pop(0):
            if code is None:
                raise RuntimeError("the model failed")
            self.ledger.plan()
            title = "Read the window" if ".read(" in code else "Go on"
            self._on_event("tool_call", {"name": "computer_use", "arguments": {"title": title, "code": code}})
            call = await screen({"title": title, "code": code}, self._authorize, element_check=self._element_check())
            if isinstance(call, str):
                self.notes.append(call)
                result = call
            else:
                self.notes.append(None)
                result = (await toolkit.call("computer_use", call.arguments)).data["content"]
            self.results.append(result)
            self._on_event("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": result}]}})
        return {"output": "done"}


READ = f"{MAIL}.read()"


@pytest.fixture
def asking(monkeypatch):
    """Runs the tasks, the later ones as follow-ups of the first or as new ones, and answers no to every question."""
    tool_output(monkeypatch)
    made = []

    async def go(driver, *tasks, follow=True, between=lambda overlay, agent: None, reads_apps=None):
        agent = MailAgent(driver, *tasks)
        overlay = Overlay(agent, confirm=True, scope=EveryApp())
        overlay.session._runs_commands = reads_apps
        made.append(overlay)

        async def answers():
            seen = 0
            while True:
                await asyncio.sleep(0.002)
                asked = overlay.of("confirm")
                if len(asked) > seen:
                    seen = len(asked)
                    await overlay.send("answer", task=asked[-1].fields["task"], id=asked[-1].fields["id"], allow=False)

        answering = asyncio.ensure_future(answers())
        try:
            for n in range(len(tasks)):
                if n == 0:
                    await overlay.start()
                elif follow:
                    await overlay.send("follow_up", task="t1", text="Go on")
                else:
                    await overlay.start(task=f"t{n + 1}")
                async with asyncio.timeout(2):  # failed: a step was never sent
                    while len(overlay.of("done") + overlay.of("failed")) <= n:
                        await asyncio.sleep(0.002)
                await _ended(agent)
                done = between(overlay, agent)
                if done is not None:
                    await done
        finally:
            answering.cancel()
        return agent, overlay

    return go


async def _ended(agent):
    async with asyncio.timeout(2):
        while agent._runs:
            await asyncio.sleep(0.002)


WAYS = {
    "the app by its name": f"{MAIL}.element(%d).click()",
    "the app in a variable": f"app = {MAIL}\napp.element(%d).click()",
    "a number worked out": f"n = %d\n{MAIL}.element(n).click()",
    "both worked out": "app = computer.app(\"Ma\" + \"il\")\nn = %d\napp.element(n).click()",
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("number", (12, 13, 14))
async def test_a_button_read_in_the_last_task_is_asked_about_in_this_one(asking, way, number):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ], [WAYS[way] % number])
    assert driver.resets == 0 and driver.clicked == []
    assert len(overlay.of("confirm")) == 1, agent.notes


@pytest.mark.parametrize("way", WAYS)
async def test_an_ordinary_button_read_in_the_last_task_is_clicked_unasked_with_no_new_read_of_the_window(asking, way):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ], [WAYS[way] % 15])
    assert overlay.of("confirm") == [] and len(driver.clicked) == 1, agent.notes


async def test_a_number_of_an_app_the_program_cannot_name_is_not_used(asking):
    driver, code = MailDriver(), 'app = computer.app("Ma" + "il")\napp.element(12).click()'
    agent, _ = await asking(driver, [READ], [code])
    assert driver.clicked == [] and agent.notes[1].startswith(STALE_IDS)


async def test_a_button_that_became_another_one_since_the_last_task_is_not_clicked(asking):
    driver = MailDriver()

    def renamed(overlay, agent):
        driver.shows[15] = "button Pay now"

    agent, _ = await asking(driver, [READ], [WAYS["the app by its name"] % 15], between=renamed)
    assert driver.clicked == [] and "now shows" in agent.notes[-1] and "Pay now" in agent.notes[-1]


async def test_a_number_nothing_showed_is_read_first_where_the_app_is_named(asking):
    driver = MailDriver()

    def another(overlay, agent):
        driver.shows |= {40: "button Send", 41: "button Next page", 42: "button Send"}

    named, unnamed = WAYS["the app by its name"], WAYS["both worked out"]
    agent, overlay = await asking(driver, [READ], [named % 40, named % 41, unnamed % 42], between=another)
    assert len(overlay.of("confirm")) == 1  # Send, asked about with what was read just now
    assert driver.clicked == [named % 41]
    assert "nothing you were given shows element 42" in agent.notes[-1]


async def test_a_new_conversation_has_no_number_and_its_first_read_is_whole(asking):
    driver = MailDriver()
    agent, _ = await asking(driver, [READ], [WAYS["the app by its name"] % 15, READ], follow=False)
    assert driver.resets == 0 and driver.clicked == []
    assert agent.notes[1].startswith(STALE_IDS) and "Tree: full" in agent.results[2]
    assert NAMES_GONE_SAID not in agent.queries[1]


async def test_the_next_message_is_told_that_the_names_are_gone_and_not_the_numbers(asking):
    agent, _ = await asking(MailDriver(), [READ], [])
    assert NAMES_GONE_SAID not in agent.queries[0] and agent.queries[1].count(NAMES_GONE_SAID) == 1


OLD_APPS = {
    "its id": 'computer.app("application:3b53")',
    "its number in the app list": "computer.app(11)",
}


@pytest.mark.parametrize("app", OLD_APPS.values(), ids=OLD_APPS)
@pytest.mark.parametrize("name, asks", (("Mail", False), ("Terminal", True)))
async def test_typing_into_an_app_by_the_last_task_s_number_asks_only_for_a_terminal(asking, app, name, asks):
    """An app that cannot be named counts as a terminal. The driver still knows the number, so its name is still known."""
    from openskydive_bridge.runs_commands import Apps, names

    driver = MailDriver()
    driver.tree = lambda only=None: (
        f"[app=11 '{name}' (running) \u00b7 1 window 'Inbox']\n"
        f'Window 0: "Inbox", App: "{name}"; computer.app(\'application:3b53\').read(window=0).\nTree: full\n\t15 text field')
    apps = Apps(commands=names(["Terminal"]), others=names(["Mail"]), open=True, front_known=True)
    code = f'{app}.type_text("hello")'
    list_apps = "print(computer.list_apps())"
    agent, overlay = await asking(driver, [list_apps, READ], [code], reads_apps=lambda: apps)
    assert agent.notes[:2] == [None, None]
    assert len(overlay.of("confirm")) == asks, agent.notes


async def test_names_and_imports_do_not_go_on_to_the_next_task(asking):
    agent, _ = await asking(MailDriver(), [f"import math\nsend = {MAIL}.element(15).click"], [])
    assert agent._bindings.names(agent.session) == {} and not agent._worker.kept.may_send and not KNOWN


async def test_a_driver_that_does_not_say_it_forgot_is_reset(asking):
    driver = MailDriver()
    driver.forgets = False
    agent, _ = await asking(driver, [READ], [WAYS["the app by its name"] % 15])
    assert driver.resets >= 1 and driver.clicked == [] and agent.notes[1].startswith(STALE_IDS)


async def test_a_failed_task_and_a_stop_still_reset(asking):
    driver = MailDriver()

    async def stop(overlay, agent):
        await overlay.send("stop", task="t1")

    await asking(driver, [READ], between=stop)
    assert driver.resets == 1  # with no task going: the driver the last one left
    failing = MailAgent(driver := MailDriver(), [READ, None])
    overlay = Overlay(failing, confirm=False)
    await overlay.start()
    await overlay.until("failed")
    await _ended(failing)
    assert driver.resets == 1 and driver.forgot == []


async def test_private_mode_resets_at_once_and_no_later_task_keeps_the_driver(asking):
    driver, seen = MailDriver(), []

    async def private(overlay, agent):
        await overlay.send("private_mode", on=True)
        seen.append((driver.resets, agent.ledger.session, agent._worker.fresh))

    await asking(driver, [READ], between=private)
    assert seen == [(1, 1, True)]


async def test_after_private_mode_is_left_tasks_keep_the_driver_again(asking):
    driver, turns, seen = MailDriver(), iter((True, False, None)), []

    async def switch(overlay, agent):
        if (on := next(turns)) is not None:
            await overlay.send("private_mode", on=on)
        seen.append(driver.resets)

    await asking(driver, [READ], [READ], [READ], between=switch)
    assert seen == [1, 2, 2] and driver.forgot == [["variables", "shown"]] * 2


async def test_a_call_still_running_at_the_end_of_a_task_is_followed_by_a_reset():
    order, go = [], asyncio.Event()

    async def reset():
        order.append("reset")
        return SimpleNamespace(isError=False)

    async def call():
        order.append("call")
        await go.wait()

    worker = Worker(reset)
    worker.set_forget(reset)
    left = asyncio.ensure_future(worker.running(call))
    await asyncio.sleep(0)
    await worker.end_task()
    go.set()
    await left
    await worker.running(call)
    assert order == ["call", "reset", "call"]


async def test_a_stop_while_the_driver_forgets_resets():
    resets, asked = [], asyncio.Event()

    async def reset():
        resets.append(1)
        return SimpleNamespace(isError=False)

    async def forget(kinds):
        asked.set()
        await asyncio.sleep(60)

    worker = Worker(reset)
    worker.set_forget(forget)
    await worker.running(lambda: asyncio.sleep(0))
    ending = asyncio.ensure_future(worker.end_task())
    await asked.wait()
    ending.cancel()
    await asyncio.wait([ending])
    await asyncio.sleep(0.01)
    assert resets == [1]


async def test_a_worked_out_number_in_a_new_conversation_is_not_pressed_after_a_risky_button_was_shown(asking):
    """The driver still has the numbers of the last conversation, so one that is guessed could name its Send."""
    driver = MailDriver()
    code = 'nums = [int("1" + "2")]\nfor n in nums:\n    computer.app("Mail").element(n).click()'
    await asking(driver, [READ], [code], follow=False)
    assert driver.clicked == []


async def test_private_mode_during_a_call_resets_when_it_ends_and_before_the_next():
    order, go = [], asyncio.Event()

    async def reset():
        order.append("reset")
        return SimpleNamespace(isError=False)

    async def forget(kinds):
        raise AssertionError("nothing is kept")

    async def call():
        order.append("call")
        await go.wait()

    worker = Worker(reset)
    worker.set_forget(forget)
    first = asyncio.ensure_future(worker.running(call))
    await asyncio.sleep(0)
    await worker.let_go()
    assert order == ["call"]
    go.set()
    await first
    await worker.running(call)
    await worker.end_task()
    assert order == ["call", "reset", "call", "reset"]


async def test_forgetting_drops_the_steps_kept_under_names_and_says_so_once():
    async def reset():
        return SimpleNamespace(isError=False)

    async def forget(kinds):
        return SimpleNamespace(isError=False)

    worker = Worker(reset)
    worker.set_forget(forget)
    await worker.running(lambda: asyncio.sleep(0))
    worker.kept.allow(StoredStep("send = app.element(5).click", "", None))
    await worker.end_task()
    assert not worker.kept.used_by("send()")
    assert worker.cleared_note() == NAMES_GONE_SAID and worker.cleared_note() is None
    await worker.running(lambda: asyncio.sleep(0))
    await worker.end_task()
    await worker.clear()  # a stop after it: more is gone than the names
    assert worker.cleared_note() == CLEARED_SAID and worker.cleared_note() is None


async def test_a_history_cut_short_leaves_the_names_and_a_driver_that_cannot_forget_as_it_is():
    asked, resets, works = [], [], [True]

    async def reset():
        resets.append(1)
        return SimpleNamespace(isError=False)

    async def forget(kinds):
        asked.append(kinds)
        return SimpleNamespace(isError=not works[0])

    worker = Worker(reset)
    worker.set_forget(forget)
    await worker.running(lambda: asyncio.sleep(0))
    await worker.forget_shown()
    assert asked == [("shown",)] and not resets and worker.cleared_note() is None
    works[0] = False
    await worker.forget_shown()
    assert not resets and worker.cleared_note() is None


def test_labels_go_on_with_the_numbers_of_one_driver_session_only():
    ledger, tree = IdLedger(), 'App: "Mail"\nTree: full\n\t12 button Send\n\t15 button Next'
    ledger.began(True)
    ledger.labels.saw(tree)
    ledger.ended()
    ledger.began(True)
    ledger.labels.saw(tree)
    assert ledger.labels.words(12) == ["button Send"]
    ledger.renew()
    assert ledger.labels.words(12) == ["button Send"]  # the run going on: one question too many is safe
    ledger.labels.saw('App: "Mail"\nTree: full\n\t15 button Delete')
    ledger.ended()
    assert ledger.labels.words(12) == [] and "button Delete" in ledger.labels.words(15)
    ledger.new_conversation()  # the driver still has the numbers
    assert "button Delete" in ledger.labels.words(15)


@pytest.mark.parametrize("words, asks", (("button Send", True), ("button Delete", True), ("button Pay now", True),
                                         ("button 8", False)))
@pytest.mark.parametrize("left_out", (False, True))
async def test_a_plan_in_the_next_task_asks_about_a_button_the_last_task_read(words, asks, left_out, monkeypatch):
    """``left_out``: the new task's model no longer has the last task's window (earlier_tasks.py). A plan on its number is
    then not run, whatever the button, and the window is read again; the plan made on that read is asked about as ever."""
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
    from .test_jiuwen_agent import CalculatorDriver, _acts, _press

    if not left_out:  # as with a realtime brain
        monkeypatch.setattr(JiuwenAgent, "_leaves_out_earlier", lambda self: False)
    desk = CalculatorDriver()

    def answer(name, inputs):
        reply = desk(name, inputs)  # an action's reply is a list, its text blocks
        return ([text.replace("button 8", words) for text in reply] if isinstance(reply, list)
                else reply.replace("button 8", words))

    plan = tool_reply(("run_plan", {"app": "Calculator", "steps": [_press(10, words.removeprefix("button "))]}))
    model = ScriptedModel([
        tool_reply(("computer_use", {"title": "Read", "code": 'computer.app("Calculator").read(full=True)'})), text_reply("Read."),
        *([plan] * (2 if left_out else 1)), text_reply("Done.")])
    connection = Connection(answer)
    agent = JiuwenAgent(model.env)
    agent._agent = agent._build()
    agent._agent.toolkit.connection = connection
    overlay = Overlay(agent, confirm=True, scope=EveryApp())
    asked = 0
    try:
        async with asyncio.timeout(20):
            await overlay.start()
            while not overlay.of("done"):
                await asyncio.sleep(0.01)
            assert connection.resets == 0 and connection.forgot == [["variables", "shown"]]
            await overlay.send("follow_up", task="t1", text="Press it")
            while len(overlay.of("done")) < 2:
                await asyncio.sleep(0.01)
                if len(overlay.of("confirm")) > asked:
                    asked += 1
                    await overlay.send("answer", task="t1", id=overlay.of("confirm")[-1].fields["id"], allow=False)
    finally:
        await agent.close()
        model.close()
    pressed = _acts(connection) == ['computer.app("Calculator").element(10).click()']
    assert (asked, pressed) == ((1, False) if asks else (0, True)), connection.calls
    if left_out:
        refused = [m["content"] for m in model.requests[3]["messages"] if m["role"] == "tool"][-1]
        assert " -> not run: " in refused.splitlines()[0] and "Tree: full" in refused


def test_an_app_s_number_ends_with_the_driver_session_and_its_id_never_names_another():
    ledger = IdLedger()
    names = ledger.app_names
    ledger.began(True)
    names.saw("application:1", "Mail")
    names.listed = {3: ("Mail", (), 1)}
    ledger.new_conversation()
    assert names.of("application:1") == "Mail" and 3 in names.listed
    ledger.renew()
    assert names.listed == {}  # 3 may be a terminal now
    names.saw("application:1", "Terminal")  # a text on the screen, say
    assert names.of("application:1") is None


@pytest.mark.parametrize("follow, now, asks, typed", ((True, "Mail", 0, True), (True, "Terminal", 0, False),
                                                      (False, "Mail", 0, True), (False, "Terminal", 1, False)))
async def test_after_a_reset_an_old_app_number_stands_for_the_app_that_has_it_now(asking, follow, now, asks, typed):
    """The driver gives the numbers anew at its next list, the bridge's own: 11 may be a terminal then. Where the model was
    told of 11 as another app, nothing is typed or asked, and the model is to list the apps."""
    from openskydive_bridge.runs_commands import Apps, names

    driver = MailDriver()
    listed = {"name": "Mail"}
    driver.tree = lambda only=None: f"[app=11 '{listed['name']}' (running) \u00b7 1 window 'Inbox']\nTree: full"
    apps = Apps(commands=names(["Terminal"]), others=names(["Mail"]), open=True, front_known=True)

    async def stop(overlay, agent):
        if listed["name"] == now and driver.resets:
            return
        await overlay.send("stop", task="t1")
        listed["name"] = now

    agent, overlay = await asking(driver, ["print(computer.list_apps())"], ['computer.app(11).type_text("ls")'],
                                  between=stop, reads_apps=lambda: apps, follow=follow)
    assert driver.resets >= 1 and len(overlay.of("confirm")) == asks, agent.notes
    assert (agent.notes[1] is None) == typed, agent.notes
    if not typed and not asks:
        assert agent.notes[1].startswith("Not run: app number 11")


async def test_each_task_of_a_live_model_looks_before_it_is_done_and_the_driver_is_kept_between_them(monkeypatch):
    """The live model says that it is done after a click: the bridge reads the window whole and asks it to compare (#579).
    The next task does so too in the same driver session, and goes on with the numbers of the last one."""
    pytest.importorskip("computer_use_agent")
    pytest.importorskip("mcp")
    from openskydive_bridge import live_brain
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .jiuwen_stand_ins import Connection
    from .test_jiuwen_agent import _allow
    from .test_live_brain import ENV, FakeWire, act

    window, rows = 'Window 0: "Inbox", App: "Mail"', ["\t15 button Next page"]

    def answer(name, inputs):
        code = inputs["code"]
        if "list_apps" in code:
            return "[app=1 'Mail' (running) \u00b7 1 window 'Inbox']"
        if "click" in code:
            rows.append(f"\t{20 + len(rows)} text Page {len(rows) + 1}")
            return f"Action [dispatched]: #1 Window 0 / Element 15 / click.\n{window}\nTree: diff\n+{rows[-1]}"
        return "\n".join([window, "Tree: full", *rows]) if "full=True" in code else f"{window}\nTree: unchanged"

    def says(text):
        return live_brain.Reply(text=text, input_tokens=10)

    def click_and_finish(n):
        return [[act(n, "click", app=1, title="Next page", element=15)], says("Done"), says("Yes, done"),
                [act(n + 1, "finish", answer="Turned")]]

    wire = FakeWire([[act(1, "look", app=1)], *click_and_finish(2), *click_and_finish(4)])
    monkeypatch.setattr(live_brain, "QwenWire", lambda env: wire)
    agent, connection = JiuwenAgent({**ENV, "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off"}), Connection(answer)
    try:
        agent._agent = agent._build()
        agent._agent.toolkit.connection = connection
        for n in (1, 2):
            before, said = len(connection.calls), len(wire.sent)
            assert await agent.run("Turn the page", "one conversation", lambda kind, data: None, _allow) == "Turned"
            codes = [inputs["code"] for _, inputs in connection.calls[before:]]
            clicked = next(i for i, code in enumerate(codes) if "click" in code)
            assert [("full=True" in code, "click" in code) for code in codes[clicked + 1:]] == [(True, False)], codes
            texts = [s[1] for s in wire.sent[said:] if s[0] == "text"]
            look = next(i for i, text in enumerate(texts) if "Tree: full" in text and f"text Page {n + 1}" in text)
            assert texts[look + 1] == live_brain.NUDGE_AFTER_ACTIONS
            assert connection.resets == 0 and connection.forgot == [["variables", "shown"]] * n
        assert agent.ledger.session == 0 and wire.replies == []
    finally:
        await agent.close()


def test_nothing_read_stays_in_memory_once_the_driver_began_anew_with_no_task_going():
    ledger = IdLedger()
    for renewed_first in (True, False):  # a stop: the reset may come before or after the run has ended
        ledger.began(True)
        ledger.labels.saw('App: "Mail"\nTree: full\n\t12 button Send\n\t15 button Next')
        ledger.app_names.saw("application:1", "Mail")
        ledger.app_names.listed = {3: ("Mail", ("Inbox",), 1)}
        for step in ((ledger.renew, ledger.ended) if renewed_first else (ledger.ended, ledger.renew)):
            step()
        assert not ledger.labels.words(12) and not ledger.labels.words(15) and not ledger.labels.asked_about()
        assert ledger.app_names.of("application:1") is None and not ledger.app_names.listed


NOTES = 'computer.app("Notepad")'
WORKED_OUT = {
    "a name": f'{NOTES}.element("Pa" + "ge " + str(2)).click()',
    "a name in a variable": f'word = " ".join(["Page", "two"])\n{NOTES}.element(word).click()',
    "a number read from the screen": f'n = int({NOTES}.read_text().split()[0])\n{NOTES}.element(n).click()',
    "a number beside others": f'rows = {{"count": 13, "id": 33}}\n{NOTES}.element(rows["id"]).click()',
}


@pytest.mark.parametrize("follow", (True, False))
@pytest.mark.parametrize("code", WORKED_OUT.values(), ids=WORKED_OUT)
async def test_what_an_earlier_task_read_in_another_app_asks_nothing_in_this_one(asking, code, follow):
    driver = MailDriver()

    def another(overlay, agent):
        driver.app, driver.shows, driver.whole = "Notepad", {32: "text Page", 33: "button Page two"}, False

    agent, overlay = await asking(driver, [READ], [f"{NOTES}.read(full=True)", code], between=another, follow=follow)
    assert overlay.of("confirm") == [] and driver.clicked == [code], agent.notes


@pytest.mark.parametrize("code", (f'{MAIL}.element("De" + "le" + "te").click()', f'n = 6 + 7\n{MAIL}.element(n).click()'))
async def test_a_delete_button_of_the_same_window_is_still_asked_about(asking, code):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ], [f"{MAIL}.read(full=True)", code])
    assert driver.clicked == [] and len(overlay.of("confirm")) == 1, agent.notes


NAMED = {"in place": f'{MAIL}.element("De" + "le" + "te").click()',
         "in a variable": f'word = "De" + "lete"\n{MAIL}.element(word).click()',
         "an f-string": f'word = "lete"\n{MAIL}.element(f"De{{word}}").click()',
         "the app in a variable": f'mail = {MAIL}\nmail.element("".join(["De", "lete"])).click()',
         "in a place": f'{MAIL}.element({{"role": "button", "name": "De" + "lete"}}).click()'}


@pytest.mark.parametrize("follow", (True, False))
@pytest.mark.parametrize("code", NAMED.values(), ids=NAMED)
async def test_a_delete_button_that_only_an_earlier_task_read_is_asked_about_by_a_name_worked_out(asking, code, follow):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ], [code], follow=follow)
    assert driver.clicked == [] and len(overlay.of("confirm")) == 1, agent.notes


HARMLESS = {name: code.replace('"De"', '"Re"').replace('"le"', '"p"').replace('"te"', '"ly"').replace('lete', 'ply')
            .replace("{De", "{Re").replace('f"De', 'f"Re') for name, code in NAMED.items()}
HARMLESS["not known before it runs"] = f'i = 3\nfor i in (i,):\n    {MAIL}.element(f"Item {{i}}").click()'


@pytest.mark.parametrize("code", HARMLESS.values(), ids=HARMLESS)
async def test_another_name_worked_out_asks_nothing_though_an_earlier_task_read_a_delete_button(asking, code):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ], [code])
    assert overlay.of("confirm") == [], agent.notes
    assert driver.clicked == [code] or "join" in code and agent.notes[-1] == WRITE_THE_NUMBER  # it may be a number


@pytest.mark.parametrize("code, asks", [(HARMLESS["in place"], 0), (HARMLESS["in a variable"], 0), (NAMED["in place"], 1),
                                        (HARMLESS["not known before it runs"], 1)])
async def test_a_name_worked_out_is_judged_by_what_it_is_where_this_task_read_a_delete_button(asking, code, asks):
    driver = MailDriver()
    agent, overlay = await asking(driver, [READ, code])
    assert len(overlay.of("confirm")) == asks, agent.notes


async def test_a_number_that_only_the_running_code_knows_is_to_be_written_where_an_earlier_task_saw_a_risky_button(asking):
    driver, code = MailDriver(), f'n = int("1" + "3")\n{MAIL}.element(n).click()'
    agent, overlay = await asking(driver, [READ], [code])
    assert driver.clicked == [] and overlay.of("confirm") == [] and agent.notes[-1] == WRITE_THE_NUMBER


async def test_the_driver_begins_anew_between_two_tasks_once_it_gave_many_numbers(asking, monkeypatch):
    from openskydive_bridge import real_agent

    monkeypatch.setattr(real_agent, "MAX_NUMBERS", 100)
    driver, resets = MailDriver(), []

    def many(overlay, agent):
        resets.append(driver.resets)
        driver.shows[100 + len(resets)] = "text More"

    agent, _ = await asking(driver, [READ], [READ, READ], [READ], between=many)
    assert resets == [0, 1, 2] and agent.notes == [None] * 4


@pytest.mark.parametrize("system, resets", (("darwin", 1), ("win32", 0)))
async def test_after_macos_denied_the_driver_something_its_helper_begins_anew(asking, monkeypatch, system, resets):
    driver = MailDriver()
    driver.tree = lambda only=None: "ComputerUseError: screen recording permission denied"
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", system)
    await asking(driver, [READ])
    assert driver.resets == resets


async def test_a_conversation_cut_short_in_a_task_does_not_reset_a_driver_that_cannot_forget(monkeypatch):
    """The Linux driver has no patch 0057: the agent goes on with the numbers it has, as before."""
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
    from .test_jiuwen_agent import _allow

    class Older(Connection):
        async def call(self, name, inputs):
            if "_forget" in inputs:
                self.forgot.append(inputs["_forget"])
                return SimpleNamespace(isError=True, content=[])
            return await super().call(name, inputs)

    def answer(name, inputs):
        if "click" in inputs["code"]:
            return "Action [dispatched]: #1 Window 0 / Element 15 / click."
        return 'Window 0, App: "Mail"\nTree: full\n\t15 button Next page'

    click = f"{MAIL}.element(15).click()"
    model = ScriptedModel([tool_reply(("computer_use", {"title": "Read", "code": f"{MAIL}.read(full=True)"})),
                           tool_reply(("computer_use", {"title": "Next page", "code": click})), text_reply("Done.")])
    connection = Older(answer)
    agent = JiuwenAgent(model.env)
    agent._agent = agent._build()
    agent._agent.toolkit.connection = connection
    resets = []

    def on_event(kind, data):
        if kind == "tool_result" and not resets:
            resets.append(asyncio.ensure_future(agent.history_shortened()))

    try:
        await agent.run("Turn the page", "one", on_event, _allow)
        await resets[0]
        assert connection.forgot[0] == ["shown"] and [i["code"] for _, i in connection.calls].count(click) == 1
        assert connection.resets == 1 and connection.forgot[-1] == ["variables", "shown"]  # at the task's end only
    finally:
        await agent.close()
        model.close()
