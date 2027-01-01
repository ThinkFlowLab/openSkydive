import pytest
from openskydive_bridge.also_changed import note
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
