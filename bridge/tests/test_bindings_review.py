"""Review of the element check's resolver and of reads of one element (re-review, 12-22).

A result can hold a read of one element and then a whole window (``print(app.element(26).read())`` and a click
in one call): only the element's part is the element alone. And the resolver must not name an app it cannot be
sure of: a wrong app is worse than none, since its element would be read and judged in the wrong app.
"""

import asyncio
import time
from types import SimpleNamespace

import pytest

from openskydive_bridge import element_check
from openskydive_bridge.app_bindings import App, Bindings, resolve
from openskydive_bridge.authorizer import MENU_CLOSES
from openskydive_bridge.element_check import ElementCheck, Target
from openskydive_bridge.element_labels import ElementLabels, identity, without_element_reads
from openskydive_bridge.gate import _role_and_name
from openskydive_bridge.live_brain import translate
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.task_outcome import TaskOutcome

from .test_always_ask import authorizer_for

CALC = 'Window 0, App: "计算器".\nTree: full\n4 text 85\n21 button 3 | 22 button 4 | 26 button 等于\n'
NEW = 'Window 0, App: "计算器".\nTree: full\n4 text 85\n21 button 7 | 22 button 9 | 26 button 等于\n'
MENU = 'Window 0: "Notes"; window=0\nTree: full\n\t3 button New Note\nMenu for window=0: ""\n\t32 menu item 删除\n'


# ---- 1. a read of one element followed by a whole window ---------------------------------------------------------

def test_a_whole_window_after_an_element_read_still_counts_for_the_result_checks():
    check = TaskOutcome("用计算器把当前显示的数字乘以 3", "计算器")
    check.saw(CALC)
    check.saw("Element 26:\nTree: full\n26 button 等于\n\n" + NEW)
    assert check.digits == {"21": "7", "22": "9"}


def test_a_whole_window_after_an_element_read_still_marks_its_menu():
    labels = ElementLabels()
    labels.saw("Element 3:\nTree: full\n3 button New Note\n\n" + MENU)
    assert labels.in_menu("app.element(32).click()")


async def test_a_menu_item_seen_after_an_element_read_is_not_asked_about():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw("Element 3:\nTree: full\n3 button New Note\n\n" + MENU)
    assert await authorizer("Delete the note", 'computer.app("Notes").element(32).click()') == MENU_CLOSES


# ---- 2. the resolver names no app it cannot be sure of -------------------------------------------------------------

A, B = 'computer.app("A")', 'computer.app("B")'
BASE = {"app": App("A")}


def apps(code, names=None):
    return [(e.app, e.number) for e in resolve(code, names).elements]


@pytest.mark.parametrize("code", [
    f"app = {A}\ndef f():\n    app.element(5).click()\napp = {B}\nf()",  # a use inside a function: when it runs
    f"def g():\n    app = {B}\n    app.element(5).click()\ng()",
])
def test_a_use_inside_a_function_is_not_resolved(code):
    resolved = resolve(code)
    assert resolved.elements == [] and sum(resolved.unresolved.values()) >= 1


@pytest.mark.parametrize("code", [
    "exec(text)\napp.element(5).click()",  # code_check refuses these; the resolver still trusts no name after one
    "setattr(m, n, v)\napp.element(5).click()",
    "x = vars()\napp.element(5).click()",
])
def test_after_a_builtin_that_may_rebind_names_they_are_unknown(code):
    assert apps(code, BASE) == []


@pytest.mark.parametrize("code", [
    "f()\napp.element(5).click()",  # a plain function cannot rebind the worker's names (code_check refuses global)
    "helper(1)\napp.element(5).click()",
    "app.element(4).click(ClickOption(count=2))\nx = VisualRef(1)\napp.element(5).click()",
])
def test_an_ordinary_call_keeps_the_names(code):
    assert apps(code, BASE)[-1] == ("A", 5)


@pytest.mark.parametrize("whole", [True, False])
def test_a_call_with_a_constructor_leaves_computer_known_for_later_calls(whole):
    bindings = Bindings()
    bindings.ran("app = computer.app(3)\napp.element(5).click(ClickOption(count=2))\nx = VisualRef(1)", 1,
                 whole=whole)
    assert apps('computer.app("Notes").element(7).click()', bindings.names(1)) == [("Notes", 7)]
    if whole:
        assert apps("app.element(6).click()", bindings.names(1)) == [(3, 6)]


def test_after_a_live_brain_double_click_the_next_click_is_resolved():
    bindings = Bindings()
    double = translate("click", {"app": 3, "element": 5, "double": True, "title": "x"}, None)["code"]
    bindings.ran(double, 1, whole=True)
    single = translate("click", {"app": 3, "element": 6, "title": "x"}, None)["code"]
    assert apps(single, bindings.names(1)) == [(3, 6)]
    bindings.ran(single, 1, whole=True)
    assert apps('computer.app("Notes").element(7).click()', bindings.names(1)) == [("Notes", 7)]


def test_a_builtin_that_only_looks_keeps_the_names():
    assert apps("print(len(app.read()))\napp.element(5).click()", BASE) == [("A", 5)]


def test_a_function_of_an_earlier_call_that_acts_on_elements_is_logged_when_called():
    bindings = Bindings()
    bindings.ran(f"def press():\n    {A}.element(5).click()", 1, whole=True)
    resolved = resolve("press()", bindings.names(1))
    assert resolved.elements == [] and sum(resolved.unresolved.values()) == 1


@pytest.mark.parametrize("code", [
    f"try:\n    app = {B}\n    boom()\n    app = {A}\nexcept Exception:\n    pass\napp.element(5).click()",
    f"for i in r:\n    app = {B}\n    if c:\n        break\n    app = {A}\napp.element(5).click()",
    f"while c:\n    app = {B}\n    app = {A}\napp.element(5).click()",
    f"with suppress(Exception):\n    boom()\n    app = {B}\napp.element(5).click()",
    f"with open_it() as x:\n    app = {A}\napp.element(5).click()",
])
def test_a_name_bound_inside_try_a_loop_or_with_is_unknown_after_it(code):
    assert apps(code, BASE) == []


def test_a_use_inside_a_with_body_and_its_target_stay_known():
    assert apps(f"with {B} as b:\n    b.element(5).click()\nb.element(6).click()", BASE) == [("B", 5), ("B", 6)]


def test_a_failed_call_leaves_every_name_it_bound_unknown():
    bindings = Bindings()
    bindings.ran(f"app = {A}", 1, whole=True)
    bindings.ran(f"app = {B}\nboom()\napp = {A}", 1, whole=False)
    assert apps("app.element(5).click()", bindings.names(1)) == []


@pytest.mark.parametrize("kind", ["jiuwen", "classic"])
async def test_a_call_whose_transport_fails_binds_nothing_for_sure(kind, monkeypatch):
    pytest.importorskip("openjiuwen")
    from .test_app_bindings import BIND, Driver, agent_with_rail

    driver = Driver()
    agent, _ = agent_with_rail(kind, driver, monkeypatch)
    agent.ledger.given('computer.app("计算器").read()', "Tree: full\n")
    await agent._toolkit.call("computer_use", {"title": "Bind", "code": BIND})
    assert agent._bindings.names(agent.session).get("app") == App("计算器")

    async def broken(name, inputs):
        raise ConnectionError("the driver went away")

    agent._refresher._call = broken
    with pytest.raises(ConnectionError):
        await agent._toolkit.call("computer_use", {"title": "Rebind", "code": 'app = computer.app("Notes")'})
    assert agent._bindings.names(agent.session).get("app") != App("Notes")
    assert agent._bindings.names(agent.session).get("app") != App("计算器")


# ---- 3. the time limit, said as it is --------------------------------------------------------------------------

async def test_a_read_cut_by_the_time_limit_says_so(monkeypatch):
    monkeypatch.setattr(element_check, "READ_BUDGET", 0.05)

    cut = []

    async def paused(code):
        try:
            await asyncio.sleep(1.0)  # as may_look while the run is paused
        finally:
            cut.append(time.get_clock_info("monotonic").resolution)
        return Reply(True, "Element 5:\nTree: full\n5 button Send\n")

    # The loop counts a timer due one clock tick early (15.6 ms on Windows), so the limit can cut a read one tick before
    # the clock reads the limit. Once a read was cut, the clock the check reads is one tick on.
    monkeypatch.setattr(element_check, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + sum(cut[:1])))
    check = ElementCheck(paused, lambda n: ["button Send"], saw_element=lambda r: None, saw=lambda r: None,
                         given_back=lambda: None)
    started = time.monotonic()
    note, _ = await check.before([Target("Notes", 5)])
    assert time.monotonic() - started < 0.5
    assert note is not None and "in time" in note and "paused" in note and "no answer" not in note


# ---- identity: role and name, never a value or a state ------------------------------------------------------------

@pytest.mark.parametrize("role", [
    "container", "container (clickable)", "button (focusable)", "full screen button",
    "text field (text-input)", "menu item", "pop-up button",
])
async def test_empty_value_on_an_unnamed_control_survives_both_click_checks(role: str) -> None:
    whole = f'{role} Actions: "AXShowMenu"'
    single = f'{role} Value: "", Actions: "AXShowMenu"'
    readings = iter([single, whole, 'button Pay, Actions: "AXShowMenu"'])

    async def read(code: str) -> Reply:
        return Reply(True, f"Element 5:\nTree: full\n5 {next(readings)}\n")

    check = ElementCheck(read, lambda n: [whole], saw_element=lambda r: None, saw=lambda r: None,
                         given_back=lambda: None)
    target = Target("Browser", 5)
    note, seen = await check.before([target])
    assert note is None
    assert seen[target] == [single]
    assert await check.after(seen) is None
    assert "Pay" in str(await check.after(seen))


@pytest.mark.parametrize("before, now", [
    ('text field Value: "abc"', 'text field Value: "abcdef"'),  # no name: the value follows the role
    ('text field (focused) Value: ""', 'text field Value: "hello"'),
    ('text field Click: deferred, Value: "a"', 'text field Click: deferred, Value: "b"'),
    ('text field Search, Value: "a"', 'text field Search, Value: "b"'),
])
def test_a_field_whose_value_changed_is_the_same_element(before, now):
    from openskydive_bridge.element_labels import same_element

    assert same_element([before], [now])


@pytest.mark.parametrize("before, now", [
    ('container Actions: "AXShowMenu"', 'container Value: "Pay", Actions: "AXShowMenu"'),
    ('container Actions: "AXShowMenu"', 'container Value: "", Actions: "AXDelete"'),
    ('container Actions: "AXShowMenu"', 'button Value: "", Actions: "AXShowMenu"'),
    ('container Actions: "AXShowMenu"', 'container Pay, Value: "", Actions: "AXShowMenu"'),
    ('button Pay Actions: "AXShowMenu"', 'button Pay Value: "", Actions: "AXShowMenu"'),
    ('menu item Pay Actions: "AXShowMenu"', 'menu item Pay Value: "", Actions: "AXShowMenu"'),
    ('pop-up button Actions: "AXShowMenu"', 'pop up button Value: "", Actions: "AXShowMenu"'),
    ('container Actions: "Delete"', 'container Value: "", Actions: "Delete"'),
    ("button Beta", "button Pay +¥30"),
    ('text field Search, Value: "a"', 'text field Password, Value: "a"'),
    ("button Beta", "link Beta"),
])
def test_a_renamed_or_other_element_is_not_the_same(before, now):
    from openskydive_bridge.element_labels import same_element

    assert not same_element([before], [now])


@pytest.mark.parametrize("words, same", [
    ("button  Pay\tnow", "button Pay now"),
    ("row Paid [24 button Undo]", "row Paid"),
    ("row Paid [34 button Undo]", "row Paid"),
    ("button Pay(2)", "button Pay"),
    ("button Pay, Description: go to it", "button Pay"),
    ('text field Value: "abc"', "text field"),
    ("button (focused) Pay (2)", "button Pay (2)"),
    ('row (selected) Paid, Value: "a" [24 button Undo]', "row Paid"),
])
def test_each_mark_alone_is_left_out_of_what_identifies_an_element(words, same):
    assert identity(words) == same


@pytest.mark.parametrize("line, told", [
    ('button  "Pay  now"', ("button", "Pay now")),
    ("Button Pay, Value: 3", ("button", "Pay")),
    ("button Pay,Value: 3", ("button", "Pay")),
    ("button Pay, Value 3", ("button", "Pay")),
    ("button Pay(on)", ("button", "Pay")),
    ("button (focused) Pay", ("button", "Pay")),
    ("check box [on] Paid", ("check box", "Paid")),
    ("link Pay (a), Description: b (c)", ("link", "Pay")),
    ("button Pay, now", ("button", "Pay, now")),
])
def test_each_mark_alone_is_left_out_of_a_role_and_name(line, told):
    assert _role_and_name(line) == told


# ---- 5. only a driver's read of one element is cut out of a result ------------------------------------------------

def test_page_text_that_looks_like_an_element_head_does_not_cut_a_window():
    window = ('Window 0, App: "Mail".\nTree: full\n4 text Element 3:\nElement 3:\n7 button Send\n'
              '   Element 9:\nTree: full\n8 button Delete\n')
    assert without_element_reads(window) == window.rstrip("\n")


def test_a_driver_element_read_is_still_cut():
    text = "Element 26:\nTree: full\n26 button 等于\n\n" + NEW
    assert "26 button 等于" not in without_element_reads(text).split("Window 0")[0]


# ---- 6. code_check runs before the resolver ------------------------------------------------------------------------

async def test_code_check_refuses_before_the_resolver_reads_any_name(monkeypatch):
    """The resolver trusts that refused code never runs (``global``, ``exec``, classes): screen() must refuse it
    before the element check resolves the call or reads anything."""
    from openskydive_bridge import real_agent

    order = []
    real_check = real_agent.check

    def check(*args, **kwargs):
        order.append("check")
        return real_check(*args, **kwargs)

    def aimed(*args, **kwargs):
        order.append("resolve")
        return [], {}

    monkeypatch.setattr(real_agent, "check", check)
    monkeypatch.setattr(real_agent, "aimed", aimed)
    async def nothing(*code):
        return None

    checker = SimpleNamespace(names=lambda: order.append("names") or {}, stale=lambda code: False, admitted=nothing,
                              paused=nothing)

    async def authorize(title, code, **options):
        order.append("authorize")
        return None

    arguments = {"title": "Step", "code": f"def f():\n    global app\n    app = {B}\nf()\napp.element(5).click()"}
    outcome = await real_agent.screen(arguments, authorize, element_check=checker)
    assert isinstance(outcome, str) and outcome != real_agent.CHECK_FAILED and order == ["check"], (outcome, order)

    order.clear()
    await real_agent.screen({"title": "Step", "code": 'computer.app("A").element(5).click()'}, authorize,
                            element_check=checker)
    assert order.index("check") < order.index("resolve")
