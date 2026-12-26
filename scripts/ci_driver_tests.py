#!/usr/bin/env python3
"""The bridge tests that need the computer-use driver or openjiuwen. CI's bridge-tests job has neither, so they skip there and
run in bridge-jiuwen.yml.

``list`` prints their files, for that job. ``check REPORT`` reads pytest's --junitxml report and fails when it skipped a test
for a missing driver that ``list`` does not send to bridge-jiuwen: no job would run it. ``check REPORT --installed`` is for
the job that has the driver: there no test may skip because it is missing."""
import re
import sys
from pathlib import Path
from xml.etree import ElementTree

TESTS = Path(__file__).resolve().parents[1] / "bridge" / "tests"
NEEDS = re.compile(r"""importorskip\(\s*["'](?:computer_use|openjiuwen|openskydive_bridge\.jiuwen)|\bneeds_computer_use\b""")
# pytest's own words for a missing module, and the reasons that tests give.
MISSING = re.compile(r"No module named '(?:computer_use|openjiuwen|httpx2)|needs? (?:computer-use|openjiuwen)", re.I)


def files() -> list[str]:
    return sorted(path.name for path in TESTS.glob("test_*.py") if NEEDS.search(path.read_text(encoding="utf-8")))


def never_run(report: str, elsewhere: list[str]) -> list[str]:
    """The tests skipped for a missing driver, except those in the files that run ``elsewhere``."""
    lost = []
    for case in ElementTree.fromstring(report).iter("testcase"):
        name = ".".join(filter(None, (case.get("classname"), case.get("name"))))  # tests.test_gate.test_x, or a whole file's
        file = re.match(r"tests\.(\w+)", name)
        for skipped in case.iter("skipped"):
            why = f"{skipped.get('message')} {skipped.text}"
            if MISSING.search(why) and not (file and f"{file[1]}.py" in elsewhere):
                lost.append(f"{name}: {skipped.get('message')}")
    return lost


def main(args: list[str]) -> int:
    if args == ["list"]:
        print("\n".join(f"tests/{name}" for name in files()))
        return 0
    if len(args) not in (2, 3) or args[0] != "check" or args[2:] not in ([], ["--installed"]):
        print(__doc__, file=sys.stderr)
        return 2
    installed = bool(args[2:])
    lost = never_run(Path(args[1]).read_text(encoding="utf-8"), [] if installed else files())
    if lost:
        print("::error::" + (
            "This job has the driver and openjiuwen, and these tests were skipped as if it had not." if installed else
            "These tests were skipped for a missing driver or openjiuwen, and no CI job runs them. Ask for it in the test's own "
            'file with pytest.importorskip("computer_use_agent") or ("openjiuwen"): bridge-jiuwen then runs that file.'))
        print("\n".join(lost))
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
