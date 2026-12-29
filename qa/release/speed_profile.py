"""Draws the speed profile of one or more versions: where the seconds went, how long each action took, every step of a run.

    python speed_profile.py --out profile.html old=DIR new=DIR new=DIR2    # the first version is compared with the others

DIR is a results folder of run_demo.py, or the warm.json that the release check saves. Folders of one name are counted together.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

TEMPLATE = Path(__file__).with_suffix(".html")


class Turn(BaseModel):
    model_config = ConfigDict(strict=True)
    start_s: float
    model_s: float
    tools: list[tuple[float, float]]  # start and length of each driver call
    title: str
    kinds: list[str]
    error: bool


class Timings(BaseModel):
    model_config = ConfigDict(strict=True)
    brain_s: float
    hands_s: float
    between_s: float
    hearing_s: float
    model_calls: int
    steps: int | None
    first_step_s: float | None
    actions: list[tuple[str, float]]
    turns: list[Turn]


class ProfiledRun(BaseModel):
    model_config = ConfigDict(strict=True)
    item: str
    run: int
    ok: bool
    ending: str
    model: str | None
    wall_s: float
    timings: Timings | None  # None when the run's logs could not be read


class Saved(BaseModel):
    """The part of the release check's warm.json that this page shows. Files saved by older versions do not have it."""

    profile: list[ProfiledRun] = []


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def _titles(folder: Path, run: dict) -> list[tuple[float, str]]:
    """When the agent reported each step of a run, and what it called it."""
    for path in folder.glob(f"*[_-]{run['item']}_r{run['run']}.events.jsonl"):
        events = _lines(path)
        if events and run["start"] <= events[0]["t"] <= run["end"]:
            return [(event["t"] - run["start"], event["ev"]["title"]) for event in events if event["ev"].get("type") == "step"]
    return []


def _kinds(calls: Sequence[dict]) -> list[str]:
    acted = [action["kind"] for call in calls for action in call["actions"]]
    return list(dict.fromkeys(acted + ["pause" for call in calls if "sleep" in call["does"]]))


def _unnamed(run: dict, last: bool, calls: Sequence[dict]) -> str:
    return "Final answer" if last and not calls and run["ending"] == "done" else "No step reported"


def _turns(run: dict, titles: Sequence[tuple[float, str]]) -> Iterator[Turn]:
    """Each model call with what the driver did until the next one. The app's reads before the first call come first."""
    asked = run["profile"]["model_calls"]
    begins = [float("-inf"), *(call["start_s"] for call in asked), float("inf")]
    for number, (begin, end) in enumerate(zip(begins, begins[1:])):
        calls = [call for call in run["driver_calls"] if begin <= call["start_s"] < end]
        title = "; ".join(dict.fromkeys(title for at, title in titles if begin <= at < end))
        tools = [(call["start_s"], call["s"]) for call in calls]
        error = any(call["error"] for call in calls)
        if number:
            yield Turn(start_s=begin, model_s=asked[number - 1]["s"], tools=tools, title=title or _unnamed(run, number == len(asked), calls), kinds=_kinds(calls), error=error)
        elif calls:
            yield Turn(start_s=0.0, model_s=0.0, tools=tools, title="Before the first model call", kinds=_kinds(calls), error=error)


def _timings(folder: Path, run: dict) -> Timings | None:
    spent = run.get("profile")
    if spent is None or run.get("driver_calls") is None:
        return None
    return Timings(brain_s=spent["waiting_on_brain_s"], hands_s=spent["waiting_on_hands_s"], between_s=spent["waiting_on_between_steps_s"],
                   hearing_s=spent["waiting_on_hearing_s"], model_calls=spent["brain_calls"], steps=(run["end_event"] or {}).get("steps"),
                   first_step_s=spent["first_step_s"], actions=[(action["kind"], action["s"]) for call in run["driver_calls"] for action in call["actions"]],
                   turns=list(_turns(run, _titles(folder, run))))


def recorded(folder: Path) -> list[ProfiledRun]:
    """The counted runs of a results folder: not the cold ones, and none that was paused or skipped."""
    runs = [run for run in _lines(folder / "runs.jsonl") if run["valid"] and not run["cold"]]
    agents = sorted({run["agent"] for run in runs if "agent" in run})
    if len(agents) > 1:
        raise ValueError(f"{folder} has runs of several agents ({', '.join(agents)}); give each a folder of its own")
    return [ProfiledRun(item=run["item"], run=run["run"], ok=bool(run["ok"]), ending=run["ending"], model=run["model"], wall_s=run["wall_s"],
                        timings=_timings(folder, run))
            for run in runs]


def _saved(name: str, place: Path) -> list[ProfiledRun]:
    try:
        return Saved.model_validate_json(place.read_bytes()).profile
    except ValidationError:
        print(f"{name}: the timings saved at {place} have another shape than this page reads", file=sys.stderr)
        return []


def read(places: Sequence[tuple[str, Path]]) -> dict[str, list[ProfiledRun]]:
    """The runs of each version, from results folders and saved files."""
    found: dict[str, list[ProfiledRun]] = {}
    for name, place in places:
        runs = found.setdefault(name, [])
        if place.is_dir():
            runs += recorded(place)
        elif place.is_file():
            runs += _saved(name, place)
        else:
            print(f"{name}: nothing recorded at {place}", file=sys.stderr)
    return found


def page(versions: dict[str, list[ProfiledRun]]) -> str:
    shown = [{"name": name, "runs": [run.model_dump() for run in runs]} for name, runs in versions.items()]
    data = json.dumps(shown, separators=(",", ":")).replace("<", "\\u003c")  # no text can close the script
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", data)


def save(runs: Sequence[ProfiledRun], results: Path) -> None:
    """Adds the timings to the results that the release check saved, for the page of the next release."""
    kept = {**json.loads(results.read_text(encoding="utf-8")), "profile": [run.model_dump() for run in runs]}
    part = results.with_suffix(".part")  # the release check caches the results even when this write fails
    part.write_text(json.dumps(kept), encoding="utf-8")
    part.replace(results)


def _named(text: str) -> tuple[str, Path]:
    name, _, place = text.partition("=")
    return name, Path(place)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("versions", nargs="+", type=_named, metavar="NAME=DIR")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--save-in", type=Path, metavar="WARM_JSON", help="keep the last version's timings in this file of the release check")
    args = parser.parse_args()
    versions = read(args.versions)
    args.out.write_text(page(versions), encoding="utf-8")
    print(args.out)
    if args.save_in and args.save_in.is_file():
        save(list(versions.values())[-1], args.save_in)
    elif args.save_in:
        print(f"Timings not saved: the check left no complete results at {args.save_in}", file=sys.stderr)


if __name__ == "__main__":
    main()
