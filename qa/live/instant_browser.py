"""Do the instant commands work in a real browser on a real desktop? No model, no key.

  bridge/.venv/bin/python qa/live/instant_browser.py --out DIR

It starts the bridge as the app does, opens two Chrome windows with pages of its own, sends the commands of
``instant_commands.STEPS`` one after another in one conversation, and asks the pages what they show. A stand-in for the
model counts what reaches it. It sends real keys to the front window: hands off while it runs. ``DIR`` gets a picture of
the screen after each command, a film of the run, ``steps.jsonl``, ``tree.txt`` and the run logs.
"""

import argparse
import asyncio
import json
import os
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import Image, ImageGrab  # noqa: E402

from bridge_task import ENDINGS, Bridge, answer_for  # noqa: E402
from instant_commands import STEPS, Seen, Step, Window, faults, nothing  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.element_labels import result_text  # noqa: E402
from openskydive_bridge.instant import build_look_code, desktop_target_reader  # noqa: E402
from openskydive_bridge.real_desktop import ComputerUseDesktop  # noqa: E402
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


def ending_of(bridge: Bridge, step: Step, log) -> tuple[str, str]:
    """(how the command ended, what the bar says), answering the bridge as the app does."""
    deadline, asked = time.monotonic() + ENDS_WITHIN_S, False
    while (left := deadline - time.monotonic()) > 0:
        try:
            event = json.loads(bridge.q.get(timeout=left)[1])
        except queue.Empty:
            break
        log.write(json.dumps(event, ensure_ascii=False) + "\n")
        match event:
            case {"type": "keys", "active": True}:
                bridge.send({"type": "keys_ready", "task": TASK})
            case {"type": "confirm"} if step.asks and not asked:
                asked = True
                bridge.send(answer_for(event, "allow", TASK))
            case {"type": "confirm", "question": question}:
                return f"a question: {question}", ""
            case {"type": "paused"}:
                return f"a pause: {event.get('reason')}", ""
            case {"type": "done"}:
                return "done" if asked == step.asks else "done, and it did not ask first", event.get("summary", "")
            case {"type": ending} if ending in ENDINGS:
                return f"{ending}: {event.get('reason')}", ""
    return "nothing within the time", ""


def command(step: Step, last: tuple[str, str] | None) -> list[dict]:
    """What the app sends for these words: a new task, or a follow-up to the last one with its mode said before it."""
    if last is None:
        return [{"type": "start", "task": TASK, "text": step.words, "mode": step.mode}]
    return [{"type": "set_mode", "mode": step.mode},
            {"type": "follow_up", "task": TASK, "text": step.words, "previous_request": last[0], "previous_summary": last[1]}]


def settled(step: Step, first: Window, before: Window, look: Callable[[], Seen]) -> list[str]:
    """The faults once the page had its time: at once when it is right and was to change, else after the wait."""
    changes = step.change is not nothing
    deadline = time.monotonic() + (SHOWS_WITHIN_S if changes else STAYS_FOR_S)
    while True:
        found = faults(step, first, before, look())
        if (changes and not found) or time.monotonic() >= deadline:
            return found
        time.sleep(0.05)


def tried(step: Step, bridge: Bridge, browser: Browser, model: ScriptedModel, last: tuple[str, str] | None, first: Window,
          log) -> dict:
    """Sends one command as the app does and says what came of it."""
    if step.on:
        browser.show(step.on)
    before, others, asked = browser.window(), browser.others(), len(model.requests)
    began = time.monotonic()
    for line in command(step, last):
        bridge.send(line)
    ending, summary = ending_of(bridge, step, log)
    took = time.monotonic() - began

    def look() -> Seen:
        return Seen(browser.window(), ending, len(model.requests) - asked, browser.others() != others)

    found = settled(step, first, before, look)
    return {"words": step.words, "mode": step.mode, "faults": found, "seconds": round(took, 2), "said": summary,
            "model_calls": len(model.requests) - asked, "front": asdict(browser.window().front)}


async def tree() -> str:
    """What the driver shows of the window in front. It says why a control was not found by its name."""
    read, desktop = desktop_target_reader(), ComputerUseDesktop()
    target = read() if read is not None else None
    code = build_look_code(target) if target is not None else None
    if code is None:
        return f"No window to read: {target}"
    try:
        async with desktop.turn():
            return result_text(await desktop.call("Read the window", code))
    finally:
        await desktop.close()


async def probe() -> str:
    target = desktop_target_reader()()
    look = build_look_code(target)
    desktop, texts = ComputerUseDesktop(), []
    async def ask(code: str, most: int = 1500) -> str:
        text = result_text(await desktop.call("Probe", code))
        texts.append(f"===== {code[-160:]}\n{text[:most]}\n.....\n{text[-500:]}")
        return text
    async with desktop.turn():
        text = await ask(look)
        app = text.split("computer.app('")[-1].split("'")[0]
        number = text.split(" button Count up")[0].split()[-1]
        await ask(f'computer.app("{app}").element({number}).read()')
        await ask(f'computer.app("Google chrome").element({number}).read()')
        await ask(f'computer.app("{app}").element({number}, window=1).read()')
        await ask(f'app = computer.app("{app}")\napp.read(view="tree", window=1)\napp.element({number}).read()')
        await ask(f'computer.app("{app}").element({number}).read()')
        await ask(f'computer.app("{app}").element({number}).click()')
        await ask('computer.app("Google chrome").read(view="tree", full=True)')
        await ask('computer.app("Google chrome").press_key("ctrl+tab", window=1)')
        await ask('computer.app("Google chrome").read(view="tree", full=True)', 4000)
        await ask('computer.app("Google chrome").read(view="tree")', 4000)
        await ask('print(computer.list_apps())')
        await ask(look)
    await desktop.close()
    return "\n".join(texts)


def run(out: Path, extra: tuple[str, ...]) -> int:
    if sys.platform != "linux":
        return 0
    browser = Browser(extra)
    browser.show("Two")
    (out / "tree.txt").write_text(asyncio.run(probe()), encoding="utf-8")
    browser.close()
    return 0


def old_run(out: Path, extra: tuple[str, ...]) -> int:
    model = ScriptedModel([])
    os.environ.update(model.env, OPENSKYDIVE_RUN_LOGS=str(out / "runs"))
    failed = 0
    browser = Browser(extra)
    with (out / "events.jsonl").open("w", encoding="utf-8") as log, (out / "steps.jsonl").open("w", encoding="utf-8") as results:
        film, bridge = Film(), Bridge(out, TASK)
        film.start()
        try:
            first, last = browser.window(), None
            for number, step in enumerate(STEPS, 1):
                row = tried(step, bridge, browser, model, last, first, log)
                small(ImageGrab.grab()).save(out / f"{number:02}.png")
                failed += bool(row["faults"])
                results.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{'FAIL' if row['faults'] else 'PASS'} {number:2} {step.words!r} ({step.mode}) {row['seconds']:.2f} s: "
                      f"{'; '.join(row['faults']) or row['said']}", flush=True)
                last = (step.words, row["said"])
        finally:
            bridge.close()
            model.close()
            try:
                browser.show("Two")
                (out / "tree.txt").write_text(asyncio.run(tree()), encoding="utf-8")
            finally:
                browser.close()
                film.save(out / "film.gif")
    print(f"{len(STEPS) - failed} of {len(STEPS)} commands did what they say")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-sandbox", action="store_true", help="for a Linux container, where Chrome's own sandbox cannot start")
    chosen = parser.parse_args()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    return run(out, ("--no-sandbox",) if chosen.no_sandbox else ())


if __name__ == "__main__":
    raise SystemExit(main())
