"""The voice of this computer, and the text that is selected in the window in front, read without the clipboard."""

import asyncio
import json
import re
import shutil
from collections.abc import Awaitable, Callable

from . import foreground
from .aimed_agent import _READ_FROM
from .commands import ALL
from .computer_media import asked
from .edit_selection import selected_in_edit
from .element_check import LOOK_TITLE
from .element_labels import result_text
from .instant import Target, look_code
from .page_focus import selected_text
from .plan_steps import TooMuch, _innermost_focus, tree_words
from .read_aloud import Speech, Voice
from .real_desktop import UnloggedDesktop
from .undo_log import may_be_secret
from .x11_selection import selected_in

FRONT_WITHIN_S = 2.0
_CHINESE = re.compile(r"[\u3400-\u9fff]")
_MAC_VOICE = re.compile(r"(?m)^(.+?) +zh_CN +#")
_HELD = re.compile(r"(?:^|, |\) )Selected text: (?:(\"(?:[^\"\\]|\\.)*\")|([^,\n]*))")
# The text comes on the standard input, so that no list of running programs shows it.
_WINDOWS = """Add-Type -AssemblyName System.Speech
[Console]::InputEncoding = [Text.Encoding]::UTF8
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
{pick}$voice.Speak([Console]::In.ReadToEnd())"""
_WINDOWS_CHINESE = """$chinese = $voice.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
if ($chinese) {$voice.SelectVoice($chinese.VoiceInfo.Name)}
"""


def _mac_command(text: str) -> list[str]:
    named = []
    if _CHINESE.search(text):
        named = ["-v", found[1]] if (found := _MAC_VOICE.search(asked("/usr/bin/say", "-v", "?"))) else []
    return ["/usr/bin/say", *named, "-f", "-"]


def _windows_command(text: str) -> list[str]:
    script = _WINDOWS.replace("{pick}", _WINDOWS_CHINESE if _CHINESE.search(text) else "")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]


def _linux_command(text: str) -> list[str]:
    asked("spd-say", "--list-output-modules")  # starts the speech service: a reader killed while it starts the service leaves it broken
    return ["spd-say", "--wait", "--pipe-mode", *(("--language", "zh") if _CHINESE.search(text) else ())]


def on_the_element(seen: str) -> str | None:
    """The selected text of the element that has the keyboard, as the driver shows it on a Mac. None: it does not say."""
    try:
        at, words = _innermost_focus(seen), tree_words(seen)
    except TooMuch:
        return None
    if at is None or may_be_secret([words[at]]):
        return None
    if held := _HELD.search(words[at]):
        return json.loads(held[1]) if held[1] else held[2]
    return "" if re.search(rf"(?m)^Selection \[{at}\]: \[(\d+),\1\) ", seen) else None


async def _mac_selection(target: Target) -> str | None:
    desktop = UnloggedDesktop()
    try:
        async with desktop.turn():
            result = await desktop.call(LOOK_TITLE, look_code(ALL["copy"], target, "darwin"))
    finally:
        await desktop.close()
    seen = result_text(result)
    return on_the_element(seen) if result.get("isError") is not True and _READ_FROM.search(seen) else None


async def _windows_selection(target: Target) -> str | None:
    """Once the bar gave the keyboard back to the window."""
    async with asyncio.timeout(FRONT_WITHIN_S):
        while (front := await asyncio.to_thread(foreground.shortcut_window)) is None or not front[1].endswith(f":{target.window}"):
            await asyncio.sleep(0.05)
    return await asyncio.to_thread(_selected_on_windows)


def _selected_on_windows() -> str | None:
    found = selected_text()
    return selected_in_edit(foreground._user32()) if found is None else found


async def _linux_selection(target: Target) -> str | None:
    return await asyncio.to_thread(selected_in, int(target.window))


def speech_for(platform: str) -> Speech | None:
    match platform:
        case "darwin":
            return Speech(_mac_selection, Voice(_mac_command, (), False))
        case "win32":
            return Speech(_windows_selection, Voice(_windows_command, (), False))
        case "linux" if shutil.which("spd-say"):
            return Speech(_linux_selection, Voice(_linux_command, ("spd-say", "--stop"), True))
    return None
