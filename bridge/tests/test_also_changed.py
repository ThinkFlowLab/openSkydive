import pytest
from openskydive_bridge.also_changed import MENU_CLOSED, menu_closed, menu_ticks, note
from openskydive_bridge.element_labels import ElementLabels, tree_labels

ACTIONS = 'Secondary Actions: "Invoke.Invoke"'
FORM = """Tree: {kind}
0 window Booking
	1 list (focusable) Guests
		2 list item (selectable) "Mia, Rome", {actions}
	3 combo box (text-input, {open}) Hotel, Value: {hotel}, {actions}
		4 list (focusable) Hotel
			5 list item (selectable) Lido, {actions}
	6 edit (text-input) Nights, Value: {nights}
	7 container Meal
		8 radio button ({none}) None, Value: <unavailable>, {actions} | 9 radio button ({full}) Full board, Value: <unavailable>, {actions}
	10 checkbox ({pets}) Pets, Value: <unavailable>, {actions}
	11 edit (read-only) Total, Value: {total}
	12 button Save"""
BEFORE = dict(actions=ACTIONS, kind="full", open="expanded", hotel="Astoria", nights="4", none="selectable", full="selected", pets="on", total="400")


def told(pressed, **after):
    labels = ElementLabels()
    labels.saw(FORM.format(**BEFORE))
    return note(tree_labels(FORM.format(**{**BEFORE, "kind": "diff", **after})), labels.latest, pressed)


def test_a_choice_that_puts_other_fields_back_is_told():
    said = told([5], open="collapsed", hotel="Lido", nights="1", none="selected", full="selectable", pets="off", total="90")
    assert "Nights is now 1 (it was 4)" in said and "None is now chosen" in said and "Pets is now off (it was on)" in said
    assert "Hotel" not in said and "Total" not in said and "Full board" not in said


@pytest.mark.parametrize("pressed, after", [
    ([5], dict(hotel="Lido")),  # only what was asked for
    ([9], dict(none="selected", full="selectable")),  # one radio button always clears the other
    ([8], dict(none="selected", full="selectable")),
    ([6], dict(nights="5", total="500")),  # a field that the program fills in itself
    ([2], dict(hotel="Lido", nights="1", pets="off")),  # another record was opened
    ([12], dict(hotel="", nights="", pets="off")),  # a button
    ([10], dict(pets="off", open="collapsed")),
])
def test_other_changes_are_not(pressed, after):
    assert told(pressed, **after) == ""


def test_typing_and_ticking_count_too():
    assert "Pets is now off" in told([6], nights="5", pets="off") and "Nights is now empty (it was 4)" in told([10], pets="off", nights='""')


def test_a_field_that_was_not_seen_before_is_left_out():
    assert note(tree_labels(FORM.format(**{**BEFORE, "hotel": "Lido"})), lambda number: "", [5]) == ""


def test_the_model_reads_the_note_after_the_changes(monkeypatch):
    from .test_live_brain import SYSTEM, act, ask, brain, png, result, sent

    b = brain([[act(1, "look", app=2)], [act(2, "click", app=2, title="Choose Lido", element=5)], [act(3, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": "Move me to the Lido and change nothing else"}]
    ask(b, history)
    history += result("c1", FORM.format(**BEFORE), png(1001, 501))
    ask(b, history)
    history += result("c2", FORM.format(**{**BEFORE, "kind": "diff", "hotel": "Lido", "pets": "off"}), png(1001, 501))
    ask(b, history)
    read = [item for item in sent() if "Pets is now off (it was on)" in str(item)]
    assert len(read) == 1 and str(read[0]).index("Tree: diff") < str(read[0]).index("Pets is now off")


MENU = """Tree: {kind}
0 window Notes
	1 menu bar
		2 menu item (focusable, {file}) File, {actions}
		3 menu item (focusable, {view}) View, {actions}"""
OPEN = dict(kind="full", file="expanded", view="collapsed", actions=ACTIONS)


@pytest.mark.parametrize("pressed, after, closed", [
    ([], dict(file="collapsed"), True),  # a click at a point
    ([9], dict(file="collapsed"), True),
    ([2], dict(file="collapsed"), False),  # its own title closes it and chooses nothing
    ([], dict(view="expanded", file="collapsed"), False),  # another menu opened
    ([], dict(), False),
])
def test_a_menu_that_closed_is_told(pressed, after, closed):
    labels = ElementLabels()
    labels.saw(MENU.format(**OPEN))
    said = menu_closed(tree_labels(MENU.format(**{**OPEN, "kind": "diff", **after})), labels.latest, pressed)
    assert said == (MENU_CLOSED if closed else "")


@pytest.mark.parametrize("was, now, said", [
    ("on, ", "", "Status bar is now off (it was on)."), ("", "on, ", "Status bar is now on (it was off)."), ("on, ", "on, ", ""), ("", "", "")])
def test_a_tick_that_changed_since_the_menu_was_last_open_is_told(was, now, said):
    menu = "Tree: diff\n+\t22 menu (focusable) View\n+\t\t24 menu item ({0}focusable) Status bar\n+\t\t28 menu item ({0}focusable) Status bar"
    labels = ElementLabels()
    labels.saw(menu.format(was).replace("diff", "full"))
    labels.saw("Tree: diff\nRemoved element IDs: 22, 24, 28\n 0 window Notes")
    assert menu_ticks(tree_labels(menu.format(now)), labels.latest) == said


def test_another_item_with_the_same_number_has_no_tick_to_compare():
    after = {24: ["menu item (focusable) Word wrap"]}
    assert menu_ticks(after, lambda number: "menu item (on, focusable) Status bar") == ""


@pytest.mark.parametrize("step, told_so", [
    (dict(name="click", title="Choose PDF", at=[500, 500]), True), (dict(name="key", title="Close the menu", key="Escape"), False)])
def test_only_a_click_can_have_chosen_an_item(step, told_so):
    from .test_live_brain import SYSTEM, act, ask, brain, png, result, sent

    b = brain([[act(1, "look", app=2)], [act(2, step.pop("name"), app=2, **step)], [act(3, "look", app=2)]])
    history = [SYSTEM, {"role": "user", "content": "Export this as a PDF"}]
    ask(b, history)
    history += result("c1", MENU.format(**OPEN), png(1001, 501))
    ask(b, history)
    history += result("c2", MENU.format(**{**OPEN, "kind": "diff", "file": "collapsed"}), png(1001, 501))
    ask(b, history)
    assert any(MENU_CLOSED in str(item) for item in sent()) is told_so
