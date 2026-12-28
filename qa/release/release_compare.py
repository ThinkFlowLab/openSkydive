"""Compare one candidate pass with saved warm results for the last release."""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

QA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QA / "live"))

from release_verdict import NotComparable, Reason, Run, flags  # noqa: E402

ITEMS = ("calc", "calc-long", "form", "export", "whiteboard", "inbox")
WARM = 2  # counted runs of a task in one pass
WORDS: dict[Reason, str] = {"right": "fewer right runs", "time": "slower", "calls": "more model calls"}


@dataclass(frozen=True)
class Version:
    commit: str
    python: Path
    model: str


@dataclass(frozen=True)
class Pass:
    """One start of run_demo.py: its counted runs by task, and what every call in it cost."""

    runs: dict[str, list[Run]]
    model_s: float
    usd: float
    hosts: Counter[str]  # which hosts of the model answered, and how many calls
    exit_code: int


class Baseline(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    commit: str
    platform: str
    model: str
    runs: dict[str, list[Run]]


@dataclass(frozen=True)
class Task:
    name: str
    old: list[Run]
    new: list[Run]
    problem: str


@dataclass(frozen=True)
class Report:
    last: str
    new: Version
    tasks: list[Task]
    measured: Pass

    @property
    def ok(self) -> bool:
        return not any(task.problem for task in self.tasks)


def _words(worse: frozenset[Reason]) -> str:
    return ", ".join(WORDS[reason] for reason in WORDS if reason in worse)


Runner = Callable[[Version, Sequence[str], Path], int]


def command(version: Version, items: Sequence[str], out: Path) -> list[str]:
    return [str(version.python), str(QA / "demo" / "run_demo.py"), "--agents", "jiuwen", "--items", ",".join(items),
            "--runs", str(WARM), "--seeds", "12", "--src", f"jiuwen={version.commit}", "--bridge-python", str(version.python),
            "--model", version.model, "--pin", "", "--out", str(out), "--no-desk-checks"]


def on_this_desktop(version: Version, items: Sequence[str], out: Path) -> int:
    return subprocess.run(command(version, items, out), cwd=QA.parent).returncode


def read_pass(version: Version, out: Path, exit_code: int) -> Pass:
    calls = sorted(_lines(out / "proxy.jsonl"), key=lambda call: call["start"])  # a call is logged when it ends
    runs: dict[str, list[Run]] = {}
    for run in _lines(out / "runs.jsonl"):
        if run["cold"]:
            continue
        own = [call for call in calls if run["start"] <= call["start"] <= run["end"]]
        runs.setdefault(run["item"], []).append(
            Run(ok=bool(run["ok"]), valid=bool(run["valid"]) and _answered(own, bool(run["ok"])), wall_s=run["wall_s"], calls=len(own), model=version.model))
    return Pass(runs=runs, model_s=sum(call.get("ms") or 0 for call in calls) / 1000,
                usd=sum((call.get("usage") or {}).get("cost") or 0 for call in calls),
                hosts=Counter(call.get("served_by") or "no host named" for call in calls), exit_code=exit_code)


def _answered(calls: Sequence[dict], ok: bool) -> bool:
    """Whether the provider answered every call the run needed. An agent whose task is done may hang up on its last call."""
    needed = calls[:-1] if ok and calls and calls[-1].get("failed") else calls
    return all(call.get("status") == 200 and not call.get("error") and not call.get("parse_error") for call in needed)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def saved_runs(path: Path, commit: str, model: str) -> dict[str, list[Run]]:
    if not path.is_file():
        return {}
    try:
        saved = Baseline.model_validate_json(path.read_bytes())
    except ValidationError:
        print("::warning::Cannot read the release baseline format", file=sys.stderr)
        return {}
    if not complete(saved.runs):
        print("::warning::Incomplete release baseline", file=sys.stderr)
        return {}
    if (saved.commit, saved.platform, saved.model) != (commit, sys.platform, model):
        return {}
    return saved.runs


def complete(runs: dict[str, list[Run]]) -> bool:
    return (runs.keys() == set(ITEMS)
            and all(len(rows) == WARM and all(row.valid for row in rows) for rows in runs.values()))


def compare(last: str, baseline: Path, new: Version, items: Sequence[str], run: Runner, out: Path) -> Report:
    if not items or len(set(items)) != len(items) or not set(items).issubset(ITEMS):
        raise ValueError("Select each release task at most once")
    old = saved_runs(baseline, last, new.model)
    measured = read_pass(new, out, run(new, items, out))
    if measured.exit_code == 0 and complete(measured.runs):
        saved = Baseline(commit=new.commit, platform=sys.platform, model=new.model, runs=measured.runs)
        (out / "warm.json").write_text(saved.model_dump_json(), encoding="utf-8")
    tasks = [_judged(name, old.get(name, []), measured) for name in items]
    return Report(last, new, tasks, measured)


def _judged(name: str, old: list[Run], measured: Pass) -> Task:
    new = measured.runs.get(name, [])
    if measured.exit_code:
        return Task(name, old, new, f"candidate exit code {measured.exit_code}")
    if len(old) != WARM or len(new) != WARM:
        return Task(name, old, new, f"not comparable: saved {len(old)} of {WARM}, candidate {len(new)} of {WARM}")
    try:
        worse = flags(old, new)
    except NotComparable as why:
        return Task(name, old, new, f"not comparable: {why}")
    return Task(name, old, new, f"inconclusive: {_words(worse)}" if worse else "")


def summary(report: Report) -> str:
    measured = report.measured
    hosts = ", ".join(f"{host} {calls}" for host, calls in measured.hosts.most_common())
    head = (f"## Release check on {sys.platform}: {'not worse' if report.ok else 'INCONCLUSIVE'}\n\n"
            f"Last release `{report.last[:8]}`, candidate `{report.new.commit[:8]}`, model `{report.new.model}`. "
            f"Model time {measured.model_s:.0f} s, cost ${measured.usd:.3f}. Answered by: {hosts or 'nobody'}.\n\n"
            "| Task | Version | Right | Warm seconds | Median s | Model calls | Result |\n"
            "|---|---|---|---|---|---|---|\n")
    return head + "".join(f"| {task.name} | saved | {_numbers(task.old)} | |\n"
                          f"| {task.name} | candidate | {_numbers(task.new)} | {task.problem or 'fine'} |\n"
                          for task in report.tasks)


def _numbers(runs: Sequence[Run]) -> str:
    right = [run for run in runs if run.ok]
    median = f"{statistics.median(run.wall_s for run in right):.1f}" if right else "-"
    calls = f"{statistics.median(run.calls for run in right):g}" if right else "-"
    return f"{len(right)} of {len(runs)} | {', '.join(f'{run.wall_s:.1f}' for run in runs)} | {median} | {calls}"


def default_model(python: Path) -> str:
    asked = subprocess.run([str(python), "-c", "from openskydive_bridge.model_config import DEFAULT_MODEL; print(DEFAULT_MODEL)"],
                           capture_output=True, text=True, check=True)
    return asked.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--last", nargs=2, metavar=("COMMIT", "BASELINE"), required=True)
    parser.add_argument("--new", nargs=2, metavar=("COMMIT", "PYTHON"), required=True)
    parser.add_argument("--items", default=",".join(ITEMS))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    # absolute(), not resolve(): an environment's python is a link, and its target is not the environment.
    python = Path(args.new[1]).absolute()
    new = Version(args.new[0], python, default_model(python))
    report = compare(args.last[0], Path(args.last[1]), new, args.items.split(","), on_this_desktop, args.out.resolve())
    text = summary(report)
    print(text)
    with args.summary.open("a", encoding="utf-8") as file:
        file.write(text)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
