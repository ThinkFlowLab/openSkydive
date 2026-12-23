"""Numbers that the local recognizer writes in words."""

import pytest

from openskydive_bridge.voice_numbers import in_digits


@pytest.mark.parametrize("words, digits", [
    ("CALCULATE ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE PLUS ONE THOUSAND TWO HUNDRED THIRTY ONE",
     "CALCULATE 129312 PLUS 1231"),
    ("ADD UP ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE AND ONE THOUSAND TWO HUNDRED THIRTY ONE",
     "ADD UP 129312 AND 1231"),
    ("PLUS ONE THOUSAND TWO HUNDRED THIRTY ONE NO ONE THOUSAND TWO HUNDRED THIRTY TWO", "PLUS 1231 NO 1232"),
    ("TWO MILLION FIVE", "2000005"),
    ("TWELVE HUNDRED", "1200"),
    ("TWO THOUSAND TWENTY SIX", "2026"),
])
def test_a_number_with_a_hundred_or_more_is_written_in_digits(words, digits):
    assert in_digits(words) == digits


@pytest.mark.parametrize("words", [
    "OPEN FIVE AND SIX", "TWENTY TWENTY SIX", "CALL ONE TWO THREE",  # no hundred: a year, a code or a small count
    "ADD ONE HUNDRED AND TWENTY FIVE", "ONE THOUSAND AND TWO HUNDRED",  # one number or two
    "ONE HUNDRED POINT FIVE", "ONE HUNDRED TWENTY THIRTY", "HUNDRED", "TWO THOUSAND THREE THOUSAND",
    "THE TWO HUNDRED FIFTIETH ROW", "THE ONE HUNDRED FIRST ROW",
    "Type one hundred dollars",  # written by a person or a model, not by the recognizer
])
def test_words_that_are_not_surely_one_number_stay_as_they_are(words):
    assert in_digits(words) == words


def test_the_last_number_of_words_still_coming_stays_in_words():
    words = "ADD ONE THOUSAND TWO HUNDRED PLUS ONE HUNDRED TWENTY"
    assert in_digits(words, more_to_come=True) == "ADD 1200 PLUS ONE HUNDRED TWENTY"
    assert in_digits(f'so far: "{words}". Go on', more_to_come=True) == 'so far: "ADD 1200 PLUS ONE HUNDRED TWENTY". Go on'
