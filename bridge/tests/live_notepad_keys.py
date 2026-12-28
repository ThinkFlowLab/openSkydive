"""Does a shortcut that openSkydive approved reach Notepad whole, or not at all? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_notepad_keys.py

Each trial has the driver press Ctrl+S for a Notepad with a file open, and compares the text and the file with what they may be:
nothing may arrive as a plain "s", and no letter typed meanwhile may become a shortcut. It takes the front and the keyboard.
"""

import ctypes
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from openskydive_bridge.foreground import WindowsFront, WindowsShow  # noqa: E402
from win_clipboard import held_key  # noqa: E402

BEGINS, TYPED = "begin ", "x"
NOT_SENT = "Effect: none"
ROUNDS, BUSY_ROUNDS = 20, 3
BUSY_FOR_S = 1.5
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
        rows = self._computer.list_windows(app_name="notepad").windows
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


def nothing() -> int:
    return 0


def types_a_letter(delay: float) -> Callable[[], int]:
    def act() -> int:
        time.sleep(delay)
        press = ctypes.WinDLL("user32").keybd_event
        press(ord(TYPED.upper()), 0x2D, 0, 0)
        press(ord(TYPED.upper()), 0x2D, KEY_UP, 0)
        return 1

    return act


@contextmanager
def suspended(pid: int) -> Iterator[None]:
    """The program answers nothing, as one that is busy, and goes on by itself after a while."""
    kernel32, ntdll = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel32.OpenProcess(SUSPEND_RESUME, 0, pid))
    if not handle or ntdll.NtSuspendProcess(handle) != 0:
        raise OSError("Notepad could not be held")
    timer = threading.Timer(BUSY_FOR_S, ntdll.NtResumeProcess, (handle,))
    timer.start()
    try:
        yield
    finally:
        timer.join()
        kernel32.CloseHandle(handle)


@dataclass(frozen=True)
class Trial:
    name: str
    times: int
    arrives: bool | None  # None: the driver may send it or refuse it
    front: str = "note"
    approved: str = "note"  # the window the approval names, or "" for none
    letter_after_s: Callable[[int], float] | None = None  # by the number of the round
    beside: Callable[["Notepad"], AbstractContextManager[None]] = lambda note: nullcontext()


TRIALS = (
    Trial("approved, in front", 5, True),
    Trial("without an approval", 3, False, approved=""),
    Trial("approved for another window", 3, False, approved="other"),
    Trial("behind another window", 3, False, front="other"),
    Trial("another key held", 3, False, beside=lambda note: held_key()),
    Trial("a letter typed meanwhile", ROUNDS, None, letter_after_s=lambda number: number * 0.015),
    Trial("a busy Notepad", BUSY_ROUNDS, None, beside=lambda note: suspended(note.pid)),
    Trial("a letter typed at a busy Notepad", BUSY_ROUNDS, None, letter_after_s=lambda number: 0.3, beside=lambda note: suspended(note.pid)),
)


def once(trial: Trial, notes: dict[str, Notepad], bring: Callable[[Notepad], None], number: int) -> tuple[Came, list[str]]:
    note = notes["note"]
    note.file.write_text(BEGINS, encoding="utf-8")
    bring(notes[trial.front])
    note.change()
    before = note.text
    meanwhile = nothing if trial.letter_after_s is None else types_a_letter(trial.letter_after_s(number))
    with trial.beside(note):
        came = note.press(notes[trial.approved].approval if trial.approved else None, meanwhile)
    return came, faults(came, before, trial.arrives)


def try_all(notes: dict[str, Notepad], bring: Callable[[Notepad], None]) -> int:
    failed = 0
    for trial in TRIALS:
        came = [once(trial, notes, bring, number) for number in range(trial.times)]
        wrong, refused = [fault for _, fault in came if fault], sum(each.answer.startswith("error: ") for each, _ in came)
        failed += len(wrong)
        print(f"{'FAIL' if wrong else 'PASS'} Ctrl+S in Notepad, {trial.name}: {trial.times - len(wrong)} of {trial.times}, {refused} refused",
              *("; ".join(each) for each in wrong[:3]), sep="\n    ", flush=True)
    return failed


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
        failed = try_all(notes, bring)
    finally:
        for note in notes.values():
            note.close()
        computer.close()
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
