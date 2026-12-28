"""Grade the release bridge on TerpPilot's 48 Windows jobs."""

import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from openskydive_bridge.model_config import DEFAULT_MODEL
from pydantic import BaseModel, computed_field

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "qa/live"
sys.path[:0] = [str(LIVE), str(ROOT / "build/nullius/app")]

import job_compare
from nullius.standard.calls import relay

JOBS = 48


class Result(BaseModel):
    model: str
    misses: dict[str, str]
    last_s: float | None
    calls: int
    usd: float | None

    @computed_field
    @property
    def correct(self) -> int:
        return JOBS - len(self.misses)

    def summary(self) -> str:
        elapsed = "unknown" if self.last_s is None else f"{self.last_s:.2f} s"
        cost = "unknown" if self.usd is None else f"${self.usd:.6f}"
        return (f"## TerpPilot on Windows (advisory)\n\n{self.correct}/{JOBS} with {self.model}. "
                f"The median time to the last action on correct single-turn jobs was {elapsed}. "
                f"The relay recorded {self.calls} model calls. Reported cost was {cost}.\n")

    def publish(self, summary: Path, artifact: Path) -> None:
        artifact.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        with summary.open("a", encoding="utf-8") as report:
            print(self.summary(), file=report)


def verify(run: job_compare.Run, calls: list[dict]) -> None:
    if len(run.jobs) != JOBS:
        raise RuntimeError(f"Expected {JOBS} TerpPilot jobs")
    if not calls or relay.failure(calls) or any(job.provider_error for job in run.jobs.values()):
        raise RuntimeError("Incomplete model run")


def score(run: job_compare.Run, calls: list[dict]) -> Result:
    verify(run, calls)
    times = [job.last_s for job in run.jobs.values() if job.ok and job.one_go and job.last_s is not None]
    cost = sum(call["cost_usd"] for call in calls) if all("cost_usd" in call for call in calls) else None
    return Result(model=DEFAULT_MODEL, misses={name: job.verdict for name, job in run.jobs.items() if not job.ok},
                  last_s=statistics.median(times) if times else None, calls=len(calls), usd=cost)


def play(bench: Path, home: Path, gateway: str) -> job_compare.Run:
    session = home / "session"
    env = dict(os.environ, OPENROUTER_API_KEY=relay.PLACEHOLDER_KEY, OPENSKYDIVE_GATEWAY_URL=gateway,
               OPENSKYDIVE_MODEL=DEFAULT_MODEL, OPENSKYDIVE_AGENT="jiuwen", OPENSKYDIVE_PROVIDER="openrouter",
               TEMP=str(home), TMP=str(home), TMPDIR=str(home))
    command = [str(bench / ".venv/Scripts/python.exe"), "lab/bench.py"]
    adapter = [sys.executable, str(LIVE / "job_lines.py"), "--isolated-desktop", "--agent", "cloud", "--out", str(session)]
    subprocess.run([*command, "command", "openSkydive", "here", "--", *adapter], cwd=bench, env=env,
                   stdout=subprocess.DEVNULL, check=True, timeout=3600)
    record, = (home / "terppilot-lab").glob("bench-openskydive-*.json")
    checked = record.rename(session / "record.json")
    subprocess.run([*command, "check", str(checked)], cwd=bench, env=env, check=True, timeout=60)
    metadata = {"agent": "jiuwen", "model": DEFAULT_MODEL}
    (session / "meta.json").write_text(json.dumps(metadata), encoding="utf-8")
    run, = job_compare.runs(session)
    return run


def main() -> None:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or sys.platform != "win32":
        raise SystemExit("Run only on GitHub-hosted Windows")
    key = os.environ.pop("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise SystemExit("Missing OpenRouter key")
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        proxy = relay.Relay("https://openrouter.ai/api/v1", key, str(home / "calls"),
                            model=DEFAULT_MODEL, max_calls=480).start()
        try:
            run = play(ROOT / "build/terppilot", home, proxy.url("terppilot"))
        finally:
            proxy.stop()
        result = score(run, proxy.calls("terppilot"))
        result.publish(Path(os.environ["GITHUB_STEP_SUMMARY"]), Path(os.environ["RUNNER_TEMP"]) / "terppilot.json")


if __name__ == "__main__":
    main()
