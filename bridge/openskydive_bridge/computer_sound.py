"""Select an output adapter and read Linux sound settings through pactl."""

import os
import re
import subprocess
from collections.abc import Callable
from functools import cached_property

from .commands.sound import Level, NoSound, Sound
from .native_output import MacSound, WindowsSound

ANSWERS_WITHIN_S = 2.0


def _asked(*command: str) -> str:
    try:
        # In English whatever the system's language: pactl translates "yes".
        return subprocess.run(command, capture_output=True, text=True, timeout=ANSWERS_WITHIN_S, check=True,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise NoSound(f"{command[0]}: {type(error).__name__}") from error


class LinuxSound:
    """PulseAudio's own tool, which PipeWire answers too."""

    @cached_property
    def _sink(self) -> str:
        name = _asked("pactl", "get-default-sink").strip()
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
            raise NoSound("unknown output")
        return name

    def level(self) -> Level:
        said = [_asked("pactl", question, self._sink) for question in ("get-sink-volume", "get-sink-mute")]
        sides = re.findall(r"(\d+)%", said[0])
        quiet = re.search(r"Mute: (yes|no)", said[1])
        if not sides or quiet is None:
            raise NoSound("the output has no volume of its own")
        return Level(max(map(int, sides)), quiet[1] == "yes")

    def set_percent(self, wanted: int, now: int) -> None:
        _asked("pactl", "set-sink-volume", self._sink, f"{wanted - now:+d}%")  # each side by as much: the balance stays

    def set_muted(self, muted: bool) -> None:
        _asked("pactl", "set-sink-mute", self._sink, str(int(muted)))


def output_for(platform: str) -> Callable[[], Sound] | None:
    return {"linux": LinuxSound, "win32": WindowsSound, "darwin": MacSound}.get(platform)
