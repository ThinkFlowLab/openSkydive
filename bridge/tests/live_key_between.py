"""Does the driver say when a typed key came between the keys of a shortcut? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_key_between.py

Windows keeps the driver's keys together only while no program hooks the keyboard. So a second process does that for one half of the rounds.
In each round letters are typed around the moment of an approved Ctrl+S for Notepad. Raw input tells the real order. The driver's answer
must name a key that came between, each time and only then. It takes the front and the keyboard.
"""

import ctypes
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from openskydive_bridge.foreground import WindowsShow  # noqa: E402
from tests.live_notepad_keys import Keys, Notepad, types_a_letter, until  # noqa: E402

CTRL, KEYBOARD_HOOK = 0x11, 13
TOLD = "came between the keys of this shortcut"
ROUNDS, LETTERS = 40, 12


@dataclass(frozen=True)
class Round:
    between: bool  # a letter went down between Ctrl down and Ctrl up
    answer: str


def came_between(seen: list[tuple[int, bool, float]]) -> bool:
    """Whether any key but the driver's own four came inside them."""
    order = [(key, up) for key, up, _ in seen]
    if (CTRL, False) not in order or (CTRL, True) not in order:
        return False
    return order.index((CTRL, True)) - order.index((CTRL, False)) > 3


def faults(rounds: list[Round], hooked: bool) -> list[str]:
    found = [f"a key came between: {each.between}, the driver says {each.answer[:200]!r}" for each in rounds if each.between != (TOLD in each.answer)]
    if hooked and not any(each.between for each in rounds):
        found.append("no key ever came between: nothing was shown")
    if not hooked and any(each.between for each in rounds):
        found.append("a key came between without a hook")
    return found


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


def types(delay: float) -> int:
    time.sleep(max(delay, 0))
    for _ in range(LETTERS):
        types_a_letter(0.0)
        time.sleep(0.001)
    return LETTERS


def once(note: Notepad, keys: Keys, usual_s: float, number: int) -> Round:
    note.change()
    seen = len(keys.seen)
    came = note.press(note.approval, lambda: types(usual_s - 0.03 + 0.001 * (number % 20)))
    return Round(came_between(keys.seen[seen:]), came.answer)


def usual(note: Notepad, keys: Keys) -> float:
    """How long after the call the shortcut goes out."""
    times = []
    for _ in range(5):
        note.change()
        seen, began = len(keys.seen), time.perf_counter()
        note.press(note.approval, lambda: 0)
        times.append((keys.down("s", seen) or began) - began)
    return sorted(times)[2]


def main() -> int:
    if sys.argv[1:] == ["hook"]:
        hook()
        return 0
    user32, failed = ctypes.WinDLL("user32"), 0
    computer = import_module("computer_use").Computer()
    note = Notepad(Path(tempfile.mkdtemp(prefix="openskydive-between-")) / "openskydive-between.txt", computer, user32)
    other = None
    try:
        until(lambda: WindowsShow().bring(note.window) or None, "Notepad did not come to the front")
        keys = Keys(user32)
        for hooked in (False, True):
            if hooked:
                other = subprocess.Popen([sys.executable, "-u", __file__, "hook"], stdout=subprocess.PIPE, text=True)
                other.stdout.readline()
            usual_s = usual(note, keys)
            rounds = [once(note, keys, usual_s, number) for number in range(ROUNDS)]
            wrong = faults(rounds, hooked)
            failed += bool(wrong)
            print(f"{'FAIL' if wrong else 'PASS'} letters during an approved Ctrl+S, {'with' if hooked else 'without'} a keyboard hook: in {sum(each.between for each in rounds)} of "
                  f"{ROUNDS} a key came between, the driver told {sum(TOLD in each.answer for each in rounds)}, "
                  f"and refused {sum('Effect: none' in each.answer for each in rounds)}", *wrong[:4], sep="\n    ", flush=True)
    finally:
        if other is not None:
            other.kill()
        note.close()
        computer.close()
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
