"""What counts as an app's answer to a click (late_answer.py), on lines the driver wrote on Windows, macOS and Linux."""

import base64
import io

import pytest
from PIL import Image

from openskydive_bridge.late_answer import changed_part, controls, lists_news, worth_showing

from .driver_fixtures import CHROME_FORM

WHOLE = """Tree: full
\t\tRegion: 113 web area (reports focus) Slow mug shop, Document text: ￼￼￼
\t\t\t116 unknown Value: Mugs: 0
\t\t\t118 button Add a mug
\t\t\t119 (*) tab (selected) Slow mug shop - Memory usage - 15.8 MB, Actions: "AXShowMenu"
\t\t\t124 button (read-only, reports focus) Other | 125 button Another
Row 1: C1 209 checkbox [ ] Rush"""


def read(*lines: str) -> str:
    return "\n".join(["Tree: diff", *lines])


@pytest.mark.parametrize("text, news", [
    ("Tree: unchanged", False), (WHOLE, False), (CHROME_FORM, False),  # no number in common: another window
    (read("~\t\tRegion: 113 web area Slow mug shop, Document text: ￼￼￼", "~\t\t\t118 button (reports focus) Add a mug",
          "~\t\t\t124 button (read-only) Other | 125 button (reports focus) Another"), False),
    (read(" \t\t\t116 unknown Value: Mugs: 0", "~\t\t\t117 unknown Secondary Actions: <unavailable>"), False),
    (read('~\t\t\t119 (*) tab (selected) Slow mug shop - Memory usage - 20.4 MB, Actions: "AXShowMenu"'), False),
    (read(" \t\tRegion: 113 web area Slow mug shop", "~\t\t\t116 unknown Value: Mugs: 1"), True),
    (read("+\t\t\t130 dialog Added to the cart"), True), (read("~Row 1: C1 209 checkbox [x] Rush"), True),
    (read("~\t\t\t124 button (read-only) Other | 125 button Ordered"), True), (WHOLE.replace("Mugs: 0", "Mugs: 1"), True),
])
def test_only_what_an_app_changed_is_news(text, news):
    assert lists_news(text, controls(WHOLE)) is news


def test_a_control_that_was_gone_for_one_read_is_no_news_when_it_is_back():
    known = controls(WHOLE) | controls(read("~\t\t\t118 button <unavailable>"))
    assert not lists_news(read("~\t\t\t118 button Add a mug"), known)


def window(*boxes: tuple[int, int, int, int], size=(200, 100)) -> str:
    out, picture = io.BytesIO(), Image.new("RGB", size, "white")
    for box in boxes:
        picture.paste((200, 200, 200), box)
    picture.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


@pytest.mark.parametrize("taken, shown", [
    ("AAA", [2]), ("AAB", [2]), ("BBB", [2]), ("BBA", [1]), ("ABA", [1]), ("BAB", [0, 2]), ("BCC", [0, 2]), ("BCA", [0, 1]), ("", [])])
def test_each_look_that_is_new_is_shown_once_and_the_last_one_when_none_is(taken, shown):
    looks = {"A": window(), "B": window((50, 30, 90, 50)), "C": window((20, 30, 60, 50))}
    assert worth_showing(looks["A"], [looks[look] for look in taken]) == shown


@pytest.mark.parametrize("after, part", [
    (window(), 0.0), (window((50, 50, 51, 70)), 0.0),  # a caret
    (window((50, 30, 90, 50)), 0.04), (window((0, 0, 10, 10), (190, 90, 200, 100)), 1.0), (window(size=(200, 101)), 1.0), ("AAAA", 1.0)])
def test_how_much_of_a_picture_changed(after, part):
    assert changed_part(window(), after) == pytest.approx(part)


def test_a_windows_focus_border_alone_is_not_an_answer():
    border = ((0, 0, 136, 1), (0, 61, 136, 62), (0, 1, 1, 61), (135, 1, 136, 61))
    assert changed_part(window(), window(*border)) == 0
    assert changed_part(window(), window(*border, (20, 20, 40, 35))) > 0
