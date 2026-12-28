"""Playback in one running Mac music app."""

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from . import app_switch, foreground, mac_automation as mac
from .commands.media import Wish


@dataclass(frozen=True)
class Player:
    name: str
    bundle: str
    pid: int


_APPS = {"com.apple.Music": "Music", "com.spotify.client": "Spotify"}
_COMMAND = {"play": "play", "pause": "pause", "next": "next track", "previous": "previous track"}
_EXPECT = {"play": "playing", "pause": "paused"}


def addresses_music(words: str) -> bool:
    return re.search(r"\b(?:video|audio|podcast)\b", words, re.I) is None


def player_in(listing: str) -> Player | None:
    player = None
    for _, block in app_switch._records(listing):
        bundle = foreground._value(foreground._ENTRY_ID.search(block))
        if not bundle or bundle not in _APPS:
            continue
        pid = foreground._value(foreground._PID.search(block))
        if player or not pid or not int(pid):
            return None
        player = Player(_APPS[bundle], bundle, int(pid))
    return player


def running() -> Player | None:
    result = subprocess.run(["/usr/bin/lsappinfo", "list"], check=True, capture_output=True, text=True, timeout=1)
    return player_in(result.stdout)


def send(player: Player, wish: Wish) -> subprocess.CompletedProcess[str]:
    script = f'''if application id "{player.bundle}" is not running then return "absent"
tell application id "{player.bundle}"
    {_COMMAND[wish]}
'''
    if expected := _EXPECT.get(wish):
        script += f"""    repeat 10 times
        if player state is {expected} then return "yes"
        delay 0.05
    end repeat
    return "unconfirmed"
"""
    script += 'end tell\nreturn "yes"'
    return subprocess.run(["/usr/bin/osascript", "-e", script], check=True, capture_output=True, text=True, timeout=2)


def apply(player: Player, wish: Wish, allowed: Callable[[], bool]) -> bool:
    try:
        if mac.permission(player.bundle, False) is not mac.Consent.GRANTED:
            raise mac.AccessDenied
        if not allowed() or running() != player or not allowed():
            return False
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise mac.AccessDenied from error
    return send(player, wish).stdout.strip() == "yes"
