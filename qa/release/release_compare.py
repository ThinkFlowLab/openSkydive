"""Runs the demo tasks with the last release and a new version in turn on this desktop, and says whether the new one is worse.

    python qa/release/release_compare.py --last COMMIT PYTHON --new COMMIT PYTHON --out DIR --summary FILE

PYTHON is the bridge environment of that version, with its own driver. The model key comes from OPENROUTER_API_KEY.
It takes the desktop and calls a paid model. A run that the provider or the setup spoiled is repeated once.
Exit code: 0 not worse, 1 worse or no result.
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
Verdict = Literal["fine", "worse", "no result"]
# Counted runs in each start of run_demo.py. The new version is in the middle: a machine that gets slower slows both.
PASSES: tuple[tuple[Side, int], ...] = (("last", 3), ("new", WARM), ("last", 2))
NAMES: dict[Side, str] = {"last": "last release", "new": "new version"}
NOT_READY, NOT_ANSWERED = "the app was not ready before the task", "a model call was not answered in full"
PAUSED, OUT_OF_TIME = "the task was paused", "the time ran out during a model call"
REPEATED = frozenset({NOT_READY, NOT_ANSWERED})  # seldom the version's fault; the other two often are
HEADLINES: dict[Verdict, str] = {"fine": "not worse", "worse": "WORSE", "no result": "NO RESULT"}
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
    reasons: dict[str, list[str]]  # by task, why each run says nothing about the version; empty for one that counts
    repeated: list[tuple[str, str]]  # task and reason of the runs that a second start replaced

    @property
    def spoiled(self) -> list[tuple[str, str]]:
        return [(name, why) for name, whys in self.reasons.items() for why in whys if why]


@dataclass(frozen=True)
class Task:
    name: str
    old: list[Run]
    new: list[Run]
    verdict: Verdict
    why: str


@dataclass(frozen=True)
class Report:
    last: Version
    new: Version
    tasks: list[Task]
    passes: list[tuple[Side, Pass]]

    @property
    def verdict(self) -> Verdict:
        found = {task.verdict for task in self.tasks}
        return "worse" if "worse" in found else "no result" if "no result" in found else "fine"

    @property
    def ok(self) -> bool:
        return self.verdict == "fine"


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
    reasons: dict[str, list[str]] = {}
    for run in _lines(out / "runs.jsonl"):
        if run["cold"]:
            continue
        own = [call for call in calls if run["start"] <= call["start"] <= run["end"]]
        reason = _spoiled_by(run, own)
        reasons.setdefault(run["item"], []).append(reason)
        runs.setdefault(run["item"], []).append(
            Run(ok=bool(run["ok"]), valid=not reason, wall_s=run["wall_s"], calls=len(own), model=version.model))
    return Pass(runs=runs, model_s=sum(call.get("ms") or 0 for call in calls) / 1000,
                usd=sum((call.get("usage") or {}).get("cost") or 0 for call in calls),
                hosts=Counter(call.get("served_by") or "no host named" for call in calls), exit_code=exit_code,
                reasons=reasons, repeated=[])


def _spoiled_by(run: dict, calls: Sequence[dict]) -> str:
    """Why this run says nothing about the version; empty when it counts."""
    if not run["valid"]:
        return PAUSED if run.get("paused") else NOT_READY
    if _answered(calls, bool(run["ok"])):
        return ""
    return OUT_OF_TIME if run.get("ending") == "timeout" else NOT_ANSWERED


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
        unlike = f"two models, {last.model} and {new.model}"
        return Report(last, new, [Task(name, [], [], "no result", unlike) for name in items], [])
    passes: list[tuple[Side, Pass]] = []
    for turn, (side, warm) in enumerate(PASSES, 1):
        version, folder = last if side == "last" else new, out / f"{turn}-{side}"
        passes.append((side, started(version, items, warm, run, folder)))
        if not _complete(passes[-1][1], items, warm):  # the check cannot pass any more, so it pays for no further start
            break
    return Report(last, new, [_judged(name, passes) for name in items], passes)


def started(version: Version, items: Sequence[str], warm: int, run: Runner, folder: Path) -> Pass:
    one = read_pass(version, folder, run(version, items, warm, folder))
    if one.spoiled and all(why in REPEATED for _, why in one.spoiled) and _finished(one, items, warm):
        return _repeated(one, version, run, folder.with_name(f"{folder.name}-again"))
    return one


def _finished(one: Pass, items: Sequence[str], warm: int) -> bool:
    return not one.exit_code and all(len(one.runs.get(name, [])) == warm for name in items)


def _repeated(first: Pass, version: Version, run: Runner, out: Path) -> Pass:
    """``first`` with each spoiled run replaced by one more run, spoiled again or not. The good runs stay."""
    missing = Counter(name for name, _ in first.spoiled)
    warm = max(missing.values())
    again = read_pass(version, out, run(version, list(missing), warm, out))
    runs = {name: [one for one in done if one.valid] + again.runs.get(name, [])[:missing[name]] for name, done in first.runs.items()}
    reasons = {name: again.reasons.get(name, [])[:count] for name, count in missing.items()}
    return Pass(runs=runs, model_s=first.model_s + again.model_s, usd=first.usd + again.usd, hosts=first.hosts + again.hosts,
                exit_code=again.exit_code, reasons=reasons, repeated=first.spoiled)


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
        return Task(name, old, new, "no result", "; ".join(missing))
    return judged(name, old, new)


def judged(name: str, old: list[Run], new: list[Run]) -> Task:
    try:
        worse = flags(old, new)
    except NotComparable as why:
        return Task(name, old, new, "no result", str(why))
    return Task(name, old, new, "worse", _words(worse)) if worse else Task(name, old, new, "fine", "")


def summary(report: Report) -> str:
    passes = [one for _, one in report.passes]
    answered = sum((one.hosts for one in passes), Counter[str]())
    hosts = ", ".join(f"{host} {calls}" for host, calls in answered.most_common())
    repeats = "".join(f"{line}\n\n" for line in _spoiled_runs(report))
    head = (f"## Release check on {sys.platform}: {HEADLINES[report.verdict]}\n\n"
            f"Last release `{report.last.commit[:8]}`, new version `{report.new.commit[:8]}`, model `{report.new.model}`. "
            f"Model time {sum(one.model_s for one in passes):.0f} s, cost ${sum(one.usd for one in passes):.3f}. "
            f"Answered by: {hosts or 'nobody'}.\n\n{repeats}"
            "| Task | Version | Right | Seconds, each run | Median s | Model calls | Result |\n"
            "|---|---|---|---|---|---|---|\n")
    return head + "".join(f"| {task.name} | last | {_numbers(task.old)} | |\n"
                          f"| {task.name} | new | {_numbers(task.new)} | {_result(task)} |\n"
                          for task in report.tasks)


def _spoiled_runs(report: Report) -> list[str]:
    said: list[str] = []
    for side, one in report.passes:
        for when, found in (("Repeated once", one.repeated), ("Spoiled again" if one.repeated else "Spoiled", one.spoiled)):
            said += [f"{when}: {name}, {NAMES[side]}: {reason}{f' ({runs} runs)' if runs > 1 else ''}."
                     for (name, reason), runs in Counter(found).items()]
    return said


def _result(task: Task) -> str:
    return f"{task.verdict}: {task.why}" if task.why else task.verdict


def annotations(report: Report) -> list[str]:
    """The lines that GitHub shows at the top of the run's page: what makes the job red, and what was repeated."""
    title = f"title=Release check on {sys.platform}"
    tasks = "; ".join(f"{task.name} ({_result(task)})" for task in report.tasks if task.verdict != "fine")
    red = [f"::error {title}::{HEADLINES[report.verdict]}: {tasks}"] if tasks else []
    return red + [f"::warning {title}::{line}" for line in _spoiled_runs(report)]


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
    for line in annotations(report):
        print(line)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
