"""Typing right after a click on a text field goes to that field itself, whichever window the driver takes as current.

A click into a browser's address bar opens a list of suggestions. The driver lists it as a second window and says that
the current one is unknown, so the plan refused to type, although the app says that the clicked field has the focus.
"""

import pytest

from openskydive_bridge.plan_runner import RENUMBERED, PlanRun, Reply

from .test_plan_input_own_way import Clock, Form, Hands, click_in, run, tree_text, type_there

LIST = 'Window 3: "" (modal unknown, parent=0); window=3\n'
SEARCH = {"kind": "click", "title": "Search", "element": 30, "label": "button Search", "expect": tree_text("Found 3")}


class Page(Form):
    """A form whose first click opens another window of the app, as the driver writes both."""

    def __init__(self, *names, opens=LIST, current="", **options):
        super().__init__(*(names or ("Address",)), **options)
        self.opens, self.current, self.open, self.codes, self.risky = opens, current, False, [], []

    def tree(self):
        tree = super().tree()
        if not self.open:
            return tree
        body = tree.split("Tree: full\n", 1)[1]
        unknown = "" if self.current or "(current" in self.opens else "Current window: unknown\n"
        return f'App: "Form".\n{unknown}Tree: full\nWindow 0:{self.current}; window=0\n{body}{self.opens}'

    async def read(self, code):
        reply = await super().read(code)
        return reply if reply.text else Reply(False, "no such element")

    async def act(self, title, code, *, risky=False, ready=None):
        reply = await super().act(title, code, risky=risky, ready=ready)
        self.codes.append(code.split(").", 1)[1])
        self.risky.append(risky)
        self.open = self.open or "click" in code
        return reply


CLICK = click_in(10, "Address", {"kind": "screen_change"})
TYPE = type_there("gold price", "Address: gold price")


@pytest.mark.parametrize("window", [0, None])
@pytest.mark.parametrize("check", [{"kind": "screen_change"}, "Address focused"])
@pytest.mark.parametrize("current", ["", " (current)"])
async def test_text_goes_to_the_clicked_field_itself(window, check, current):
    page = Page(current=current)
    typed = {name: value for name, value in TYPE.items() if name != "window" or window is not None}
    outcome, _ = await run(page, click_in(10, "Address", check), typed, SEARCH, app="Form")
    assert outcome.finished and page.codes[1] == 'element(10).type_text("gold price")'
    assert page.fields[10][1] == "gold price" and page.risky == [False] * 3


async def test_more_text_and_a_wait_after_the_click_go_there_too():
    page = Page()
    wait = {"kind": "wait", "title": "Wait", "seconds": 1, "expect": {"kind": "none"}}
    outcome, _ = await run(page, CLICK, wait, type_there("gold ", "gold"), type_there("price", "gold price"), SEARCH,
                           app="Form")
    assert outcome.finished and page.codes[1:3] == ['element(10).type_text("gold ")', 'element(10).type_text("price")']


@pytest.mark.parametrize("key", ["enter", "a", "5"])
async def test_a_key_is_still_refused_while_the_current_window_is_unknown(key):
    page = Page()
    outcome, _ = await run(page, CLICK, {"kind": "key", "title": "Key", "text": key, "window": 0,
                                         "expect": tree_text("Found 3")}, app="Form")
    assert len(page.codes) == 1 and "cannot be told" in outcome.text


def moved(page):
    page.focus = 11


def gone(page):
    page.fields = {11: page.fields[11]}


def another(page):
    page.fields[10][0] = "Password hint"


def no_field(page):
    whole = page.tree
    page.tree = lambda: whole().replace("10 edit (text-input, reports focus)", "10 button (reports focus)")


@pytest.mark.parametrize("change", [moved, gone, another, no_field])
async def test_a_field_that_moved_changed_or_went_gets_nothing(change):
    page = Page("Address", "Note")
    act = page.act

    async def then_change(title, code, **options):
        reply = await act(title, code, **options)
        if len(page.codes) == 1:
            change(page)
        return reply

    page.act = then_change
    outcome, _ = await run(page, CLICK, TYPE, app="Form")
    assert len(page.codes) == 1 and not outcome.complete
    assert all(value == "" for _, value in page.fields.values())


async def test_a_click_that_opened_another_field_types_there_as_before_while_the_window_is_known():
    # A search button drawn as a field, which opens the real one: the window named is current, so the text goes to it.
    page = Page("Address", "Search", current=" (current)")
    act = page.act

    async def opens_another(title, code, **options):
        reply = await act(title, code, **options)
        page.focus = 11
        return reply

    page.act = opens_another
    await run(page, CLICK, type_there("gold", "Search: gold"), SEARCH, app="Form")
    assert page.codes[1] == 'type_text("gold", window=0)' and page.fields[11][1] == "gold"


@pytest.mark.parametrize("opens", [
    'Window 3: "Sign in" (current, reports input, modal, parent=0); window=3\n',
    'Window 3: "Sign in" (modal, parent=0); window=3\n',
    'Blocked by: 3\nWindow 3: "Sign in" (parent=0); window=3\n',
    'Window 3: "Sign in" (current, parent=0); window=3\n',
])
async def test_a_dialog_after_the_click_stops_the_text(opens):
    page = Page(opens=opens)
    outcome, _ = await run(page, CLICK, TYPE, app="Form")
    assert not any("type_text" in code for code, risky in zip(page.codes, page.risky) if not risky)
    assert page.fields[10][1] == "" and not outcome.complete


async def test_a_dialog_that_comes_while_the_user_is_asked_stops_the_text():
    page = Page()
    act = page.act

    async def asked(title, code, *, risky=False, ready=None):
        async def then_a_dialog():
            if "type_text" in code:
                page.opens = 'Window 3: "Sign in" (modal, parent=0); window=3\n'
                clock.now += 60
            await ready()

        return await act(title, code, risky=risky, ready=then_a_dialog if ready else None)

    page.act, clock = asked, Clock()
    outcome = await PlanRun(page, clock=clock, sleep=clock.sleep)({"app": "Form", "steps": [CLICK, TYPE]})
    assert page.fields[10][1] == "" and "dialog" in outcome.text


async def test_a_password_field_is_still_asked_about():
    page = Page("Password", "Name")
    whole = page.tree
    page.tree = lambda: whole().replace(") Password", ") Password, Protected: true")
    click = click_in(10, "Password", {"kind": "screen_change"})
    await run(page, click, type_there("made-up", "Password"), app="Form")
    assert page.codes[1].startswith("element(10).type_text") and page.risky[1] is True


@pytest.mark.parametrize("window", [0, None])
@pytest.mark.parametrize("current", ["", " (current)"])
async def test_a_focus_that_went_on_to_a_password_field_is_asked_about_or_stops(window, current):
    page = Page("Name", "Password", current=current)
    whole, act = page.tree, page.act
    page.tree = lambda: whole().replace(") Password", ") Password, Protected: true")

    async def goes_on(title, code, **options):
        reply = await act(title, code, **options)
        page.focus = 11
        return reply

    page.act = goes_on
    typed = {name: value for name, value in type_there("made-up", "x").items() if name != "window" or window == 0}
    await run(page, click_in(10, "Name", {"kind": "screen_change"}), typed, app="Form")
    assert page.fields[10][1] == "" and page.risky[1:] in ([], [True])
    assert bool(page.risky[1:]) is (window is None or bool(current))  # refused only for the window that is not known


async def test_beside_a_password_field_text_for_the_clicked_field_is_not_asked_about():
    # The user agreed to this: the text goes to that field by its number, and cannot land in the other one.
    page = Page("Name", "Password")
    whole = page.tree
    page.tree = lambda: whole().replace(") Password", ") Password, Protected: true").replace(
        "Tree: full\n", "Tree: full\n1 window (reports focus) Form\n")
    await run(page, click_in(10, "Name", {"kind": "screen_change"}), type_there("Kai", "Name: Kai"), app="Form")
    assert page.codes[1] == 'element(10).type_text("Kai")' and page.risky == [False, False]
    assert page.fields[10][1] == "Kai" and page.fields[11][1] == ""


async def test_no_field_was_clicked_so_nothing_is_guessed():
    page = Page()
    page.focus = 10
    outcome, _ = await run(page, SEARCH, TYPE, app="Form")
    assert len(page.codes) == 1 and "cannot be told" in outcome.text


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("window", [None, 0])
async def test_after_a_reset_of_the_driver_the_clicked_number_is_not_used(window, paused):
    # Two fields of one name: the new session may give the clicked one's number to the other. No later step names a
    # number, which would stop the plan by itself.
    page, hands, clock = Page("Name", "Name", current=" (current)"), Hands(), Clock()
    act = page.act

    async def then_a_reset(title, code, **options):
        reply = await act(title, code, **options)
        hands.ids_current = lambda app: False
        hands.count += paused
        return reply

    page.act = then_a_reset
    typed = {name: value for name, value in type_there("Kai", "Name: Kai").items() if name != "window" or window == 0}
    outcome = await PlanRun(page, clock=clock, sleep=clock.sleep, watch=hands)(
        {"app": "Form", "steps": [click_in(10, "Name", {"kind": "screen_change"}), typed]})
    assert len(page.codes) == 1 and RENUMBERED in outcome.text
    assert [value for _, value in page.fields.values()] == ["", ""]


@pytest.mark.parametrize("window", [None, 0])
async def test_after_a_reset_while_the_user_is_asked_the_clicked_number_is_not_used(window):
    page, hands, clock = Page("Password", "Password"), Hands(), Clock()
    whole, act = page.tree, page.act
    page.tree = lambda: whole().replace(") Password", ") Password, Protected: true")

    async def asked(title, code, *, risky=False, ready=None):
        async def then_a_reset():
            if "type_text" in code:
                hands.ids_current = lambda app: False
            await ready()

        return await act(title, code, risky=risky, ready=then_a_reset if ready else None)

    page.act = asked
    typed = {name: value for name, value in type_there("made-up", "x").items() if name != "window" or window == 0}
    outcome = await PlanRun(page, clock=clock, sleep=clock.sleep, watch=hands)(
        {"app": "Form", "steps": [click_in(10, "Password", {"kind": "screen_change"}), typed]})
    assert page.codes == ["element(10).click()"] and RENUMBERED in outcome.text


async def test_a_pause_after_the_click_is_looked_at_again():
    page, hands, clock = Page("Address", "Note"), Hands(), Clock()
    read = page.read

    async def the_user_moves_the_focus(code):
        reply = await read(code)
        if page.codes and not hands.count:
            hands.count, page.focus, page.fields[11][1] = 1, 11, "mine"
        return reply

    page.read = the_user_moves_the_focus
    await PlanRun(page, clock=clock, sleep=clock.sleep, watch=hands)({"app": "Form", "steps": [CLICK, TYPE]})
    assert len(page.codes) == 1 and page.fields[10][1] == "" and page.fields[11][1] == "mine"
