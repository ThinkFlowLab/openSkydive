"""Print measurements from one run directory per OS, build and input mode."""

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "demo"))
from run_demo import ITEMS
from verdict import SLOWER_PCT


class Event(BaseModel):
    t: int | None = None
    at: int | None = None
    kind: str = ""
    ok: bool = False
    selected: bool | int = False
    unread: bool = False


class Page(BaseModel):
    ok: bool | None = None
    finished: bool | None = None
    events: list[Event] = []
    steps: list[Event] = []


class Profile(BaseModel):
    brain_calls: int | None = None


class Trial(BaseModel, validate_assignment=True):
    item: str
    agent: str | None = None
    model: str | None = None
    seed: int | None = None
    cold: bool = False
    valid: bool = False
    ending: str | None = None
    oracle_ok: bool | None = None
    start: float | None = None
    end: float | None = None
    wall_s: float | None = None
    page: Page | None = None
    profile: Profile | None = None
    skipped: str | None = None

    def outcome(self) -> bool | None:
        if self.page is None:
            return self.oracle_ok
        return self.page.ok and self.page.finished

    def missed(self, limit: float) -> bool:
        return self.valid and (self.ending == "timeout" or (self.wall_s is not None and self.wall_s > limit))

    def contains(self, stamp: float) -> bool:
        return self.start is not None and self.end is not None and self.start <= stamp <= self.end


def timestamps(item: str, page: Page) -> list[int | None]:
    match item:
        case "inbox":
            return [e.t for e in page.events if e.kind == "check" and e.selected is True and e.unread]
        case "export" | "whiteboard":
            return [s.at for s in page.steps if s.ok]
        case _:
            return []


def first(trial: Trial) -> float | None:
    if trial.page is None:
        return None
    times = timestamps(trial.item, trial.page)
    offsets = [t / 1000 - trial.start for t in times if t is not None and trial.contains(t / 1000)]
    return round(min(offsets), 4) if offsets else None


def p95(values: list[float]) -> float | None:
    return sorted(values)[math.ceil(.95 * len(values)) - 1] if len(values) >= 20 else None


def coverage(runs: list[Trial]) -> dict[str, object]:
    seeds = Counter(r.seed for r in runs if r.valid and not r.cold and r.seed is not None)
    return dict(coverage=len(runs) == 9 and list(seeds.values()) == [3, 3, 3], seeds=dict(seeds))


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def counts(runs: list[Trial]) -> dict[str, object]:
    successes = [r for r in runs if r.valid and r.outcome() and r.ending == "done"]
    finished = [r.wall_s for r in successes if r.wall_s is not None]
    inputs = [s for r in runs if r.valid and (s := first(r)) is not None]
    limit = ITEMS[runs[0].item]["timeout"]
    return dict(n=len(runs), verified=len(successes), **coverage(runs), **totals(runs),
                limit_s=limit, over_limit=sum(r.missed(limit) for r in runs),
                first_n=len(inputs), first_s=median(inputs), first_p95=p95(inputs),
                completion_n=len(finished), completion_s=median(finished),
                completion_p95=p95(finished))


def totals(runs: list[Trial]) -> dict[str, int | None]:
    made = [r for r in runs if r.skipped is None]
    calls = [r.profile.brain_calls for r in made if r.profile and r.profile.brain_calls is not None]
    return dict(false_done=sum(r.ending == "done" and r.outcome() is False for r in runs),
                calls=sum(calls) if made and len(calls) == len(made) else None)


def charges(folder: Path, runs: list[Trial]) -> dict[str, int | float | None]:
    log = folder / "proxy.jsonl"
    if not log.exists():
        return {"cost_usd": None}
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    prices = [(c.get("usage") or {}).get("cost") for c in calls
              if any(r.contains(c["start"]) for r in runs)]
    return dict(calls=len(prices), cost_usd=sum(prices) if prices and None not in prices else None)


def read(folder: Path) -> Iterator[dict[str, object]]:
    groups: dict[tuple[str, str | None, str | None, bool], list[Trial]] = defaultdict(list)
    for line in (folder / "runs.jsonl").read_text(encoding="utf-8").splitlines():
        trial = Trial.model_validate_json(line)
        groups[trial.item, trial.agent, trial.model, trial.cold].append(trial)
    for (item, agent, model, cold), trials in groups.items():
        yield dict(item=item, agent=agent, model=model, cold=cold, **(counts(trials) | charges(folder, trials)))


def comparison(current: float | None, previous: float | None) -> dict[str, float | bool | None]:
    if current is None or not previous:
        return {"change_pct": None, "above_30": None}
    return {"change_pct": round((current / previous - 1) * 100, 2),
            "above_30": current > previous * (1 + SLOWER_PCT / 100)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    for field in ("os", "build", "input"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    previous = read(args.previous) if args.previous else []
    earlier = {(r["item"], r["agent"], r["model"], r["cold"]): r["completion_s"] for r in previous}
    for row in read(args.folder):
        old = earlier.get((row["item"], row["agent"], row["model"], row["cold"]))
        delta = comparison(row["completion_s"], old)
        print(json.dumps(dict(os=args.os, build=args.build, input=args.input, **row, **delta)))


if __name__ == "__main__":
    main()
