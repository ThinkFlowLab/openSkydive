"""Runs the demo tasks with the last release and a new version in turn on this desktop, and says whether the new one is worse.

    python qa/release/release_compare.py --last COMMIT PYTHON --new COMMIT PYTHON --out DIR --summary FILE

PYTHON is the bridge environment of that version, with its own driver. The model key comes from OPENROUTER_API_KEY.
It takes the desktop and calls a paid model. Exit code: 0 not worse, 1 worse or not comparable.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

QA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QA / "live"))

from release_verdict import NotComparable, Reason, Run, failed, flags  # noqa: E402

ITEMS = ("calc", "calc-long", "form", "export", "whiteboard", "inbox")
WARM = 2  # counted runs of a task in one pass
WORDS: dict[Reason, str] = {"right": "fewer right runs", "time": "slower", "calls": "more model calls"}


@dataclass(frozen=True)
class Version:
    name: Literal["last", "new"]
    commit: str
    python: Path
    model: str


@dataclass(frozen=True)
class Pass:
    """One start of run_demo.py: its counted runs by task, and what every call in it cost."""

    runs: dict[str, list[Run]]
    model_s: float
    usd: float
    exit_code: int


@dataclass(frozen=True)
class Round:
    old: list[Run]
    new: list[Run]
    worse: frozenset[Reason]
    why_not: str  # why the two were not compared, "" when they were


@dataclass(frozen=True)
class Task:
    name: str
    rounds: list[Round]

    @property
    def problem(self) -> str:
        """"" when the new version is not worse. One bad round alone is not enough."""
        last = self.rounds[-1]
        if last.why_not:
            return f"not comparable: {last.why_not}"
        worse = failed(self.rounds[0].worse, last.worse)
        if self.rounds[0].why_not and last.worse:
            return "not comparable: only one round could be compared, and it was worse"
        return ", ".join(WORDS[reason] for reason in WORDS if reason in worse)


@dataclass(frozen=True)
class Report:
    last: Version
    new: Version
    tasks: list[Task]
    model_s: float
    usd: float

    @property
    def ok(self) -> bool:
        return not any(task.problem for task in self.tasks)


Runner = Callable[[Version, Sequence[str], Path], int]


def command(version: Version, items: Sequence[str], out: Path) -> list[str]:
    return [str(version.python), str(QA / "demo" / "run_demo.py"), "--agents", "jiuwen", "--items", ",".join(items),
            "--runs", str(WARM), "--seeds", "12", "--src", f"jiuwen={version.commit}", "--bridge-python", str(version.python),
            "--model", version.model, "--pin", "", "--out", str(out), "--no-desk-checks"]


def on_this_desktop(version: Version, items: Sequence[str], out: Path) -> int:
    return subprocess.run(command(version, items, out), cwd=QA.parent).returncode


def read_pass(version: Version, out: Path, exit_code: int) -> Pass:
    calls = _lines(out / "proxy.jsonl")
    runs: dict[str, list[Run]] = {}
    for run in _lines(out / "runs.jsonl"):
        if run["cold"]:
            continue
        own = [call for call in calls if run["start"] <= call["start"] <= run["end"]]
        answered = all(call.get("status") == 200 for call in own)
        runs.setdefault(run["item"], []).append(
            Run(ok=bool(run["ok"]), valid=bool(run["valid"]) and answered, wall_s=run["wall_s"], calls=len(own), model=version.model))
    return Pass(runs=runs, model_s=sum(call.get("ms") or 0 for call in calls) / 1000,
                usd=sum((call.get("usage") or {}).get("cost") or 0 for call in calls), exit_code=exit_code)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def compare(last: Version, new: Version, items: Sequence[str], run: Runner, out: Path) -> Report:
    first, passes = _round(last, new, items, run, out / "round-1")
    again = [name for name in items if first[name].worse or first[name].why_not]
    second: dict[str, Round] = {}
    if again:
        second, more = _round(last, new, again, run, out / "round-2")
        passes += more
    return Report(last=last, new=new, tasks=[Task(name, [first[name], *([second[name]] if name in second else [])]) for name in items],
                  model_s=sum(one.model_s for one in passes), usd=sum(one.usd for one in passes))


def _round(last: Version, new: Version, items: Sequence[str], run: Runner, out: Path) -> tuple[dict[str, Round], list[Pass]]:
    """Last release, new, new, last release: a machine that gets slower meanwhile slows both alike."""
    passes: list[tuple[Version, Pass]] = []
    for turn, version in enumerate((last, new, new, last), 1):
        folder = out / f"{turn}-{version.name}"
        passes.append((version, read_pass(version, folder, run(version, items, folder))))
    return {name: _judged(name, last, new, passes) for name in items}, [one for _, one in passes]


def _judged(name: str, last: Version, new: Version, passes: Sequence[tuple[Version, Pass]]) -> Round:
    old_runs, new_runs = ([run for version, one in passes if version is side for run in one.runs.get(name, [])] for side in (last, new))
    missing = [f"{version.name}: {len(one.runs.get(name, []))} of {WARM} runs, exit code {one.exit_code}"
               for version, one in passes if len(one.runs.get(name, [])) != WARM]
    try:
        if missing:
            raise NotComparable("; ".join(missing))
        return Round(old_runs, new_runs, flags(old_runs, new_runs), "")
    except NotComparable as why:
        return Round(old_runs, new_runs, frozenset(), str(why))


def summary(report: Report) -> str:
    head = (f"## Release check on {sys.platform}: {'not worse' if report.ok else 'WORSE OR NOT COMPARABLE'}\n\n"
            f"Last release `{report.last.commit[:8]}`, new version `{report.new.commit[:8]}`, model `{report.new.model}`. "
            f"Model time {report.model_s:.0f} s, cost ${report.usd:.3f}.\n\n"
            "| Task | Round | Version | Right | Seconds, each run | Median s | Model calls | Result |\n|---|---|---|---|---|---|---|---|\n")
    return head + "".join(_rows(task) for task in report.tasks)


def _rows(task: Task) -> str:
    rows = []
    for number, one in enumerate(task.rounds, 1):
        for name, runs in (("last", one.old), ("new", one.new)):
            right = [run for run in runs if run.ok]
            median = f"{statistics.median(run.wall_s for run in right):.1f}" if right else "-"
            calls = f"{statistics.median(run.calls for run in right):g}" if right else "-"
            result = (task.problem or "fine") if name == "new" and number == len(task.rounds) else ""
            rows.append(f"| {task.name} | {number} | {name} | {len(right)} of {len(runs)} | "
                        f"{', '.join(f'{run.wall_s:.1f}' for run in runs)} | {median} | {calls} | {result} |\n")
    return "".join(rows)


def default_model(python: Path) -> str:
    asked = subprocess.run([str(python), "-c", "from openskydive_bridge.model_config import DEFAULT_MODEL; print(DEFAULT_MODEL)"],
                           capture_output=True, text=True, check=True)
    return asked.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("last", "new"):
        parser.add_argument(f"--{name}", nargs=2, metavar=("COMMIT", "PYTHON"), required=True)
    parser.add_argument("--items", default=",".join(ITEMS))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    # absolute(), not resolve(): an environment's python is a link, and its target is not the environment.
    last, new = (Version(name, commit, Path(python).absolute(), default_model(Path(python).absolute()))
                 for name, (commit, python) in (("last", args.last), ("new", args.new)))
    report = compare(last, new, args.items.split(","), on_this_desktop, args.out.resolve())
    text = summary(report)
    print(text)
    with args.summary.open("a", encoding="utf-8") as file:
        file.write(text)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
