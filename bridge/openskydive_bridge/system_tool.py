"""Asks one of the system's own command-line tools: a fixed program with a list of arguments, never a shell."""

import subprocess

from .commands.local import CannotDo

ANSWERS_WITHIN_S = 5.0


def asked(*command: str, within_s: float = ANSWERS_WITHIN_S) -> str:
    """What the tool printed. One that is missing, fails or does not answer is a ``CannotDo``."""
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=within_s, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise CannotDo(f"{command[0]}: {type(error).__name__}") from error
    return done.stdout.strip()
