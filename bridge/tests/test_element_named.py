"""Every way a step's code can name an element by its number: the gate reads what the app shows on it."""

import pytest

from openskydive_bridge.authorizer import MENU_CLOSES
from openskydive_bridge.element_labels import ElementLabels
from openskydive_bridge.gate import needs_confirmation

from .test_always_ask import authorizer_for
from .test_session import Overlay, Scripted

APP = 'app = computer.app("Mail")\n'
TREE = 'Window 0: "Mail"; window=0\nTree: full\n\t4 text field Body\n\t5 button Send\n\t6 button Open\n\t7 button 确定\n\t8 button +¥30\n'
NAMED = [
    "app.element(5).click()",
    "app.element( 5 ).click()",
    "app.element(5, window=1).click()",
    "app.element(5, timeout_ms=5000).click()",
    "app.element(5, fresh=True).click()",
    "app.element(target=5).click()",
    "app.element(window=1, target=5).click()",
    "app.element(\n    5,\n    window=1,\n).click()",
    "app.element(5,).click()",
    "app.element(*[5]).click()",
    "app.element(**{'target': 5}).click()",
    "app.element(VisualRef(5)).click()",
    "n = 5\napp.element(n).click()",
    "for n in (6, 5):\n    app.element(n, window=1).click()",
    "for n in range(4, 7):\n    app.element(n).click()",
    "steps = {'last': 5}\napp.element(steps['last']).click()",
    "find = app.element\nfind(5).click()",
    "app.element(6).click()\napp.element(5, window=1).click()",
    "app.element(5).click(",  # does not parse
    "# app.element(5)\napp.element(6).click()",
]


def labels() -> ElementLabels:
    seen = ElementLabels()
    seen.saw(TREE)
    return seen


def asks(code: str) -> bool:
    return needs_confirmation("Continue", APP + code, label=labels().of(APP + code))


@pytest.mark.parametrize("code", NAMED)
def test_a_send_button_is_asked_about_however_its_number_is_written(code):
    assert asks(code)


@pytest.mark.parametrize("number", [7, 8])
def test_a_confirm_and_a_price_button_are_too(number):
    assert asks(f"app.element({number}, window=1).click()") and asks(f"app.element(target={number}).click()")


@pytest.mark.parametrize("code", [
    "app.element(6, window=1).click()",
    "app.element(6, window=5).click()",  # the window's number is not the element's
    "app.element(6, timeout_ms=5).click()",
    "app.element(target=6, window=5).click()",
    "app.element(6).click()\nfor n in range(5):\n    print(n)",
    'app.element("Open").click()\napp.click(at=(1, 2))',
    "n = 6\napp.element(n).click()",
])
def test_another_number_in_the_step_does_not_make_an_ordinary_button_ask(code):
    assert not asks(code)


def test_a_huge_range_is_read_up_to_a_bound():
    assert asks("for n in range(1, 999999999):\n    app.element(n).click()")


async def test_an_option_does_not_hide_the_button_from_the_question():
    async def run(on_event, authorize):
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": "app.read()", "title": "Read"}})
        on_event("tool_result", {"name": "computer_use", "result": TREE})
        await authorize("Continue with the next step", APP + "app.element(5, window=1).click()")
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.session.close()


async def test_a_menu_item_named_with_an_option_is_known_as_one():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw('Window 0: "Notes"; window=0\nTree: full\n\t3 button New\nMenu for window=0: ""\n\t32 menu item Delete\n')
    assert await authorizer("Remove it", 'app = computer.app("Notes")\napp.element(32, window=0).click()') == MENU_CLOSES
    assert questions == []
