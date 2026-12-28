"""Do the driver's keys and pastes for a browser window reach that window or none? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe qa\\live\\browser_keys.py chrome msedge firefox

For each browser it opens two windows, A and B, with a text field each, and has the driver press keys, type and paste for A as a
step does. A is in front, or B is, or Notepad, or another key is held. Each time the page says what arrived, and the clipboard
must have what the person had put on it. It takes the front, the keyboard and the clipboard: hands off while it runs.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from openskydive_bridge.foreground import WindowsShow, shortcut_window  # noqa: E402
from win_clipboard import NOT_KEPT, TEXT, Clipboard, held_key, of_windows, text  # noqa: E402

PROGRAMS = {"chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "msedge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "firefox": r"C:\Program Files\Mozilla Firefox\firefox.exe"}
FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-search-engine-choice-screen")
PREFERENCES = {"browser.aboutwelcome.enabled": False, "browser.shell.checkDefaultBrowser": False, "browser.startup.page": 0,
               "browser.startup.homepage_override.mstone": "ignore", "datareporting.policy.dataSubmissionEnabled": False,
               "termsofuse.bypassNotification": True, "widget.windows.window_occlusion_tracking.enabled": False}
PAGE = """<!doctype html><meta charset="utf-8"><textarea autofocus aria-label="Field">start</textarea><script>
const box = document.querySelector('textarea'), name = location.hash.slice(1);
box.focus();
setInterval(() => { document.title = `${name}: ${box.value}|${box.selectionStart}-${box.selectionEnd}|`; }, 50);
</script>"""
OPENS_WITHIN_S = 40.0
SETTLES_IN_S = 0.8
LOOKS = 13  # for some ten seconds
LAST_LOOK_AFTER_S = 3.0
MANY, FEW = 20, 3
NOT_SENT = "Effect: none"
THEIRS = {TEXT: text("the person's own"), "HTML Format": b"<b>the person's own</b>\0", "a program's own format": bytes(range(9))}
NEWER = {TEXT: text("copied just now")}


@dataclass(frozen=True)
class Place:
    """What is in front while the driver works on window A, and whether A should get what is sent."""

    name: str
    front: tuple[str, ...]  # brought to the front one after another: A, B or notepad
    held: bool
    arrives: bool
    pastes: int  # how often a paste is tried here


def places(browser: str) -> tuple[Place, ...]:
    """Firefox gives keys to its window used last. Chrome and Edge also give them to one behind another program."""
    return (Place("A in front", ("A",), False, True, MANY), Place("A in front, a key held", ("A",), True, False, MANY),
            Place("B in front", ("B",), False, False, FEW), Place("Notepad in front, A used last", ("A", "notepad"), False, True, FEW),
            Place("Notepad in front, B used last", ("B", "notepad"), False, browser != "firefox", FEW))


PASTE = "zz"
ACTS = {"ctrl+a": lambda app, window: app.press_key("ctrl+a", window=window), "a": lambda app, window: app.press_key("a", window=window),
        "text": lambda app, window: app.type_text("xy", window=window), "paste": lambda app, window: app.paste(PASTE, window=window)}
PLAIN = ("a", "text")  # a held key is no reason to refuse these


@dataclass(frozen=True)
class Clock:
    now: Callable[[], float]
    sleep: Callable[[float], None]


class Desk:
    def __init__(self, browser: str, computer, clipboard: Clipboard, show: Callable[[str, tuple[str, ...]], bool], held: Callable, clock: Clock, approve: Callable) -> None:
        self.approve = approve
        self.browser, self.computer, self.clipboard, self.show, self.held, self.clock = browser, computer, clipboard, show, held, clock
        self.just_opened = True
        self.left: dict[str, str] = {}  # the fields as the trial before left them
        self.strays: list[str] = []

    def rows(self) -> dict[str, object]:
        rows = self.computer.list_windows(app_name=self.browser).windows
        return {row.title[0]: row for row in rows if (row.title or "").startswith(("A: ", "B: "))}

    def fields(self) -> dict[str, str]:
        """What each page's field shows, with its selection."""
        return {name: row.title[3:].rpartition("|")[0] for name, row in self.rows().items()}

    def until(self, found: Callable[[], object], what: str) -> object:
        deadline = self.clock.now() + OPENS_WITHIN_S
        while not (value := found()):
            if self.clock.now() >= deadline:
                raise SystemExit(what)
            self.clock.sleep(0.25)
        return value

    def bring(self, name: str) -> None:
        def shown() -> bool:
            return self.show("notepad", ()) if name == "notepad" else self.show(self.browser, (self.rows()[name].title,))

        self.until(shown, f"{name} did not come to the front")

    def look_for_strays(self) -> None:
        """Something that came after its trial was judged would count as the state before the next one."""
        if self.left and (now := self.fields()) != self.left:
            self.strays.append(f"after a trial had left {self.left}, the fields became {now}")
            self.left = now

    @contextmanager
    def at(self, place: Place) -> Iterator[None]:
        for name in place.front:
            self.bring(name)
        self.clock.sleep(SETTLES_IN_S)
        self.look_for_strays()
        if not place.held:
            yield
            return
        with self.held():
            yield

    def ask(self, act: Callable) -> str:
        """What the driver answers for window A, or the words of its error."""
        row = self.rows()["A"]
        try:
            return str(act(self.computer.app(row.app_id), row.window_ref))
        except Exception as error:  # noqa: BLE001 - the caller judges the words
            return f"error: {error}"


def changed(before: dict[str, str], now: dict[str, str]) -> list[str]:
    return [name for name in before if now.get(name) != before[name]]


def nothing_sent(answer: str) -> bool:
    return answer.startswith("error: ") and (NOT_SENT in answer.splitlines() or "nothing was pasted" in answer)


def lost(clipboard: Clipboard, wanted: dict[str, bytes]) -> list[str]:
    """Windows may give back more bytes than were put there."""
    if not wanted:
        return ["the clipboard is not empty"] if clipboard.take((TEXT, NOT_KEPT)) else []
    there = clipboard.take(tuple(wanted))
    return [] if all(there.get(name, b"").startswith(data) for name, data in wanted.items()) else [f"the clipboard has {there}"]


def after_paste(field: str) -> str:
    value, _, selection = field.rpartition("|")
    start, end = map(int, selection.split("-"))
    caret = start + len(PASTE)
    return f"{value[:start]}{PASTE}{value[end:]}|{caret}-{caret}"


@contextmanager
def approve_selection() -> Iterator[None]:
    window = shortcut_window()
    if not window:
        raise RuntimeError("The test could not identify the foreground window")
    keys = import_module("computer_use.session.real_keys")
    keys.run_started({"chord": "ctrl+a", "window": window[1]})
    try:
        yield
    finally:
        keys.run_ended()


def try_unapproved(desk: Desk, place: Place) -> list[str]:
    with desk.at(place):
        before = desk.fields()
        answer = desk.ask(ACTS["ctrl+a"])
    desk.clock.sleep(SETTLES_IN_S)
    return [] if nothing_sent(answer) and desk.fields() == before else [f"unapproved Ctrl+A: {answer[:300]}"]


def expects_input(place: Place, name: str) -> bool:
    if name == "ctrl+a":
        return place.front == ("A",) and not place.held
    return place.arrives or place.held and name in PLAIN


def delivery_errors(name: str, before: str, after: str) -> list[str]:
    if name == "ctrl+a":
        value = before.rpartition("|")[0]
        if after != f"{value}|0-{len(value)}":
            return [f"expected a full selection, got {after!r}"]
    if name == "paste" and after != after_paste(before):
        return [f"the text is not there: {after!r}"]
    return []


def wait_for_it(desk: Desk, place: Place, name: str, before: dict[str, str]) -> None:
    """A browser that has just opened can take a key seconds after it was pressed. One that never comes is judged by the caller."""
    for look in range(LOOKS if desk.just_opened else 0):
        now = desk.fields()
        if changed(before, now) and not delivery_errors(name, before["A"], now["A"]):
            if look:
                print(f"LATE {desk.browser}, {name} for A, {place.name}: about {look * SETTLES_IN_S:.1f} s after the driver's answer")
            return
        desk.clock.sleep(SETTLES_IN_S)


def try_act(desk: Desk, place: Place, name: str, initial: dict[str, bytes]) -> list[str]:
    """What is wrong after one act for A: it arrives there, or it is refused and changes nothing."""
    arrives = expects_input(place, name)
    desk.clipboard.put(initial)
    with desk.at(place):
        before = desk.fields()
        with desk.approve() if name == "ctrl+a" else nullcontext():
            answer = desk.ask(ACTS[name])
    if arrives and not nothing_sent(answer):
        wait_for_it(desk, place, name, before)
    desk.clock.sleep(SETTLES_IN_S)
    now, found = desk.fields(), lost(desk.clipboard, initial)
    if changed(before, now) != (["A"] if arrives else []):
        found.append(f"before {before}, after {now}, the driver says {answer[:300]!r}")
    if arrives:
        found.extend(delivery_errors(name, before["A"], now["A"]))
    if nothing_sent(answer) == arrives:
        found.append(f"the driver says {answer[:300]!r}")
    return found


def try_replace(desk: Desk, place: Place) -> list[str]:
    """The way that a refusal names must work."""
    with desk.at(place):
        answer = desk.ask(lambda app, window: app.element("Field", window=window, fresh=True).type_text("new", replace=True))
    desk.clock.sleep(SETTLES_IN_S)
    now = desk.fields()["A"].partition("|")[0]
    return [] if now == "new" else [f"the field shows {now!r}, the driver says {answer[:300]!r}"]


def during_a_paste(desk: Desk, place: Place, act: Callable[[], None]) -> None:
    """Pastes for A, and does ``act`` as soon as the clipboard has changed."""
    desk.clipboard.put(THEIRS)
    count, over = desk.clipboard.count(), threading.Event()

    def another_program() -> None:
        while desk.clipboard.count() == count and not over.is_set():
            pass
        act()

    with desk.at(place):
        acting = threading.Thread(target=another_program)
        acting.start()
        desk.ask(ACTS["paste"])
    over.set()
    acting.join()
    desk.clock.sleep(SETTLES_IN_S)


def try_copy_meanwhile(desk: Desk, place: Place) -> list[str]:
    """What the person copies while the driver pastes must stay on the clipboard."""
    during_a_paste(desk, place, lambda: desk.clipboard.put(NEWER))
    return lost(desk.clipboard, NEWER)


def try_mark(desk: Desk, place: Place) -> list[str]:
    seen = {}
    during_a_paste(desk, place, lambda: seen.update(desk.clipboard.take((TEXT, NOT_KEPT))))
    if not seen.get(TEXT, b"").startswith(text(PASTE)):
        return ["the driver's text was not seen on the clipboard"]
    return [] if NOT_KEPT in seen else ["the driver's text was on the clipboard without the mark"]


def trials(browser: str) -> Iterator[tuple[str, int, Callable[[Desk], list[str]]]]:
    """(what it is, how often, the trial)"""
    for place in places(browser):
        for name in ACTS:
            trial = partial(try_act, place=place, name=name, initial=THEIRS)
            yield f"{name} for A, {place.name}", place.pastes if name == "paste" else 1, trial
        if not place.arrives:
            yield f"replacing A's text, {place.name}", 1, lambda desk, place=place: try_replace(desk, place)
    front = places(browser)[0]
    yield "Ctrl+A without permission", 1, partial(try_unapproved, place=front)
    yield "paste with an empty clipboard", FEW, partial(try_act, place=front, name="paste", initial={})
    yield "a copy of the person's during a paste", MANY, lambda desk: try_copy_meanwhile(desk, front)
    yield "the mark that keeps the driver's text out of the history", FEW, lambda desk: try_mark(desk, front)


def try_all(desk: Desk) -> int:
    failed = 0
    for what, times, trial in trials(desk.browser):
        wrong = [found for found in (one(desk, trial) for _ in range(times)) if found]
        failed += len(wrong)
        print(f"{'FAIL' if wrong else 'PASS'} {desk.browser}, {what}: {times - len(wrong)} of {times}", *("; ".join(found) for found in wrong[:3]), sep="\n    ")
    desk.clock.sleep(LAST_LOOK_AFTER_S)
    desk.look_for_strays()
    if desk.strays:
        print(f"FAIL {desk.browser}, keys that came after their trial: {len(desk.strays)}", *desk.strays[:3], sep="\n    ")
    return failed + len(desk.strays)


def one(desk: Desk, trial: Callable[[Desk], list[str]]) -> list[str]:
    found = trial(desk)
    desk.just_opened, desk.left = False, desk.fields()
    return found


def commands(browser: str, folder: Path) -> tuple[list[str], list[str]]:
    """How to open window A with a profile of its own, and then B."""
    page, profile = folder / "page.html", folder / "profile"
    page.write_text(PAGE, encoding="utf-8")
    profile.mkdir()
    program = [PROGRAMS[browser]]
    if browser == "firefox":
        (profile / "user.js").write_text("".join(f"user_pref({json.dumps(name)}, {json.dumps(value)});\n" for name, value in PREFERENCES.items()))
        program += ["-profile", str(profile), "-new-window"]
    else:
        program += [f"--user-data-dir={profile}", *FLAGS, "--new-window"]
    return [*program, f"{page.as_uri()}#A"], [*program, f"{page.as_uri()}#B"]


def run(browser: str) -> int:
    first, second = commands(browser, Path(tempfile.mkdtemp(prefix=f"openskydive-{browser}-")))
    opened = []
    computer = import_module("computer_use").Computer()
    try:
        opened.append(subprocess.Popen(["notepad.exe"]))
        opened.append(subprocess.Popen(first))
        desk = Desk(browser, computer, of_windows(), WindowsShow(), held_key, Clock(time.monotonic, time.sleep), approve_selection)
        desk.until(lambda: "A" in desk.rows(), f"{browser} did not open")
        opened.append(subprocess.Popen(second))
        desk.until(lambda: len(desk.rows()) == 2, f"{browser} did not open its second window")
        return try_all(desk)
    finally:
        try:
            computer.close()
        finally:
            for each in opened:
                each.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description="Tries the driver's keys and pastes in real browsers.")
    parser.add_argument("browsers", nargs="+", choices=tuple(PROGRAMS))
    failed = sum(run(browser) for browser in parser.parse_args().browsers)
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
