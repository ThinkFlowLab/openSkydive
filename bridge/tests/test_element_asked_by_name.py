"""A button the gate asks about is asked about when the code names it by its text too, not only by its number.

"Confirm", "确定" and a price are asked about only on a control's label (gate.risky_element): in a title or in code
the same words may mean anything. The label was looked up by number only, so a click on such a button by its name ran
unasked.
Each call here goes through the run's own Authorizer, after a read of the app; the last test goes through the rail."""

import time

import pytest

pytest.importorskip("openjiuwen")  # test_call_target_check needs it

from openskydive_bridge.element_labels import ElementLabels  # noqa: E402

from . import test_call_target_check  # noqa: E402
from .driver_fixtures import calculator  # noqa: E402
from .test_always_ask import authorizer_for  # noqa: E402
from .test_call_target_check import APP as CALC, KINDS, Desk, in_a_session  # noqa: E402

APP = 'app = computer.app("Shop")\n'
TREE = ('Window 0: "Shop"; window=0\nTree: full\n\t4 text field Confirm address\n\t5 button Confirm\n\t6 button Open\n'
        '\t7 button 确定\n\t8 button Extra socks +¥30\n\t9 link Red socks $5\n\t11 button Next\n')
PATH = '[{"role": "button", "name": "%s"}]'


async def questions(code: str, *trees: str) -> int:
    authorizer, _, asked = authorizer_for(confirm=True)
    for tree in trees or (TREE,):
        authorizer.saw(tree)
    assert await authorizer("Continue", APP + code) is None
    return len(asked)


@pytest.mark.parametrize("name", ["Confirm", "确定", "Extra socks +¥30"])
@pytest.mark.parametrize("written", ['"%s"', '"%s", window=0', '"%s", fresh=True', 'target="%s"', '["%s"]', PATH,
                                     '["Order", {"name": "%s"}]', '*["%s"]', '**{"target": "%s"}'])
async def test_a_button_is_asked_about_by_its_name_as_by_its_number(name, written):
    assert await questions(f"app.element({written % name}).click()") == 1


@pytest.mark.parametrize("code", [
    'name = "Confirm"\napp.element(name).click()',
    'button = app.element("Confirm")\nbutton.click()',
    'for name in ("Open", "Confirm"):\n    app.element(name).click()',
    'names = {"last": "Confirm"}\napp.element(names["last"]).click()',
    'find = app.element\nfind("Confirm").click()',
    'def press(name):\n    app.element(name).click()\npress("Confirm")',
    'role = "button"\napp.element([{"role": role, "name": "Confirm"}]).click()',
    'path = [{"role": "button", "name": "Confirm"}]\napp.element(path).click()',
    'app.element("Open").click()\napp.element("Confirm").click()',
    'app.element("confirm").click()',  # the driver's lookup by the text in the picture ignores case
    'app.element("Con" + "firm").click()',
    'name = "Con"\napp.element(f"{name}firm").click()',
    'name = "Con" + "firm"\napp.element(name).click()',
    'app.element("CONFIRM".title()).click()',
    'app.element([{"role": "button"}]).click()',  # which button is not said
])
async def test_a_name_that_the_code_works_out_is_asked_about_too(code):
    assert await questions(code) == 1


async def test_a_button_the_run_has_not_read_is_asked_about_by_its_name():
    tree = 'Window 0: "Shop"; window=0\nTree: full\n\t6 button Open\n'
    assert await questions('app.element("Confirm").click()', tree) == 1


@pytest.mark.parametrize("code", [
    'app.element("Open").click()',
    'app.element([{"role": "button", "name": "Next"}]).click()',
    'app.element([{"role": "text_field", "name": "Confirm address"}]).type_text("x")',
    'app.element([{"role": "link", "name": "Red socks $5"}]).click()',  # a price on a link only shows it
    'app.element(["Confirm order", "Next"]).click()',  # the button inside the place named first
    'app.element("Confirm").read()',
    'name = "Open"\napp.element(name).click()\nprint("Confirm next")',
    'for name in ("Open", "Next"):\n    app.element(name).click()',
])
async def test_an_ordinary_control_is_not_asked_about_by_its_name(code):
    assert await questions(code) == 0


@pytest.mark.parametrize("tree", [TREE, TREE.replace("8 button Extra socks +¥30", "8 button Extra socks (+¥30)")])
async def test_a_price_the_tree_shows_on_a_button_of_that_name_is_asked_about(tree):
    code = 'app.element([{"role": "button", "name": "Extra socks"}]).click()'
    assert await questions(code, tree) == ("(+¥30)" in tree)


@pytest.mark.parametrize("role", ["checkBox", "check box", "check_box"])  # the driver takes them for the same
async def test_a_role_is_found_however_the_code_writes_it(role):
    code = f'app.element([{{"role": "{role}", "name": "Gift wrap"}}]).click()'
    assert await questions(code, TREE + "\t12 check box Gift wrap (+$5)\n") == 1


@pytest.mark.parametrize("key", ["role", "name"])
async def test_a_role_or_name_that_is_not_a_text_does_not_stop_the_check(key):
    code = f'app.element([{{"{key}": 0x{"F" * 6000}}}]).click()\napp.element("Confirm").click()'
    assert await questions(code) == 1


@pytest.mark.parametrize("code", [
    f'app.element("{"1," * 300_000}").click()',
    f"names = {[f'Item {n}' for n in range(3_000)]}\nfor name in names:\n    app.element(name).click()",
    "\n".join(f"app.element(x{n}).click()" for n in range(2_000)),
])
def test_long_code_does_not_hold_the_event_loop(code):
    labels = ElementLabels()
    labels.saw("Tree: full\n" + "\n".join(f"\t{n} button Send item {n} now" for n in range(5_000)))
    start = time.perf_counter()
    labels.to_ask_about(code)
    assert time.perf_counter() - start < 1  # about 0.1 s


async def test_a_heading_of_the_same_name_does_not_stand_for_a_button_not_read_yet():
    assert await questions('app.element("Confirm").click()', TREE.replace("button Confirm", "heading Confirm")) == 1


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("target", ["10", '"Confirm"'])
async def test_the_agents_own_rail_asks_either_way(kind, target, monkeypatch):
    shown = calculator().replace("10 button 8 ", "10 button Confirm ")
    monkeypatch.setattr(test_call_target_check, "calculator", lambda: shown)
    notes, asked, _ = await in_a_session(kind, Desk(), monkeypatch, [("Continue", f"{CALC}.element({target}).click()")],
                                         answer=False, change="never")
    assert len(asked) == 1 and notes[0] is not None
