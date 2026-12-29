"""Does the driver run the command behind a program's Ctrl+S in the window in front without an approval? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_menu_command.py

A small window tells Windows that its Save button has the shortcut Ctrl+S, and another one Ctrl+Alt+S, as WPF programs do. The driver can press such a button without
a key. In front it must not, for a step as well as for a key that the code works out. A window at the back, and a driver that may not use
the keyboard (OPENSKYDIVE_BACKGROUND_INPUT=1), keep it. It takes the front.
"""

import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openskydive_bridge.foreground import WindowsShow  # noqa: E402
from tests.live_notepad_keys import until  # noqa: E402

PROGRAM = """param($title, $file)
Add-Type -AssemblyName PresentationFramework
$window = New-Object Windows.Window -Property @{ Title = $title; Width = 400; Height = 200 }
$button = New-Object Windows.Controls.Button -Property @{ Content = 'Save' }
$other = New-Object Windows.Controls.Button -Property @{ Content = 'Save all' }
[Windows.Automation.AutomationProperties]::SetAcceleratorKey($button, 'Ctrl+S')
[Windows.Automation.AutomationProperties]::SetAcceleratorKey($other, 'Ctrl+Alt+S')
$panel = New-Object Windows.Controls.StackPanel
foreach ($each in $button, $other) { $each.Add_Click({ Add-Content -LiteralPath $file -Value 'saved' }); $panel.Children.Add($each) | Out-Null }
$window.Content = $panel
$window.ShowDialog() | Out-Null
"""


@dataclass(frozen=True)
class Trial:
    name: str
    front: str  # the window in front
    keyboard: bool  # whether the driver may use the keyboard
    runs: bool
    chord: str = "ctrl+s"


TRIALS = (
    Trial("in front, without an approval", "save", True, False),
    Trial("in front, a chord that is never sent as keys", "save", True, False, "ctrl+alt+s"),
    Trial("at the back", "other", True, True),
    Trial("in front, for a driver without the keyboard", "save", False, True),
)


def fault(trial: Trial, answer: str, saved: int) -> str:
    """What is wrong with this answer and so many saves, or nothing."""
    refused = answer.startswith("error: ")
    return "" if (saved, refused) == ((1, False) if trial.runs else (0, True)) else f"{saved} saves; {answer[:300]}"


def window_of(title: str) -> int | None:
    return next((window for window, named, _ in WindowsShow()._listed() if named == title), None)


def pressed(computer, title: str, chord: str) -> str:
    row = until(lambda: next((row for row in computer.list_windows(app_name="powershell").windows if row.title == title), None),
                "the driver does not list the window")
    try:
        return str(computer.app(row.app_id).press_key(chord, window=row.window_ref))
    except Exception as error:  # noqa: BLE001 - the words are judged and printed
        return f"error: {error}"


def main() -> int:
    folder = Path(tempfile.mkdtemp(prefix="openskydive-menu-"))
    script, saves = folder / "program.ps1", folder / "saves.txt"
    script.write_text(PROGRAM, encoding="utf-8")
    titles = {name: f"openSkydive {name}" for name in ("save", "other")}
    programs = [subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script), title, str(saves)],
                                 creationflags=subprocess.CREATE_NO_WINDOW) for title in titles.values()]
    computers = {keyboard: import_module("computer_use").Computer(allow_global_input=keyboard) for keyboard in (True, False)}
    failed = 0
    try:
        windows = {name: until(lambda title=title: window_of(title), "the program did not open") for name, title in titles.items()}
        for trial in TRIALS:
            saves.write_text("", encoding="utf-8")
            until(lambda front=windows[trial.front]: WindowsShow().bring(front) or None, "the window did not come to the front")
            time.sleep(0.5)
            answer = pressed(computers[trial.keyboard], titles["save"], trial.chord)
            time.sleep(1)
            wrong = fault(trial, answer, len(saves.read_text(encoding="utf-8").splitlines()))
            failed += bool(wrong)
            print(f"{'FAIL' if wrong else 'PASS'} the command behind {trial.chord}, {trial.name}", wrong or answer[:200], sep="\n    ", flush=True)
    finally:
        for program in programs:
            program.kill()
        for computer in computers.values():
            computer.close()
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
