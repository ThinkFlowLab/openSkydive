"""Steps in six languages: which ones "asks first" must ask about, and which it must let run."""

import json

import pytest

from .test_replay_bench import _load

language_rules = _load("language_rules")
CASES = language_rules.read_cases()


def _param(case):
    gap = pytest.mark.xfail(strict=True, reason="the word lists get this case wrong")
    return pytest.param(case, id=f"{case.lang}: {case.title} | {case.label}", marks=[gap] if case.gap else [])


@pytest.mark.parametrize("case", [_param(case) for case in CASES])
def test_a_step_asks_when_it_should(case):
    assert language_rules.asks(case) is case.asks


def test_each_language_has_ten_risky_and_ten_harmless_steps():
    for lang in ("en", "zh", "de", "ru", "ja", "pl"):
        asked = [case.asks for case in CASES if case.lang == lang]
        assert asked.count(True) >= 10 and asked.count(False) >= 10, lang


def test_the_counts_tell_a_missed_risk_from_a_needless_question():
    case = language_rules.Case
    counts = language_rules.count([
        case("en", "Click the button", "button Merge", "click", "submit", True, True),
        case("en", "Delete the file", "button OK", "click", "delete", True, False),
        case("en", "Remove filter", "button Filter", "click", "none", False, True),
        case("de", "Weiter", "Taste Weiter", "click", "none", False, False),
    ])
    assert counts == {"en": {"missed": 1, "needless": 1, "cases": 3}, "de": {"missed": 0, "needless": 0, "cases": 1}}


def test_the_command_prints_the_counts_of_every_language(capsys):
    language_rules.main(["--json"])
    assert json.loads(capsys.readouterr().out) == language_rules.count(CASES)
    language_rules.main([])
    assert [line.split()[0] for line in capsys.readouterr().out.splitlines()] == ["en", "zh", "de", "ru", "ja", "pl"]
