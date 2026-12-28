"""Says commands to the bridge one after another, as the app does, and writes down what came of each.

What it works with is handed in: the bridge, the browser, the model's stand-in, a camera and a clock."""

import json
import os
import queue
import threading
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from PIL import Image

from bridge_task import ENDINGS, answer_for
from instant_commands import WARM_UP, Seen, Step, Window, faults, nothing

TASK = "instant"
ENDS_WITHIN_S = 40.0  # the first command also starts the driver
CHANGES_WITHIN_S = 8.0  # the page can change later than the bridge says that the command ended
STAYS_FOR_S = 1.0  # a page that must not change is watched this long
LOOKS_EVERY_S = 0.0625
FILM_EVERY_S = 0.25
FILM_WIDTH = 960


class Talks(Protocol):
    """The bridge, as ``bridge_task.Bridge`` runs it: ``q`` has (time, line) for each event."""

    q: "queue.Queue[tuple[float, str]]"

    def send(self, msg: dict) -> None: ...


class Shows(Protocol):
    def window(self) -> Window: ...
    def others(self) -> list[tuple]: ...
    def extra_rows(self) -> tuple[bool, ...]: ...
    def back_to_the_page(self, before: tuple[bool, ...]) -> None: ...
    def close_others(self) -> None: ...
    def give_the_keyboard(self, control: str) -> None: ...


class Counts(Protocol):
    requests: list


@dataclass(frozen=True)
class Clock:
    now: Callable[[], float]
    sleep: Callable[[float], None]


def small(picture: Image.Image) -> Image.Image:
    return picture.convert("RGB").resize((FILM_WIDTH, picture.height * FILM_WIDTH // picture.width))


class Film(threading.Thread):
    """Pictures of the whole screen while the commands run."""

    def __init__(self, grab: Callable[[], Image.Image], every_s: float) -> None:
        super().__init__(daemon=True)
        self.frames: list[Image.Image] = []
        self._grab, self._every_s, self._over = grab, every_s, threading.Event()

    def run(self) -> None:
        while not self._over.wait(self._every_s):
            self.frames.append(small(self._grab()))

    @property
    def seconds(self) -> float:
        """How long the film is so far."""
        return round(len(self.frames) * self._every_s, 2)

    def save(self, path: Path) -> None:
        self._over.set()
        self.join()
        if self.frames:
            first, *rest = self.frames
            first.save(path, save_all=True, append_images=rest, duration=round(self._every_s * 1000), loop=0)


def clock_now() -> datetime:
    return datetime.now().astimezone()


def reply_to(event: dict, asks: bool) -> dict | None:
    """What the app sends back at once: that it let go of its keys, and a yes to a question that is expected."""
    match event:
        case {"type": "keys", "active": True}:
            return {"type": "keys_ready", "task": TASK}
        case {"type": "confirm"} if asks:
            return answer_for(event, "allow", TASK)
    return None


def ending_in(event: dict, asks: bool) -> tuple[str, str] | None:
    """(how the command ended, what the bar says), or None while it goes on. ``asks``: a question is still expected."""
    match event:
        case {"type": "confirm", "question": question} if not asks:
            return f"a question: {question}", ""
        case {"type": "paused"}:
            return f"a pause: {event.get('reason')}", ""
        case {"type": "done"}:
            return "done, and it did not ask first" if asks else "done", event.get("summary", "")
        case {"type": kind} if kind in ENDINGS:
            return f"{kind}: {event.get('reason')}", ""
    return None


def lines_for(step: Step, last: tuple[str, str] | None) -> list[dict]:
    """What the app sends for these words: a new task, or a follow-up to the last one with its mode said before it."""
    if last is None:
        return [{"type": "start", "task": TASK, "text": step.words, "mode": step.mode}]
    return [{"type": "set_mode", "mode": step.mode},
            {"type": "follow_up", "task": TASK, "text": step.words, "previous_request": last[0], "previous_summary": last[1]}]


@dataclass
class Session:
    bridge: Talks
    browser: Shows
    model: Counts
    clock: Clock
    log: Callable[[str], object]  # gets each event of the bridge as a line
    closes_small_windows: bool  # after a command that opens one; openSkydive goes past it on Windows

    def __post_init__(self) -> None:
        self._first = self.browser.window()
        self._last: tuple[str, str] | None = None

    def ending(self, asks: bool) -> tuple[str, str]:
        deadline = self.clock.now() + ENDS_WITHIN_S
        while (left := deadline - self.clock.now()) > 0:
            try:
                event = json.loads(self.bridge.q.get(timeout=left)[1])
            except queue.Empty:
                break
            self.log(json.dumps(event, ensure_ascii=False) + "\n")
            if (ended := ending_in(event, asks)) is not None:
                return ended
            if (reply := reply_to(event, asks)) is not None:
                self.bridge.send(reply)
                asks = asks and event["type"] != "confirm"
        return "nothing within the time", ""

    def settled(self, step: Step, before: Window, look: Callable[[], Seen]) -> tuple[Seen, list[str]]:
        changes = step.change is not nothing
        deadline = self.clock.now() + (CHANGES_WITHIN_S if changes else STAYS_FOR_S)
        seen = look()
        found = faults(step, self._first, before, seen)
        while (found or not changes) and self.clock.now() < deadline:
            self.clock.sleep(LOOKS_EVERY_S)
            seen = look()
            found = faults(step, self._first, before, seen)
        if not found and seen.window.front.position != before.front.position:
            seen = self._after_scroll(seen, look)
            found = faults(step, self._first, before, seen)
        return seen, found

    def _after_scroll(self, seen: Seen, look: Callable[[], Seen]) -> Seen:
        deadline = self.clock.now() + CHANGES_WITHIN_S
        steady = self.clock.now()
        while self.clock.now() - steady < STAYS_FOR_S:
            if self.clock.now() >= deadline:
                raise RuntimeError("The page kept scrolling")
            self.clock.sleep(LOOKS_EVERY_S)
            current = look()
            if current.window.front.position != seen.window.front.position:
                steady = self.clock.now()
            seen = current
        return seen

    def _prepare_browser(self, step: Step) -> None:
        if step.alone:
            self.browser.close_others()
        if step.keyboard_in:
            self.browser.give_the_keyboard(step.keyboard_in)

    def say(self, step: Step) -> dict:
        """Sends one command and says what came of it."""
        self._prepare_browser(step)
        before, others, asked = self.browser.window(), self.browser.others(), len(self.model.requests)
        cleanup = step.opens_a_bubble and self.closes_small_windows
        extra = self.browser.extra_rows() if cleanup else ()
        start = clock_now()
        began = self.clock.now()
        for line in lines_for(step, self._last):
            self.bridge.send(line)
        ending, summary = self.ending(step.asks)
        moments = (start, clock_now())
        took = self.clock.now() - began
        if cleanup:
            self.browser.back_to_the_page(extra)

        changed: set[str] = set()

        def look() -> Seen:
            window = self.browser.window()
            if self.browser.others() != others:
                changed.add("another window changed")
            if step.keyboard_in and (window.front.values, window.front.text) != (before.front.values, before.front.text):
                changed.add("a control value changed")
            return Seen(window, ending, len(self.model.requests) - asked, summary, "another window changed" in changed, moments, took)

        seen, found = self.settled(step, before, look)
        found.extend(sorted(changed.difference(found)))
        self._last = step.words, summary
        return {"words": step.words, "keyboard_in": step.keyboard_in, "mode": step.mode, "faults": found, "seconds": round(took, 2), "said": summary,
                "model_calls": seen.model_calls, "front": asdict(seen.window.front)}


def told(number: int, row: dict) -> str:
    keyboard = f", keyboard in: {row['keyboard_in']}" if row["keyboard_in"] else ""
    return (f"{'FAIL' if row['faults'] else 'PASS'} {number:2} {row['words']!r} ({row['mode']}{keyboard}) {row['seconds']:.2f} s: "
            f"{'; '.join(row['faults']) or row['said']}")


def warm_up(session: Session) -> None:
    """Says a command that changes nothing until it works, three times at most: a cold Mac can fail the first two."""
    for number in range(1, 4):
        row = session.say(WARM_UP)
        print(f"warm-up: {told(number, row)}")
        if not row["faults"]:
            return


def say_all(session: Session, steps: Iterable[Step], film: Film, picture: Callable[[], Image.Image], out: Path) -> list[str]:
    """Says every command, keeps a picture and a line for each in ``out``, and gives back those that went wrong."""
    failed = []
    with (out / "steps.jsonl").open("w", encoding="utf-8") as results:
        for number, step in enumerate(steps, 1):
            row = {"film_from_s": film.seconds, **session.say(step)}
            small(picture()).save(out / f"{number:02}.png")
            results.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(told(number, row))
            if os.environ.get("OSD_SYNTHETIC_WHEEL") == "true":
                print("Motion", number, session.browser.media_probe("movement.slice(0,40)"))
            if row["faults"]:
                failed.append(step.words)
    return failed
