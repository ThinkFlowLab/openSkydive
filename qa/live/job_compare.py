"""Compares two result folders of a test that ran through job_lines.py, job by job.

    python job_compare.py [--compare-models] BEFORE_DIR AFTER_DIR

A run's folder has ``record.json`` (the test's own record: what was right), ``jobs.jsonl`` (what job_lines.py measured) and
``meta.json`` (agent, model, commit). A folder with several such folders in it is several runs of one side: a job then counts by how
often it was right, and by the median of its times.

Exit code: 0 no job got worse, 1 a job was right less often, or the jobs are slower by more than verdict.py's limit, 2 the two cannot
be compared, with the reason. A gap of a few jobs in one run each can be luck: this names the jobs and does not judge that.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from verdict import SLOWER_PCT

SAME, WORSE, NOT_COMPARABLE = 0, 1, 2
SETTING = ("test", "pc", "agent", "model", "jobs")  # what must be the same in all runs
HEAD = ("Job", "Right before", "Right after", "Result after", "First touch s", "after", "Last touch s", "after", "Total s", "after",
        "Model calls", "after", "Model s", "after", "Tools s", "after", "Cost $", "after", "Questions", "after")


class NotComparable(Exception):
    """Why the two sides say nothing about each other."""


@dataclass(frozen=True)
class Job:
    ok: bool
    verdict: str
    said_done: bool  # it said "done", and the windows say otherwise
    one_go: bool  # no second part: its times have no pause of the test's in them
    first_s: float | None  # from the goal to the first touch that a window felt
    last_s: float | None
    wall_s: float
    model_calls: int
    model_s: float
    tool_s: float
    usd: float | None  # None: not known
    usd_complete: bool  # no model call was cut short, whose cost nobody told
    asked_back: bool  # it ended with a question
    provider_error: bool  # the model's provider ended it: says nothing about the agent
    new_bridge: bool  # the one before it had to be stopped: the agent was still loading, and knew nothing of a first part
    questions: int


@dataclass(frozen=True)
class Run:
    setting: dict[str, object]  # by the names in ``SETTING``
    jobs: dict[str, Job]


def _seconds(ms: float | None) -> float | None:
    return None if ms is None else ms / 1000


def _job(result: dict, turns: Sequence[dict]) -> Job:
    costs = [turn["usd"] for turn in turns]
    return Job(result["ok"], result["verdict"], result["said_done"], result["one_go"], _seconds(result["first_ms"]),
               _seconds(result["last_ms"]), sum(turn["wall_s"] for turn in turns), sum(turn["model_calls"] for turn in turns),
               sum(turn["model_s"] for turn in turns), sum(turn["tool_s"] for turn in turns),
               None if None in costs else sum(costs), all(turn["usd_complete"] for turn in turns),
               any(turn["end"] == "ask" for turn in turns),
               any(turn["provider_error"] for turn in turns), any(turn["run"] == 1 < turn["bridge"] for turn in turns),
               sum(len(turn["questions"]) for turn in turns))


def _read(folder: Path) -> Run:
    record, meta = (json.loads((folder / name).read_text(encoding="utf-8")) for name in ("record.json", "meta.json"))
    lines = [json.loads(line) for line in (folder / "jobs.jsonl").read_text(encoding="utf-8").splitlines()]
    about, results = record["about"], record["results"]
    if broken := next((result for result in results if "error" in result), None):
        raise NotComparable(f"{folder}: {broken['task']} broke off: {broken['error']}")
    if len(results) != about["tasks"]:
        raise NotComparable(f"{folder}: only {len(results)} of {about['tasks']} jobs were done")
    if paused := next((line for line in lines if not line["valid"]), None):
        raise NotComparable(f"{folder}: paused in “{paused['goal']}”, so the run does not count")
    if [turn["goal"] for result in results for turn in result["turns"]] != [line["goal"] for line in lines]:
        raise NotComparable(f"{folder}: record.json and jobs.jsonl do not have the same goals in the same order")
    expected = [(n, turn) for n, result in enumerate(results, 1) for turn in range(1, len(result["turns"]) + 1)]
    if not results or any(not result["turns"] for result in results) or expected != [(t["n"], t["turn"]) for t in lines]:
        raise NotComparable(f"{folder}: missing or misnumbered job or turn")
    if len({result["task"] for result in results}) != len(results):
        raise NotComparable(f"{folder}: duplicate job")
    turns, jobs = iter(lines), {}
    for result in results:
        jobs[result["task"]] = _job(result, [next(turns) for _ in result["turns"]])
    return Run({"test": about["test"], "pc": about["pc"], "agent": meta["agent"], "model": meta["model"], "jobs": list(jobs)}, jobs)


def runs(folder: Path) -> list[Run]:
    found = []
    for path in sorted(folder.rglob("record.json")):
        try:
            found.append(_read(path.parent))
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise NotComparable(f"{path.parent} cannot be read: {error!r}") from error
    if not found:
        raise NotComparable(f"{folder}: no record.json in it")
    return found


def _same_setting(every: Sequence[Run], *, compare_models: bool = False) -> None:
    for name in SETTING:
        if compare_models and name == "model":
            continue
        if len(found := dict.fromkeys(json.dumps(run.setting[name]) for run in every)) > 1:
            raise NotComparable(f"Not the same {name}: {' and '.join(found)}")


def _median(jobs: Sequence[Job], of: Callable[[Job], float | None]) -> float | None:
    known = [value for value in map(of, jobs) if value is not None]
    return statistics.median(known) if known else None


def _shown(value: float | None, digits: int) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _row(name: str, before: Sequence[Job], after: Sequence[Job]) -> str:
    cells = [name, *(f"{sum(job.ok for job in side)} of {len(side)}" for side in (before, after)),
             ", ".join(dict.fromkeys("provider error" if job.provider_error else job.verdict for job in after))]
    for of, digits in ((lambda job: job.first_s, 1), (lambda job: job.last_s, 1), (lambda job: job.wall_s, 1),
                       (lambda job: job.model_calls, 0), (lambda job: job.model_s, 1), (lambda job: job.tool_s, 1),
                       (lambda job: job.usd, 4), (lambda job: job.questions, 0)):
        cells += [_shown(_median(side, of), digits) for side in (before, after)]
    return "| " + " | ".join(cells) + " |"


def _cost(side: Sequence[Run]) -> str:
    jobs = [job for run in side for job in run.jobs.values()]
    if any(job.usd is None for job in jobs):
        return "unknown"
    return f"{'' if all(job.usd_complete for job in jobs) else 'at least '}${sum(job.usd for job in jobs):.2f}"


def _times(names: Sequence[str], before: Sequence[Run], after: Sequence[Run]) -> tuple[str, bool]:
    """Whether the jobs are slower, from those that every run got right with no second word."""
    pairs = []
    for name in names:
        sides = [[run.jobs[name] for run in side] for side in (before, after)]
        if all(job.ok and job.one_go and not job.new_bridge and job.last_s is not None for side in sides for job in side):
            pairs.append([_median(side, lambda job: job.last_s) for side in sides])
    if not pairs:
        return "Last touch: no job was right in one go in every run, so there is no time to compare", False
    middle = statistics.median(was for was, _ in pairs)
    change = statistics.median(now - was for was, now in pairs)
    slower = change > middle * SLOWER_PCT / 100
    return (f"Last touch: {middle:.1f} s before, and {change:+.1f} s in the middle over {len(pairs)} job{'s' * (len(pairs) != 1)}"
            f"{f', more than the limit of {SLOWER_PCT:g} %' if slower else ''}"), slower


def _shares(names: Sequence[str], side: Sequence[Run]) -> dict[str, float]:
    """How often each job was right, of the runs that its provider did not end; without the jobs that have no such run."""
    counted = {name: [run.jobs[name].ok for run in side if not run.jobs[name].provider_error] for name in names}
    return {name: sum(right) / len(right) for name, right in counted.items() if right}


def _named(names: Sequence[str], found: Sequence[Run], which: Callable[[Job], bool]) -> str:
    return ", ".join(name for name in names if any(which(run.jobs[name]) for run in found)) or "none"


def _count(side: Sequence[Run], which: Callable[[Job], bool]) -> int:
    return sum(which(job) for run in side for job in run.jobs.values())


def compare(before: Sequence[Run], after: Sequence[Run], *, compare_models: bool = False) -> tuple[list[str], int]:
    if compare_models:
        _same_setting(before)
        _same_setting(after)
    _same_setting([*before, *after], compare_models=compare_models)
    names = list(before[0].jobs)
    was, now = _shares(names, before), _shares(names, after)
    both = [name for name in names if name in was and name in now]
    worse, better = [name for name in both if now[name] < was[name]], [name for name in both if now[name] > was[name]]
    times, slower = _times(names, before, after)
    lines = ["| " + " | ".join(HEAD) + " |", "|" + "---|" * len(HEAD),
             *(_row(name, [run.jobs[name] for run in before], [run.jobs[name] for run in after]) for name in names), "",
             f"Right: {_count(before, lambda job: job.ok)} of {len(names) * len(before)} before, "
             f"{_count(after, lambda job: job.ok)} of {len(names) * len(after)} after",
             f"Worse: {', '.join(worse) or 'none'}", f"Better: {', '.join(better) or 'none'}",
             f'Said "done" and it was not: {_count(before, lambda job: job.said_done)} before, '
             f"{_count(after, lambda job: job.said_done)} after",
             f"Ended by the model's provider, so neither worse nor better: "
             f"{_named(names, [*before, *after], lambda job: job.provider_error)}",
             f"Ended with a question after, to be read by hand: {_named(names, after, lambda job: job.asked_back)}",
             f"Began on a new bridge, so not in the time: {_named(names, [*before, *after], lambda job: job.new_bridge)}",
             times, f"Cost: {_cost(before)} before, {_cost(after)} after"]
    if compare_models:
        lines.insert(0, f"Models: {before[0].setting['model']} before, {after[0].setting['model']} after\n")
    return lines, WORSE if worse or slower else SAME


def main(argv: Sequence[str]) -> int:
    compare_models = bool(argv) and argv[0] == "--compare-models"
    if compare_models:
        argv = argv[1:]
    if len(argv) != 2:
        print(__doc__)
        return NOT_COMPARABLE
    try:
        lines, code = compare(*(runs(Path(folder)) for folder in argv), compare_models=compare_models)
    except NotComparable as error:
        print(f"Cannot be compared. {error}")
        return NOT_COMPARABLE
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
