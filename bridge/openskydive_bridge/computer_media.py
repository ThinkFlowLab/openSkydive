"""Address the current media player on Windows or an unambiguous MPRIS player on Linux."""

import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from os import environ
from pathlib import Path

from .commands.media import Media, MediaError, Wish

TAKES_WITHIN_S = 2.0
POWERSHELL_WITHIN_S = 4.0  # its first start on a slow machine takes almost three seconds
MAX_PLAYERS = 4


def asked(*command: str) -> str:
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=2, check=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise MediaError(f"{command[0]}: {type(error).__name__}") from error
    return done.stdout.strip()


def settled(look: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + TAKES_WITHIN_S
    while not look():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.0625)
    return True


def confirmed(change: Callable[[Callable[[], bool]], bool], allowed: Callable[[], bool]) -> bool:
    """Whether the change happened. TimeoutError: it was sent, which is after the change asked for permission, and nothing confirms it."""
    sent = False

    def may_send() -> bool:
        nonlocal sent
        sent = allowed()
        return sent

    try:
        done = change(may_send)
    except (OSError, subprocess.SubprocessError, MediaError, ValueError) as error:
        if sent:
            raise TimeoutError("sent, and nothing confirms it") from error
        return False
    if sent and not done:
        raise TimeoutError("sent, and nothing confirms it")
    return done


_PLAYER = "org.mpris.MediaPlayer2"
_STATE = {"play": "Playing", "pause": "Paused"}
_METHOD = {"play": "Play", "pause": "Pause", "next": "Next", "previous": "Previous"}


def _those(states: dict[str, str], wanted: str) -> list[str]:
    return [name for name, state in states.items() if state == wanted]


class LinuxMedia:
    """dbus-send, which is part of D-Bus itself."""

    def _selected(self) -> tuple[str, str] | None:
        players = self._players()
        if len(players) > MAX_PLAYERS:
            return None
        states = {name: self._read(name, "PlaybackStatus") for name in players}
        if set(states.values()) - {"Playing", "Paused", "Stopped"}:
            return None
        playing = _those(states, "Playing")
        likely = playing or _those(states, "Paused") or list(states)
        if len(likely) != 1:
            return None
        return likely[0], states[likely[0]]

    def ask(self, wish: Wish, allowed: Callable[[], bool]) -> bool:
        selected = self._selected()
        if selected is None:
            return False
        return self._request(*selected, wish, allowed)

    def _request(self, name: str, state: str, wish: Wish, allowed: Callable[[], bool]) -> bool:
        if wish in ("next", "previous") and self._read(name, f"CanGo{_METHOD[wish]}") != "true":
            return False
        if self._selected() != (name, state) or not allowed():
            return False
        if wish == "pause" and state == "Stopped":
            return False
        if state == _STATE.get(wish):
            return True
        self._send(name, "/org/mpris/MediaPlayer2", f"{_PLAYER}.Player.{_METHOD[wish]}")
        return wish not in _STATE or settled(lambda: self._read(name, "PlaybackStatus") == _STATE[wish])

    def _players(self) -> list[str]:
        listed = self._send("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames")
        return re.findall(rf"(?<!\S){re.escape(_PLAYER)}\.[\w.-]+(?=\s|$)", listed)

    def _read(self, name: str, what: str) -> str:
        said = self._send(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get", f"string:{_PLAYER}.Player", f"string:{what}")
        return said.split()[-1] if said else ""

    @staticmethod
    def _send(name: str, path: str, *words: str) -> str:
        return asked("dbus-send", "--session", "--print-reply=literal", "--reply-timeout=2000", f"--dest={name}", path, *words)


WAIT_ANSWER = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Wait-Answer($operation, $type, $limit = 3000) {
  $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
  if (-not $task.Wait($limit)) { throw 'no answer' }
  $task.Result
}
"""
_ASK_WINDOWS = WAIT_ANSWER + r"""
$managers = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$player = (Wait-Answer ($managers::RequestAsync()) $managers).GetCurrentSession()
if ($null -eq $player) { 'none'; exit }
if ($wanted -and [string]$player.GetPlaybackInfo().PlaybackStatus -eq $wanted) { 'yes'; exit }
[Console]::WriteLine('ready')
if ([Console]::ReadLine() -ne 'send') { exit }
if (-not (Wait-Answer ($player.$method()) ([bool]))) { 'no'; exit }
$tries = 0
while ($wanted -and [string]$player.GetPlaybackInfo().PlaybackStatus -ne $wanted) {
  if (++$tries -gt 40) { 'no'; exit }
  Start-Sleep -Milliseconds 50
}
'yes'
"""
_WINDOWS_METHOD = {"play": "TryPlayAsync", "pause": "TryPauseAsync", "next": "TrySkipNextAsync", "previous": "TrySkipPreviousAsync"}


def windows_reply(command: list[str], allowed: Callable[[], bool]) -> bool:
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as task:
            deadline = threading.Timer(12, task.kill)
            deadline.start()
            try:
                assert task.stdout is not None
                status = task.stdout.readline().strip()
                if status == "ready":
                    reply, _ = task.communicate("send\n" if allowed() else "stop\n")
                    status = reply.strip()
                return task.wait() == 0 and status == "yes"
            finally:
                deadline.cancel()
    except OSError as error:
        raise MediaError("Windows media session unavailable") from error


def powershell(script: str) -> list[str]:
    program = Path(environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return [str(program), "-NoProfile", "-NonInteractive", "-Command", script]


def windows_says(script: str) -> str:
    try:
        return subprocess.run(powershell(script), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=POWERSHELL_WITHIN_S,
                              check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise MediaError(f"powershell: {type(error).__name__}") from error


class WindowsMedia:
    def ask(self, wish: Wish, allowed: Callable[[], bool]) -> bool:
        script = f"$method = '{_WINDOWS_METHOD[wish]}'; $wanted = '{_STATE.get(wish, '')}'\n{_ASK_WINDOWS}"
        return allowed() and windows_reply(powershell(script), allowed)


def computer_media(platform: str) -> Media | None:
    match platform:
        case "win32":
            return WindowsMedia()
        case "linux" if shutil.which("dbus-send"):
            return LinuxMedia()
        case _:
            return None
