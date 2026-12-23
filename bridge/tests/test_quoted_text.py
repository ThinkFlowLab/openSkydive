"""Quoted text in a request, read once also when quotes never close."""
import re

import pytest

from openskydive_bridge.quoted_text import closed_quotes

MARK, QUOTE = re.compile(r"(?=“)"), re.compile(r"“(?P<words>[^”\n]+)(?P<closed>”?)")


@pytest.mark.parametrize("text,found", [
    ("“a”“b” “c”", ["a", "b", "c"]), ("“a “b” c”", ["a “b"]), ("“a\n“b”", ["b"]), ("“”“b”", ["b"]), ("“a “b “c", []), ("none", []),
])
def test_each_closed_quote_is_found_once(text, found):
    assert [quote["words"] for _, quote in closed_quotes(MARK, QUOTE, text, 0)] == found


def test_the_search_can_start_after_a_quote():
    assert [quote["words"] for _, quote in closed_quotes(MARK, QUOTE, "“a”“b”", 3)] == ["b"]
