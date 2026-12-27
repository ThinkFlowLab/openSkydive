"""The sound of this computer's own output: through pactl on Linux."""

import os
import re
import subprocess
from functools import cached_property

from .commands.sound import Level, NoSound

ANSWERS_WITHIN_S = 2.0


def _asked(*command: str) -> str:
    try:
        # In English whatever the system's language: pactl translates "yes".
        return subprocess.run(command, capture_output=True, text=True, timeout=ANSWERS_WITHIN_S, check=True,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise NoSound(f"{command[0]}: {type(error).__name__}") from error


def _level(said: str, percent: str, muted: str) -> Level:
    """From what a tool says: ``percent`` finds the number of each side, and ``muted`` a yes or a no."""
    if not (sides := re.findall(percent, said)) or (quiet := re.search(muted, said)) is None:
        raise NoSound("the output has no volume of its own")
    return Level(max(map(int, sides)), quiet[1] in ("true", "yes"))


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
        return _level("\n".join(said), r"(\d+)%", r"Mute: (yes|no)")

    def set_percent(self, wanted: int, now: int) -> None:
        _asked("pactl", "set-sink-volume", self._sink, f"{wanted - now:+d}%")  # each side by as much: the balance stays

    def set_muted(self, muted: bool) -> None:
        _asked("pactl", "set-sink-mute", self._sink, str(int(muted)))
