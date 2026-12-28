"""Does the driver say when another key came between the keys of a shortcut? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_key_between.py [--rounds 20]

Windows keeps the driver's keys together only while no program hooks the keyboard. So a second process does that for one half of the rounds.
In each round a third process types letters, less than a millisecond apart, around the moment of an approved shortcut. Raw input tells the
real order. The driver's answer must name a key that came between, each time and only then. It takes the front and the keyboard.
"""

import argparse
import ctypes
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from browser_keys import FLAGS, PROGRAMS  # noqa: E402
from openskydive_bridge.foreground import WindowsShow, shortcut_window  # noqa: E402
from tests.live_notepad_keys import KEY_UP, Keys, until  # noqa: E402

CTRL, X, KEYBOARD_HOOK = 0x11, 0x58, 13
TOLD = "another key came between the keys of this shortcut"
TYPING_S, GAP_S = 0.04, 0.0004
FIRST_S, STEPS, STEP_S = -0.003, 12, 0.001  # the letters begin from 3 ms before to 8 ms after the usual moment
PAGE = """<!doctype html><meta charset="utf-8"><title>between</title><textarea autofocus>one two three four five six seven</textarea>
<script>addEventListener('keydown', e => { if (e.ctrlKey && e.key.length === 1) e.preventDefault(); }, true);</script>"""
CHORDS = {"ctrl+s": 4, "ctrl+shift+Right": 6}  # and how many events each has


@dataclass(frozen=True)
class Round:
    between: bool  # another key came between the driver's own events
    answer: str


@dataclass(frozen=True)
class Place:
    name: str
    found: Callable[[], Callable[[str], object]]  # looks the window up and gives what presses a key there
    approval: str


def came_between(seen: list[tuple[int, bool, float]], own: int) -> bool:
    """Whether any key but the driver's ``own`` events came inside them."""
    order = [(key, up) for key, up, _ in seen]
    if (CTRL, False) not in order or (CTRL, True) not in order:
        return False
    return order.index((CTRL, True)) - order.index((CTRL, False)) > own - 1


def faults(rounds: list[Round], hooked: bool) -> list[str]:
    found = [f"a key came between: {each.between}, the driver says {each.answer[:200]!r}" for each in rounds if each.between != (TOLD in each.answer)]
    if hooked and not any(each.between for each in rounds):
        found.append("no key ever came between: nothing was shown")
    if not hooked and any(each.between for each in rounds):
        found.append("a key came between without a hook")
    return found


def refusals(rounds: list[Round]) -> str:
    """The driver's own words for the rounds in which it sent nothing."""
    words = Counter(re.sub(r"\s+", " ", each.answer)[:110] for each in rounds if "Effect: none" in each.answer)
    return "; ".join(f"{count} times {said!r}" for said, count in words.most_common(3))


def told(rounds: list[Round]) -> str:
    between = [each for each in rounds if each.between]
    named = sum(TOLD in each.answer for each in between)
    return (f"a key came between in {len(between)} of {len(rounds)} rounds: the driver told of {named}, missed {len(between) - named}, "
            f"and told of one that was not there in {sum(TOLD in each.answer for each in rounds) - named}; it refused {sum('Effect: none' in each.answer for each in rounds)}")


def hook() -> None:
    """A program that watches every key and lets it pass."""
    user32 = ctypes.WinDLL("user32")
    kind = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.CallNextHookEx.argtypes, user32.CallNextHookEx.restype = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t
    user32.SetWindowsHookExW.argtypes, user32.SetWindowsHookExW.restype = [ctypes.c_int, kind, wintypes.HINSTANCE, wintypes.DWORD], wintypes.HANDLE
    passes = kind(lambda code, message, key: user32.CallNextHookEx(None, code, message, key))
    if not user32.SetWindowsHookExW(KEYBOARD_HOOK, passes, None, 0):
        raise OSError("no keyboard hook")
    print("ready", flush=True)
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        pass


def typist() -> None:
    """Types letters without a pause from one moment to another, for each line of its input."""
    press = ctypes.WinDLL("user32").keybd_event
    print("ready", flush=True)
    for line in sys.stdin:
        begins, ends = map(float, line.split())
        while time.perf_counter() < begins:
            time.sleep(0.0005)
        while time.perf_counter() < ends:
            press(X, 0x2D, 0, 0)
            press(X, 0x2D, KEY_UP, 0)
            after = time.perf_counter() + GAP_S
            while time.perf_counter() < after:
                pass
        print("typed", flush=True)


def helper(what: str) -> subprocess.Popen[str]:
    process = subprocess.Popen([sys.executable, "-u", __file__, what], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    if process.stdout.readline().strip() != "ready":
        raise SystemExit(f"the {what} did not start")
    return process


def approved(press: Callable[[str], object], place: Place, chord: str) -> str:
    grants = import_module("computer_use.session.real_keys")
    grants.run_started({"chord": chord, "window": place.approval})
    try:
        return str(press(chord))
    except Exception as error:  # noqa: BLE001 - the words are judged and printed
        return f"error: {error}"
    finally:
        grants.run_ended()


def usual(place: Place, chord: str, keys: Keys) -> float:
    """How long after the call the shortcut goes out."""
    times = []
    for _ in range(5):
        press = place.found()
        seen, began = len(keys.seen), time.perf_counter()
        approved(press, place, chord)
        time.sleep(0.2)
        sent = next((when for key, up, when in keys.seen[seen:] if key == CTRL and not up), None)
        times.append((sent or began) - began)
    return sorted(times)[2]


def once(place: Place, chord: str, keys: Keys, letters: subprocess.Popen[str], begins_s: float) -> Round:
    press = place.found()
    seen, begins = len(keys.seen), time.perf_counter() + begins_s
    letters.stdin.write(f"{begins} {begins + TYPING_S}\n")
    letters.stdin.flush()
    answer = approved(press, place, chord)
    letters.stdout.readline()
    time.sleep(0.2)
    return Round(came_between(keys.seen[seen:], CHORDS[chord]), answer)


def opened(computer, program: str, command: list[str], title: str) -> tuple[Place, subprocess.Popen[bytes]]:
    process = subprocess.Popen(command)
    row = until(lambda: next((row for row in computer.list_windows(app_name=program).windows if title in (row.title or "")), None), f"{program} did not open")
    window = until(lambda: next((window for window, shown, _ in WindowsShow()._listed() if title in shown), None), f"{program} has no window")
    until(lambda: WindowsShow().bring(window) or None, f"{program} did not come to the front")
    time.sleep(3)

    def found() -> Callable[[str], object]:
        """For each round anew: a typed letter can end the driver's session, and its numbers end with it."""
        now = next(row for row in computer.list_windows(app_name=program).windows if title in (row.title or ""))
        app = computer.app(now.app_id)
        return lambda chord: app.press_key(chord, window=now.window_ref)

    return Place(program, found, shortcut_window()[1]), process


def main() -> int:
    parser = argparse.ArgumentParser(description="Types letters around approved shortcuts, with and without a keyboard hook.")
    parser.add_argument("helper", nargs="?", choices=("hook", "typist"))
    parser.add_argument("--rounds", type=int, default=20)
    given = parser.parse_args()
    if given.helper is not None:
        {"hook": hook, "typist": typist}[given.helper]()
        return 0
    folder, failed = Path(tempfile.mkdtemp(prefix="openskydive-between-")), 0
    note, page = folder / "between.txt", folder / "between.html"
    note.write_text("one two three four five six seven", encoding="utf-8")
    page.write_text(PAGE, encoding="utf-8")
    computer, keys, letters = import_module("computer_use").Computer(), Keys(ctypes.WinDLL("user32")), helper("typist")
    try:
        for program, command in (("notepad", ["notepad.exe", str(note)]), ("chrome", [PROGRAMS["chrome"], f"--user-data-dir={folder / 'profile'}", *FLAGS, "--new-window", page.as_uri()])):
            place, process = opened(computer, program, command, "between")
            for chord in CHORDS:
                for hooked in (False, True):
                    other = helper("hook") if hooked else None
                    usual_s = usual(place, chord, keys)
                    rounds = [once(place, chord, keys, letters, usual_s + FIRST_S + STEP_S * (number % STEPS)) for number in range(given.rounds)]
                    if other is not None:
                        other.kill()
                    wrong = faults(rounds, hooked)
                    failed += bool(wrong)
                    print(f"{'FAIL' if wrong else 'PASS'} {chord} in {program}, {'with' if hooked else 'without'} a keyboard hook: {told(rounds)}", f"refused: {refusals(rounds)}", *wrong[:4], sep="\n    ", flush=True)
            process.kill()
    finally:
        letters.kill()
        computer.close()
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
