"""Linux check: a browser command typed into openSkydive's own bar reaches the window the person was in, or no window.

  xvfb-run -a -s "-screen 0 1600x1000x24" dbus-run-session -- sh -ec 'openbox & sleep 1; \
      bridge/.venv/bin/python qa/linux-remote-start/typed_commands.py --app src-tauri/target/debug/openskydive --out DIR'

The real app, its bridge and driver run beside a real Chrome with two windows. xdotool opens the bar with its shortcut, types
as a person would and presses Return. A stand-in for the model counts what reaches it: no key, no paid call. DIR gets a
picture after each case and the app's output.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "qa"), str(ROOT / "qa" / "live"), str(ROOT / "bridge")]
from PIL import ImageGrab  # noqa: E402

from instant_live import Clock  # noqa: E402
from instant_pages import Browser  # noqa: E402
from isolated_x11 import require_test_display  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

BAR = "openSkydive"  # the title of its window
ACTS_WITHIN_S = 20.0  # the first command also starts the driver
STAYS_FOR_S = 3.0  # a page that must not change is watched this long


def xdotool(*args: str) -> str:
    return subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=10).stdout.strip()


def window_of(title: str) -> str:
    """The newest window whose title matches."""
    if not until(lambda: xdotool("search", "--name", title), 20):
        raise SystemExit(f"no window {title!r}; there are {xdotool('search', '--onlyvisible', '--name', '.+', 'getwindowname', '%@').splitlines()}")
    return xdotool("search", "--name", title).splitlines()[-1]


def until(what: Callable[[], object], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.1)
    return False


@dataclass(frozen=True)
class Seen:
    front: str  # the page in front in the window under test
    tabs: int
    others: tuple  # what the other window shows
    asked: int  # requests that reached the model


class Desk:
    def __init__(self, app: int, browser: Browser, model: ScriptedModel, terminal: str) -> None:
        self._app, self._browser, self._model = app, browser, model
        self.terminal = terminal
        self.other, self.browser = window_of("^Other - "), window_of("^One - ")

    def seen(self) -> Seen:
        window = self._browser.window()
        return Seen(window.front.name, len(window.tabs), tuple(self._browser.others()), len(self._model.requests))

    def bar_has_the_keyboard(self) -> bool:
        return xdotool("getactivewindow", "getwindowpid") == str(self._app)

    def go_to(self, window: str) -> None:
        xdotool("windowactivate", "--sync", window)
        if not until(lambda: xdotool("getactivewindow") == window, 5):
            raise SystemExit(f"window {window} did not come to the front")
        time.sleep(0.5)

    def open_bar(self) -> None:
        """With its shortcut. Some window managers show the bar and leave the keyboard where it was: then with a click too."""
        if not self._bar():
            xdotool("key", "ctrl+shift+space")
            until(self._bar, 5)
        if not until(self.bar_has_the_keyboard, 2):
            self.click_bar()
        time.sleep(0.5)

    def _bar(self) -> list[str]:
        return xdotool("search", "--onlyvisible", "--name", f"^{BAR}$").splitlines()

    def click_bar(self) -> None:
        """Clicks into the text box of the bar, or of its panel, which has a line above it."""
        shape = dict(line.split("=") for line in xdotool("getwindowgeometry", "--shell", self._bar()[-1]).splitlines())
        down = 25 if int(shape["HEIGHT"]) < 130 else 68
        xdotool("mousemove", str(int(shape["X"]) + 150), str(int(shape["Y"]) + down), "click", "1")
        if not until(self.bar_has_the_keyboard, 3):
            raise SystemExit(f"a click did not give the bar the keyboard: {shape}")
        time.sleep(0.5)

    def answer_yes(self) -> None:
        if not until(self.bar_has_the_keyboard, 5):
            xdotool("windowactivate", "--sync", self._bar()[-1])
        time.sleep(1)
        xdotool("key", "ctrl+Return")

    def to_another_workspace(self) -> None:
        xdotool("set_num_desktops", "2")
        xdotool("set_desktop", "1")
        if not until(lambda: xdotool("get_desktop") == "1", 5):
            raise SystemExit("this window manager has no second workspace")
        if not until(self.bar_has_the_keyboard, 1):
            self.click_bar()

    def back(self) -> None:
        """The first workspace and the browser's window, as they were."""
        xdotool("set_desktop", "0")
        self.go_to(self.browser)

    @property
    def asked(self) -> int:
        return len(self._model.requests)

    def type(self, words: str) -> None:
        xdotool("type", "--delay", "30", words)
        time.sleep(0.3)
        xdotool("key", "Return")


@dataclass(frozen=True)
class Case:
    name: str
    does: Callable[[Desk], None]
    right: Callable[[Seen, Seen], bool]
    changes: bool = True


def typed(words: str, *, window: str = "browser", with_the_bar_open: Callable[[Desk], object] = lambda desk: None) -> Callable[[Desk], None]:
    def does(desk: Desk) -> None:
        desk.go_to(getattr(desk, window))
        desk.open_bar()
        with_the_bar_open(desk)
        desk.type(words)
    return does


def after_a_click(desk: Desk) -> None:
    """The person used the bar over one window, went to the other one by themselves, and clicks the bar there."""
    desk.go_to(desk.browser)
    desk.open_bar()
    desk.go_to(desk.other)
    desk.click_bar()
    desk.type("zoom in")


def with_a_question(desk: Desk) -> None:
    typed("close this tab")(desk)
    time.sleep(3)
    desk.answer_yes()


def under_the_terminal(desk: Desk) -> None:
    subprocess.run(["wmctrl", "-i", "-r", hex(int(desk.terminal)), "-b", "add,above"], check=True, timeout=5)
    typed("previous tab")(desk)


def went_to_the_model(before: Seen, now: Seen) -> bool:
    return now.asked > before.asked and (now.front, now.tabs, now.others) == (before.front, before.tabs, before.others)


def shows(page: str, tabs: int) -> Callable[[Seen, Seen], bool]:
    return lambda before, now: (now.front, now.tabs, now.asked, now.others) == (page, tabs, before.asked, before.others)


def only_the_other_zoomed(before: Seen, now: Seen) -> bool:
    return now.others[0][1] < before.others[0][1] and (now.front, now.asked) == (before.front, before.asked)


CASES = (
    Case("the browser was in front", typed("next tab"), shows("Two", 3)),
    Case("a second command", typed("next tab"), shows("Three", 3)),
    Case("a terminal that stays on top lies over the browser", under_the_terminal, shows("Two", 3)),
    Case("the terminal was in front", typed("next tab", window="terminal"), went_to_the_model, changes=False),
    Case("another browser window was in front", after_a_click, only_the_other_zoomed),
    Case("the browser was minimized meanwhile", typed("next tab", with_the_bar_open=lambda desk: xdotool("windowminimize", desk.browser)),
         went_to_the_model, changes=False),
    Case("another workspace was opened meanwhile", typed("next tab", with_the_bar_open=Desk.to_another_workspace),
         went_to_the_model, changes=False),
    Case("a command that asks first", with_a_question, lambda before, now: now.tabs == before.tabs - 1 and now.asked == before.asked),
)


def judge(case: Case, desk: Desk, picture: Path) -> tuple[bool, Seen, Seen]:
    desk.back()
    before = desk.seen()
    case.does(desk)
    if case.changes:
        until(lambda: case.right(before, desk.seen()), ACTS_WITHIN_S)
    else:
        until(lambda: desk.asked > before.asked, ACTS_WITHIN_S)
        time.sleep(STAYS_FOR_S)
    ImageGrab.grab().convert("RGB").save(picture)
    desk.back()
    now = desk.seen()
    return case.right(before, now), before, now


def start_app(app: str, model: ScriptedModel, out: Path, home: Path) -> subprocess.Popen[bytes]:
    address = model.env["OPENSKYDIVE_API_BASE"]
    (home / "settings.json").write_text(json.dumps({
        "model": {"provider": "custom", "model": "m"}, "customAddress": address, "micOn": False, "setupSeen": True, "checkUpdates": False,
        "lastVersion": "999.0.0"}))  # later than any version, so no notice of an update opens
    env = {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY")}
    env |= model.env | {"OPENSKYDIVE_HOME": str(home), "OPENSKYDIVE_BRIDGE_DIR": str(ROOT / "bridge"), "OPENSKYDIVE_RUN_LOGS": str(out / "runs"),
                        "OPENSKYDIVE_API_KEY": "a-stand-in"}
    return subprocess.Popen([app], stdout=(out / "app.log").open("wb"), stderr=subprocess.STDOUT, env=env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--app", required=True, help="the built app")
    parser.add_argument("--out", type=Path, required=True)
    chosen = parser.parse_args()
    require_test_display()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    model, failed = ScriptedModel([]), 0
    terminal = subprocess.Popen(["xterm", "-T", "a terminal", "-geometry", "60x15+300+200", "-e", "sleep", "3600"])
    browser = Browser(("--no-sandbox",), Clock(time.monotonic, time.sleep))
    app = start_app(chosen.app, model, out, Path(tempfile.mkdtemp(prefix="openskydive-home-")))
    try:
        time.sleep(15)  # the app, its bridge and its shortcut
        desk = Desk(app.pid, browser, model, window_of("^a terminal$"))
        for number, case in enumerate(CASES, 1):
            try:
                right, before, now = judge(case, desk, out / f"{number}.png")
            except SystemExit as error:
                right, before, now = False, error, None
            failed += not right
            print(f"{'PASS' if right else 'FAIL'}  {case.name}: {before} -> {now}", flush=True)
        if app.poll() is not None:
            failed += 1
            print("FAIL  the app ended")
    finally:
        app.terminate()
        browser.close()
        terminal.kill()
        model.close()
    print(f"{len(CASES) - failed} of {len(CASES)} went where they should")
    return min(failed, 1)


if __name__ == "__main__":
    sys.exit(main())
