"""How qa/release/release_compare.py runs two versions, reads their runs and reports, with a stand-in for the desktop runs."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

import release_compare
from openskydive_bridge.model_config import DEFAULT_MODEL
from release_compare import Version, command, compare, default_model, read_pass, summary

LAST = Version(name="last", commit="aaa", python=Path("/last/python"), model="m")
NEW = Version(name="new", commit="bbb", python=Path("/new/python"), model="m")
NEVER = -1
Script = dict[tuple[str, str], list[float]]  # (version, task): its counted times, one entry a round


class Desktop:
    """Writes what run_demo.py leaves behind: one cold run of 99 s and two counted runs of each task, four calls each."""

    def __init__(self, times: Script, broken: str, error_in: int):
        self.times, self.broken, self.error_in = times, broken, error_in
        self.passes: list[tuple[str, tuple[str, ...]]] = []

    def __call__(self, version, items, out):
        turn = len(self.passes)
        self.passes.append((version.name, tuple(items)))
        out.mkdir(parents=True)
        if version.name == self.broken:
            return 3
        runs, calls, now = [], [], 1000.0
        for item in items:
            by_round = self.times.get((version.name, item), [10.0])
            seconds = by_round[min(turn // 4, len(by_round) - 1)]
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


def report_of(tmp_path, desktop):
    return compare(LAST, NEW, ("calc", "form"), desktop, tmp_path)


def test_each_version_runs_first_and_last_as_often(tmp_path):
    desktop = Desktop({}, "", NEVER)
    assert report_of(tmp_path, desktop).ok
    assert desktop.passes == [(name, ("calc", "form")) for name in ("last", "new", "new", "last")]
    assert sorted(folder.name for folder in (tmp_path / "round-1").iterdir()) == ["1-last", "2-new", "3-new", "4-last"]


def test_cold_runs_do_not_count(tmp_path):
    [calc, _] = report_of(tmp_path, Desktop({}, "", NEVER)).tasks
    assert [(run.wall_s, run.calls) for run in calc.rounds[0].new] == [(10.0, 4)] * 4


def test_only_a_flagged_task_runs_again(tmp_path):
    desktop = Desktop({("new", "calc"): [20.0]}, "", NEVER)
    report_of(tmp_path, desktop)
    assert [items for _, items in desktop.passes[4:]] == [("calc",)] * 4


@pytest.mark.parametrize(("times", "ok"), [([20.0, 20.0], False), ([20.0, 10.0], True)])
def test_slow_twice_is_red_and_slow_once_is_green(tmp_path, times, ok):
    report = report_of(tmp_path, Desktop({("new", "calc"): times}, "", NEVER))
    assert report.ok is ok
    assert ("slower" in summary(report)) is (not ok)


def test_a_version_that_does_not_run_is_red_and_says_its_exit_code(tmp_path):
    report = report_of(tmp_path, Desktop({}, "new", NEVER))
    assert not report.ok
    assert "exit code 3" in summary(report)


def test_a_provider_error_is_tried_again_and_does_not_count_as_slower(tmp_path):
    desktop = Desktop({}, "", 1)
    assert report_of(tmp_path, desktop).ok
    assert len(desktop.passes) == 8


def test_two_models_are_not_compared(tmp_path):
    other = Version(name="new", commit="bbb", python=Path("/new/python"), model="other")
    report = compare(LAST, other, ["calc"], Desktop({}, "", NEVER), tmp_path)
    assert not report.ok
    assert "two models" in summary(report)


def test_the_summary_shows_every_run_and_what_the_check_cost(tmp_path):
    text = summary(report_of(tmp_path, Desktop({("new", "calc"): [11.5]}, "", NEVER)))
    assert "| calc | 1 | last | 4 of 4 | 10.0, 10.0, 10.0, 10.0 | 10.0 | 4 |  |\n" in text
    assert "| calc | 1 | new | 4 of 4 | 11.5, 11.5, 11.5, 11.5 | 11.5 | 4 | fine |\n" in text
    # Cold runs are paid for too: 4 passes of 2 tasks, 3 runs and 4 calls of half a second.
    assert "Model time 48 s, cost $0.096." in text


def test_the_result_stands_once_in_the_last_round(tmp_path):
    text = summary(report_of(tmp_path, Desktop({("new", "calc"): [20.0, 20.0]}, "", NEVER)))
    assert "| calc | 1 | new | 4 of 4 | 20.0, 20.0, 20.0, 20.0 | 20.0 | 4 |  |\n" in text
    assert "| calc | 2 | new | 4 of 4 | 20.0, 20.0, 20.0, 20.0 | 20.0 | 4 | slower |\n" in text


def test_a_call_the_provider_cut_short_adds_no_time_and_no_cost(tmp_path):
    (tmp_path / "proxy.jsonl").write_text('{"start": 1, "status": 503}\n{"start": 2, "ms": 250, "status": 200, "usage": {"cost": 0.5}}\n')
    one = read_pass(NEW, tmp_path, 0)
    assert (one.model_s, one.usd, one.runs) == (0.25, 0.5, {})


def test_the_model_is_the_versions_own_default():
    assert default_model(Path(sys.executable)) == DEFAULT_MODEL


def test_a_version_whose_bridge_does_not_start_stops_the_check(tmp_path):
    broken = tmp_path / "python"
    broken.write_text("#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    with pytest.raises(subprocess.CalledProcessError):
        default_model(broken)


@pytest.mark.parametrize(("times", "code"), [([10.0], 0), ([20.0], 1)])
def test_the_command_ends_with_the_verdict_and_adds_it_to_the_summary_file(tmp_path, monkeypatch, capsys, times, code):
    summary_file = tmp_path / "summary.md"
    summary_file.write_text("before\n")
    monkeypatch.setattr(release_compare, "on_this_desktop", Desktop({("new", "calc"): times}, "", NEVER))
    monkeypatch.setattr(sys, "argv", ["release_compare.py", "--last", "aaa", sys.executable, "--new", "bbb", sys.executable,
                                      "--items", "calc", "--out", str(tmp_path / "out"), "--summary", str(summary_file)])
    assert release_compare.main() == code
    assert summary_file.read_text() == "before\n" + capsys.readouterr().out.removesuffix("\n")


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
    assert line[0] == "/new/python"
    options = dict(zip(line[2::2], line[3::2]))
    assert options["--src"] == "jiuwen=bbb" and options["--bridge-python"] == "/new/python"
    assert (options["--model"], options["--pin"], options["--items"], options["--runs"]) == ("m", "", "calc,form", "2")
