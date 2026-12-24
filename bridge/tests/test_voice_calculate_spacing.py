"""One recognizer writes a Chinese sentence with a space between words, or a pause as a comma: the same words, so the
same request (real Mac, 2026-12-23: 3 of 12 spoken sums did not start)."""

import itertools

import pytest

from openskydive_bridge.voice_decide import grounded
from openskydive_bridge.voice_numbers import quote_differs

WORDS = ("帮我", "算", "一下", "12", "乘以", "7")


def _spacings(words):
    for gaps in itertools.product(("", " "), repeat=len(words) - 1):
        yield "".join(word + gap for word, gap in zip(words, (*gaps, "")))


def test_a_space_between_words_changes_no_spoken_sum():
    written = list(_spacings(WORDS))
    assert [pair for pair in itertools.product(written, written) if not grounded(*pair)] == []


@pytest.mark.parametrize("quote, transcript", [
    ("算一下12乘以7", "算一下，12乘以7"), ("算一下，十二乘以七", "算一下12乘以7"), ("算一下：12加7", "算 一下 12 加 7"),
    ("计算12乘以7", "算 一下 12 乘以 7"), ("计算一下12乘以7", "计算 一下 12 乘以 7"),
    ("算一下12乘以7", "算 一下 12 * 7"), ("算一下25加18", "算 一下 25 + 18")])
def test_a_pause_or_a_space_after_the_word_calculate_changes_no_spoken_sum(quote, transcript):
    assert grounded(quote, transcript) and grounded(transcript, quote)


def test_a_space_in_the_word_calculate_adds_no_number():
    assert not quote_differs("算 一下 99减42", "算一下99减42")


@pytest.mark.parametrize("quote, transcript", [
    ("算一下12乘以7", "算 一下 12 乘以 8"), ("算一下12乘以7", "算 一下 112 乘以 7"), ("算一下12乘以7", "算 一下 1 12 乘以 7"),
    ("算一下12乘以7", "算 一 12 乘以 7"), ("算一下12乘以7", "算 一下 12 加 7"), ("算一下12乘以7", "算 一下 -12 乘以 7"),
    ("算一下12乘以7", "不要 算 一下 12 乘以 7"), ("不要算一下12乘以7", "算 一下 12 乘以 7"),
    ("算一下12乘以7", "算 一下 12 * 8"), ("算一下25加18", "不要 算 一下 25 + 18"),
    ("算一下12乘以7", "算 两下 12 乘以 7"), ("算一下13元", "计算 13 元"),
    ("看一下12乘以7", "算 一下 12 乘以 7"), ("第一个改成12乘以7", "第 二个 改成 12 乘以 7")])
def test_a_spaced_sum_with_another_number_operation_sign_or_no_is_still_refused(quote, transcript):
    assert not grounded(quote, transcript)


@pytest.mark.parametrize("quote, transcript", [
    ("帮我算一下", "帮我算一下，12加7"), ("帮我算 一下", "帮我算 一下 25 + 18"), ("算一下 25", "算 一下 25 + 18")])
def test_a_quote_of_only_the_beginning_is_still_found(quote, transcript):
    assert grounded(quote, transcript)  # as before 算 一下 was read as one word
