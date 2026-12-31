"""Grade the installed release on three SkyBench Job Application forms."""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Self  # Any: the values of a task status, as RemoteControl declares it

import installed

sys.path.insert(0, str(installed.QA.parent / "build/nullius/app"))
from nullius.catalogue.benchmarks.skybench import driver, native
from nullius.standard.calls import relay
from openskydive_bridge import remote_control
from openskydive_bridge.model_config import DEFAULT_MODEL
from openskydive_bridge.remote_state import WAITING
from pydantic import BaseModel

demo_platform = installed.demo_platform
OPENROUTER = "https://openrouter.ai/api/v1"


@contextmanager
def process(command: list[str], env: dict[str, str]) -> Iterator[subprocess.Popen[bytes]]:
    child = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield child
    finally:
        child.terminate()
        try:
            child.wait(10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(10)


@contextmanager
def chromium(url: str) -> Iterator[None]:
    path, _ = demo_platform.browser()
    if not path:
        raise FileNotFoundError("Missing Chrome or Edge")
    with tempfile.TemporaryDirectory() as profile:
        command = [path, f"--user-data-dir={profile}", f"--app={url}", "--window-size=1280,900",
                   "--no-first-run", "--no-default-browser-check", *demo_platform.browser_flags()]
        with process(command, demo_platform.browser_env()):
            yield


class AskedUser(RuntimeError):
    pass


class Unattended(remote_control.RemoteControl):
    """Ends the form when the app asks the user, since nobody is there to answer."""

    async def task_status(self) -> dict[str, Any]:
        status = await super().task_status()
        if status["phase"] == WAITING:
            raise AskedUser(status.get("waiting_for"))
        return status


remote_control.RemoteControl = Unattended  # native.play looks the class up by this name


class Result(BaseModel):
    unit: str
    outcome: str
    correct: int | None
    fields: int | None
    seconds: float | None
    calls: int
    usd: float | None

    @classmethod
    def measured(cls, unit: str, outcome: str, checks: dict[str, bool], seconds: float | None, calls: list[dict]) -> Self:
        cost = sum(call["cost_usd"] for call in calls) if calls and all("cost_usd" in call for call in calls) else None
        return cls(unit=unit, outcome=outcome, correct=sum(checks.values()) if checks else None,
                   fields=len(checks) or None, seconds=seconds, calls=len(calls), usd=cost)

    def publish(self, results: Path, summary: Path) -> None:
        row = self.model_dump_json()
        print(row)
        with results.open("a", encoding="utf-8") as log:
            print(row, file=log)
        with summary.open("a", encoding="utf-8") as report:
            fields = f"{self.correct}/{self.fields}" if self.fields else "ungraded"
            cost = f"${self.usd:.6f}" if self.usd is not None else "unknown"
            print(f"| {self.unit} | {self.outcome} | {fields} | {self.seconds if self.seconds is not None else '-'} | "
                  f"{self.calls} | {cost} |", file=report)


def play(trial: driver.Task, app: str, home: Path, gateway: str) -> dict:
    env = installed.settings(home, relay.PLACEHOLDER_KEY)
    env["OPENSKYDIVE_GATEWAY_URL"] = gateway
    with process([app], env) as child:
        link = native.endpoint(child, home / "mcp.json")
        return native.play(trial, link, native.safari if sys.platform == "darwin" else chromium)


def attempt(unit: str, app: str, key: str, home: Path) -> Result:
    trial = driver.task(unit)
    proxy = relay.Relay(OPENROUTER, key, str(home / "calls"), model=DEFAULT_MODEL).start()
    try:
        record = play(trial, app, home, proxy.url(unit))
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        problem = type(error).__name__
        if isinstance(error, RuntimeError):
            said = ascii(str(error)).replace("##[", "## [")  # GitHub runs "::" at a line's start and "##[" anywhere
            print(f"{unit} ended early: {said}")
    else:
        problem = ""
    finally:
        proxy.stop()
    calls = proxy.calls(unit)
    failure = relay.failure(calls, agent=True)
    if failure or problem or not calls:
        reason = failure[0] if failure else problem or "NoModelCalls"
        return Result.measured(unit, reason, {}, None, calls)
    grade = trial.grade(record)
    return Result.measured(unit, "pass" if grade["passed"] else "miss", grade["detail"]["checks"], record["seconds"], calls)


def keep_run_logs(home: Path, unit: str, folder: Path) -> None:
    try:
        folder.mkdir(exist_ok=True)
        for log in (home / "runs").glob("*.jsonl"):
            shutil.copyfile(log, folder / f"{unit}-{log.name}")
    except OSError as error:  # the remaining forms still run
        print(f"Run log of {unit} not saved: {type(error).__name__}")


def main() -> int:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Run only on a GitHub-hosted desktop")
    os.environ.pop("COMPUTER_USE_MACOS_DRIVER", None)
    os.environ.pop("OPENROUTER_API_KEY", None)
    key = sys.stdin.read().strip()
    if not key:
        raise SystemExit("Missing OpenRouter key")
    summary, results = Path(os.environ["GITHUB_STEP_SUMMARY"]), Path(sys.argv[2])
    browser = "Safari" if sys.platform == "darwin" else demo_platform.browser()[1]
    with summary.open("a", encoding="utf-8") as report:
        print(f"## SkyBench on {sys.platform} with {browser} and {DEFAULT_MODEL} (advisory)\n", file=report)
        print("| Form | Outcome | Fields | Seconds | Calls | Cost |\n|---|---|---|---|---|---|", file=report)
    failed = False
    for unit in driver.units("mac-applications")["units"]:
        print(f"Starting {unit}")
        with tempfile.TemporaryDirectory() as folder:
            try:
                result = attempt(unit, sys.argv[1], key, Path(folder))
            finally:
                keep_run_logs(Path(folder), unit, results.parent / "skybench-runs")
            result.publish(results, summary)
        failed |= result.outcome != "pass"
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
