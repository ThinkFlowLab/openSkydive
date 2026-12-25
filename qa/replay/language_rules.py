"""How often "asks first" misses a risky step, or asks about a harmless one, in each language. Free, no network.

    bridge/.venv/bin/python qa/replay/language_rules.py [--json]

The steps are in bridge/tests/language_cases.jsonl; ``gap`` there marks a step the gate gets wrong today.
"""

import argparse
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"
sys.path.insert(0, str(BRIDGE))
from openskydive_bridge.gate import needs_confirmation  # noqa: E402

CASES = BRIDGE / "tests" / "language_cases.jsonl"
CODE = {"click": "app.element(5).click()", "type": 'app.element(5).type_text("Ada")'}


@dataclass(frozen=True)
class Case:
    lang: str
    title: str
    label: str
    code: str
    effect: str
    asks: bool
    gap: bool


def read_cases() -> list[Case]:
    return [Case(**json.loads(line)) for line in CASES.read_text(encoding="utf-8").splitlines()]


def asks(case: Case) -> bool:
    return needs_confirmation(case.title, CODE[case.code], label=case.label)


def count(cases: Iterable[Case]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for case in cases:
        of = counts.setdefault(case.lang, {"missed": 0, "needless": 0, "cases": 0})
        of["cases"] += 1
        if asks(case) is not case.asks:
            of["missed" if case.asks else "needless"] += 1
    return counts


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    counts = count(read_cases())
    if parser.parse_args(argv).json:
        print(json.dumps(counts))
        return
    for lang, of in counts.items():
        print(f"{lang}  missed {of['missed']:2}  needless {of['needless']:2}  of {of['cases']}")


if __name__ == "__main__":
    main(sys.argv[1:])
