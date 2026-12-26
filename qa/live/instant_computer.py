"""Do the instant commands that need no window work on this computer? No model, no key.

  bridge/.venv/bin/python qa/live/instant_computer.py --out DIR

It starts the bridge as the app does, sends sentences one after another and reads from the system itself what each changed:
the volume, the pages in the browser, a player, dark mode, the saved screenshot, the battery and the lock. A stand-in for the
model counts what reaches it. It changes this computer and locks it at the end: run it on one that nobody uses. ``DIR`` gets
``computer.jsonl``, a picture of the screen after each command and a film. A command is ``pass``, ``fail``, ``agent`` (this
system has no way for it, and the agent got the request) or ``not tried`` with the reason.
"""

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from PIL import Image, ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_browser import TASK, Film, command, ending_of, small  # noqa: E402
from instant_commands import Step, nothing  # noqa: E402
from instant_player import Player  # noqa: E402
from openskydive_bridge.commands.local import CannotDo  # noqa: E402
from openskydive_bridge.computer_sound import WindowsSound  # noqa: E402
from openskydive_bridge.foreground import desktop_foreground  # noqa: E402
from openskydive_bridge.instant import desktop_target_reader  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

SHOWS_WITHIN_S = 20.0  # a browser that starts and loads a page from the network
AGENT_ONLY = {"darwin": frozenset({"media", "dark", "screenshot", "lock"}), "win32": frozenset(), "linux": frozenset({"lock"})}
State = str | int | bool | tuple[int, bool] | None


class NotHere(Exception):
    """What a command works on is missing on this computer; the text says what."""


@dataclass(frozen=True)
class Check:
    group: str
    words: str
    read: Callable[[], State]  # the state it changes, from the system and not from the bridge
    right: Callable[[State, State, str], bool]  # by the state before, the state after and what the bar says


def output(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20).stdout.strip()


def sound() -> tuple[int, bool]:
    """(percent, muted)"""
    match sys.platform:
        case "darwin":
            said = output("osascript", "-e", "get volume settings")
            level, muted = re.search(r"output volume:(\d+)", said), "output muted:true" in said
        case "win32":
            muted_now = ctypes.c_int()
            try:
                WindowsSound()._with(15, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(muted_now))  # GetMute
                return WindowsSound().volume(), bool(muted_now.value)
            except CannotDo as error:
                raise NotHere(f"no audio device ({error})") from error
        case _:
            level = re.search(r"(\d+)%", output("pactl", "get-sink-volume", "@DEFAULT_SINK@"))
            muted = output("pactl", "get-sink-mute", "@DEFAULT_SINK@").endswith("yes")
    if level is None:
        raise NotHere("no audio device")
    return int(level[1]), muted


def pages() -> str:
    """The titles of the windows, on macOS of the one in front."""
    match sys.platform:
        case "darwin":
            read = desktop_target_reader(foreground=desktop_foreground())
            front = read() if read else None
            return f"{front.app}: {front.title}" if front else ""
        case "win32":
            return output("powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Process | Where-Object MainWindowTitle | ForEach-Object MainWindowTitle")
        case _:
            return output("wmctrl", "-l")


def dark() -> bool:
    if sys.platform == "win32":
        return output("reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "/v", "AppsUseLightTheme").endswith("0x0")
    return "dark" in output("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")


def screenshots() -> int:
    """How many saved pictures show a whole screen with something on it."""
    size = ImageGrab.grab(all_screens=True).size
    # In the home folder where the person has no folder for pictures, as xdg-user-dir says.
    pictures = map(Image.open, [file for folder in (Path.home(), Path.home() / "Pictures") for file in (folder / "Screenshots").glob("Screenshot *.png")])
    return sum(picture.size == size and len(picture.convert("RGB").getcolors(1 << 24) or ()) > 1 for picture in pictures)


def battery() -> int | None:
    match sys.platform:
        case "darwin":
            found = re.search(r"InternalBattery.*?(\d+)%", output("pmset", "-g", "batt"))
        case "win32":
            found = re.search(r"(\d+)", output("powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Battery).EstimatedChargeRemaining"))
        case _:
            found = re.search(r"(\d+)", output("sh", "-c", "cat /sys/class/power_supply/BAT*/capacity 2>/dev/null"))
    return int(found[1]) if found else None


def locked() -> bool:
    return sys.platform == "win32" and "LogonUI.exe" in output("tasklist", "/fi", "imagename eq LogonUI.exe")


def becomes(wanted: State) -> Callable[[State, State, str], bool]:
    return lambda before, after, said: after == wanted


def shows(title: str) -> Callable[[State, State, str], bool]:
    return lambda before, after, said: isinstance(after, str) and title in after


def more_by(change: int) -> Callable[[State, State, str], bool]:
    return lambda before, after, said: isinstance(before, int) and after == before + change


def sounds(level: int, muted: bool) -> Callable[[State, State, str], bool]:
    return lambda before, after, said: isinstance(after, tuple) and abs(after[0] - level) <= 2 and after[1] == muted


def told(before: State, after: State, said: str) -> bool:
    return said == ("This computer has no battery." if after is None else f"The battery is at {after}%.")


def checks(player: Player) -> tuple[Check, ...]:
    return (
        Check("sound", "volume 40", sound, sounds(40, False)),
        Check("sound", "louder", sound, sounds(50, False)),
        Check("sound", "小声一点", sound, sounds(40, False)),
        Check("sound", "mute", sound, sounds(40, True)),
        Check("sound", "取消静音", sound, sounds(40, False)),
        Check("answer", "what is 12 times 7?", lambda: None, lambda before, after, said: said == "84."),
        Check("battery", "how much battery is left?", battery, told),
        Check("media", "pause the music", player.playing, becomes(False)),
        Check("media", "stop the music", player.playing, becomes(False)),  # it is paused: this must not start it
        Check("media", "播放音乐", player.playing, becomes(True)),
        Check("media", "next song", player.track, more_by(1)),
        Check("media", "上一首", player.track, more_by(-1)),
        Check("dark", "turn on dark mode", dark, becomes(True)),
        Check("dark", "dark mode off", dark, becomes(False)),
        Check("web", "open example.com", pages, shows("Example Domain")),
        Check("web", "search Wikipedia for salt & pepper", pages, shows("salt & pepper")),
        Check("web", "打开 GitHub", pages, shows("GitHub")),
        Check("screenshot", "take a screenshot", screenshots, more_by(1)),
        Check("lock", "lock the screen", locked, becomes(True)),
    )


def verdict(check: Check, before: State, after: State, said: str, ending: str, model_calls: int, agent_only: bool) -> tuple[str, str]:
    """(the result, why)"""
    if agent_only:
        return ("agent", "this system has no way for it") if model_calls else ("fail", "neither done nor given to the agent")
    if model_calls:
        return "fail", "the agent was asked"
    if ending != "done":
        return "fail", f"it ended with {ending}"
    return ("pass", "") if check.right(before, after, said) else ("fail", f"it was {before!r} and is {after!r}")


def tried(check: Check, bridge: Bridge, model: ScriptedModel, last: tuple[str, str] | None, log) -> dict[str, State | float]:
    """Sends the words as the app does, and looks until the system shows the change or had its time."""
    agent_only = check.group in AGENT_ONLY[sys.platform]
    try:
        before = None if agent_only else check.read()
    except NotHere as missing:
        return {"group": check.group, "words": check.words, "result": "not tried", "why": str(missing)}
    step, asked, began = Step(check.words, nothing), len(model.requests), time.monotonic()
    for line in command(step, last):
        bridge.send(line)
    ending, said = ending_of(bridge, step, log)
    took, deadline = time.monotonic() - began, time.monotonic() + SHOWS_WITHIN_S
    while True:
        after = None if agent_only else check.read()
        result, why = verdict(check, before, after, said, ending, len(model.requests) - asked, agent_only)
        if result != "fail" or ending != "done" or time.monotonic() > deadline:
            return {"group": check.group, "words": check.words, "result": result, "why": why, "said": said, "before": before, "after": after,
                    "seconds": round(took, 2), "model_calls": len(model.requests) - asked}
        time.sleep(0.25)


def run(out: Path, extra: tuple[str, ...]) -> int:
    model = ScriptedModel([])
    os.environ.update(model.env)
    results: list[str] = []
    with (out / "computer-events.jsonl").open("w", encoding="utf-8") as log, (out / "computer.jsonl").open("w", encoding="utf-8") as rows:
        film, player, bridge = Film(), Player(extra), Bridge(out, "instant-computer")
        film.start()
        try:
            last = None
            for number, check in enumerate(checks(player), 1):
                row = tried(check, bridge, model, last, log)
                results.append(str(row["result"]))
                rows.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{row['result']:9} {number:2} {check.words!r}: {row.get('said', '')} {row['why']}", flush=True)
                if check.group != "lock":
                    small(ImageGrab.grab()).save(out / f"computer-{number:02}.png")
                if "said" in row:
                    last = (check.words, str(row["said"]))
        finally:
            bridge.close()
            model.close()
            player.close()
            film.save(out / "computer.gif")
    print(", ".join(f"{results.count(result)} {result}" for result in ("pass", "fail", "agent", "not tried")))
    return 1 if "fail" in results else 0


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
