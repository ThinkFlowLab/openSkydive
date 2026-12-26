"""What plays on this computer: Linux through MPRIS on the session bus, Windows through its media controls.

macOS has no public way that works without a new permission, so it has none here."""

import re
import shutil
import time
from pathlib import Path
from os import environ

from .commands.local import Media, Wish
from .system_tool import asked

TAKES_WITHIN_S = 2.0  # a player says that it plays a moment after it was told to

_PLAYER = "org.mpris.MediaPlayer2"
_STATE = {"play": "Playing", "pause": "Paused"}
_METHOD = {"play": "Play", "pause": "Pause", "next": "Next", "previous": "Previous"}


def _those(states: dict[str, str], wanted: str) -> list[str]:
    return [name for name, state in states.items() if state == wanted]


class LinuxMedia:
    """dbus-send, which is part of D-Bus itself."""

    def ask(self, wish: Wish) -> bool:
        states = {name: self._read(name, "PlaybackStatus") for name in self._players()}
        playing = _those(states, "Playing")
        likely = playing or _those(states, "Paused") or list(states)
        if not likely:
            return False
        match wish:
            case "pause":
                return all([self._told(name, wish) for name in playing])
            case "play":
                return bool(playing) or self._told(likely[0], wish)
            case "next" | "previous":
                return self._skipped(likely[0], wish)

    def _skipped(self, name: str, wish: Wish) -> bool:
        if self._read(name, f"CanGo{_METHOD[wish]}") != "true":
            return False
        self._send(name, "/org/mpris/MediaPlayer2", f"{_PLAYER}.Player.{_METHOD[wish]}")
        return True

    def _told(self, name: str, wish: Wish) -> bool:
        self._send(name, "/org/mpris/MediaPlayer2", f"{_PLAYER}.Player.{_METHOD[wish]}")
        deadline = time.monotonic() + TAKES_WITHIN_S
        while (state := self._read(name, "PlaybackStatus")) != _STATE[wish] and time.monotonic() < deadline:
            time.sleep(0.05)
        return state == _STATE[wish]

    def _players(self) -> list[str]:
        listed = self._send("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames")
        return re.findall(rf"{re.escape(_PLAYER)}\.[\w.-]+", listed)

    def _read(self, name: str, what: str) -> str:
        said = self._send(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get", f"string:{_PLAYER}.Player", f"string:{what}")
        return said.split()[-1] if said else ""

    @staticmethod
    def _send(name: str, path: str, *words: str) -> str:
        return asked("dbus-send", "--session", "--print-reply=literal", "--reply-timeout=2000", f"--dest={name}", path, *words)


# The player Windows shows in its own media controls. It is asked for a state and not sent the play/pause key, which would start one that is paused.
_ASK_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$managers = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Wait-Answer($operation, $type) {
  $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
  if (-not $task.Wait(3000)) { throw 'no answer' }
  $task.Result
}
$player = (Wait-Answer ($managers::RequestAsync()) $managers).GetCurrentSession()
if ($null -eq $player) { 'none'; exit }
if ($wanted -and [string]$player.GetPlaybackInfo().PlaybackStatus -eq $wanted) { 'yes'; exit }
if (-not (Wait-Answer ($player.$method()) ([bool]))) { 'no'; exit }
$tries = 0
while ($wanted -and [string]$player.GetPlaybackInfo().PlaybackStatus -ne $wanted) {
  if (++$tries -gt 40) { 'no'; exit }
  Start-Sleep -Milliseconds 50
}
'yes'
"""
_WINDOWS_METHOD = {"play": "TryPlayAsync", "pause": "TryPauseAsync", "next": "TrySkipNextAsync", "previous": "TrySkipPreviousAsync"}


class WindowsMedia:
    def ask(self, wish: Wish) -> bool:
        powershell = Path(environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        script = f"$method = '{_WINDOWS_METHOD[wish]}'; $wanted = '{_STATE.get(wish, '')}'\n{_ASK_WINDOWS}"
        return asked(str(powershell), "-NoProfile", "-NonInteractive", "-Command", script, within_s=15.0) == "yes"


def computer_media(platform: str) -> Media | None:
    match platform:
        case "darwin":
            return None
        case "win32":
            return WindowsMedia()
        case _:
            return LinuxMedia() if shutil.which("dbus-send") else None
