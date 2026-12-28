import json
import sys
from pathlib import Path

import pytest

import measure_tasks as metrics


def test_false_completions_and_warm_coverage() -> None:
    records = [metrics.Trial(item="form", seed=seed, cold=False, wall_s=seed, valid=True,
                             oracle_ok=True, ending="done", profile={"brain_calls": 3})
               for seed in (1, 2, 3) for _ in range(3)]
    result = metrics.counts(records)
    assert (result["verified"], result["coverage"], result["calls"], result["completion_s"]) == (9, True, 27, 2)
    assert not metrics.counts([records[0]] * 9)["coverage"]
    assert not metrics.counts(records[:-1])["coverage"]
    assert not metrics.counts(records + records)["coverage"]
    records[0].oracle_ok = False
    records[1].ending = "failed"
    records[2].valid = False
    assert not metrics.counts(records)["coverage"]
    records[3].cold = True
    result = metrics.counts(records)
    assert (result["verified"], result["false_done"], result["completion_n"], result["coverage"]) == (6, 1, 6, False)


def test_latency_requires_observed_relevant_input() -> None:
    trial = metrics.Trial(item="inbox", start=1.5, end=3.0, page={"events": [
        {"kind": "archive", "selected": 16, "t": 2900},
        {"kind": "check", "unread": False, "selected": True, "t": 1700},
        {"kind": "check", "unread": True, "selected": False, "t": 1800},
        {"kind": "check", "unread": True, "selected": True, "t": 2250}]})
    assert metrics.first(trial) == .75
    trial.page = None
    assert metrics.first(trial) is None
    trial.page = {}
    trial.item = "form"
    trial.profile = {"first_step_s": 0.1}
    assert metrics.first(trial) is None
    trial.item = "whiteboard"
    trial.page = {"steps": [{"ok": False, "at": 1700}, {"ok": True, "at": 2900}, {"ok": True, "at": 2500}]}
    assert metrics.first(trial) == 1
    trial.page = {'steps': [{'ok': True, 'at': 3000}]}
    assert metrics.first(trial) == 1.5
    trial.item = "export"
    trial.page = {"steps": [{"ok": True, "at": 1300}, {"ok": True, "at": 3001}]}
    assert metrics.first(trial) is None


def test_tail_needs_twenty_and_uses_nearest_rank() -> None:
    assert metrics.p95(list(range(19))) is None
    assert metrics.p95(list(range(20, 0, -1))) == 19
    assert metrics.p95(list(range(21))) == 19


def test_archive_splits_cold_and_model_and_marks_missing_cost(tmp_path: Path) -> None:
    record = dict(item="calc", valid=True, seed=2, oracle_ok=True, ending="done", wall_s=180,
                  start=0, end=180, model="m", profile={"brain_calls": 2})
    trials = [record | {"cold": True}, record | {"cold": False, "wall_s": 181},
              record | {"cold": False, "model": "other"}]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in trials))
    rows = list(metrics.read(tmp_path))
    assert len(rows) == 3
    assert [r["over_limit"] for r in rows] == [0, 1, 0]
    assert all(r["limit_s"] == 180 and r["cost_usd"] is None for r in rows)
    (tmp_path / "proxy.jsonl").write_text('{"start":1,"usage":{"cost":0.012}}\n')
    assert next(metrics.read(tmp_path))["cost_usd"] == .012
    (tmp_path / "proxy.jsonl").write_text('{"start":1,"status":503}\n')
    assert next(metrics.read(tmp_path))["cost_usd"] is None
    (tmp_path / "proxy.jsonl").write_text("".join(json.dumps({"start": s})+"\n" for s in (-1, 0, 180, 181)))
    assert next(metrics.read(tmp_path))["calls"] == 2
    assert metrics.charges(tmp_path, [metrics.Trial(item="form", start=1)])["calls"] == 0
    assert metrics.charges(tmp_path, [metrics.Trial(item="form", end=2)])["calls"] == 0


def test_absolute_time_and_relative_boundary() -> None:
    assert metrics.comparison(13, 10) == {"change_pct": 30, "above_30": False}
    assert metrics.comparison(13.01, 10)["above_30"] is True
    assert metrics.comparison(4, 8)["change_pct"] == -50
    assert metrics.comparison(None, 10)["change_pct"] is None
    assert metrics.comparison(3, None)["change_pct"] is None
    assert metrics.comparison(3, 0)["change_pct"] is None


def test_incomplete_measurements_are_unknown() -> None:
    result = metrics.counts([metrics.Trial(item="form", ending="done")])
    assert result["false_done"] == 0 and result["calls"] is None
    assert result["completion_n"] == 0 and result["completion_s"] is None
    assert result["first_n"] == 0 and result["first_s"] is None


def test_distinct_agents_and_unavailable_trials(tmp_path: Path) -> None:
    runs = [dict(item="calc", agent=agent, model="m", valid=False, page=None, profile=None)
            for agent in ("jiuwen", "default")]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
    assert [row["agent"] for row in metrics.read(tmp_path)] == ["jiuwen", "default"]


def test_cli_requires_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["report", str(tmp_path)])
    with pytest.raises(SystemExit):
        metrics.main()
    (tmp_path / "runs.jsonl").write_text('{"item":"form","start":1,"end":2}\n')
    sys.argv.extend(["--os", "Linux", "--input", "typed", "--build", "v1", "--previous", str(tmp_path)])
    metrics.main()
    assert json.loads(capsys.readouterr().out)["os"] == "Linux"


def test_agent_done_cannot_override_the_page() -> None:
    run = metrics.Trial(item="export", oracle_ok=True, valid=True, ending="done", page={"ok": True, "finished": False})
    assert metrics.counts([run])["verified"] == 0
    run.page = {"ok": False, "finished": True}
    assert metrics.counts([run])["false_done"] == 1
    run.page = {"ok": True, "finished": True}
    assert metrics.counts([run])["verified"] == 1
    run.ending = "stopped"
    assert metrics.counts([run])["verified"] == 0


@pytest.mark.parametrize(("item", "limit"), [("calc", 180), ("whiteboard", 300), ("inbox", 360)])
def test_deadlines_include_timeouts_and_late_failures(item: str, limit: int) -> None:
    trials = [metrics.Trial(item=item, valid=True, ending=ending, wall_s=limit + extra)
              for ending, extra in (("timeout", 0), ("timeout", .01), ("failed", .01), ("failed", 0))]
    trials.append(metrics.Trial(item=item, valid=False, ending="timeout", wall_s=limit + 1))
    result = metrics.counts(trials)
    assert result["over_limit"] == 3
    assert result["completion_n"] == 0
