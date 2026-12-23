"""The element check knows the app of an element a call acts on by number, wherever the app's handle was bound.

The driver's worker keeps a call's Python names for the next call, and its own prompt teaches the model to keep
them ("Preserve bindings across replies": ``app = computer.app("Notes")`` once, ``app.element(12).click()`` later).
A check that knows only ``computer.app(<literal>)`` written in the same call skips those calls. Here a run's calls go
through each agent's rail and, when let through, through its own call path to a stand-in driver, so the bridge
sees which calls ran; the Calculator then changes, and a later call by number must be checked against it.
"""

from types import SimpleNamespace

import pytest

from .driver_fixtures import calculator
from .test_call_target_check import APP, EIGHT, Desk, agent_with_rail, through_rail
from .test_session import Overlay, Scripted

pytest.importorskip("openjiuwen")

KINDS = ["jiuwen", "classic"]
BIND = 'app = computer.app("计算器")\nprint(app.read())'
CHANGED = "link Terms"


class Driver(Desk):
    """Desk, whose dispatched calls succeed, unless their code raises."""

    def __init__(self, to=CHANGED):
        super().__init__(to)
        self.dispatched: list[str] = []

    async def dispatch(self, name, inputs):
        self.dispatched.append(inputs["code"])
        ok = "raise" not in inputs["code"]
        return SimpleNamespace(success=ok, data={"content": "ok" if ok else "Traceback: RuntimeError"},
                               error=None if ok else "RuntimeError")


def read_of(app: str, number: int = EIGHT, options: str = "") -> str:
    return f"computer.app({app}).element({number}{options}).read()"


CALC = '"计算器"'


async def run_steps(kind, monkeypatch, steps, driver=None):
    """Each step: ("call", code), ("change",) the Calculator's element 10 changes, ("renew",) a new driver session.
    Returns the notes of the calls (None: let through) and the driver."""
    driver = driver or Driver()
    agent, rail = agent_with_rail(kind, driver, monkeypatch)
    notes = []

    async def run(on_event, authorize):
        agent._authorize = authorize
        agent._on_event = on_event
        tree = calculator()
        on_event("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": tree}]}})
        agent.ledger.given(f"{APP}.read()", tree)
        for step in steps:
            if step[0] == "change":
                driver.changed = True
            elif step[0] == "renew":
                agent.session += 1
                agent.ledger.given(f"{APP}.read()", tree)
            else:
                note = await through_rail(rail, "Step", step[1])
                notes.append(note)
                if note is None:
                    await agent._toolkit.call("computer_use", {"title": "Step", "code": step[1]})
        return "done"

    overlay = Overlay(Scripted(run), confirm=True)
    await overlay.start()
    await overlay.until("done")
    return notes, driver


def changed(note) -> bool:
    return note is not None and CHANGED in note


@pytest.mark.parametrize("kind", KINDS)
async def test_a_handle_bound_in_an_earlier_call_is_checked(kind, monkeypatch):
    notes, driver = await run_steps(kind, monkeypatch, [("call", BIND), ("change",), ("call", "app.element(10).click()")])
    assert notes[0] is None and changed(notes[1]), notes
    assert read_of(CALC) in driver.reads


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("code", [
    "b = app\nb.element(10).click()",  # an alias
    "app.element(10, fresh=True).click()",  # keywords of element
    "app.element(10, window=0).click()",
    "app.element(target=10).click()",
    "x = 1\napp.element(10).click()\napp = computer.app(name)",  # a use before a rebinding: the old binding
])
async def test_shapes_through_a_remembered_handle_are_checked(kind, monkeypatch, code):
    notes, driver = await run_steps(kind, monkeypatch, [("call", BIND), ("change",), ("call", code)])
    assert changed(notes[1]), (code, notes)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("code", [
    'with computer.app("计算器") as a:\n    a.element(10).click()',
    'a: object = computer.app("计算器")\na.element(10).click()',
    'c = computer\nc.app("计算器").element(10).click()',
    'computer.app(name="计算器").element(10).click()',
    'a = computer.app(name)\na = computer.app("计算器")\na.element(10).click()',  # rebinding, in order
])
async def test_shapes_bound_in_the_same_call_are_checked(kind, monkeypatch, code):
    notes, driver = await run_steps(kind, monkeypatch, [("change",), ("call", code)])
    assert changed(notes[0]), (code, notes)


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_kept_from_an_earlier_call_is_checked(kind, monkeypatch):
    steps = [("call", 'e = computer.app("计算器").element(10)'), ("change",), ("call", "e.click()")]
    notes, driver = await run_steps(kind, monkeypatch, steps)
    assert notes[0] is None and changed(notes[1]), notes


@pytest.mark.parametrize("kind", KINDS)
async def test_the_element_is_read_with_its_own_options(kind, monkeypatch):
    notes, driver = await run_steps(kind, monkeypatch, [("call", BIND), ("call", "app.element(10, window=0).click()")])
    assert read_of(CALC, options=", window=0") in driver.reads, driver.reads


# ---- bindings that no longer hold: not used (the call is left as on main, and logged by its shape) ---------------

@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("between", [
    [("renew",)],  # a new driver session: the worker's names are gone
    [("call", "app = computer.app(name)")],  # rebound to an app this cannot name
    [("call", "app = None")],
    [("call", 'app = computer.app("Notes")\nraise RuntimeError')],  # failed: which binding holds is not known
    [("call", "for app in apps:\n    pass")],
])
async def test_a_binding_that_no_longer_holds_is_not_used(kind, monkeypatch, between):
    driver = Driver()
    steps = [("call", BIND), *between, ("change",), ("call", "app.element(10).click()")]
    notes, driver = await run_steps(kind, monkeypatch, steps, driver)
    assert read_of(CALC) not in driver.reads, (between, driver.reads)
    assert notes[-1] is None


@pytest.mark.parametrize("kind", KINDS)
async def test_a_call_that_was_not_run_binds_nothing(kind, monkeypatch):
    # The first call is refused (its element changed), so its binding never reached the worker.
    steps = [("change",), ("call", 'b = computer.app("计算器")\nb.element(10).click()'),
             ("call", "b.element(10).click()")]
    notes, driver = await run_steps(kind, monkeypatch, steps)
    assert changed(notes[0]) and notes[1] is None
    assert driver.reads.count(read_of(CALC)) == 1


# ---- the resolver alone: forms the code checks may refuse before it is reached ---------------------------------

def test_the_resolver_follows_every_form_in_order():
    from openskydive_bridge.app_bindings import App, Element, resolve

    def found(code, names=None):
        return [(e.app, e.number, e.options) for e in resolve(code, names).elements]

    assert found('(a := computer.app("X")).element(1).click()') == [("X", 1, ())]
    assert found('del a\na.element(1).click()', {"a": App("X")}) == []
    assert found('a.element(1).click()\na = computer.app("Y")\na.element(2).click()', {"a": App("X")}) == [
        ("X", 1, ()), ("Y", 2, ())]
    assert found('if ok:\n    a = computer.app("Y")\na.element(1).click()', {"a": App("X")}) == []
    assert found('if ok:\n    a = computer.app("X")\nelse:\n    a = computer.app("X")\na.element(1).click()') == [
        ("X", 1, ())]
    assert found('for i in r:\n    a.element(1).click()\n    a = computer.app("Y")', {"a": App("X")}) == []
    assert found('try:\n    a = computer.app("Y")\nexcept E:\n    pass\na.element(1).click()', {"a": App("X")}) == []
    assert found('def f(a):\n    a.element(1).click()\nf(x)', {"a": App("X")}) == []
    assert found('def f():\n    b = computer.app("Y")\nb.element(1).click()') == []
    assert found('import computer\ncomputer.app("X").element(1).click()') == []
    assert found('e = computer.app("X").element(3, window=1)\nprint(e.read())\nf = e\nf.click()') == [
        ("X", 3, (("window", 1),))]
    assert found('computer.app("X").element(1)') == []  # made, not acted on
    assert found('click(computer.app("X").element(1))') == [("X", 1, ())]  # passed on: acted on
    assert found('computer.app("X").element("Send").click()') == []
    assert resolve('computer.app("X").element(n).click()\napp.element(2).click()').unresolved == {
        "computed_number": 1, "app_not_resolved": 1}
    assert resolve('computer.app(name).element(2).click()').unresolved == {"app_not_a_literal": 1}
    assert resolve('a = computer.app("X")').names == {"a": App("X")}
    assert resolve('e = computer.app("X").element(2)').names == {"e": Element("X", 2)}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("first", [
    'app = computer.app("计算器")\napp.element(10).click(ClickOption(count=2))\nx = VisualRef(1)',
    "ClickOption(count=2)\nraise RuntimeError()",  # a failed call that did not assign computer
])
async def test_a_call_using_the_driver_s_constructors_leaves_later_calls_checked(kind, monkeypatch, first):
    notes, _ = await run_steps(kind, monkeypatch, [("call", BIND), ("call", first), ("change",),
                                                   ("call", 'computer.app("计算器").element(10).click()')])
    assert changed(notes[-1]), notes
