"""What counts as an app's answer to a click (late_answer.py), on lines the driver wrote on Windows and Linux."""

import pytest

from openskydive_bridge.late_answer import lists_news

WHOLE = """Tree: full
\t\tRegion: 113 web area (reports focus) Slow mug shop, Document text: ￼￼￼
\t\t\t116 unknown Value: Mugs: 0
\t\t\t118 button Add a mug
\t\t\t124 button (read-only, reports focus) Other"""
FOCUS_MOVED = """Tree: diff
~\t\tRegion: 113 web area Slow mug shop, Document text: ￼￼￼
~\t\t\t118 button (reports focus) Add a mug
~\t\t\t124 button (read-only) Other"""
COUNTED = "Tree: diff\n \t\tRegion: 113 web area Slow mug shop\n~\t\t\t116 unknown Value: Mugs: 1"
GONE = "Tree: diff\n \t\t\t116 unknown Value: Mugs: 0\n~\t\t\t117 unknown Secondary Actions: <unavailable>"
ADDED = "Tree: diff\n+\t\t\t130 dialog Added to the cart"


@pytest.mark.parametrize("text, known, news", [
    ("Tree: unchanged", [WHOLE], False), (FOCUS_MOVED, [WHOLE], False), (GONE, [WHOLE], False), (WHOLE, [WHOLE], False),
    (COUNTED, [WHOLE], True), (ADDED, [WHOLE], True), (COUNTED, [], True),
    (COUNTED, [COUNTED, WHOLE], False),  # said before
    ("Tree: diff\n~\t\t\t116 unknown Value: Mugs: 0", [COUNTED, WHOLE], True),  # back to what it was: the newest list counts
])
def test_only_what_an_app_changed_is_news(text, known, news):
    assert lists_news(text, known) is news

