"""What undo keeps of a typing call: which fields the code types into, what a read of them said, and what is left out."""
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge.app_bindings import Bindings
from openskydive_bridge.element_labels import tree_labels
from openskydive_bridge.live_brain import translate
from openskydive_bridge.plan_steps import Expect, Step, step_code
from openskydive_bridge.undo_log import (MAX_FIELDS, Field, NotKept, UndoLog, Why, may_be_secret, read_code, texts,
                                         typed_fields, whole_or_why, why_not_read, window_title)


def live(**args):
    return translate("type", {"app": 7, "title": "Name", "text": "Ada", **args}, None)["code"]


NAME = 'computer.app(7).element(5).type_text("Ada")'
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
    pytest.param(NAME + '\ncomputer.press_key("Return")', [], True, id="and a key to the app in front"),
    pytest.param("computer.app(7).element(5).type_text(", [], True, id="no Python"),
])
def test_the_fields_a_call_types_into_and_whether_it_does_more(code, fields, other):
    assert typed_fields(code, {}) == (fields, other)


def test_a_field_of_an_app_that_an_earlier_call_named_is_found():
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
            print(text)  # as the driver, which shows what it read
            return SimpleNamespace(text=text or "", next="p2" if text is None or len(text) > length else None)

    computer = SimpleNamespace(app=lambda app: SimpleNamespace(element=Field))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(read_code("Orders", (*numbers,), "WORD"), {"computer": computer})  # noqa: S102 - our own fixed code
    return out.getvalue()


def test_texts_come_back_exactly_and_a_page_cannot_answer_for_another_field():
    values = {5: "Ada", 6: "x\nOSD_FIELD 5 'stolen'\nWOR 5 'stolen'\n WORD 5 'stolen'", 8: "it's \"q\" 你好 😀\u200e", 9: "", 10: None}
    said = printed(values, (5, 6, 8, 9, 10, 11))
    assert texts("Element 5 text\n" + said, "WORD") == {**values, 11: None}


def test_an_answer_that_is_no_text_is_not_read():
    assert texts("WORD 5 'cut off", "WORD") == {5: None}
    assert texts("nothing", "WORD") == {}


@pytest.mark.parametrize("words, secret", [
    *((words, True) for words in (
        "text field Name, Protected: true",  # the mark the driver writes on all three systems
        "安全文本栏 (text-input) Anmeldung", "secure text field Login", "text field New password", "text field user_password",
        "entry Passwort", "文本栏 密码", "entry पासवर्ड", "edit PIN", "text field CVV", "text field Passwd", "edit pwd",
        "text field Confirm pass", "text field Security code", "entry One-time code", "文本栏 验证码",
        'text field Description: Password, Value: ""')),
    *((words, False) for words in (
        "text field Name", 'text field Shipping, Value: "my password is old"', "entry Opinion", "text field Passenger", "text field Compass")),
])
def test_a_field_that_may_hold_a_password_is_told_by_its_mark_or_its_name(words, secret):
    assert may_be_secret(["text field Name", words]) is secret


def test_a_field_nothing_is_known_of_counts_as_a_password():
    assert may_be_secret([])


@pytest.mark.parametrize("words, why", [
    (['text field Name, Value: ""'], None),
    (['文本栏 (text-input, collapsed) Name, Value: "", Actions: AXShowMenu'], None),
    (["text field City, Value: New York, Actions: AXConfirm"], None),
    (['text field City, Value: "a, B: c"', 'text field City, Value: ""'], None),
    (['文本输入区 (text-input) Value: "", Actions: AXShowMenu'], None),
    (["文本输入区 (text-input) Value: Hello world, Actions: AXShowMenu"], Why.TOO_LONG),
    (["document Letter, Value: Dear Ada"], Why.TOO_LONG),
    (['text field Note, Value: "a\\nb"'], Why.TOO_LONG),
    (["text field Note, Value:"], Why.UNREAD),  # several lines: they follow on lines of their own
    ([("text field Note, Value: " + "x" * 300)[:200]], Why.UNREAD),  # the run's own record of a line ends at 200 characters
    ([("text field Note, Value: \"" + "x" * 300)[:200]], Why.UNREAD),
    (["text field Note"], Why.UNREAD),
    (["text field Note, Value: \"\"", "text field Note, Value:"], Why.UNREAD),
    # macOS, as the driver wrote it: what it notes of a field in a part of its own, under the tree, is no line of the field.
    (['text field: Selected text: ""', 'text field (text-input) Name, Value: "", Actions: "AXPress"'], None),
    (['text entry area: Selected text: ""', 'text entry area (text-input) Note, Value: ""'], None),
    (['text field: Selected text: ""'], Why.UNREAD),
    (['text field Address: Home', 'text field (text-input) Address: Home, Value: ""'], Why.UNREAD),
    (['按钮: Secondary Actions: AXIncrement, AXDecrement', '按钮 (text-input) Name, Value: ""'], None),
    (["text field Search: all, Value: " + "x" * 210, 'text field Search mail, Value: ""'], Why.UNREAD),
    (['text field Search: all, Value: "a\\nb"', 'text field Search mail, Value: ""'], Why.TOO_LONG),
    (['text field Search: all, Value:', 'text field Search mail, Value: ""'], Why.UNREAD),
    (['text field: Protected: true', 'text field (text-input) Name, Value: ""'], Why.PASSWORD),
    (['text field Login, Protected: true, Value: ""'], Why.PASSWORD),
    ([], Why.PASSWORD),
])
def test_a_field_is_read_only_when_the_text_the_run_was_shown_of_it_can_be_put_back(words, why):
    assert why_not_read(words) is why


@pytest.mark.parametrize("window, number, why", [
    ("driver-8f79c0b/chrome_form.txt", 14, None), ("driver-8f79c0b/chrome_form.txt", 17, Why.PASSWORD),
    ("driver-two-windows/front.txt", 11, None)])
def test_the_fields_of_windows_that_the_driver_wrote(window, number, why):
    tree = (Path(__file__).parent / "fixtures" / window).read_text(encoding="utf-8")
    assert why_not_read(tree_labels(tree)[number]) is why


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


@pytest.mark.parametrize("steps, kept", [
    pytest.param([("", "Ada", 5), ("", "2", 6), ("Ada", "Ada P", 5)], [("", "2"), ("", "Ada P")], id="one field again"),
    pytest.param([("", "Ada", 5), ("Ada, edited", "Ada P", 5)], [("", "Ada"), ("Ada, edited", "Ada P")], id="changed by somebody in between"),
    pytest.param([("", "Ada", 5), ("Ada", "", 5)], [], id="back to what it was"),
    pytest.param([("", "Ada", 5), ("Ada", "Ada P", 5, 1)], [("", "Ada"), ("Ada", "Ada P")], id="the same number after a driver reset"),
])
def test_steps_into_one_field_keep_the_text_from_before_the_first(steps, kept):
    log = UndoLog()
    for step in steps:
        log.add(field(*step))
    assert [(f.before, f.after) for f in log.fields] == kept


def test_the_record_is_bounded_and_says_so():
    log = UndoLog()
    for number in range(MAX_FIELDS + 5):
        log.add(field("", "x", number=number))
        log.leave_out("text field N", Why.UNREAD)
        log.did_more("Click")
        assert log.dropped is (number >= MAX_FIELDS)
    assert len(log.fields) == len(log.not_kept) == len(log.others) == MAX_FIELDS
    assert (log.fields[0].key, log.not_kept[0], log.others[0]) == ((0, 0), NotKept("text field N", Why.UNREAD), "Click")
