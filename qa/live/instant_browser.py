"""Do the instant commands work in a real browser on a real desktop? No model, no key.

  bridge/.venv/bin/python qa/live/instant_browser.py --out DIR

It starts the bridge as the app does, opens two Chrome windows with pages of its own, sends the commands of
``instant_commands.STEPS`` one after another in one conversation, and asks the browser what it shows. A stand-in for the
model counts what reaches it. It sends real keys to the front window: hands off while it runs. ``DIR`` gets a picture of
the screen after each command, a film of the run and ``steps.jsonl``. A bookmark that Chrome did not keep is known only once
Chrome has quit: it is in what this prints, and not in ``steps.jsonl``.
"""

import argparse
import os
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_commands import lost_bookmarks, steps_here  # noqa: E402
from instant_live import FILM_EVERY_S, TASK, Clock, Film, Session, say_all, warm_up  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.commands.sound import Level, NoSound, Sound  # noqa: E402
from openskydive_bridge.computer_sound import computer_sound  # noqa: E402
from openskydive_bridge.run_log import VARIABLE  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def level_of(sound: Sound) -> Level | None:
    try:
        return sound.level()
    except NoSound as error:
        print(f"no sound output ({error}): the commands for it must go to the model")
        return None


def _stop(*_: object) -> None:
    raise SystemExit("stopped")


@contextmanager
def put_back(sound: Sound, before: Level | None) -> Iterator[None]:
    """The person's volume and mute come back however the run ends; another Ctrl+C or a request to end waits for that."""
    earlier = signal.signal(signal.SIGTERM, _stop)
    try:
        yield
    finally:
        interrupts = signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            if before is not None:
                sound.set_percent(before.percent, sound.level().percent)
                sound.set_muted(before.muted)
        finally:
            signal.signal(signal.SIGINT, interrupts)
            signal.signal(signal.SIGTERM, earlier)


def run(out: Path, chrome_flags: tuple[str, ...]) -> int:
    sound = computer_sound(sys.platform)
    before = level_of(sound)
    steps = steps_here(before is not None)
    model = ScriptedModel([])
    os.environ.update(model.env | {VARIABLE: str(out / "logs")})  # the bridge's own account of each command
    clock = Clock(time.monotonic, time.sleep)
    film, opened = Film(ImageGrab.grab, FILM_EVERY_S), [model]
    film.start()
    try:
        opened.append(browser := Browser(chrome_flags, clock))
        with put_back(sound, before), closing(Bridge(out, TASK)) as bridge, (out / "events.jsonl").open("w", encoding="utf-8") as log:
            session = Session(bridge, browser, model, clock, log.write)
            warm_up(session)
            failed = say_all(session, steps, film, ImageGrab.grab, out)
        kept = browser.quit()
    finally:
        for each in reversed(opened):
            each.close()
        film.save(out / "film.gif")
    for words in lost_bookmarks(steps, kept):
        print(f"FAIL {words!r}: Chrome quit with {kept} bookmark(s) in its file")
        if words not in failed:
            failed.append(words)
    print(f"{len(steps) - len(failed)} of {len(steps)} commands did what they say")
    return len(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description="Tries the instant commands in a real browser.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chrome-flag", action="append", default=[], help="such as --no-sandbox, for a Linux container")
    chosen = parser.parse_args()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    return min(run(out, tuple(chosen.chrome_flag)), 1)


if __name__ == "__main__":
    raise SystemExit(main())
