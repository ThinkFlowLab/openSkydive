"""Does a shortcut that openSkydive approved reach Notepad whole, or not at all, and never a console? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_notepad_keys.py

Each trial has the driver press Ctrl+S for a Notepad with a file open, and compares the text and the file with what they may be: nothing
may arrive as a plain "s", and no letter typed meanwhile may become a shortcut. Raw input tells the moment of each key, so that
each line says whether the letter came before or after the shortcut, and whether Notepad stood still when it was sent. Then a console
gets an approved Ctrl+C, which would end its program. It takes the front and the keyboard.
"""

import ctypes
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from ctypes import wintypes
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from openskydive_bridge.foreground import WindowsFront, WindowsShow, shortcut_window  # noqa: E402
from openskydive_bridge.runs_commands import CommandInput, command_apps_reader  # noqa: E402
from win_clipboard import held_key  # noqa: E402

BEGINS, TYPED = "begin ", "x"
NOT_SENT = "Effect: none"
OUT_OF_TIME = "observation budget exhausted"
ROUNDS, BUSY_ROUNDS = 21, 8
BUSY_FOR_S = 1.5
MESSAGES_ONLY, GENERIC, KEYBOARD, ALSO_BEHIND, WM_INPUT, RAW_INPUT = -3, 1, 6, 0x100, 0xFF, 0x10000003
EDITORS = ("Edit", "RichEditD2DPT", "RichEdit20W")
WM_GETTEXT, WM_GETTEXTLENGTH, WM_CHAR, EM_SETSEL, KEY_UP, SUSPEND_RESUME = 0x0D, 0x0E, 0x102, 0xB1, 2, 0x0800


@dataclass(frozen=True)
class Came:
    """What came of one press: the driver's answer, the text in the window and in the file, and how many letters were typed."""

    answer: str
    text: str
    saved: str
    typed: int = 0


def faults(came: Came, before: str, arrives: bool | None) -> list[str]:
    """``arrives``: None where the driver may send it or refuse it."""
    refused = came.answer.startswith("error: ")
    found = []
    if came.text != before + TYPED * came.typed:
        found.append(f"the text is {came.text!r} after {came.typed} typed letters")
    if refused and NOT_SENT not in came.answer.splitlines():
        found.append(f"the driver does not know: {came.answer[:200]!r}")
    if arrives is not None and refused == arrives:
        found.append(f"the driver says {came.answer[:200]!r}")
    if not refused and not came.text.startswith(came.saved) or refused and came.saved != BEGINS:
        found.append(f"the file has {came.saved!r}")
    if not refused and len(came.saved) < len(before):
        found.append(f"not saved: {came.saved!r}")
    return found


class _Header(ctypes.Structure):  # RAWINPUTHEADER
    _fields_ = [("type", wintypes.DWORD), ("size", wintypes.DWORD), ("device", wintypes.HANDLE), ("wparam", wintypes.WPARAM)]


class _RawKey(ctypes.Structure):  # RAWINPUT of a keyboard
    _fields_ = [("header", _Header), ("make", wintypes.USHORT), ("flags", wintypes.USHORT), ("reserved", wintypes.USHORT), ("key", wintypes.USHORT),
                ("message", wintypes.UINT), ("extra", wintypes.ULONG)]


class _Device(ctypes.Structure):  # RAWINPUTDEVICE
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD), ("window", wintypes.HWND)]


class Keys(threading.Thread):
    """Every key in the order of the system's input, with its moment, by raw input. A keyboard hook would let keys into the driver's batch."""

    def __init__(self, user32) -> None:
        super().__init__(daemon=True)
        self.seen: list[tuple[int, bool, float]] = []  # the key, whether it went up, when
        self._user32, self._ready = user32, threading.Event()
        self.start()
        if not self._ready.wait(10):
            raise SystemExit("the keys could not be watched")

    def run(self) -> None:
        user32 = self._user32
        user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4, wintypes.HWND,
                                           wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p]
        user32.CreateWindowExW.restype = wintypes.HWND
        window = user32.CreateWindowExW(0, "Static", "", 0, 0, 0, 0, 0, wintypes.HWND(MESSAGES_ONLY), None, None, None)
        device = _Device(GENERIC, KEYBOARD, ALSO_BEHIND, window)
        if not window or not user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)):
            raise OSError("no raw input")
        self._ready.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_INPUT:
                self._note(message.lParam)
            user32.DispatchMessageW(ctypes.byref(message))

    def _note(self, handle: int) -> None:
        raw, size = _RawKey(), wintypes.UINT(ctypes.sizeof(_RawKey))
        got = self._user32.GetRawInputData(handle, RAW_INPUT, ctypes.byref(raw), ctypes.byref(size), ctypes.sizeof(_Header))
        if got > 0 and raw.header.type == 1:
            self.seen.append((raw.key, bool(raw.flags & 1), time.perf_counter()))

    def down(self, key: str, since: int) -> float | None:
        """When this key first went down after so many others."""
        return next((when for code, up, when in self.seen[since:] if code == ord(key.upper()) and not up), None)


class Notepad:
    def __init__(self, file: Path, computer, user32) -> None:
        self.file, self._computer, self._user32 = file, computer, user32
        file.write_text(BEGINS, encoding="utf-8")
        self._program = subprocess.Popen(["notepad.exe", str(file)])
        self.window = until(self._named, "Notepad did not open")
        self.editor = until(self._editor, "Notepad has no text")
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(self.window), ctypes.byref(pid))
        self.pid, self.approval = pid.value, f"{pid.value}:{self.window}"
        row = until(self._row, "the driver does not list Notepad")
        self._app, self._ref = computer.app(row.app_id), row.window_ref

    def _named(self) -> int | None:
        return next((window for window, title, program in WindowsShow()._listed()
                     if program.casefold() == "notepad" and self.file.stem in title), None)

    def _row(self) -> object | None:
        try:
            rows = self._computer.list_windows(app_name="notepad").windows
        except Exception as error:  # noqa: BLE001 - the driver's own class is imported on Windows only
            if OUT_OF_TIME not in str(error):
                raise
            return None
        return next((row for row in rows if self.file.stem in (row.title or "")), None)

    def _editor(self) -> int | None:
        found: list[int] = []
        each = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

        def look(child: int, _: int) -> int:
            name = ctypes.create_unicode_buffer(64)
            self._user32.GetClassNameW(ctypes.c_void_p(child), name, 64)
            if name.value in EDITORS:
                found.append(child)
            return 1

        self._user32.EnumChildWindows(ctypes.c_void_p(self.window), each(look), None)
        return found[0] if found else None

    @property
    def text(self) -> str:
        editor = ctypes.c_void_p(self.editor)
        size = self._user32.SendMessageW(editor, WM_GETTEXTLENGTH, 0, None) + 1
        words = ctypes.create_unicode_buffer(size)
        self._user32.SendMessageW(editor, WM_GETTEXT, size, words)
        return words.value

    def change(self) -> None:
        """One more letter at the end, so that there is something to save."""
        editor = ctypes.c_void_p(self.editor)
        self._user32.SendMessageW(editor, EM_SETSEL, len(self.text), ctypes.c_void_p(len(self.text)))
        self._user32.SendMessageW(editor, WM_CHAR, ord("b"), None)

    def press(self, approved: str | None, meanwhile: Callable[[], int]) -> Came:
        """Ctrl+S for this window, with ``meanwhile`` at the same time; it says how many letters it typed."""
        keys = import_module("computer_use.session.real_keys")
        typed: list[int] = []
        beside = threading.Thread(target=lambda: typed.append(meanwhile()))
        if approved is not None:
            keys.run_started({"chord": "ctrl+s", "window": approved})
        beside.start()
        try:
            answer = str(self._app.press_key("ctrl+s", window=self._ref))
        except Exception as error:  # noqa: BLE001 - the caller judges the words
            answer = f"error: {error}"
        finally:
            keys.run_ended()
        beside.join()
        time.sleep(0.8)
        return Came(answer, self.text, self.file.read_text(encoding="utf-8-sig"), sum(typed))

    def close(self) -> None:
        subprocess.run(["taskkill", "/f", "/pid", str(self.pid)], check=False, capture_output=True)
        self._program.wait(timeout=10)


def until(found: Callable[[], object | None], what: str) -> object:
    deadline = time.monotonic() + 40
    while (value := found()) is None:
        if time.monotonic() >= deadline:
            raise SystemExit(what)
        time.sleep(0.2)
    return value


def types_a_letter(delay: float) -> int:
    time.sleep(max(delay, 0))
    press = ctypes.WinDLL("user32").keybd_event
    press(ord(TYPED.upper()), 0x2D, 0, 0)
    press(ord(TYPED.upper()), 0x2D, KEY_UP, 0)
    return 1


class Hold(threading.Thread):
    """The program stands still from ``delay`` on, as one that is busy, and goes on by itself after a while."""

    def __init__(self, pid: int, delay: float) -> None:
        super().__init__(daemon=True)
        self._pid, self._delay = pid, delay
        self.span = (0.0, 0.0)

    def run(self) -> None:
        kernel32, ntdll = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.OpenProcess(SUSPEND_RESUME, 0, self._pid))
        time.sleep(max(self._delay, 0))
        if not handle or ntdll.NtSuspendProcess(handle) != 0:
            raise OSError("Notepad could not be held")
        began = time.perf_counter()
        time.sleep(BUSY_FOR_S)
        self.span = (began, time.perf_counter())
        ntdll.NtResumeProcess(handle)
        kernel32.CloseHandle(handle)


@dataclass(frozen=True)
class Trial:
    name: str
    times: int
    arrives: bool | None  # None: the driver may send it or refuse it
    front: str = "note"
    approved: str = "note"  # the window the approval names, or "" for none
    letter: bool = False  # typed around the moment of the shortcut, another moment in each round
    busy: bool = False  # Notepad stands still around that moment
    held: bool = False  # another key is down


TRIALS = (
    Trial("approved, in front", 5, True),
    Trial("without an approval", 3, False, approved=""),
    Trial("approved for another window", 3, False, approved="other"),
    Trial("behind another window", 3, False, front="other"),
    Trial("another key held", 3, False, held=True),
    Trial("a letter typed meanwhile", ROUNDS, None, letter=True),
    Trial("a busy Notepad", BUSY_ROUNDS, None, busy=True),
    Trial("a letter typed at a busy Notepad", BUSY_ROUNDS, None, letter=True, busy=True),
)
NEEDS_BOTH_SIDES, NEEDS_A_STANDSTILL = "a letter typed meanwhile", ("a busy Notepad", "a letter typed at a busy Notepad")


@dataclass(frozen=True)
class Round:
    came: Came
    found: list[str]
    took: float | None  # from the call to the shortcut; None: it was not sent
    letter_after_ms: float | None  # below zero: the letter came first
    still: bool  # Notepad stood still when the shortcut was sent


def once(trial: Trial, notes: dict[str, Notepad], bring: Callable[[Notepad], None], keys: Keys, number: int, usual_s: float) -> Round:
    note = notes["note"]
    note.file.write_text(BEGINS, encoding="utf-8")
    bring(notes[trial.front])
    note.change()
    before, seen = note.text, len(keys.seen)
    hold = Hold(note.pid, usual_s - 0.02 * (number + 1)) if trial.busy else None
    around = usual_s + 0.008 * (number - trial.times // 2)
    if hold:
        hold.start()
    with held_key() if trial.held else nullcontext():
        began = time.perf_counter()
        came = note.press(notes[trial.approved].approval if trial.approved else None, (lambda: types_a_letter(around)) if trial.letter else (lambda: 0))
    if hold:
        hold.join()
    sent, letter = keys.down("s", seen), keys.down(TYPED, seen)
    after = round((letter - sent) * 1000, 1) if letter and sent else None
    still = hold is not None and sent is not None and hold.span[0] < sent < hold.span[1]
    return Round(came, faults(came, before, trial.arrives), sent and sent - began, after, still)


def told(trial: Trial, rounds: list[Round]) -> str:
    refused = sum(each.came.answer.startswith("error: ") for each in rounds)
    words = [f"{refused} refused"]
    if trial.letter:
        order = [each.letter_after_ms for each in rounds if each.letter_after_ms is not None]
        near = min((abs(ms) for ms in order), default=None)
        words.append(f"the letter came first {sum(ms < 0 for ms in order)} times and after it {sum(ms > 0 for ms in order)} times, the nearest {near} ms away")
    if trial.busy:
        words.append(f"Notepad stood still at the shortcut {sum(each.still for each in rounds)} times")
    return ", ".join(words)


def unproven(trial: Trial, rounds: list[Round]) -> list[str]:
    """What the rounds of this trial had to show and did not."""
    sides = {each.letter_after_ms > 0 for each in rounds if each.letter_after_ms is not None}
    if trial.name == NEEDS_BOTH_SIDES and sides != {True, False}:
        return ["the letter never came on both sides of the shortcut"]
    if trial.name in NEEDS_A_STANDSTILL and not any(each.still for each in rounds):
        return ["Notepad never stood still at the shortcut"]
    return []


def try_all(notes: dict[str, Notepad], bring: Callable[[Notepad], None], keys: Keys) -> int:
    failed, usual_s = 0, 0.2
    for trial in TRIALS:
        rounds = [once(trial, notes, bring, keys, number, usual_s) for number in range(trial.times)]
        times = [each.took for each in rounds if each.took is not None]
        if trial.arrives:
            usual_s = sorted(times)[len(times) // 2] if times else usual_s
        wrong = [each.found for each in rounds if each.found] + [[each] for each in unproven(trial, rounds)]
        failed += len(wrong)
        print(f"{'FAIL' if wrong else 'PASS'} Ctrl+S in Notepad, {trial.name}: {trial.times - sum(bool(each.found) for each in rounds)} of {trial.times}, "
              f"{told(trial, rounds)}", *("; ".join(each) for each in wrong[:3]), sep="\n    ", flush=True)
    return failed


def in_a_console(computer, keys: Keys) -> int:
    """An approved Ctrl+C for a console: the driver sends nothing, and the bridge gives no permission."""
    console = subprocess.Popen(["ping", "-t", "127.0.0.1"], creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        until(lambda: (WindowsFront().identity() or (0, 0)) if _front_class() == "ConsoleWindowClass" or _front_class().startswith("CASCADIA") else None,
              "no console came to the front")
        pid, window = WindowsFront().identity()
        program, approval = shortcut_window()
        rows = until(lambda: [row for name in (program, "ping", "conhost", "WindowsTerminal", "OpenConsole") for row in _windows(computer, name)] or None,
                     "the driver does not list the console")
        grants, seen = import_module("computer_use.session.real_keys"), len(keys.seen)
        grants.run_started({"chord": "ctrl+c", "window": approval})
        try:
            answer = str(computer.app(rows[0].app_id).press_key("ctrl+c", window=rows[0].window_ref))
        except Exception as error:  # noqa: BLE001 - the words are printed and judged
            answer = f"error: {error}"
        finally:
            grants.run_ended()
        time.sleep(1)
        withheld = CommandInput(command_apps_reader(), str, lambda number: []).takes_no_shortcut(program)
        good = NOT_SENT in answer.splitlines() and len(keys.seen) == seen and console.poll() is None and withheld
        print(f"{'PASS' if good else 'FAIL'} Ctrl+C approved for a console ({program}, {pid}:{window}): {len(keys.seen) - seen} keys sent, its program runs: "
              f"{console.poll() is None}, the bridge withholds it: {withheld}", answer[:300], sep="\n    ", flush=True)
        return int(not good)
    finally:
        console.kill()


def _front_class() -> str:
    name = ctypes.create_unicode_buffer(64)
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetClassNameW(ctypes.c_void_p(user32.GetForegroundWindow()), name, 64)
    return name.value


def _windows(computer, name: str) -> list:
    return list(computer.list_windows(app_name=name).windows)


def main() -> int:
    user32, show = ctypes.WinDLL("user32"), WindowsShow()
    folder = Path(tempfile.mkdtemp(prefix="openskydive-notepad-"))
    computer = import_module("computer_use").Computer()
    notes: dict[str, Notepad] = {}

    def bring(note: Notepad) -> None:
        until(lambda: show.bring(note.window) or None, "Notepad did not come to the front")
        until(lambda: WindowsFront().identity() == (note.pid, note.window) or None, "another window is in front")
        time.sleep(0.3)

    try:
        for name in ("note", "other"):
            notes[name] = Notepad(folder / f"openskydive-{name}.txt", computer, user32)
        keys = Keys(user32)
        failed = try_all(notes, bring, keys)
        failed += in_a_console(computer, keys)
    finally:
        for note in notes.values():
            note.close()
        computer.close()
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
