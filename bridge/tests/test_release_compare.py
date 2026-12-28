"""Release comparisons with saved warm results and a simulated desktop."""

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

import release_compare
from openskydive_bridge.model_config import DEFAULT_MODEL
from release_compare import ITEMS, Version, command, compare, default_model, read_pass, summary

LAST = Version(commit="aaa", python=Path("/last/python"), model="m")
NEW = Version(commit="bbb", python=Path("/new/python"), model="m")
NEVER = -1
Script = dict[str, float]


class Desktop:
    """Writes what run_demo.py leaves behind: one cold run of 99 s and two counted runs of each task, four calls each."""

    def __init__(self, times: Script, broken: str, error_in: int) -> None:
        self.times, self.broken, self.error_in = times, broken, error_in
        self.passes: list[tuple[str, tuple[str, ...]]] = []

    def __call__(self, version: Version, items: Sequence[str], out: Path) -> int:
        turn = len(self.passes)
        self.passes.append((version.commit, tuple(items)))
        out.mkdir(parents=True)
        if version.commit == self.broken:
            return 3
        runs, calls, now = [], [], 1000.0
        for item in items:
            seconds = self.times.get(item, 10.0)
            for number in range(3):
                wall = 99.0 if number == 0 else seconds
                runs.append({"item": item, "cold": number == 0, "ok": True, "valid": True, "wall_s": wall,
                             "start": now, "end": now + wall})
                status = 503 if turn == self.error_in and number == 1 else 200
                calls += [{"start": now + wall * at / 3, "ms": 500, "status": status, "resp_model": "m", "served_by": "host",
                           "usage": {"cost": 0.001}} for at in range(4)]  # the first and the last at the run's own ends
                now += wall + 5
        (out / "runs.jsonl").write_text("".join(json.dumps(run) + "\n" for run in runs))
        (out / "proxy.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
        return 0


@pytest.fixture
def baseline(tmp_path: Path) -> Path:
    folder = tmp_path / "previous"
    compare("older", folder / "missing", LAST, ITEMS, Desktop({}, "", NEVER), folder)
    return folder / "warm.json"


def test_one_pass_even_for_a_regression(tmp_path: Path, baseline: Path) -> None:
    desktop = Desktop({"calc": 20}, "", NEVER)
    report = compare("aaa", baseline, NEW, ITEMS, desktop, tmp_path / "new")
    assert desktop.passes == [("bbb", ITEMS)]
    assert len((tmp_path / "new/runs.jsonl").read_text().splitlines()) == 18
    assert not report.ok
    assert report.tasks[0].problem == "inconclusive: slower"
    assert all(not task.problem for task in report.tasks[1:])


def test_missing_baseline_records_candidate_without_claiming_success(tmp_path: Path) -> None:
    desktop = Desktop({}, "", NEVER)
    report = compare("aaa", tmp_path / "missing", NEW, ITEMS, desktop, tmp_path / "new")
    assert not report.ok and "0 of 2" in summary(report)
    assert desktop.passes == [("bbb", ITEMS)]
    assert (tmp_path / "new/warm.json").is_file()


def test_subset_counts_only_new_cost_and_never_replaces_baseline(tmp_path: Path, baseline: Path) -> None:
    report = compare("aaa", baseline, NEW, ["calc"], Desktop({"calc": 11.5}, "", NEVER), tmp_path / "new")
    assert report.ok
    text = summary(report)
    assert "2 of 2 | 10.0, 10.0 | 10.0 | 4" in text
    assert "2 of 2 | 11.5, 11.5 | 11.5 | 4" in text
    assert "Model time 6 s, cost $0.012" in text
    assert "host 12" in text
    assert not (tmp_path / "new/warm.json").exists()


@pytest.mark.parametrize("items", [[], ["calc", "calc"], ["other"], ["calc,calc"]])
def test_bad_selection_never_spends(tmp_path: Path, items: list[str]) -> None:
    desktop = Desktop({}, "", NEVER)
    with pytest.raises(ValueError):
        compare("aaa", tmp_path / "missing", NEW, items, desktop, tmp_path)
    assert not desktop.passes


@pytest.mark.parametrize("field", ["commit", "platform", "model"])
def test_mismatched_results_are_inconclusive(tmp_path: Path, baseline: Path, field: str) -> None:
    saved = json.loads(baseline.read_text())
    saved[field] = "different"
    baseline.write_text(json.dumps(saved))
    report = compare("aaa", baseline, NEW, ITEMS, Desktop({}, "", NEVER), tmp_path / "new")
    assert not report.ok and "0 of 2" in summary(report)


@pytest.mark.parametrize("damage", ["truncated", "missing", "partial", "invalid", "short"])
def test_damaged_cache_allows_a_fresh_baseline(tmp_path: Path, baseline: Path, damage: str,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    saved = json.loads(baseline.read_text())
    match damage:
        case "missing":
            del saved["platform"]
        case "partial":
            del saved["runs"]["form"]
        case "invalid":
            saved["runs"]["form"][0]["valid"] = False
        case "short":
            saved["runs"]["form"].pop()
    baseline.write_text('{"private":' if damage == "truncated" else json.dumps(saved))
    folder = tmp_path / "fresh"
    report = compare("aaa", baseline, LAST, ITEMS, Desktop({}, "", NEVER), folder)
    assert not report.ok and "0 of 2" in report.tasks[0].problem
    assert (folder / "warm.json").is_file()
    warning = capsys.readouterr().err
    assert "baseline" in warning and "private" not in warning


@pytest.mark.parametrize(("broken", "error", "reason"), [("bbb", NEVER, "exit code 3"), ("", 0, "paused")])
def test_no_retry_or_cache_after_error(tmp_path: Path, baseline: Path, broken: str, error: int, reason: str) -> None:
    desktop = Desktop({}, broken, error)
    report = compare("aaa", baseline, NEW, ITEMS, desktop, tmp_path / "new")
    assert not report.ok and reason in summary(report)
    assert desktop.passes == [("bbb", ITEMS)]
    assert not (tmp_path / "new/warm.json").exists()


CUT = {"status": None, "failed": "IncompleteRead"}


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
    said = subprocess.run(command(version, ["no-such-task"], tmp_path), capture_output=True, text=True)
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
    previous = Version("aaa", Path(sys.executable), DEFAULT_MODEL)
    compare("older", tmp_path / "missing", previous, ITEMS, Desktop({}, "", NEVER), tmp_path / "old")
    monkeypatch.setattr(sys, "argv", ["release_compare.py", "--last", "aaa", str(tmp_path / "old/warm.json"), "--new", "bbb", sys.executable,
                                      "--items", "calc", "--out", str(tmp_path / "out"), "--summary", str(summary_file)])
    assert release_compare.main() == code
    assert desktop.passes == [("bbb", ("calc",))]
    assert summary_file.read_text(encoding="utf-8") == "before\n" + capsys.readouterr().out.removesuffix("\n")


@pytest.mark.parametrize("missing", ["--last", "--new", "--out", "--summary"])
def test_the_command_needs_both_versions_and_both_places(tmp_path, monkeypatch, capsys, missing):
    given = {"--last": ["aaa", "p"], "--new": ["bbb", "p"], "--out": [str(tmp_path)], "--summary": [str(tmp_path / "s")]}
    del given[missing]
    monkeypatch.setattr(sys, "argv", ["release_compare.py", *(word for name, words in given.items() for word in (name, *words))])
    with pytest.raises(SystemExit):
        release_compare.main()
    assert f"required: {missing}" in capsys.readouterr().err


def test_the_runner_gets_the_versions_own_bridge_driver_and_model(tmp_path):
    line = command(NEW, ["calc", "form"], tmp_path)
    assert line[0] == str(NEW.python)
    options = dict(zip(line[2::2], line[3::2]))
    assert options["--src"] == "jiuwen=bbb" and options["--bridge-python"] == str(NEW.python)
    assert (options["--model"], options["--pin"], options["--items"], options["--runs"]) == ("m", "", "calc,form", "2")
