"""Check Chrome history and tab selection on a disposable Mac."""

import os
import subprocess
import sys
import time
from contextlib import ExitStack, closing
from pathlib import Path

from bridge_task import Bridge
from instant_commands import Change, Step, Window, shows
from instant_live import TASK, Clock, Session, told, warm_up
from instant_pages import Browser
from tests.jiuwen_stand_ins import ScriptedModel


def transition(source: str, destination: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        if before.front.name != source:
            return f"Expected to start on {source}"
        return shows(destination)(first, before, now)
    return change


HISTORY_AND_TABS = (
    Step("go back", transition("One", "Before")),
    Step("前进", transition("Before", "One")),
    Step("tab 3", transition("One", "Three")),
    Step("tab 1", transition("Three", "One")),
)


def checked_step(browser: Browser, session: Session, step: Step) -> dict:
    before = browser.editor_selection()
    row = session.say(step)
    if browser.editor_selection() != before:
        row["faults"].append("The text or selection in Three changed")
    return row


def run(out: Path, selector: Path) -> int:
    if sys.platform != "darwin" or os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Layout tests require a hosted Mac")
    out.mkdir(parents=True, exist_ok=True)
    clock = Clock(time.monotonic, time.sleep)
    failed = 0
    with ExitStack() as stack:
        model = stack.enter_context(closing(ScriptedModel([])))
        os.environ.update(model.env)
        browser = stack.enter_context(closing(Browser((), clock)))
        bridge = stack.enter_context(closing(Bridge(out, TASK)))
        log = stack.enter_context((out / "events.jsonl").open("w", encoding="utf-8"))
        session = Session(bridge, browser, model, clock, log.write, closes_small_windows=True)
        warm_up(session)
        initial = subprocess.check_output([selector], text=True, timeout=10).strip()
        stack.callback(subprocess.run, [selector, initial], check=True, timeout=10)
        for layout in ("German", "French", "Spanish", "Spanish-ISO", "Italian"):
            source = f"com.apple.keylayout.{layout}"
            subprocess.run([selector, source], check=True, timeout=10)
            for number, step in enumerate(HISTORY_AND_TABS, 1):
                row = checked_step(browser, session, step)
                active = subprocess.check_output([selector], text=True, timeout=10).strip()
                if active != source:
                    raise RuntimeError(f"Expected {source}, saw {active}")
                print(layout, told(number, row))
                failed += bool(row["faults"])
        browser.quit()
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1]), Path(sys.argv[2])))
