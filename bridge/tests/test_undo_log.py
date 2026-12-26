"""What undo keeps of a typing call: which fields the code types into, what a read of them said, and what is left out."""
import contextlib
import io
from types import SimpleNamespace

import pytest

from openskydive_bridge.live_brain import translate
from openskydive_bridge.plan_steps import Expect, Step, step_code
from openskydive_bridge.undo_log import (MAX_FIELDS, Field, NotKept, UndoLog, Why, may_be_secret, read_code, texts,
                                         typed_fields, whole_or_why, window_title)


def live(**args):
    return translate("type", {"app": 7, "title": "Name", "text": "Ada", **args}, None)["code"]


FUSED = ('app = computer.app(7)\nimport time\napp.element(5).type_text("Ada")\napp.element(6).type_text("2")')


@pytest.mark.parametrize("code, fields, other", [
    pytest.param(step_code("Orders", Step("type", "t", Expect(), element=5, text="Ada")), [("Orders", 5)], False, id="plan step"),
    pytest.param(live(element=5, replace=True), [(7, 5)], False, id="one session"),
    pytest.param(live(element=5, enter=True), [(7, 5)], True, id="and Return"),
    pytest.param(FUSED, [(7, 5), (7, 6)], False, id="two fields in one call"),
    pytest.param(FUSED + "\napp.element(9).click()", [(7, 5), (7, 6)], True, id="and a click"),
    pytest.param(FUSED.replace("(6)", "(5)"), [(7, 5)], False, id="one field twice"),
    pytest.param(live(), [], True, id="where the cursor is"),
    pytest.param('app = computer.app(7)\nn = 5\napp.element(n).type_text("Ada")', [], True, id="a number worked out"),
    pytest.param('t = "Ada"\ncomputer.app(7).element(5).type_text(t)', [], True, id="a text worked out"),
    pytest.param('computer.app(7).element(5, window=0).type_text("Ada")', [], True, id="with an option"),
    pytest.param('computer.app(7).element(5).type_text("a")\ncomputer.app(8).element(6).type_text("b")', [], True, id="two apps"),
    pytest.param("computer.app(7).element(5).click()", [], True, id="a click"),
    pytest.param("computer.app(7).element(5).type_text(", [], True, id="no Python"),
])
def test_the_fields_a_call_types_into_and_whether_it_does_more(code, fields, other):
    assert typed_fields(code, {}) == (fields, other)


def test_a_field_of_an_app_that_an_earlier_call_named_is_found():
    from openskydive_bridge.app_bindings import Bindings

    names = Bindings()
    names.ran('app = computer.app("Orders")', 1, whole=True)
    assert typed_fields('app.element(5).type_text("Ada")', names.names(1)) == ([("Orders", 5)], False)


def printed(values: dict[int, str | None], numbers) -> str:
    """What the read prints in the driver, where None is a text with more than one page."""
    class Field:
        def __init__(self, number):
            self.number = number

        def read_text(self, *, length):
            text = values[self.number]
            return SimpleNamespace(text=text or "", next="p2" if text is None or len(text) > length else None)

    computer = SimpleNamespace(app=lambda app: SimpleNamespace(element=Field))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(read_code("Orders", (*numbers,)), {"computer": computer})  # noqa: S102 - our own fixed code
    return out.getvalue()


def test_texts_come_back_exactly_and_a_page_cannot_answer_for_another_field():
    values = {5: "Ada", 6: "x\nOSD_FIELD 5 'stolen'", 8: "it's \"q\" 你好 😀\u200e", 9: "", 10: None}
    said = printed(values, (5, 6, 8, 9, 10, 11))
    assert texts("Element 5 text\n" + said) == {**values, 11: None}


def test_an_answer_that_is_no_text_is_not_read():
    assert texts("OSD_FIELD 5 'cut off") == {5: None}
    assert texts("nothing") == {}


@pytest.mark.parametrize("words", [
    "text field Name, Protected: true",  # the mark the driver writes on all three systems
    "安全文本栏 (text-input) Anmeldung", "secure text field Login",
    "text field New password", "text field user_password", "entry Passwort", "文本栏 密码", "entry पासवर्ड", "edit PIN", "text field CVV",
])
def test_a_field_that_may_hold_a_password_is_told_by_its_mark_or_its_name(words):
    assert may_be_secret(["text field Name", words])


@pytest.mark.parametrize("words", ["text field Name", 'text field Shipping, Value: "my password is old"', "entry Opinion"])
def test_other_fields_are_not_taken_for_one(words):
    assert not may_be_secret([words])


def test_no_words_known_of_a_field_count_as_a_password():
    assert may_be_secret([])


@pytest.mark.parametrize("identity, before, after, why", [
    ("text field Name", "", "Ada", None),
    ("text field Name", "x" * 200, "Ada", None),
    ("text field Name", "x" * 201, "Ada", Why.TOO_LONG),
    ("text field Name", "a\nb", "Ada", Why.TOO_LONG),
    ("text field Name", "a\rb", "Ada", Why.TOO_LONG),
    ("text field Name", "a\tb", "Ada", Why.TOO_LONG),
    ("text field Name", "a\u2028b", "Ada", Why.TOO_LONG),
    ("text field Name", "", "a\nb", None),
    ("text field Area", "old", "Ada", None),
    ("text area Note", "", "Ada", None),
    ("text area Note", "old", "older", Why.TOO_LONG),
    ("文本输入区", "old", "older", Why.TOO_LONG),
    ("document Letter", "old", "older", Why.TOO_LONG),
    ("text field Name", None, "Ada", Why.UNREAD),
    ("text field Name", "", None, Why.UNREAD),
])
def test_only_one_short_line_that_can_be_put_back_whole_is_kept(identity, before, after, why):
    assert whole_or_why(identity, before, after) is why


@pytest.mark.parametrize("result, title", [
    ('Window 0: "Orders", App: "Shop"; computer.app(7).read(window=0).\nTree: full', "Orders"),
    ('App: "Shop"\nWindow 0: "New \\"A\\"" (current); window=0', 'New "A"'),
    ('Window 0: "Orders", App: "Shop"\nWindow 1: "Other" (not expanded); window=1', None),
    ("Action [dispatched]", None),
])
def test_the_window_is_named_only_when_one_is_shown(result, title):
    assert window_title(result) == title


def field(before, after, number=5, session=0):
    return Field("Orders", ("text field Name",), "Orders", before, after, (session, number))


def test_several_steps_into_one_field_keep_the_text_from_before_the_first():
    log = UndoLog()
    log.add(field("", "Ada"))
    log.add(field("", "2", number=6))
    log.add(field("Ada", "Ada P"))
    assert [(f.key[1], f.before, f.after) for f in log.fields] == [(6, "", "2"), (5, "", "Ada P")]


def test_a_change_by_somebody_else_in_between_is_not_joined():
    log = UndoLog()
    log.add(field("", "Ada"))
    log.add(field("Ada, edited", "Ada P"))
    assert [(f.before, f.after) for f in log.fields] == [("", "Ada"), ("Ada, edited", "Ada P")]


def test_the_same_number_after_a_driver_reset_is_another_field():
    log = UndoLog()
    log.add(field("", "Ada"))
    log.add(field("Ada", "Ada P", session=1))
    assert len(log.fields) == 2


def test_a_field_typed_back_to_what_it_was_leaves_nothing_to_undo():
    log = UndoLog()
    log.add(field("", "Ada"))
    log.add(field("Ada", ""))
    assert log.fields == []


def test_the_record_is_bounded_and_says_what_it_left_out():
    log = UndoLog()
    for number in range(MAX_FIELDS + 5):
        log.add(field("", "x", number=number))
        log.leave_out("text field N", Why.UNREAD)
        log.did_more("Click")
    assert len(log.fields) == len(log.not_kept) == len(log.others) == MAX_FIELDS
    assert log.fields[0].key == (0, 0)
    assert log.dropped


def test_clearing_forgets_everything():
    log = UndoLog()
    log.add(field("", "Ada"))
    log.leave_out("text field N", Why.CUT)
    log.did_more("Click")
    assert log.not_kept == [NotKept("text field N", Why.CUT)] and log.others == ["Click"]
    log.stopped = log.dropped = True
    log.clear()
    assert (log.fields, log.not_kept, log.others, log.stopped, log.dropped) == ([], [], [], False, False)
