"""One id ledger for every brain (id_ledger.py, kept by RealAgent): A4, a pause mid-sum after which every key was two
buttons off, replayed on the jiuwen path and on the realtime brain's path against a driver that numbers anew."""
import asyncio
import re
import sys
import types
from types import SimpleNamespace

import pytest

from openskydive_bridge import live_brain
from openskydive_bridge.id_ledger import (CLICK_PLACE, OLD_REFERENCE, PLANNED_BEFORE, READ_FOR_YOU, RENUMBERED_SAID, STALE_IDS, UNREAD_READ, WINDOW_FOR_KEYS,
                                          IdLedger, apps_of,
                                          planning)
from openskydive_bridge.real_agent import RealAgent

from .test_live_brain import ENV, SYSTEM, TOOLS, FakeWire, result

TARGET = ["1", "2", "3", "4", "×", "5", "6", "7", "8", "="]  # 1234 × 5678 =
LABELS = ["7", "8", "9", "×", "4", "5", "6", "−", "1", "2", "3", "+", "0", ".", "="]
READ = 'app = computer.app(1)\napp.read(view="tree", full=True)'
APPS = "[app=1 'Calculator' (running) · 1 window 'Calculator']"


@pytest.fixture(autouse=True)
def tool_output(monkeypatch):
    try:
        import openjiuwen.core.foundation.tool.schema  # noqa: F401
    except ModuleNotFoundError:
        names = ["openjiuwen", "openjiuwen.core", "openjiuwen.core.foundation", "openjiuwen.core.foundation.tool",
                 "openjiuwen.core.foundation.tool.schema"]
        for name in names:
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
        sys.modules[names[-1]].ToolOutput = lambda **fields: SimpleNamespace(**fields)


class RenumberingDriver:
    """Calculator as the driver numbers it: from a session's first read, each new session two numbers further on (the
    v5 test's shift), and a number used before any read in a session refused, as the driver does."""

    def __init__(self):
        self.session, self.read, self.pressed, self.resets = 0, False, [], 0

    def number(self, label):
        return 10 + LABELS.index(label) + 2 * self.session

    def tree(self):
        return 'Window 0, App: "Calculator"\nTree: full\n' + "\n".join(
            f"\t{self.number(label)} button {label}" for label in LABELS)

    async def call(self, name, inputs):
        code, out = inputs["code"], []
        if "list_apps" in code:
            return SimpleNamespace(data={"content": APPS}, error=None, success=True)
        for line in code.splitlines():
            clicked = re.search(r"\.element\((\d+)\)\.click\(\)", line)
            if clicked:
                if not self.read:
                    error = "ComputerUseError: element reference was not observed in this application"
                    return SimpleNamespace(data={"content": error}, error=error, success=False)
                i = int(clicked.group(1)) - 10 - 2 * self.session
                self.pressed.append(LABELS[i] if 0 <= i < len(LABELS) else "?")
                out.append(f"Action [dispatched]: #1 Window 0 / Element {clicked.group(1)} / click.")
            elif ".press_key(" in line:
                out.append("Action [dispatched]: #1 Window 0 / key.")
            elif ".read(" in line:
                whole = not self.read or "full=True" in line  # a later read gives what changed, unless asked whole
                self.read = True
                out.append(self.tree() if whole else 'Window 0, App: "Calculator"\nTree: unchanged')
        return SimpleNamespace(data={"content": "\n".join(out)}, error=None, success=True)

    async def connection_call(self, name, inputs):
        self.session, self.read, self.resets = self.session + 1, False, self.resets + 1
        return SimpleNamespace(isError=False)


def agent_with(driver):
    agent = RealAgent({})
    toolkit = SimpleNamespace(call=driver.call, connection=SimpleNamespace(call=driver.connection_call))
    agent._refresh_apps(toolkit)
    return agent, toolkit


def said(out):
    return out.error or out.data["content"]


def numbers(text):
    return {label: int(n) for n, label in re.findall(r"(\d+) button (\S+)", text)}


def click(n):
    return f"app = computer.app(1)\napp.element({n}).click()"


# ---- the ledger ------------------------------------------------------------------------------------------------------

def test_a_read_by_number_and_a_click_by_name_are_the_same_app_until_the_session_ends():
    ledger = IdLedger()
    assert apps_of('a = computer.app(1)\nb = computer.app("Notes")') == {("n", 1), ("s", "notes")}
    ledger.given(READ, 'Window 0, App: "Calculator"\nTree: full\n10 button 7')
    ledger.plan()
    assert not ledger.stale('computer.app("calculator").element(10).click()')
    assert ledger.stale('computer.app("Notes").element(10).click()')  # another app: none of its reads was given
    ledger.renew()
    ledger.plan()
    assert ledger.stale(click(10)) and ledger.notice() and not ledger.notice()


def test_a_read_given_after_the_model_call_does_not_count_for_that_reply():
    ledger = IdLedger()
    ledger.plan()  # the reply [read, click] is planned on no read of the app
    ledger.given(READ, "Window 0\nTree: full\n10 button 7")
    assert ledger.stale(click(10))
    ledger.plan()  # the next reply is written on it
    assert not ledger.stale(click(10))


def test_a_failed_or_partial_read_does_not_count():
    ledger = IdLedger()
    ledger.given(READ.replace(", full=True", ""), "Window 0\nTree: diff\n~10 button 7")
    ledger.given(READ, "ComputerUseError: no window")
    ledger.plan()
    assert ledger.stale(click(10))
    assert not ledger.stale("app = computer.app(1)\napp.press_key(\"7\")")  # no element number: nothing to check


# ---- A4 on the jiuwen path (the model writes code; openJiuwen runs a reply's calls in order) --------------------------

async def reply(agent, toolkit, *codes, pause_after=None):
    """One model reply: planned at its model call (the PlanningRail), its calls run in order."""
    agent.ledger.plan()
    outs = []
    for i, code in enumerate(codes):
        outs.append(said(await toolkit.call("computer_use", {"title": "t", "code": code})))
        if pause_after == i:
            await agent._worker.clear()  # what reset_when_held does at a pause between calls
    return outs


async def test_a4_on_the_jiuwen_path_no_key_is_pressed_by_a_number_of_the_session_before_a_pause():
    driver = RenumberingDriver()
    agent, toolkit = agent_with(driver)
    tree = numbers((await reply(agent, toolkit, READ))[0])
    outs = await reply(agent, toolkit, *[click(tree[k]) for k in TARGET], pause_after=1)
    assert driver.pressed == ["1", "2"] and all(out == STALE_IDS for out in outs[2:])
    # A read and the clicks in one reply: the numbers were written before that read, on the old tree.
    outs = await reply(agent, toolkit, READ, *[click(tree[k]) for k in TARGET[2:]])
    assert RENUMBERED_SAID in outs[0] and all(out == STALE_IDS for out in outs[1:])
    assert driver.pressed == ["1", "2"]
    tree = numbers(outs[0])
    await reply(agent, toolkit, *[click(tree[k]) for k in TARGET[2:]])
    assert driver.pressed == TARGET and driver.resets == 1


# ---- A4 on the realtime brain's path (the brain hands out a reply's actions one per ask) ------------------------------

class CalculatorModel(FakeWire):
    """The model behind the brain: it presses the remaining keys by the numbers of the latest tree it was given, as a
    model does (stale ones too), and looks first when it has no tree or was told its numbers did not hold."""

    def __init__(self, driver):
        super().__init__([])
        self.driver, self.n = driver, 0

    async def reply(self, timeout):
        self.sent.append(("reply",))
        self.n += 1
        given = [s[-1] for s in self.sent if s[0] in ("text", "output")]
        trees = [numbers(t) for t in given if "Tree: full" in t]
        last = next((i for i in range(len(self.sent) - 2, -1, -1) if self.sent[i] == ("reply",)), -1)
        since = " ".join(str(s[-1]) for s in self.sent[last + 1:] if s[0] in ("text", "output"))
        left = TARGET[len(self.driver.pressed):]
        if not left:
            calls = [{"id": f"m{self.n}", "name": "finish", "args": {"answer": "7006652"}}]
        elif not trees or "Not run" in since or RENUMBERED_SAID in since:
            calls = [{"id": f"m{self.n}", "name": "look", "args": {"app": 1}}]
        else:
            calls = [{"id": f"m{self.n}_{i}", "name": "click", "args": {"app": 1, "title": f"Press {k}",
                                                                       "element": trees[-1][k]}}
                     for i, k in enumerate(left)]
        return live_brain.Reply(calls=calls, usd=0.001, input_tokens=1000)


async def test_a4_on_the_brain_path_no_key_is_pressed_by_a_number_of_the_session_before_a_pause():
    driver = RenumberingDriver()
    agent, toolkit = agent_with(driver)
    model = CalculatorModel(driver)
    brain = live_brain.LiveBrain(ENV, wire=lambda: model)
    plan = planning(agent.ledger, brain)  # what the agent's PlanningRail does at each of its model calls
    history = [SYSTEM, {"role": "user", "content": "1234 × 5678"}]
    paused = False
    for _ in range(40):
        plan()
        answer = await brain.ask(history, TOOLS)
        if not answer.calls:
            break
        call = answer.calls[0]
        history += result(call["id"], said(await toolkit.call("computer_use", call["args"])))
        if not paused and len(driver.pressed) >= 2:
            paused = True
            await agent._worker.clear()  # a pause mid-sum, between two of the brain's calls
    assert answer.text == "7006652"
    assert driver.pressed == TARGET and driver.resets == 1  # no key was pressed by a number of session 0 in session 1


def test_an_apps_list_names_the_number_of_an_app_read_by_its_name():
    # The realtime brain opens an app by name and reads it in that open; its clicks name the app's number.
    ledger = IdLedger()
    ledger.given('app = computer.app("Notes")\napp.read(full=True)', "Window 0\nTree: full\n3 button New")
    ledger.given("print(computer.list_apps())", "[app=2 'Notes' (running) · 1 window 'Notes']")
    ledger.plan()
    assert not ledger.stale("app = computer.app(2)\napp.element(3).click()")
    assert ledger.stale("app = computer.app(1)\napp.element(3).click()")


async def test_a4_on_the_brain_path_a_reply_written_before_a_reset_keeps_its_plan_across_the_brains_asks():
    # Fable's review of 777547d4: each brain ask was a model call to the ledger, but the brain hands one Qwen reply out
    # over several asks. After a reset, the brain's apps call took the notice, "go on" dropped its look, and the next
    # reply [4 keys, click by an old number] ran: the keys' group read the tree, and the click then passed as planned.
    driver = RenumberingDriver()
    agent, toolkit = agent_with(driver)
    old = {label: 10 + LABELS.index(label) for label in LABELS}
    keys = [{"id": f"c{i}", "name": "key", "args": {"app": 1, "title": f"Key {k}", "key": k}}
            for i, k in enumerate("3456", 1)]
    press = [{"id": "c5", "name": "click", "args": {"app": 1, "title": "Press 7", "element": old["7"]}}]
    replies = [[{"id": "a0", "name": "look", "args": {"app": 1}}],
               [{"id": "a1", "name": "click", "args": {"app": 1, "title": "Press 1", "element": old["1"]}}],
               [{"id": "b1", "name": "click", "args": {"app": 1, "title": "Press 2", "element": old["2"]}}],
               keys + press, [{"id": "f", "name": "finish", "args": {"answer": "x"}}]]
    brain = live_brain.LiveBrain(ENV, wire=lambda: FakeWire(replies))
    plan = planning(agent.ledger, brain)  # what the agent's PlanningRail does at each of its model calls
    history = [SYSTEM, {"role": "user", "content": "sum"}]
    for _ in range(30):
        plan()
        answer = await brain.ask(history, TOOLS)
        if not answer.calls:
            break
        call = answer.calls[0]
        out = said(await toolkit.call("computer_use", call["args"]))
        history += result(call["id"], out)
        if call["id"] == "a1":
            await agent._worker.clear()  # a pause between calls
        if "list_apps" in call["args"]["code"] and driver.session == 1:
            history.append({"role": "user", "content": "go on"})  # the person speaks while the brain relooks
    assert driver.session == 1 and driver.pressed == ["1"]  # 7 by its old number would press 4 now


def test_a_read_counts_only_for_the_app_it_read_and_only_with_its_tree_given():
    # Fable's review of 777547d4, non-blocking findings 2 to 5.
    apps = "[app=1 'Google Chrome' (running) · 1 window 'A',\n app=2 '计算器' (running) · 1 window '计算器',\n " \
           "app=3 'Google Chrome' (running) · 1 window 'B']"
    ledger = IdLedger()
    ledger.given("print(computer.list_apps())", apps)
    ledger.given('app = computer.app(1)\napp.read(full=True)', 'Window 0: "A", App: "Google Chrome"\nTree: full\n5 x')
    ledger.plan()
    assert not ledger.stale("computer.app(1).element(5).click()")
    assert ledger.stale("computer.app(3).element(5).click()")  # the same name, another app
    # The tree not given to the model (only what the code printed), or a read that failed after other output.
    ledger.given('app = computer.app(2)\nt = app.read(full=True)\nprint("7" in str(t))', "True")
    ledger.given('app = computer.app(2)\nprint(computer.list_apps())\napp.read(full=True)',
                 apps + "\nComputerUseError: no window | Effect: none")
    ledger.plan()
    assert ledger.stale("computer.app(2).element(5).click()")
    # One code with two apps, one read: only the app its header names.
    ledger.given('a = computer.app(1)\nb = computer.app(2)\nb.press_key("c")\na.read(full=True)',
                 'Window 0: "A", App: "Google Chrome"\nTree: full\n5 x')
    ledger.plan()
    assert ledger.stale("computer.app(2).element(5).click()")
    # A header the driver ends with a full stop names the app too: a read by another name counts for its number.
    ledger.given('app = computer.app("Calculator")\napp.read(full=True)', 'App: "计算器".\nWindow 0 (not expanded)\nTree: full\n5 x')
    ledger.plan()
    assert not ledger.stale("computer.app(2).element(5).click()")


async def test_a4_on_the_brain_path_a_whole_tree_the_brain_kept_from_the_model_is_not_planned_on():
    # Fable's re-check of 44de83ef: after a reset, the first group's read was the session's first, so the driver
    # gave the whole tree; the brain answered that quiet call "done" to the model, but the ledger counted the tree as
    # given, so the model's next click by an old number ran.
    driver = RenumberingDriver()
    agent, toolkit = agent_with(driver)
    old = {label: 10 + LABELS.index(label) for label in LABELS}
    keys = [{"id": f"c{i}", "name": "key", "args": {"app": 1, "title": f"Key {k}", "key": k}}
            for i, k in enumerate("34568", 1)]
    replies = [[{"id": "a0", "name": "look", "args": {"app": 1}}],
               [{"id": "a1", "name": "click", "args": {"app": 1, "title": "Press 1", "element": old["1"]}}],
               [{"id": "b1", "name": "click", "args": {"app": 1, "title": "Press 2", "element": old["2"]}}], keys,
               [{"id": "d1", "name": "click", "args": {"app": 1, "title": "Press 7", "element": old["7"]}}],
               [{"id": "f", "name": "finish", "args": {"answer": "x"}}]]
    wire = FakeWire(replies)
    brain = live_brain.LiveBrain(ENV, wire=lambda: wire)
    plan = planning(agent.ledger, brain)
    history = [SYSTEM, {"role": "user", "content": "sum"}]
    for _ in range(30):
        plan()
        answer = await brain.ask(history, TOOLS)
        if not answer.calls:
            break
        call = answer.calls[0]
        history += result(call["id"], said(await toolkit.call("computer_use", call["args"])))
        if call["id"] == "a1":
            await agent._worker.clear()  # a pause between calls
        if "list_apps" in call["args"]["code"] and driver.session == 1:
            history.append({"role": "user", "content": "go on"})  # the person speaks while the brain relooks
    given = " ".join(str(s[-1]) for s in wire.sent if s[0] in ("output", "text"))
    # A number ran in the new session only if the model was given that session's whole tree before (this fake model
    # does not use it; a model does).
    assert driver.pressed == ["1"] or "\t12 button 7" in given


BY_ID = 'Window 0: "{title}", App: "{name}" (window scope); computer.app(\'application:{id}\').read(window=0).\n' \
        'Window 1: "Other" (outside read scope); window=1\nTree: {tree}\n47 button Next'


def _read(*texts, code='computer.app("Google Chrome").read(full=True)'):
    ledger = IdLedger()
    for text in texts:
        ledger.given(code, text)
    ledger.plan()
    return ledger


def _header(app_id="a1", tree="full", title="Home", name="Google Chrome"):
    return BY_ID.format(id=app_id, tree=tree, title=title, name=name)


def test_an_app_that_was_read_by_its_name_may_be_called_by_the_id_in_the_reads_header():
    ledger = _read(_header())
    assert not ledger.stale("computer.app('application:a1').element(47).click()")
    assert ledger.stale("computer.app('application:b2').element(47).click()")
    ledger.renew()
    ledger.plan()
    assert ledger.stale("computer.app('application:a1').element(47).click()")


@pytest.mark.parametrize("text", [
    _header(tree="diff"), _header(tree="unchanged"), _header(tree="deferred (MCP text budget)."),
    _header("b2") + "\n" + _header("a1", "diff"), _header("a1", "diff") + "\n" + _header("b2"),
    _header("a1", "diff") + "\nCaptured text from element 3.\nTree: full\n",
    _header("a1").replace("Tree: full", 'App: "Files".\nTree: full'), _header("a1").replace("Tree: full", "Element 7:\nTree: full"),
    _header("b2", title="x\\\", App: \\\"C\\\"; computer.app('application:a1')"),
    _header("b2", title="x\u2028Window 0, App: \\\"C\\\"; computer.app('application:a1')"),
    _header("a1", "diff") + "\nTree: full\n9 button Last", _header("a1", "full (menu only)."), _header("a1", "full (menu only)"),
    *(_header("a1").replace("Tree: full", f"{other}\nTree: full") for other in (
        "Action [dispatched]: #1 key.", "Captured text from element 3.", "Scope: application menu")),
    _header("b2").replace("Tree: full", "Note: Window 0, App: \"C\"; computer.app('application:a1')\nTree: full"),
    _header("b2") + "\n5 text a\u2028Window 0, App: \"C\"; computer.app('application:a1').\u2028Tree: full\u2028"])
def test_an_id_counts_only_with_a_whole_tree_of_its_own(text):
    assert _read(_header("c3"), text).stale("computer.app('application:a1').element(47).click()")


@pytest.mark.parametrize("window", [
    'Window 0, App: "Google Chrome"; ', 'Window 0, App: "Google Chrome" (application scope); ',
    'Window 0: "Say \\"hi\\"", App: "Google Chrome"; ', 'Window 0: "C:\\\\", App: "The \\"best\\" app"; '])
def test_a_header_without_a_title_or_with_quotes_in_it_gives_the_id(window):
    assert not _read(f"{window}computer.app('application:a1').read(window=0).\nTree: full\n47 button Next").stale(
        "computer.app('application:a1').element(47).click()")


def test_two_apps_of_one_name_are_told_apart_by_their_ids():
    ledger = _read(_header("a1"))
    assert ledger.stale("computer.app('application:b2').element(47).click()")
    ledger = _read(_header("a1"), _header("b2"))
    assert not ledger.stale("computer.app('application:b2').element(47).click()")


def test_an_id_that_was_read_lets_no_call_through_that_names_no_app():
    both = "a = computer.app('application:a1'); b = computer.app('application:b2'); b.read(full=True)"
    ledger = _read(_header("b2"), code=both)
    assert ledger.stale("a.element(47).click()") and not ledger.stale("computer.app('application:b2').element(47).click()")


def test_a_menu_read_gives_no_tree_to_the_read_after_it():
    menu = _header("a1").split("\n")[0] + "\nScope: application menu.\n3 menu item Copy\n"
    titled = 'Window 0: "Home", App: "Files". Reuse the existing App handle.\nTree: full\n47 button Next'
    assert _read(menu + titled).stale("computer.app('application:a1').element(47).click()")
    assert _read(_header("a1").split("\n")[0] + "\n" + titled).stale("computer.app('application:a1').element(47).click()")


def test_a_macos_id_is_an_id_too():
    text = _header("a1").replace("application:a1", "instance:1F2E-3D4C-AB:7")
    assert not _read(text).stale("computer.app('instance:1F2E-3D4C-AB:7').element(47).click()")


def test_a_long_title_is_read_too():
    assert _read(_header(title="." * 200_000)).stale("computer.app('application:b2').element(47).click()")


# ---- a refused call comes with a new read (error retries 12-23) ------------------------------------------------------

class LookingDriver(RenumberingDriver):
    """The bridge's own reads go straight to the connection, whose answers are MCP results."""

    def __init__(self, running=True):
        super().__init__()
        self.running, self.looks, self.keys = running, [], []
        self.shown = None  # in place of the window's tree, for the bridge's own read

    async def call(self, name, inputs):
        if ".press_key(" in inputs["code"]:
            if not self.read:  # the driver's own refusal of input before any read of the app in its session
                error = "ComputerUseError: this App has no delivered input context\nEffect: none"
                return SimpleNamespace(data={"content": error}, error=error, success=False)
            self.keys.append(inputs["code"])
        return await super().call(name, inputs)

    async def connection_call(self, name, inputs):
        if name != "computer_use":
            return await super().connection_call(name, inputs)
        if "list_apps" in inputs["code"]:
            text = f"'Calculator' {int(self.running)} window(s)" if self.running else "'Notes' 1 window(s)"
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])
        self.looks.append(inputs["code"])
        self.read, text = True, self.shown or self.tree()
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])


class MayLook:
    def __init__(self, refuse=None):
        self.refuse, self.asked, self.seen = refuse, [], []

    def saw(self, text):
        self.seen.append(text)

    async def may_look(self, code):
        self.asked.append(code)
        return self.refuse


def by_name(n):
    return f'app = computer.app("Calculator")\napp.element({n}).click()'


async def looking(driver, refuse=None):
    agent, toolkit = agent_with(driver)
    agent._authorize = MayLook(refuse)
    tree = numbers((await reply(agent, toolkit, 'computer.app("Calculator").read(full=True)'))[0])
    await agent._worker.clear()
    return agent, toolkit, tree


async def test_a_refused_old_number_comes_with_a_new_read_and_only_the_next_reply_may_use_it():
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    outs = await reply(agent, toolkit, by_name(old["7"]), by_name(old["8"]))
    assert driver.pressed == []  # refused, and nothing is run in its place
    assert outs[0].startswith(STALE_IDS) and "Tree: full" in outs[0]
    assert outs[1] == STALE_IDS and len(driver.looks) == 1  # one read for a reply, whose calls all stay refused
    new = numbers(outs[0])
    assert new != old
    await reply(agent, toolkit, by_name(new["7"]))
    assert driver.pressed == ["7"]


async def test_the_new_read_asks_as_the_bridges_own_look_and_is_left_out_when_refused():
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver, refuse="Not run: Private mode")
    outs = await reply(agent, toolkit, by_name(old["7"]))
    assert outs == [STALE_IDS] and driver.looks == [] and len(agent._authorize.asked) == 1


async def test_the_new_read_does_not_open_an_app_that_is_not_running():
    driver = LookingDriver(running=False)
    agent, toolkit, old = await looking(driver)
    outs = await reply(agent, toolkit, by_name(old["7"]))
    assert outs == [STALE_IDS] and driver.looks == []
    assert (await reply(agent, toolkit, by_name(old["7"])))[0].startswith(STALE_IDS) and driver.pressed == []


@pytest.mark.parametrize("code", (
    "app.element(12).click()",
    "computer.app(1).element(12).click()",  # an app number ends with the session too
    'computer.app("Calculator").element(12).click()\ncomputer.app("Notes").element(3).click()',
    'name = "Notes"\ncomputer.app("Calculator").element(12).click()\ncomputer.app(name).element(3).click()'))
async def test_no_new_read_when_the_code_does_not_name_one_app(code):
    driver = LookingDriver()
    agent, toolkit, _ = await looking(driver)
    assert (await reply(agent, toolkit, code)) == [STALE_IDS] and driver.looks == [] and driver.pressed == []


async def test_a_live_brain_gets_no_second_read_as_it_looks_again_itself():
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    agent._rereads = JiuwenAgent._rereads.__get__(SimpleNamespace(_brain=object()))
    assert await reply(agent, toolkit, by_name(old["7"])) == [STALE_IDS] and driver.looks == []


KEY = 'computer.app("Calculator").press_key("Return")'


async def test_the_new_read_does_not_let_the_replys_other_calls_through():
    """The driver refuses input to an app not read in its session; the read made here must not lift that for a call the
    model wrote before it (a Return after a text that was not typed)."""
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    outs = await reply(agent, toolkit, by_name(old["7"]), KEY)
    assert outs[1] == PLANNED_BEFORE and driver.keys == [] and driver.pressed == []
    await reply(agent, toolkit, KEY)
    assert driver.keys == [KEY]


async def test_input_to_an_app_not_read_yet_comes_with_a_read_and_is_not_sent_again():
    driver = LookingDriver()
    agent, toolkit, _ = await looking(driver)
    outs = await reply(agent, toolkit, KEY, KEY)
    assert outs[1] == PLANNED_BEFORE and driver.keys == [] and len(driver.looks) == 1
    agent.ledger.plan()
    out = await toolkit.call("computer_use", {"title": "t", "code": KEY})
    assert driver.keys == [KEY] and out.success


async def test_the_read_after_unread_input_is_in_the_text_the_model_gets():
    driver = LookingDriver()
    agent, toolkit, _ = await looking(driver)
    agent.ledger.plan()
    out = await toolkit.call("computer_use", {"title": "t", "code": KEY})
    text = out.data["content"]
    assert not out.success and "no delivered input context" in text and UNREAD_READ in text and "Tree: full" in text


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
async def test_the_read_after_unread_input_says_on_windows_that_the_keys_need_the_window(monkeypatch, platform, told):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", platform)
    agent, toolkit, _ = await looking(LookingDriver())
    agent.ledger.plan()
    out = await toolkit.call("computer_use", {"title": "t", "code": KEY})
    assert (WINDOW_FOR_KEYS in out.data["content"]) is told and UNREAD_READ in out.data["content"]


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
@pytest.mark.parametrize("what", ("application", "window"))
async def test_an_old_app_or_window_number_is_refused_with_what_to_write_and_nothing_is_read(monkeypatch, what, platform, told):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", platform)
    error = f"ComputerUseError: {what} reference is unknown or belongs to an expired session\nEffect: none"
    text, driver = await _refused(error)
    assert error in text and (OLD_REFERENCE in text) is told and driver.looks == []
    assert "opens an app that is not running" in OLD_REFERENCE  # the person may have quit it since


async def _refused(error, success=False):
    driver = LookingDriver()
    agent, _, _ = await looking(driver)

    async def refusing(name, inputs):
        return SimpleNamespace(data={"content": error}, error=None if success else error, success=success)

    toolkit = SimpleNamespace(call=refusing, connection=SimpleNamespace(call=driver.connection_call))
    agent._refresh_apps(toolkit)
    agent.ledger.plan()
    out = await toolkit.call("computer_use", {"title": "t", "code": "x = 1"})
    return out.data["content"], driver


# What Python says of the driver's own App.click for the calls a model wrote or might write.
@pytest.mark.parametrize("call", ("app.click(p, options=ClickOption(count=2))", "app.click(p)", "app.click(p, ClickOption(count=2))"))
async def test_a_click_whose_place_is_not_named_is_answered_with_how_to_write_it(monkeypatch, call):
    """(Windows 12-26) The model sent the first of these twice before it wrote at=. The first argument is the options."""
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")

    class App:
        def click(self, options=None, *, at, window=None, force_pointer=False):
            raise AssertionError("it cannot be called so")

    with pytest.raises(TypeError) as refused:
        eval(call, {"app": App(), "p": (28, 25), "ClickOption": dict})
    error = "TypeError: App.click()" + str(refused.value).split("click()", 1)[1]
    text, driver = await _refused(error)
    assert error in text and CLICK_PLACE in text and driver.looks == []
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "darwin")
    assert CLICK_PLACE not in (await _refused(error))[0]


async def test_another_error_of_a_click_gets_no_advice_on_its_place(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    assert CLICK_PLACE not in (await _refused("ComputerUseError: click: the window changed\nEffect: none"))[0]


async def test_a_text_that_says_the_same_in_a_result_that_worked_gets_no_advice(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    error = "ComputerUseError: window reference is unknown or belongs to an expired session"
    assert OLD_REFERENCE not in (await _refused(error, success=True))[0]


async def test_an_input_whose_effect_is_not_none_gets_no_read():
    driver = LookingDriver()
    agent, toolkit, _ = await looking(driver)

    async def possible(name, inputs):
        error = "ComputerUseError: this App has no delivered input context\nEffect: possible"
        return SimpleNamespace(data={"content": error}, error=error, success=False)

    driver.call = possible
    toolkit = SimpleNamespace(call=possible, connection=SimpleNamespace(call=driver.connection_call))
    agent._refresh_apps(toolkit)
    agent.ledger.plan()
    out = await toolkit.call("computer_use", {"title": "t", "code": KEY})
    assert UNREAD_READ not in out.data["content"] and driver.looks == []


async def test_the_gate_sees_the_new_read_as_the_model_does():
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    outs = await reply(agent, toolkit, by_name(old["7"]))
    assert len(agent._authorize.seen) == 1 and agent._authorize.seen[0] in outs[0]


async def test_no_new_read_for_an_agent_that_does_not_note_what_a_reply_was_planned_on():
    """The classic agent has no PlanningRail: a new read would make the old numbers of the reply's next call pass."""
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    agent.ledger._planned = None
    for _ in range(2):
        assert said(await toolkit.call("computer_use", {"title": "t", "code": by_name(old["7"])})) == STALE_IDS
    assert driver.looks == [] and driver.pressed == []


async def test_a_pause_ends_the_new_read_and_the_app_is_not_read_after_it():
    """The person may quit the app while the run is paused; a read by its name would open it again."""
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    paused = asyncio.Event()

    async def held():
        await paused.wait()
        return "pause"

    async def may_look(code):
        paused.set()
        await asyncio.sleep(0.05)  # the wait for the resume
        return None

    agent._authorize.held, agent._authorize.may_look = held, may_look
    (out,) = await reply(agent, toolkit, by_name(old["7"]))
    assert out.startswith(STALE_IDS) and "paused" in out and READ_FOR_YOU not in out
    await asyncio.sleep(0.1)
    assert driver.looks == []


async def test_a_new_read_that_is_not_given_still_holds_back_the_replys_other_calls():
    """The driver's refusal is lifted by the read itself, whether or not the model gets its text."""
    driver = LookingDriver()
    agent, toolkit, old = await looking(driver)
    driver.shown = "App: Calculator\nno tree"
    outs = await reply(agent, toolkit, by_name(old["7"]), KEY)
    assert len(driver.looks) == 1 and driver.keys == []
    assert outs == [STALE_IDS, PLANNED_BEFORE]


async def test_a_new_task_is_not_held_back_by_the_last_ones_reply():
    agent, _, _ = await looking(LookingDriver())
    agent.ledger.plan()
    agent.ledger.reread_started()
    assert agent.ledger.superseded()
    agent.ledger.new_task()
    assert not agent.ledger.superseded()


# --- in the agent the product runs, built as it is there --------------------------------------------------------------

@pytest.fixture
def needs_computer_use():
    pytest.importorskip("computer_use_agent")
    pytest.importorskip("mcp")


async def _task(code, answer, extra=None):
    """One task through the bridge's Session and the default agent's own ``_build``; only the driver and the model
    are stand-ins. What the model was told of ``code``."""
    from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
    from .test_session import Overlay
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    first = tool_reply(("computer_use", {"title": "Open the folder", "code": code, **(extra or {})}))
    model = ScriptedModel([first, text_reply("Done")])
    agent = JiuwenAgent(model.env)
    agent._agent = agent._build()
    agent._agent.toolkit.connection = Connection(answer)
    overlay = Overlay(agent, confirm=False)
    try:
        await overlay.start()
        async with asyncio.timeout(10):
            while not overlay.of("done"):
                assert not overlay.of("failed"), overlay.of("failed")
                await asyncio.sleep(0.01)
        return next(str(m["content"]) for m in model.requests[1]["messages"] if m.get("role") == "tool")
    finally:
        await overlay.session.close()
        await agent.close()
        model.close()


async def test_the_agent_the_product_runs_reads_the_window_again_for_a_refused_number(needs_computer_use):
    ran = []

    def driver(name, inputs):
        ran.append(inputs.get("code", ""))
        if ".read(" in ran[-1]:
            return "Tree: full\n1 window Notepad\n\t9 button Save"
        return "'Notepad' 1 window(s)"

    told = await _task('computer.app("Notepad").element(9).click()', driver)
    assert "Not run: this code names an element number" in told
    assert READ_FOR_YOU.strip()[:40] in told and "9 button Save" in told
    assert not any(".click(" in code for code in ran)  # the refused click is not sent


async def test_the_agent_the_product_runs_says_the_rest_of_what_a_failed_call_needs(needs_computer_use, monkeypatch):
    """The other answers to a failed call, each through the default agent's own build as well."""
    def driver(name, inputs):
        code = inputs.get("code", "")
        if ".read(" in code:
            return "Tree: full\n1 window Notepad\n\t9 button Save"
        if "press_key" in code:
            return RuntimeError("ComputerUseError: app 'Notepad' has no delivered input context\nEffect: none")
        return "'Notepad' 1 window(s)"

    # Only real_agent's own look at the system: the rest of the bridge runs as on this one.
    monkeypatch.setattr("openskydive_bridge.real_agent.sys", SimpleNamespace(platform="win32"))
    told = await _task('computer.app("Notepad").press_key("enter")', driver)
    assert WINDOW_FOR_KEYS in told and UNREAD_READ.strip()[:40] in told and "9 button Save" in told
    told = await _task('computer.app("Notepad").press_key("enter")', driver, extra={"app": "Notepad"})
    assert 'computer_use has no argument "app"' in told
