import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "qa"), str(ROOT / "qa" / "live"), str(ROOT / "bridge")]
from PIL import ImageGrab  # noqa: E402

from openskydive_bridge.app_link import AppLink, read_endpoint  # noqa: E402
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
    found: list[str] = []
    if not until(lambda: found.extend(xdotool("search", "--name", title).splitlines()) or found, 20):
        raise SystemExit(f"no window {title!r}; there are {xdotool('search', '--onlyvisible', '--name', '.+', 'getwindowname', '%@').splitlines()}")
    return found[-1]

def until(what: Callable[[], object], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return time.monotonic() < end
        time.sleep(0.1)
    return False

@dataclass(frozen=True)
class Seen:
    front: str  # the page in front in the window under test
    tabs: tuple[str, ...]
    active: str
    width: int
    others: tuple  # what the other window shows
    asked: int  # requests that reached the model

class Desk:
    def __init__(self, app: int, browser: Browser, model: ScriptedModel, windows: dict[str, str], endpoint: Path) -> None:
        self.endpoint = endpoint
        self._app, self._browser, self.model = app, browser, model
        self.terminal, self.other, self.browser = windows["terminal"], windows["other"], windows["browser"]

    def seen(self) -> Seen:
        window = self._browser.window()
        return Seen(window.front.name, window.tabs, self._browser.shown_id(), window.front.width, tuple(self._browser.others()), len(self.model.requests))

    def bar_has_the_keyboard(self) -> bool:
        return xdotool("getactivewindow", "getwindowpid") == str(self._app)

    def go_to(self, window: str) -> None:
        xdotool("windowactivate", "--sync", window)
        if not until(lambda: xdotool("getactivewindow") == window, 5):
            raise SystemExit(f"window {window} did not come to the front")
        time.sleep(0.5)

    def open_bar(self) -> None:
        if not self._bar():
            xdotool("key", "ctrl+shift+space")
            until(self._bar, 5)
        if not until(self.bar_has_the_keyboard, 2):
            self.click_bar()
        time.sleep(0.5)

    def _bar(self) -> list[str]:
        return xdotool("search", "--onlyvisible", "--name", f"^{BAR}$").splitlines()

    def click_bar(self) -> None:
        shape = dict(line.split("=") for line in xdotool("getwindowgeometry", "--shell", self._bar()[-1]).splitlines())
        down = 25 if int(shape["HEIGHT"]) < 130 else 68
        xdotool("mousemove", str(int(shape["X"]) + 150), str(int(shape["Y"]) + down), "click", "1")
        if not until(self.bar_has_the_keyboard, 3):
            raise SystemExit(f"a click did not give the bar the keyboard: {shape}")
        time.sleep(0.5)

    def answer_yes(self, before: Seen) -> bool:
        if not until(self.bar_has_the_keyboard, 5):
            self.go_to(self._bar()[-1])
        if not self.bar_has_the_keyboard() or self.seen() != before:
            return False
        xdotool("key", "ctrl+Return")
        return True

    def to_another_workspace(self) -> None:
        xdotool("set_num_desktops", "2")
        xdotool("set_desktop", "1")
        if not until(lambda: xdotool("get_desktop") == "1", 5):
            raise SystemExit("this window manager has no second workspace")
        if not until(self.bar_has_the_keyboard, 1):
            self.click_bar()

    def back(self) -> None:
        xdotool("set_desktop", "0")
        self.go_to(self.browser)

    def type(self, words: str) -> None:
        xdotool("type", "--delay", "30", words)
        time.sleep(0.3)
        xdotool("key", "Return")

@dataclass(frozen=True)
class Case:
    name: str
    does: Callable[[Desk], bool | None]
    right: Callable[[Seen, Seen], bool]
    changes: bool = True

def typed(words: str, window: str, *changes: Callable[[Desk], object]) -> Callable[[Desk], None]:
    def does(desk: Desk) -> None:
        desk.go_to(getattr(desk, window))
        desk.open_bar()
        for change in changes:
            change(desk)
        desk.type(words)
    return does

async def approved_close(desk: Desk) -> bool:
    link = await AppLink.open(read_endpoint(desk.endpoint))
    try:
        before = desk.seen()
        typed("close this tab", "browser")(desk)
        async with asyncio.timeout(ACTS_WITHIN_S):
            async for event in link.messages():
                if event["type"] == "confirm":
                    return desk.answer_yes(before)
                if event["type"] in ("done", "stopped", "failed"):
                    return False
    except TimeoutError:
        return False
    finally:
        await link.close()
    return False

def under_the_terminal(desk: Desk) -> None:
    subprocess.run(["wmctrl", "-i", "-r", hex(int(desk.terminal)), "-b", "add,above"], check=True, timeout=5)
    typed("previous tab", "browser")(desk)

def went_to_the_model(before: Seen, now: Seen) -> bool:
    return now.asked > before.asked and replace(now, asked=before.asked) == before

def shows(page: str, tabs: int) -> Callable[[Seen, Seen], bool]:
    return lambda before, now: len(now.tabs) == tabs and now == replace(before, front=page, active=now.active)

def only_the_other_zoomed(before: Seen, now: Seen) -> bool:
    if len(now.others) != 1 or len(before.others) != 1:
        return False
    (name, width, *rest), = before.others
    return now.others[0][1] < width and now == replace(before, others=((name, now.others[0][1], *rest),))

def closed_front(before: Seen, now: Seen) -> bool:
    remaining = tuple(tab for tab in before.tabs if tab != before.active)
    return before.active in before.tabs and now.active in remaining and now == replace(before, tabs=remaining, active=now.active, front=now.front)

CASES = (
    Case("the browser was in front", typed("next tab", "browser"), shows("Two", 3)),
    Case("a second command", typed("next tab", "browser"), shows("Three", 3)),
    Case("a terminal that stays on top lies over the browser", under_the_terminal, shows("Two", 3)),
    Case("the terminal was in front", typed("next tab", window="terminal"), went_to_the_model, changes=False),
    Case("another browser window was in front", typed("zoom in", "browser", lambda d: d.go_to(d.other), Desk.click_bar), only_the_other_zoomed),
    Case("the browser was minimized meanwhile", typed("next tab", "browser", lambda desk: xdotool("windowminimize", desk.browser)),
         went_to_the_model, changes=False),
    Case("another workspace was opened meanwhile", typed("next tab", "browser", Desk.to_another_workspace),
         went_to_the_model, changes=False),
    Case("a command that closes a tab, in Normal mode", typed("close this tab", "browser"), closed_front),
)
IN_SAFE_MODE = (
    Case("a command that asks first, in Safe mode", lambda desk: asyncio.run(approved_close(desk)), closed_front),
)

def judge(case: Case, desk: Desk, picture: Path) -> tuple[bool, Seen, Seen]:
    desk.back()
    before = desk.seen()
    submitted = case.does(desk)
    if case.changes:
        timely = submitted is not False and until(lambda: case.right(before, desk.seen()), ACTS_WITHIN_S)
    else:
        timely = until(lambda: len(desk.model.requests) > before.asked, ACTS_WITHIN_S)
        if timely:
            time.sleep(STAYS_FOR_S)
        desk.back()
    ImageGrab.grab().convert("RGB").save(picture)
    now = desk.seen()
    return timely and case.right(before, now), before, now

def start_app(app: str, model: ScriptedModel, out: Path, home: Path, safe: bool) -> subprocess.Popen[bytes]:
    address = model.env["OPENSKYDIVE_API_BASE"]
    (home / "settings.json").write_text(json.dumps({
        "model": {"provider": "custom", "model": "m"}, "customAddress": address, "micOn": False, "mcpEnabled": True, "setupSeen": True, "checkUpdates": False,
        "lastVersion": "999.0.0", "confirmRisky": safe}))  # later than any version, so no notice of an update opens
    env = {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY")}
    env |= model.env | {"OPENSKYDIVE_HOME": str(home), "OPENSKYDIVE_MCP_FILE": str(home / "mcp.json"),
                        "OPENSKYDIVE_BRIDGE_DIR": str(ROOT / "bridge"), "OPENSKYDIVE_RUN_LOGS": str(out / "runs"),
                        "OPENSKYDIVE_API_KEY": "a-stand-in"}
    return subprocess.Popen([app], stdout=(out / ("app-safe.log" if safe else "app.log")).open("wb"), stderr=subprocess.STDOUT, env=env)

def main() -> int:
    parser = argparse.ArgumentParser(description="Types browser commands into the bar on Linux.")
    parser.add_argument("--app", required=True, help="the built app")
    parser.add_argument("--out", type=Path, required=True)
    chosen = parser.parse_args()
    require_test_display()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    model, failed = ScriptedModel([]), 0
    terminal = subprocess.Popen(["xterm", "-T", "a terminal", "-geometry", "60x15+300+200", "-e", "sleep", "3600"])
    browser = Browser(("--no-sandbox",), Clock(time.monotonic, time.sleep))
    try:
        # Looked up once: a browser window's title is the page in front, which the cases change.
        windows = {"terminal": window_of("^a terminal$"), "other": window_of("^Other - "), "browser": window_of("^One - ")}
        for safe, cases, first in ((False, CASES, 1), (True, IN_SAFE_MODE, len(CASES) + 1)):
            failed += run(cases, first, chosen.app, browser, model, windows, out, safe)
    finally:
        browser.close()
        terminal.kill()
        model.close()
    count = len(CASES) + len(IN_SAFE_MODE)
    print(f"{count - failed} of {count} went where they should")
    return min(failed, 1)

def run(cases: tuple[Case, ...], first: int, path: str, browser: Browser, model: ScriptedModel, windows: dict[str, str], out: Path, safe: bool) -> int:
    """How many of these failed, in an app of their own that has Safe mode on or off."""
    home, failed = Path(tempfile.mkdtemp(prefix="openskydive-home-")), 0
    app = start_app(path, model, out, home, safe)
    try:
        time.sleep(15)  # the app, its bridge and its shortcut
        desk = Desk(app.pid, browser, model, windows, home / "mcp.json")
        for number, case in enumerate(cases, first):
            try:
                right, before, now = judge(case, desk, out / f"{number}.png")
            except SystemExit as error:
                right, before, now = False, error, None
            failed += not right
            print(f"{'PASS' if right else 'FAIL'}  {case.name}: {before} -> {now}")
        if app.poll() is not None:
            failed += 1
            print("FAIL  the app ended")
    finally:
        app.terminate()
        app.wait(timeout=20)
    return failed

if __name__ == "__main__":
    sys.exit(main())
