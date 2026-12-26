"""Do the instant commands work in a real browser on a real desktop? No model, no key.

  bridge/.venv/bin/python qa/live/instant_browser.py --out DIR

It starts the bridge as the app does, opens two Chrome windows with pages of its own, sends the commands of
``instant_commands.STEPS`` one after another in one conversation, and asks the pages what they show. A stand-in for the
model counts what reaches it. It sends real keys to the front window: hands off while it runs. ``DIR`` gets a picture of
the screen after each command, a film of the run and ``steps.jsonl``.
"""

import argparse
import json
import os
import queue
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import Image, ImageGrab  # noqa: E402

from bridge_task import ENDINGS, Bridge  # noqa: E402
from instant_bench import FixtureServer, _launch_isolated_chrome  # noqa: E402
from instant_commands import STEPS, Page, Seen, Step, faults, page_of  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

TASK = "instant"
ENDS_WITHIN_S = 40.0  # the first command also starts the driver
SHOWS_WITHIN_S = 4.0  # after the command ended: the page's own report can come later than the bridge's
STAYS_FOR_S = 1.0  # a page that must not change is watched this long
FILM_EVERY_S = 0.25
FILM_WIDTH = 960


class Film(threading.Thread):
    """Pictures of the whole screen while the commands run."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.frames: list[Image.Image] = []
        self._over = threading.Event()

    def run(self) -> None:
        while not self._over.wait(FILM_EVERY_S):
            self.frames.append(small(ImageGrab.grab()))

    def save(self, path: Path) -> None:
        self._over.set()
        self.join()
        if self.frames:
            self.frames[0].save(path, save_all=True, append_images=self.frames[1:], duration=int(FILM_EVERY_S * 1000), loop=0)


def small(picture: Image.Image) -> Image.Image:
    return picture.convert("RGB").resize((FILM_WIDTH, picture.height * FILM_WIDTH // picture.width))


def ending_of(bridge: Bridge, log) -> tuple[str, str]:
    """(how the command ended, what the bar says), answering the bridge as the app does."""
    deadline = time.monotonic() + ENDS_WITHIN_S
    while (left := deadline - time.monotonic()) > 0:
        try:
            event = json.loads(bridge.q.get(timeout=left)[1])
        except queue.Empty:
            break
        log.write(json.dumps(event, ensure_ascii=False) + "\n")
        match event:
            case {"type": "keys", "active": True}:
                bridge.send({"type": "keys_ready", "task": TASK})
            case {"type": "confirm", "question": question}:
                return f"a question: {question}", ""
            case {"type": "paused"}:
                return f"a pause: {event.get('reason')}", ""
            case {"type": "done"}:
                return "done", event.get("summary", "")
            case {"type": ending} if ending in ENDINGS:
                return f"{ending}: {event.get('reason')}", ""
    return "nothing within the time", ""


def command(step: Step, last: tuple[str, str] | None) -> list[dict]:
    """What the app sends for these words: a new task, or a follow-up to the last one with its mode said before it."""
    if last is None:
        return [{"type": "start", "task": TASK, "text": step.words, "mode": step.mode}]
    return [{"type": "set_mode", "mode": step.mode},
            {"type": "follow_up", "task": TASK, "text": step.words, "previous_request": last[0], "previous_summary": last[1]}]


def settled(step: Step, first: Page, before: Page, look) -> list[str]:
    """The faults once the page had its time: at once when it is right and was to change, else after the wait."""
    changes = step.tabs or step.zoom
    deadline = time.monotonic() + (SHOWS_WITHIN_S if changes else STAYS_FOR_S)
    while True:
        found = faults(step, first, before, look())
        if (changes and not found) or time.monotonic() >= deadline:
            return found
        time.sleep(0.05)


@contextmanager
def browser():
    server = FixtureServer()
    server.start()
    process, profile = _launch_isolated_chrome(server)
    try:
        yield server
    finally:
        process.kill()
        process.wait()
        server.stop()
        shutil.rmtree(profile, ignore_errors=True)


def run(out: Path) -> int:
    model = ScriptedModel([])
    os.environ.update(model.env)
    failed = 0
    with browser() as server, (out / "events.jsonl").open("w", encoding="utf-8") as log, (
            out / "steps.jsonl").open("w", encoding="utf-8") as results:
        film, bridge = Film(), Bridge(out, TASK)
        film.start()
        try:
            first, last = page_of(server.events), None
            if first is None:
                raise SystemExit("the browser window never showed a page")
            for number, step in enumerate(STEPS, 1):
                before, asked, mark = page_of(server.events), len(model.requests), server.cursor()
                began = time.monotonic()
                for line in command(step, last):
                    bridge.send(line)
                ending, summary = ending_of(bridge, log)
                took = time.monotonic() - began

                def look() -> Seen:
                    elsewhere = sum(event.win != "W2" for event in server.since(mark))
                    return Seen(page_of(server.events), ending, len(model.requests) - asked, elsewhere)

                found = settled(step, first, before, look)
                small(ImageGrab.grab()).save(out / f"{number:02}.png")
                failed += bool(found)
                results.write(json.dumps({"words": step.words, "mode": step.mode, "faults": found, "seconds": round(took, 2),
                                          "said": summary, "model_calls": len(model.requests) - asked,
                                          "page": vars(page_of(server.events))}, ensure_ascii=False) + "\n")
                print(f"{'FAIL' if found else 'PASS'} {number:2} {step.words!r} ({step.mode}) {took:.2f} s: "
                      f"{'; '.join(found) or summary}", flush=True)
                last = (step.words, summary)
        finally:
            bridge.close()
            model.close()
            film.save(out / "film.gif")
    print(f"{len(STEPS) - failed} of {len(STEPS)} commands did what they say")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    return run(out)


if __name__ == "__main__":
    raise SystemExit(main())
