"""Move the video of one browser window through the system's media session, which tells its position before and after."""

import base64
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Protocol

from pydantic import BaseModel, ConfigDict, TypeAdapter

from .commands.media import MediaError
from .commands.video import Seek, moved
from .computer_media import MAX_PLAYERS, WAIT_ANSWER, LinuxMedia, asked, powershell, settled
from .instant import Target

LONGEST_S = 24 * 3600  # a live stream says that it is longer
NEAR_S = 2.0
_BEFORE_TITLE = r"(?:\(\d+\+?\)|[^\w\s])?\s*"  # a count of messages or a sign, as in "(2) " and "▶ "
_AFTER_TITLE = r"(?=$|\s+[-–—:]\s|\s*[_|｜·•])"
ENDS_WITHIN_S = 12.0
Allowed = Callable[[], bool]


class Playing(BaseModel):
    """What a browser tells the system about the video or sound of one of its tabs."""

    model_config = ConfigDict(frozen=True)
    source: str
    title: str
    track: str
    status: str
    seekable: bool
    position: float
    end: float
    rate: float
    at: float  # when this was so, in seconds

    @property
    def usable(self) -> bool:
        return self.seekable and self.status in ("Playing", "Paused") and 0 < self.end <= LONGEST_S

    def is_at(self, place: float, before: "Playing") -> bool:
        if not self.usable or (self.source, self.title, self.track) != (before.source, before.title, before.track):
            return False
        played = (self.at - before.at) * before.rate if "Playing" in (before.status, self.status) else 0.0
        return moved(before.position, self.position, place, played, NEAR_S)


class Player(Protocol):
    def seek(self, target: Target, wish: Seek, allowed: Allowed) -> float | None:
        """Where the window's video is after the move. None: nothing was sent. A MediaError after sending: it was not seen to follow."""


def _plain(title: str) -> str:
    return " ".join(title.casefold().split())


def _in_front(target: Target, media: list[Playing]) -> Playing | None:
    """The one that the window shows. A tab behind it can be the one that plays: the window's title begins with that of its own."""
    window = _plain(target.title or "")
    shown = [one for one in media if (title := _plain(one.title)) and re.match(_BEFORE_TITLE + re.escape(title) + _AFTER_TITLE, window)]
    return shown[0] if len(shown) == 1 and shown[0].usable else None


class LinuxVideo:
    def seek(self, target: Target, wish: Seek, allowed: Allowed) -> float | None:
        before = _in_front(target, self._media_of(target.x11_pid))
        if before is None or (place := wish.place(before.position, before.end)) is None or not allowed():
            return None
        self._send(before.source, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player.SetPosition",
                   f"objpath:{before.track}", f"int64:{round(place * 1_000_000)}")
        if not settled(lambda: self._playing(before.source).is_at(place, before)):
            raise MediaError("the video did not move")
        return self._playing(before.source).position

    def _media_of(self, pid: int | None) -> list[Playing]:
        names = LinuxMedia()._players()
        return [self._playing(name) for name in names if self._process(name) == pid] if len(names) <= MAX_PLAYERS else []

    def _process(self, name: str) -> int:
        said = self._send("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.GetConnectionUnixProcessID", f"string:{name}")
        return int(said.split()[-1])

    def _playing(self, name: str) -> Playing:
        said = self._send(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.GetAll", "string:org.mpris.MediaPlayer2.Player")

        def value(key: str, kind: str) -> str:
            found = re.search(rf'(?m)string "{key}"\s+variant\s+{kind} (.*)$', said)
            return found[1].strip() if found else ""

        position = value("Position", "int64")
        return Playing(source=name, title=value("xesam:title", "string")[1:-1], track=value("mpris:trackid", "object path")[1:-1],
                       status=value("PlaybackStatus", "string")[1:-1], seekable=bool(position) and value("CanSeek", "boolean") == "true",
                       rate=float(value("Rate", "double") or "1"), at=time.monotonic(), position=int(position or "0") / 1_000_000, end=int(value("mpris:length", "int64") or "0") / 1_000_000)

    @staticmethod
    def _send(name: str, path: str, *words: str) -> str:
        return asked("dbus-send", "--session", "--print-reply", "--reply-timeout=2000", f"--dest={name}", path, *words)


_WINDOWS = WAIT_ANSWER + r"""
$managers = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$properties = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
$sessions = @((Wait-Answer ($managers::RequestAsync()) $managers).GetSessions())
function Say-Media {
  $media = @($sessions | ForEach-Object {
    $line = $_.GetTimelineProperties()
    $info = $_.GetPlaybackInfo()
    $now = [DateTimeOffset]::Now
    $rate = if ($null -eq $info.PlaybackRate) { 1 } else { $info.PlaybackRate }
    $since = if ([string]$info.PlaybackStatus -eq 'Playing') { ($now - $line.LastUpdatedTime).TotalSeconds * $rate } else { 0 }
    @{ source = $_.SourceAppUserModelId; title = [string](Wait-Answer ($_.TryGetMediaPropertiesAsync()) $properties).Title; track = ''
       status = [string]$info.PlaybackStatus; seekable = $info.Controls.IsPlaybackPositionEnabled
       position = $line.Position.TotalSeconds + $since; end = $line.EndTime.TotalSeconds
       rate = $rate; at = $now.ToUnixTimeMilliseconds() / 1000 }
  })
  [Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $media -Compress))))
}
Say-Media
$number, $ticks = [Console]::ReadLine() -split ' '
if (-not $ticks) { exit }
if (-not (Wait-Answer ($sessions[[int]$number].TryChangePlaybackPositionAsync([long]$ticks)) ([bool]))) { exit }
foreach ($look in 1..12) { Start-Sleep -Milliseconds 150; Say-Media }
"""
_MEDIA = TypeAdapter(list[Playing])


def _heard(line: str) -> list[Playing]:
    if not line.strip():
        raise MediaError("Windows told nothing of its media")
    return _MEDIA.validate_json(base64.b64decode(line))


def _belongs(media: Playing, target: Target) -> bool:
    """A browser gives its media an app ID such as Chrome, MSEdge or Chrome.UserData.2."""
    return re.split(r"[._!]", media.source)[0].casefold() == (target.program or "").casefold()


class WindowsVideo:
    def __init__(self, command: list[str]) -> None:
        self._command = command

    def seek(self, target: Target, wish: Seek, allowed: Allowed) -> float | None:
        try:
            with subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  encoding="ascii", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as task:
                deadline = threading.Timer(ENDS_WITHIN_S, task.kill)
                deadline.start()
                try:
                    return self._moved(task, target, wish, allowed)
                finally:
                    deadline.cancel()
                    task.kill()
        except (OSError, ValueError) as error:  # a ValueError: its answer was cut or has another shape
            raise MediaError("Windows media session unavailable") from error

    @staticmethod
    def _moved(task: subprocess.Popen[str], target: Target, wish: Seek, allowed: Allowed) -> float | None:
        assert task.stdin is not None
        assert task.stdout is not None
        media = _heard(task.stdout.readline())
        before = _in_front(target, [one for one in media if _belongs(one, target)])
        if before is None or (place := wish.place(before.position, before.end)) is None or not allowed():
            return None
        task.stdin.write(f"{media.index(before)} {round(place * 10_000_000)}\n")
        task.stdin.flush()
        for line in task.stdout:
            for now in _heard(line):
                if now.is_at(place, before):
                    return now.position
        raise MediaError("the video did not move")


def computer_video(platform: str) -> Player | None:
    match platform:
        case "win32":
            return WindowsVideo(powershell(_WINDOWS))
        case "linux" if shutil.which("dbus-send"):
            return LinuxVideo()
        case _:
            return None
