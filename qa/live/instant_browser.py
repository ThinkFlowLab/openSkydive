"""Run instant_commands.steps_for on an isolated desktop. The test sends real keys and records the screen."""

import argparse
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_commands import edge_steps, lost_bookmarks, named_steps, steps_for  # noqa: E402
from instant_live import FILM_EVERY_S, TASK, Clock, Film, Session, say_all, warm_up  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.run_log import VARIABLE  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def run(out: Path, chrome_flags: tuple[str, ...]) -> int:
    model = ScriptedModel([])
    os.environ.update(model.env | {VARIABLE: str(out / "logs")})  # the bridge's own account of each command
    clock = Clock(time.monotonic, time.sleep)
    film, opened = Film(ImageGrab.grab, FILM_EVERY_S), [model]
    film.start()
    try:
        opened.append(browser := Browser(chrome_flags, clock))
        opened.append(bridge := Bridge(out, TASK))
        with (out / "events.jsonl").open("w", encoding="utf-8") as log:
            session = Session(bridge, browser, model, clock, log.write, closes_small_windows=sys.platform != "win32")
            warm_up(session)
            steps = named_steps(sys.platform, chrome_flags) if os.environ.get("OPENSKYDIVE_TEST_NAMED") == "true" else steps_for(sys.platform)
            if os.environ.get("OPENSKYDIVE_TEST_BROWSER") == "edge":
                steps = edge_steps(steps, browser.panel_visible)
            steps = (*steps, *(steps[-4:-1] * 5))
            failed = say_all(session, steps, film, ImageGrab.grab, out)
        kept = browser.quit()
    finally:
        for each in reversed(opened):
            each.close()
        film.save(out / "film.gif")
    for words in lost_bookmarks(steps, kept):
        print(f"FAIL {words!r}: The browser quit with {kept} bookmark(s) in its file")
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
