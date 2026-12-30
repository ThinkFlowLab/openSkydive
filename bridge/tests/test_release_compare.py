"""Release comparisons of two versions in turn on a simulated desktop."""

import json
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

import release_compare
from openskydive_bridge.model_config import DEFAULT_MODEL
from release_verdict import Run
from release_compare import ITEMS, PASSES, WARM, Version, command, compare, default_model, read_pass, summary

LAST = Version(commit="aaa", python=Path("/last/python"), model="m")
NEW = Version(commit="bbb", python=Path("/new/python"), model="m")
CUT = {"status": None, "failed": "IncompleteRead"}
NEVER: Mapping[int, Sequence[str]] = {}
TURNS = [("aaa", 3), ("bbb", 5), ("aaa", 2)]


class Desktop:
    """Writes what run_demo.py leaves behind: a cold run of 99 s and the counted runs of each task, four calls each.
    In start ``n`` the provider fails in the first counted run of the tasks ``error_in[n]``."""

    def __init__(self, new_times: Mapping[str, float], broken: str, error_in: Mapping[int, Sequence[str]]) -> None:
        self.new_times, self.broken, self.error_in = new_times, broken, error_in
        self.passes: list[tuple[str, int]] = []
        self.items: list[tuple[str, ...]] = []

    def __call__(self, version: Version, items: Sequence[str], warm: int, out: Path) -> int:
        turn = len(self.passes)
        self.passes.append((version.commit, warm))
        self.items.append(tuple(items))
        out.mkdir(parents=True)
        if version.commit == self.broken:
            return 3
        runs, calls, now = [], [], 1000.0
        for item in items:
            seconds = self.new_times.get(item, 10.0) if version.commit == "bbb" else 10.0
            for number in range(warm + 1):
                wall = 99.0 if number == 0 else seconds
                runs.append({"item": item, "cold": number == 0, "ok": True, "valid": True, "wall_s": wall,
                             "start": now, "end": now + wall})
                status = 503 if item in self.error_in.get(turn, ()) and number == 1 else 200
                calls += [{"start": now + wall * at / 3, "ms": 500, "status": status, "resp_model": "m", "served_by": "host",
                           "usage": {"cost": 0.001}} for at in range(4)]  # the first and the last at the run's own ends
                now += wall + 5
        (out / "runs.jsonl").write_text("".join(json.dumps(run) + "\n" for run in runs))
        (out / "proxy.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
        return 0


def test_both_versions_run_in_turn_with_the_same_number_of_counted_runs(tmp_path: Path) -> None:
    desktop = Desktop({}, "", NEVER)
    report = compare(LAST, NEW, ITEMS, desktop, tmp_path)
    assert report.ok and desktop.passes == TURNS and set(desktop.items) == {ITEMS}
    assert {side: sum(warm for who, warm in PASSES if who == side) for side in ("last", "new")} == {"last": WARM, "new": WARM}
    assert all(len(task.old) == len(task.new) == WARM for task in report.tasks)


def test_each_start_has_the_folder_that_the_workflow_draws_the_speed_profile_from(tmp_path: Path) -> None:
    compare(LAST, NEW, ["calc"], Desktop({}, "", NEVER), tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["1-last", "2-new", "3-last"]


def test_a_start_that_fails_after_its_runs_is_not_compared(tmp_path: Path) -> None:
    desktop = Desktop({}, "", NEVER)

    def fails_at_the_end(version: Version, items: Sequence[str], warm: int, out: Path) -> int:
        desktop(version, items, warm, out)
        return 1 if len(desktop.passes) == len(TURNS) else 0

    report = compare(LAST, NEW, ["calc"], fails_at_the_end, tmp_path)
    assert report.tasks[0].why == "last release: 5 of 5 valid runs, exit code 1"


def test_only_the_slower_task_is_named(tmp_path: Path) -> None:
    report = compare(LAST, NEW, ITEMS, Desktop({"form": 20}, "", NEVER), tmp_path)
    assert not report.ok
    assert {task.name: (task.verdict, task.why) for task in report.tasks if task.verdict != "fine"} == {"form": ("worse", "slower")}
    assert ": WORSE\n" in summary(report) and "| worse: slower |" in summary(report)


def test_the_summary_has_both_versions_and_what_all_passes_cost(tmp_path: Path) -> None:
    text = summary(compare(LAST, NEW, ["calc"], Desktop({"calc": 11.5}, "", NEVER), tmp_path))
    assert "not worse" in text and "| calc | last | 5 of 5 | 10.0, 10.0, 10.0, 10.0, 10.0 | 10.0 | 4 |" in text
    assert "| calc | new | 5 of 5 | 11.5, 11.5, 11.5, 11.5, 11.5 | 11.5 | 4 | fine |" in text
    assert "Model time 26 s, cost $0.052" in text and "host 52" in text


@pytest.mark.parametrize("items", [[], ["calc", "calc"], ["other"], ["calc,calc"]])
def test_bad_selection_never_spends(tmp_path: Path, items: list[str]) -> None:
    desktop = Desktop({}, "", NEVER)
    with pytest.raises(ValueError):
        compare(LAST, NEW, items, desktop, tmp_path)
    assert not desktop.passes


def test_two_models_are_not_compared_and_never_spend(tmp_path: Path) -> None:
    desktop = Desktop({}, "", NEVER)
    report = compare(LAST, replace(NEW, model="other"), ["calc"], desktop, tmp_path)
    assert not report.ok and not desktop.passes and "no result: two models, m and other" in summary(report)


@pytest.mark.parametrize(("broken", "passes", "reason"), [("aaa", 1, "last release: 0 of 5 valid runs, exit code 3"),
                                                          ("bbb", 2, "new version: 0 of 5 valid runs, exit code 3")])
def test_a_version_that_does_not_start_ends_the_check(tmp_path: Path, broken: str, passes: int, reason: str) -> None:
    desktop = Desktop({}, broken, NEVER)
    report = compare(LAST, NEW, ["calc"], desktop, tmp_path)
    assert not report.ok and reason in summary(report)
    assert desktop.passes == TURNS[:passes]


PROVIDER = "a model call was not answered in full"


@pytest.mark.parametrize(("turn", "commit", "side"), [(0, "aaa", "last release"), (1, "bbb", "new version")])
def test_a_spoiled_run_is_repeated_once_and_the_check_goes_on(tmp_path: Path, turn: int, commit: str, side: str) -> None:
    desktop = Desktop({}, "", {turn: ["form"]})
    report = compare(LAST, NEW, ["calc", "form"], desktop, tmp_path)
    assert desktop.passes == [*TURNS[:turn + 1], (commit, 1), *TURNS[turn + 1:]]
    assert desktop.items[turn + 1] == ("form",)
    assert (tmp_path / f"{turn + 1}-{'last' if turn == 0 else 'new'}-again" / "runs.jsonl").is_file()
    assert report.ok and all(len(task.old) == len(task.new) == WARM for task in report.tasks)
    assert f"Repeated once: form, {side}: {PROVIDER}." in summary(report)


def test_a_run_that_is_spoiled_again_gives_no_result_and_ends_the_check(tmp_path: Path) -> None:
    desktop = Desktop({"calc": 20}, "", {0: ["form"], 1: ["form"]})
    report = compare(LAST, NEW, ["calc", "form"], desktop, tmp_path)
    assert desktop.passes == [("aaa", 3), ("aaa", 1)]
    assert {task.verdict for task in report.tasks} == {"no result"} and not report.ok
    text = summary(report)
    assert ": NO RESULT\n" in text and "WORSE" not in text
    assert f"Spoiled again: form, last release: {PROVIDER}." in text


def test_a_spoiled_run_that_no_task_needed_is_not_reported(tmp_path: Path) -> None:
    def record(item: str, number: int, valid: bool) -> dict:
        at = 100.0 * number + (50 if item == "form" else 0)
        return {"item": item, "cold": False, "ok": True, "valid": valid, "wall_s": 9.0, "start": at, "end": at + 9}

    starts = [[("calc", (False, True, True)), ("form", (False, False, True))], [("calc", (True, False)), ("form", (True, True))]]

    def desktop(version: Version, items: Sequence[str], warm: int, out: Path) -> int:
        out.mkdir()
        found = [record(item, number, valid) for item, valids in starts.pop(0) for number, valid in enumerate(valids)]
        (out / "runs.jsonl").write_text("".join(json.dumps(run) + "\n" for run in found))
        return 0

    one = release_compare.started(LAST, ["calc", "form"], 3, desktop, tmp_path / "1-last")
    assert {name: [run.valid for run in runs] for name, runs in one.runs.items()} == {"calc": [True] * 3, "form": [True] * 3}
    assert len(one.repeated) == 3 and one.spoiled == []


def test_the_cost_of_a_repeat_is_counted(tmp_path: Path) -> None:
    whole = compare(LAST, NEW, ["calc"], Desktop({}, "", NEVER), tmp_path / "whole")
    repeated = compare(LAST, NEW, ["calc"], Desktop({}, "", {0: ["calc"]}), tmp_path / "repeated")
    assert sum(one.usd for _, one in repeated.passes) == pytest.approx(sum(one.usd for _, one in whole.passes) + 0.008)
    assert sum(sum(one.hosts.values()) for _, one in repeated.passes) == 52 + 8
    assert sum(one.model_s for _, one in repeated.passes) == 26 + 4


def test_a_start_that_failed_is_not_repeated(tmp_path: Path) -> None:
    desktop = Desktop({}, "", {0: ["calc"]})
    report = compare(LAST, NEW, ["calc"], lambda *given: desktop(*given) + 1, tmp_path)
    assert desktop.passes == TURNS[:1]
    assert f"Spoiled: calc, last release: {PROVIDER}." in summary(report) and "Repeated" not in summary(report)


@pytest.mark.parametrize(("record", "why", "starts"), [
    ({"valid": False, "paused": None, "ending": "done"}, "the app was not ready before the task", 2),
    ({"valid": True, "paused": None, "ending": "failed"}, PROVIDER, 2),
    ({"valid": False, "paused": "you moved the mouse", "ending": "stopped"}, "the task was paused", 1),
    ({"valid": True, "paused": None, "ending": "timeout"}, "the time ran out during a model call", 1),
], ids=["not ready", "not answered", "paused", "timeout"])
def test_only_what_the_version_cannot_cause_is_repeated(tmp_path, record, why, starts):
    """A version that pauses itself or is too slow must not get a second chance."""
    folders: list[Path] = []

    def desktop(version: Version, items: Sequence[str], warm: int, out: Path) -> int:
        folders.append(out)
        out.mkdir()
        run = {"item": "calc", "cold": False, "ok": False, "wall_s": 9.0, "start": 1.0, "end": 10.0, **record}
        (out / "runs.jsonl").write_text(json.dumps(run))
        (out / "proxy.jsonl").write_text(json.dumps({"start": 2.0, "status": 200}) + "\n" + json.dumps({"start": 3.0, **CUT}))
        return 0

    one = release_compare.started(NEW, ["calc"], 1, desktop, tmp_path / "2-new")
    assert len(folders) == starts and one.spoiled == [("calc", why)] and not one.runs["calc"][0].valid


def test_a_repeat_that_fails_gives_no_result(tmp_path: Path) -> None:
    desktop = Desktop({}, "", {0: ["calc"]})
    report = compare(LAST, NEW, ["calc"], lambda *given: desktop(*given) + (len(desktop.passes) == 2), tmp_path)
    assert desktop.passes == [("aaa", 3), ("aaa", 1)]
    assert report.verdict == "no result" and "exit code 1" in report.tasks[0].why


def test_the_run_page_names_every_task_that_is_not_fine_and_every_repeat() -> None:
    right, wrong = Run(ok=True, valid=True, wall_s=9, calls=4, model="m"), Run(ok=False, valid=True, wall_s=9, calls=4, model="m")
    tasks = [release_compare.judged(name, old, new) for name, old, new in (
        ("calc", [right] * 5, [right] * 5), ("form", [right] * 5, [wrong] * 5), ("inbox", [wrong] * 5, [wrong] * 5))]
    one = release_compare.Pass({}, 0, 0, Counter(), 0, {}, [("form", PROVIDER), ("form", PROVIDER)])
    lines = release_compare.annotations(release_compare.Report(LAST, NEW, tasks, [("new", one)]))
    title = f"title=Release check on {sys.platform}"
    assert lines == [f"::error {title}::WORSE: form (worse: fewer right runs); inbox (no result: neither version got it right)",
                     f"::warning {title}::Repeated once: form, new version: {PROVIDER} (2 runs)."]
    assert release_compare.annotations(release_compare.Report(LAST, NEW, tasks[:1], [])) == []


def test_a_worse_task_is_named_although_another_has_no_result() -> None:
    right, wrong = Run(ok=True, valid=True, wall_s=9, calls=4, model="m"), Run(ok=False, valid=True, wall_s=9, calls=4, model="m")
    tasks = [release_compare.judged("calc", [right] * 5, [wrong] * 5), release_compare.judged("form", [wrong] * 5, [wrong] * 5)]
    assert [(task.verdict, task.why) for task in tasks] == [("worse", "fewer right runs"), ("no result", "neither version got it right")]
    assert release_compare.Report(LAST, NEW, tasks, []).verdict == "worse"


def test_a_start_without_runs_ends_the_check_although_it_reports_success(tmp_path: Path) -> None:
    desktop = Desktop({}, "aaa", NEVER)
    report = compare(LAST, NEW, ["calc"], lambda *given: desktop(*given) * 0, tmp_path)
    assert not report.ok and "last release: 0 of 5 valid runs;" in report.tasks[0].why and desktop.passes == TURNS[:1]




@pytest.mark.parametrize(("calls", "ok", "valid"), [
    ([{}, {}], True, True),
    ([CUT, {}], True, False),
    ([{"error": "502"}, {}], True, False),
    ([{"parse_error": "x"}, {}], True, False),
    ([{"status": 429}, {}], True, False),
    ([{}, CUT], True, True),  # the task was done, and the agent hung up
    ([{}, CUT], False, False),
    ([{}, {"status": 503}], True, False),
    ([{}, {}, CUT], True, True),
    ([{}, {"status": 503}, CUT], True, False),
])
def test_a_run_counts_only_when_the_provider_answered_every_call_it_needed(tmp_path, calls, ok, valid):
    run = {"item": "calc", "cold": False, "ok": ok, "valid": True, "wall_s": 9.0, "start": 1.0, "end": 10.0}
    (tmp_path / "runs.jsonl").write_text(json.dumps(run))
    (tmp_path / "proxy.jsonl").write_text("".join(json.dumps({"start": 2.0 + at, "status": 200, **call}) + "\n" for at, call in enumerate(calls)))
    assert read_pass(NEW, tmp_path, 0).runs["calc"][0].valid is valid


def test_a_call_the_provider_cut_short_adds_no_time_and_no_cost(tmp_path):
    (tmp_path / "proxy.jsonl").write_text('{"start": 1, "status": 503}\n{"start": 2, "ms": 250, "status": 200, "usage": {"cost": 0.5}}\n')
    one = read_pass(NEW, tmp_path, 0)
    assert (one.model_s, one.usd, one.runs) == (0.25, 0.5, {})


def test_a_stalled_early_call_that_is_logged_last_is_not_the_last_call(tmp_path):
    run = {"item": "calc", "cold": False, "ok": True, "valid": True, "wall_s": 90.0, "start": 1.0, "end": 91.0}
    calls = [{"start": 70.0, "status": 200}, {"start": 80.0, "status": 200}, {"start": 10.0, **CUT}]
    (tmp_path / "runs.jsonl").write_text(json.dumps(run))
    (tmp_path / "proxy.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
    assert not read_pass(NEW, tmp_path, 0).runs["calc"][0].valid


def test_the_demo_runner_knows_every_flag_it_is_given(tmp_path):
    version = Version(commit="bbb", python=Path(sys.executable), model="m")
    said = subprocess.run(command(version, ["no-such-task"], 5, tmp_path), capture_output=True, text=True)
    assert "unknown: no-such-task" in said.stderr


def test_the_model_is_the_versions_own_default():
    assert default_model(Path(sys.executable)) == DEFAULT_MODEL


def test_a_version_whose_bridge_does_not_start_stops_the_check(tmp_path):
    windows = sys.platform == "win32"
    broken = tmp_path / ("python.cmd" if windows else "python")
    broken.write_text("@exit /b 1\n" if windows else "#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    with pytest.raises(subprocess.CalledProcessError):
        default_model(broken)


@pytest.mark.parametrize(("times", "code"), [(10.0, 0), (20.0, 1)])
def test_the_command_ends_with_the_verdict_and_adds_it_to_the_summary_file(tmp_path, monkeypatch, capsys, times, code):
    summary_file = tmp_path / "summary.md"
    summary_file.write_text("before\n")
    desktop = Desktop({"calc": times}, "", NEVER)
    monkeypatch.setattr(release_compare, "on_this_desktop", desktop)
    monkeypatch.setattr(sys, "argv", ["release_compare.py", "--last", "aaa", sys.executable, "--new", "bbb", sys.executable,
                                      "--items", "calc", "--out", str(tmp_path / "out"), "--summary", str(summary_file)])
    assert release_compare.main() == code
    assert desktop.passes == TURNS and set(desktop.items) == {("calc",)}
    text, _, annotation = capsys.readouterr().out.partition("::error ")
    assert summary_file.read_text(encoding="utf-8") == "before\n" + text.removesuffix("\n")
    assert annotation == ("" if code == 0 else f"title=Release check on {sys.platform}::WORSE: calc (worse: slower)\n")


@pytest.mark.parametrize("missing", ["--last", "--new", "--out", "--summary"])
def test_the_command_needs_both_versions_and_both_places(tmp_path, monkeypatch, capsys, missing):
    given = {"--last": ["aaa", "p"], "--new": ["bbb", "p"], "--out": [str(tmp_path)], "--summary": [str(tmp_path / "s")]}
    del given[missing]
    monkeypatch.setattr(sys, "argv", ["release_compare.py", *(word for name, words in given.items() for word in (name, *words))])
    with pytest.raises(SystemExit):
        release_compare.main()
    assert f"required: {missing}" in capsys.readouterr().err


def test_the_runner_gets_the_versions_own_bridge_driver_and_model(tmp_path):
    line = command(NEW, ["calc", "form"], 3, tmp_path)
    assert line[0] == str(NEW.python)
    options = dict(zip(line[2::2], line[3::2]))
    assert options["--src"] == "jiuwen=bbb" and options["--bridge-python"] == str(NEW.python)
    assert (options["--model"], options["--pin"], options["--items"], options["--runs"]) == ("m", "", "calc,form", "3")
