"""Do the instant commands that need no window work on this computer? No model, no key.

  bridge/.venv/bin/python qa/live/instant_computer.py --out DIR

It starts the bridge as the app does, sends the sentences of ``instant_checks.CHECKS`` one after another and reads from the
system itself what each changed. A stand-in for the model counts what reaches it. It changes this computer and locks it at the end:
run it on one that nobody uses. ``DIR`` gets ``computer.jsonl``, a picture of the screen after each command and a film. A command is ``pass``,
``fail``, ``agent`` (this system has no way for it, and the agent got the request) or ``not tried`` with the reason.
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import Image, ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_browser import TASK, Film, command, ending_of, small  # noqa: E402
from instant_checks import AGENT_ONLY, CHECKS, Answer, NotHere, State, line, linux_sound, mac_sound, tally, tried, whole_screens, windows_dark  # noqa: E402
from instant_commands import Step, nothing  # noqa: E402
from instant_player import Player  # noqa: E402
from openskydive_bridge.commands.local import CannotDo  # noqa: E402
from openskydive_bridge.computer_sound import WindowsSound  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

SHOWS_WITHIN_S = 20.0  # a browser that starts and loads a page from the network
TOOL_WITHIN_S = 60.0  # the first swift script of a Mac is slow


def output(*words: str) -> str:
    return subprocess.run(words, capture_output=True, encoding="utf-8", errors="replace", timeout=TOOL_WITHIN_S).stdout.strip()


def windows_sound() -> tuple[int, bool]:
    muted = ctypes.c_int()
    try:
        WindowsSound()._with(15, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(muted))  # GetMute
        return WindowsSound().volume(), bool(muted.value)
    except CannotDo as error:
        raise NotHere(f"no audio device ({error})") from error


def powershell(script: str) -> str:
    return output("powershell", "-NoProfile", "-Command", f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; {script}")


def screenshots() -> int:
    """In the home folder where the person has no folder for pictures, as xdg-user-dir says."""
    files = [file for folder in (Path.home(), Path.home() / "Pictures") for file in (folder / "Screenshots").glob("Screenshot *.png")]
    pictures = [Image.open(file).convert("RGB") for file in files]
    return whole_screens([(picture.size, len(picture.getcolors(1 << 24) or ())) for picture in pictures], ImageGrab.grab(all_screens=True).size)


MAC = {
    "sound": lambda: mac_sound(output("osascript", "-e", "get volume settings")),
    "pages": lambda: output("swift", str(HERE / "window_titles.swift")),
}
WINDOWS = {
    "sound": windows_sound,
    "pages": lambda: powershell("Get-Process | Where-Object MainWindowTitle | ForEach-Object MainWindowTitle"),
    "dark": lambda: windows_dark(output("reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "/v", "AppsUseLightTheme")),
    "screenshots": screenshots,
    "locked": lambda: "LogonUI.exe" in output("tasklist", "/fi", "imagename eq LogonUI.exe"),
}
LINUX = {
    "sound": lambda: linux_sound(output("pactl", "get-sink-volume", "@DEFAULT_SINK@"), output("pactl", "get-sink-mute", "@DEFAULT_SINK@")),
    "pages": lambda: output("wmctrl", "-l"),
    "dark": lambda: "dark" in output("gsettings", "get", "org.gnome.desktop.interface", "color-scheme"),
    "screenshots": screenshots,
}
READERS = {"darwin": MAC, "win32": WINDOWS}.get(sys.platform, LINUX)


def reader(player: Player) -> Callable[[str], State]:
    readers = READERS | {"playing": player.playing, "track": player.track, "": lambda: None}
    return lambda what: readers[what]()


class Conversation:
    """One conversation with the bridge, as the app has it."""

    def __init__(self, bridge: Bridge, model: ScriptedModel, log: TextIO) -> None:
        self._bridge, self._model, self._log = bridge, model, log
        self._last: tuple[str, str] | None = None
        self.answered_at = 0.0

    def ask(self, words: str) -> Answer:
        step, asked = Step(words, nothing), len(self._model.requests)
        for sent in command(step, self._last):
            self._bridge.send(sent)
        ending, said = ending_of(self._bridge, step, self._log)
        self._last, self.answered_at = (words, said), time.monotonic()
        return Answer(ending, said, len(self._model.requests) - asked)

    def more_time(self) -> bool:
        time.sleep(0.25)
        return time.monotonic() < self.answered_at + SHOWS_WITHIN_S


def run(out: Path, extra: tuple[str, ...]) -> int:
    model = ScriptedModel([])
    os.environ.update(model.env)
    rows: list[dict[str, State]] = []
    with (out / "computer-events.jsonl").open("w", encoding="utf-8") as log, (out / "computer.jsonl").open("w", encoding="utf-8") as results:
        film, player, bridge = Film(), Player(extra), Bridge(out, "instant-computer")
        film.start()
        try:
            conversation, read = Conversation(bridge, model, log), reader(player)
            agent_only = AGENT_ONLY.get(sys.platform, frozenset())
            for number, check in enumerate(CHECKS, 1):
                rows.append(tried(check, read, conversation.ask, conversation.more_time, agent_only=check.group in agent_only))
                results.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                print(line(number, rows[-1]), flush=True)
                if check.group != "lock":  # Windows gives no picture of a locked screen
                    small(ImageGrab.grab()).save(out / f"computer-{number:02}.png")
        finally:
            bridge.close()
            model.close()
            player.close()
            film.save(out / "computer.gif")
    said, code = tally(rows)
    print(said)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-sandbox", action="store_true", help="for a Linux container, where Chrome's own sandbox cannot start")
    chosen = parser.parse_args()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    return run(out, ("--no-sandbox",) if chosen.no_sandbox else ())


if __name__ == "__main__":
    raise SystemExit(main())
