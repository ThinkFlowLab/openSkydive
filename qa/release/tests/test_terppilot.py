import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "qa/release"), str(ROOT / "bridge")]

import terppilot_release as pilot
from tests.test_job_compare import _run


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    bench = tmp_path / "pilot"
    bench.mkdir()
    jobs = {f"task {n}": (True, n) for n in range(1, 49)}
    jobs["task 1"] = (True, 99, {"goals": ["private", "follow-up"]})
    jobs["task 2"] = (False, 99)
    jobs["task 3"] = (True, 1, {"record": {"last_ms": None}})
    _run(tmp_path / "session", jobs)
    scratch = tmp_path / "terppilot-lab"
    scratch.mkdir()
    (tmp_path / "session/record.json").rename(scratch / "bench-openskydive-123.json")
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setenv("OPENROUTER_API_KEY", "private")
    return runner


def test_grades_all_jobs_once_and_checks_the_same_record(tmp_path: Path, desktop: Mock) -> None:
    run = pilot.play(tmp_path / "pilot", tmp_path, "http://127.0.0.1:1234/v1")
    launch, verify = desktop.call_args_list
    command = launch.args[0]
    assert command[2:6] == ["command", "openSkydive", "here", "--"]
    assert command[6] == sys.executable
    assert command[8:] == ["--isolated-desktop", "--agent", "cloud", "--out", str(tmp_path / "session")]
    assert launch.kwargs["env"]["OPENROUTER_API_KEY"] == pilot.relay.PLACEHOLDER_KEY
    assert launch.kwargs["env"]["OPENSKYDIVE_GATEWAY_URL"] == "http://127.0.0.1:1234/v1"
    assert verify.args[0] == command[:2] + ["check", str(tmp_path / "session/record.json")]
    assert all(c.kwargs["check"] and "private" not in c.kwargs["env"].values() for c in (launch, verify))
    result = pilot.score(run, [{"status": 200, "cost_usd": .025}, {"status": 200, "cost_usd": .01}])
    result.publish(tmp_path / "summary", tmp_path / "result.json")
    summary = (tmp_path / "summary").read_text()
    assert "47/48" in summary and "26.00 s" in summary and "$0.035000" in summary
    saved = (tmp_path / "result.json").read_text()
    assert "private" not in saved and "follow-up" not in saved
    assert json.loads(saved)["misses"] == {"task 2": "wrong"}


def test_rejected_record_stops_scoring(tmp_path: Path, desktop: Mock) -> None:
    desktop.side_effect = [None, subprocess.CalledProcessError(1, "check")]
    with pytest.raises(subprocess.CalledProcessError):
        pilot.play(tmp_path / "pilot", tmp_path, "gateway")


def test_unknown_cost_and_no_single_turn_success(tmp_path: Path, desktop: Mock) -> None:
    run = pilot.play(tmp_path / "pilot", tmp_path, "gateway")
    run.jobs.update(dict.fromkeys(run.jobs, run.jobs["task 2"]))
    result = pilot.score(run, [{"status": 200}])
    assert result.usd is None and result.last_s is None
    assert "0/48" in result.summary() and "unknown" in result.summary()


@pytest.mark.parametrize("calls", [[], [{"status": 401}], [{"refused": "calls"}]])
def test_provider_failure_has_no_score(tmp_path: Path, desktop: Mock, calls: list[dict]) -> None:
    run = pilot.play(tmp_path / "pilot", tmp_path, "gateway")
    with pytest.raises(RuntimeError, match="model"):
        pilot.score(run, calls)


def test_partial_run_has_no_score(tmp_path: Path, desktop: Mock) -> None:
    run = pilot.play(tmp_path / "pilot", tmp_path, "gateway")
    run.jobs.pop("task 48")
    with pytest.raises(RuntimeError, match="48"):
        pilot.score(run, [{"status": 200}])


def test_provider_interruption_before_last_job(tmp_path: Path, desktop: Mock) -> None:
    turns = tmp_path / "session/jobs.jsonl"
    first, *rest = turns.read_text().splitlines()
    turns.write_text("\n".join([json.dumps(dict(json.loads(first), provider_error=True)), *rest]))
    run = pilot.play(tmp_path / "pilot", tmp_path, "gateway")
    with pytest.raises(RuntimeError, match="model"):
        pilot.score(run, [{"status": 200}])


def test_hosted_run_stops_relay_and_publishes(tmp_path: Path, desktop: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = Mock()
    proxy.calls.return_value = [{"status": 200}]
    proxy.url.return_value = "gateway"
    factory = Mock()
    factory.return_value.start.return_value = proxy
    monkeypatch.setattr(pilot.relay, "Relay", factory)
    monkeypatch.setattr(pilot.tempfile, "TemporaryDirectory", lambda: nullcontext(str(tmp_path)))
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    pilot.main()
    proxy.stop.assert_called_once()
    assert "47/48" in (tmp_path / "summary").read_text()
    assert json.loads((tmp_path / "terppilot.json").read_text())["calls"] == 1


def test_requires_hosted_windows_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    with pytest.raises(SystemExit, match="GitHub"):
        pilot.main()
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(SystemExit, match="GitHub"):
        pilot.main()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="key"):
        pilot.main()
