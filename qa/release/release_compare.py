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
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

QA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QA / "live"))

from release_verdict import NotComparable, Reason, Run, flags  # noqa: E402

ITEMS = ("calc", "calc-long", "form", "export", "whiteboard", "inbox")
WARM = 5  # counted runs of a task for each version
Side = Literal["last", "new"]
# Counted runs in each start of run_demo.py. The new version is in the middle: a machine that gets slower slows both.
PASSES: tuple[tuple[Side, int], ...] = (("last", 3), ("new", WARM), ("last", 2))
NAMES: dict[Side, str] = {"last": "last release", "new": "new version"}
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


@dataclass(frozen=True)
class Task:
    name: str
    old: list[Run]
    new: list[Run]
    problem: str


@dataclass(frozen=True)
class Report:
    last: Version
    new: Version
    tasks: list[Task]
    passes: list[Pass]

    @property
    def ok(self) -> bool:
        return not any(task.problem for task in self.tasks)


def _words(worse: frozenset[Reason]) -> str:
    return ", ".join(WORDS[reason] for reason in WORDS if reason in worse)


Runner = Callable[[Version, Sequence[str], int, Path], int]


def command(version: Version, items: Sequence[str], warm: int, out: Path) -> list[str]:
    return [str(version.python), str(QA / "demo" / "run_demo.py"), "--agents", "jiuwen", "--items", ",".join(items),
            "--runs", str(warm), "--seeds", "12", "--src", f"jiuwen={version.commit}", "--bridge-python", str(version.python),
            "--model", version.model, "--pin", "", "--out", str(out), "--no-desk-checks"]


def on_this_desktop(version: Version, items: Sequence[str], warm: int, out: Path) -> int:
    return subprocess.run(command(version, items, warm, out), cwd=QA.parent).returncode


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


def compare(last: Version, new: Version, items: Sequence[str], run: Runner, out: Path) -> Report:
    if not items or len(set(items)) != len(items) or not set(items).issubset(ITEMS):
        raise ValueError("Select each release task at most once")
    if last.model != new.model:  # known before the first paid call
        unlike = f"not comparable: two models, {last.model} and {new.model}"
        return Report(last, new, [Task(name, [], [], unlike) for name in items], [])
    passes: list[tuple[Side, Pass]] = []
    for turn, (side, warm) in enumerate(PASSES, 1):
        version, folder = last if side == "last" else new, out / f"{turn}-{side}"
        passes.append((side, read_pass(version, folder, run(version, items, warm, folder))))
        if not _complete(passes[-1][1], items, warm):  # the check cannot pass any more, so it pays for no further start
            break
    return Report(last, new, [_judged(name, passes) for name in items], [one for _, one in passes])


def _complete(one: Pass, items: Sequence[str], warm: int) -> bool:
    return not one.exit_code and all(_valid(one.runs.get(name, [])) == warm for name in items)


def _valid(runs: Sequence[Run]) -> int:
    return sum(run.valid for run in runs)


def _judged(name: str, passes: Sequence[tuple[Side, Pass]]) -> Task:
    runs: dict[Side, list[Run]] = {side: [run for who, one in passes if who == side for run in one.runs.get(name, [])] for side in NAMES}
    old, new = runs["last"], runs["new"]
    codes: dict[Side, int] = {side: one.exit_code for side, one in passes if one.exit_code}
    missing = [f"{NAMES[side]}: {_valid(runs[side])} of {WARM} valid runs{f', exit code {codes[side]}' if side in codes else ''}"
               for side in NAMES if _valid(runs[side]) != WARM or side in codes]
    if missing:
        return Task(name, old, new, f"not comparable: {'; '.join(missing)}")
    try:
        worse = flags(old, new)
    except NotComparable as why:
        return Task(name, old, new, f"not comparable: {why}")
    return Task(name, old, new, f"worse: {_words(worse)}" if worse else "")


def summary(report: Report) -> str:
    answered = sum((one.hosts for one in report.passes), Counter[str]())
    hosts = ", ".join(f"{host} {calls}" for host, calls in answered.most_common())
    head = (f"## Release check on {sys.platform}: {'not worse' if report.ok else 'WORSE OR NOT COMPARABLE'}\n\n"
            f"Last release `{report.last.commit[:8]}`, new version `{report.new.commit[:8]}`, model `{report.new.model}`. "
            f"Model time {sum(one.model_s for one in report.passes):.0f} s, cost ${sum(one.usd for one in report.passes):.3f}. "
            f"Answered by: {hosts or 'nobody'}.\n\n"
            "| Task | Version | Right | Seconds, each run | Median s | Model calls | Result |\n"
            "|---|---|---|---|---|---|---|\n")
    return head + "".join(f"| {task.name} | last | {_numbers(task.old)} | |\n"
                          f"| {task.name} | new | {_numbers(task.new)} | {task.problem or 'fine'} |\n"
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
    for side in NAMES:
        parser.add_argument(f"--{side}", nargs=2, metavar=("COMMIT", "PYTHON"), required=True)
    parser.add_argument("--items", default=",".join(ITEMS))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    # absolute(), not resolve(): an environment's python is a link, and its target is not the environment.
    last, new = (Version(commit, Path(python).absolute(), default_model(Path(python).absolute())) for commit, python in (args.last, args.new))
    report = compare(last, new, args.items.split(","), on_this_desktop, args.out.resolve())
    text = summary(report)
    print(text)
    with args.summary.open("a", encoding="utf-8") as file:
        file.write(text)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
