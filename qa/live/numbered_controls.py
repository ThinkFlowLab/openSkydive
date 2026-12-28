"""Shows numbers on the controls of a real Chrome window and presses controls by them. Real clicks: isolated desktops only."""

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_commands import Change, Step, Window, nothing, presses, shows  # noqa: E402
from instant_live import TASK, Clock, Session, small, told, warm_up  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.run_log import VARIABLE  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

NEAR = 20.0  # of the desktop's units: the frame of a window is known only about
PLACE = """(() => { const box = document.querySelector('[data-is="%s"]').getBoundingClientRect(), side = (outerWidth - innerWidth) / 2;
  return [screenX + side + box.x, screenY + outerHeight - innerHeight + box.y, devicePixelRatio] })()"""
MOVES = "document.querySelector('[data-is=\"%s\"]').style.marginLeft = '160px'"
# Chrome's window is never read whole on Linux, and there openSkydive also asks about a control that is not the first on its line.
ASKS_ABOUT_ALL = "linux"
GONE = {"en": "no longer there", "zh": "已不在原处"}


@dataclass
class Numbers:
    """The app's side of the numbers: it says that each is on screen, and keeps where they are."""

    marks: list[dict[str, float]] = field(default_factory=list)

    def answer(self, event: dict) -> dict | None:
        if event.get("type") != "numbers":
            return None
        self.marks = event["marks"]
        return {"type": "numbers_shown", "id": event["id"], "shown": [mark["n"] for mark in self.marks]} if self.marks else None

    def on(self, browser: Browser, name: str) -> int:
        x, y, scale = browser.media_probe(PLACE % name)
        units = 1.0 if sys.platform == "darwin" else scale
        far = {mark["n"]: math.dist((mark["x"], mark["y"]), (x * units, y * units)) for mark in self.marks}
        nearest = min(far, key=far.__getitem__, default=0)
        print(f"{name}: number {nearest} of {len(far)}, {far.get(nearest, math.inf):.0f} from where the page says it is")
        if far.get(nearest, math.inf) > NEAR:
            raise SystemExit(f"No number is on {name}, which is at {x * units:.0f}, {y * units:.0f}: {self.marks}")
        return int(nearest)


class Trial:
    def __init__(self, session: Session, browser: Browser, numbers: Numbers, out: Path) -> None:
        self._session, self._browser, self._numbers, self._out = session, browser, numbers, out
        self._rows: list[dict] = []

    @property
    def failed(self) -> int:
        return sum(bool(row["faults"]) for row in self._rows)

    def say(self, step: Step) -> None:
        row = self._session.say(step)
        self._rows.append(row)
        small(ImageGrab.grab()).save(self._out / f"{len(self._rows):02}.png")
        print(told(len(self._rows), row))

    def press(self, show: str, name: str, click: str, *, asks: bool, contains: str, change: Change | None = None) -> None:
        self.say(Step(show, nothing))
        number = self._numbers.on(self._browser, name)
        self.say(Step(click.format(number), change or presses(name), asks=asks or sys.platform == ASKS_ABOUT_ALL, contains=contains))
        if self._numbers.marks:
            self._rows[-1]["faults"].append("the numbers stayed")

    def press_a_moved_one(self, show: str, name: str, click: str, contains: str) -> None:
        self.say(Step(show, nothing))
        number = self._numbers.on(self._browser, name)
        self._browser.media_probe(MOVES % name)
        self.say(Step(click.format(number), nothing, contains=contains))


def twice(name: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        once = replace(before, front=replace(before.front, pressed=(*before.front.pressed, name)))
        return presses(name)(first, once, now)
    return change


def steps(trial: Trial) -> None:
    trial.say(Step("next tab", shows("Two")))
    trial.press("show numbers", "second twin", "click {}", asks=False, contains="Pressed “Twin”")
    trial.press("显示数字", "first twin", "点击{}", asks=False, contains="已按下“Twin”")
    trial.press("show numbers", "Delete draft", "click {}", asks=True, contains="Pressed “Delete draft”")
    trial.press("show numbers", "unnamed", "click {}", asks=True, contains="which has no name")
    trial.press("show numbers", "second twin", "double-click {}", asks=False, contains="Double-clicked", change=twice("second twin"))
    trial.press("显示数字", "first twin", "右击{}", asks=False, contains="已右键点击", change=presses("menu of first twin"))
    trial.press_a_moved_one("show numbers", "first twin", "click {}", GONE["en"])
    trial.press_a_moved_one("显示数字", "second twin", "点击{}", GONE["zh"])
    trial.say(Step("show numbers", nothing))
    trial.say(Step("hide numbers", nothing, contains="no numbers"))
    trial.say(Step("click 1", nothing, asks_model=True))


def run(out: Path, chrome_flags: tuple[str, ...]) -> int:
    model, clock, numbers = ScriptedModel([]), Clock(time.monotonic, time.sleep), Numbers()
    opened = [model]
    try:
        opened.append(browser := Browser(chrome_flags, clock))
        with patch.dict(os.environ, model.env | {VARIABLE: str(out / "logs")}):
            opened.append(bridge := Bridge(out, TASK))
        with (out / "events.jsonl").open("w", encoding="utf-8") as log:

            def heard(line: str) -> None:
                log.write(line)
                if (answer := numbers.answer(json.loads(line))) is not None:
                    bridge.send(answer)

            session = Session(bridge, browser, model, clock, heard, closes_small_windows=sys.platform != "win32")
            warm_up(session)
            trial = Trial(session, browser, numbers, out)
            steps(trial)
        return trial.failed
    finally:
        for each in reversed(opened):
            each.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chrome-flag", action="append", default=[])
    chosen = parser.parse_args()
    os.environ["OPENSKYDIVE_TEST_NAMED"] = "true"  # the page with named buttons (instant_pages.NAMED)
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    return min(run(out, tuple(chosen.chrome_flag)), 1)


if __name__ == "__main__":
    raise SystemExit(main())
