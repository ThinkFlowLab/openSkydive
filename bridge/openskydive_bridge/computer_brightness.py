"""Read and set the brightness of the one built-in screen, through logind on Linux and WMI on Windows."""

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .app_switch import Switch
from .commands.brightness import Wish, target
from .computer_media import MediaError, asked, powershell, settled, windows_reply

_BACKLIGHTS = Path("/sys/class/backlight")
WINDOWS_ANSWERS_WITHIN_S = 4.0  # PowerShell takes a second to start


@dataclass(frozen=True)
class Dimming:
    percent: int
    change: Switch


Dimmer = Callable[[Wish], Dimming | None]


def _raw(light: Path, name: str) -> int:
    return int((light / name).read_text(encoding="ascii"))


def _set_backlight(light: Path, raw: int, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    asked("busctl", "call", "--system", "org.freedesktop.login1", "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session",
          "SetBrightness", "ssu", "backlight", light.name, str(raw))
    return settled(lambda: _raw(light, "brightness") == raw)


def _linux(wish: Wish) -> Dimming | None:
    try:
        light, = _BACKLIGHTS.iterdir()
        most, now = _raw(light, "max_brightness"), _raw(light, "brightness")
    except (OSError, ValueError):
        return None
    if most < 1:
        return None
    percent = target(wish, round(100 * now / most), {round(100 * raw / most) for raw in range(most + 1)})
    return Dimming(percent, partial(_reported, partial(_set_backlight, light, round(percent * most / 100))))


def _reported(change: Switch, allowed: Callable[[], bool]) -> bool:
    try:
        return change(allowed)
    except MediaError as error:
        raise OSError("the screen did not answer") from error


_SCREEN = r"""
$ErrorActionPreference = 'Stop'
function Read-Screens { @(Get-WmiObject -Namespace root\wmi -Class WmiMonitorBrightness | Where-Object { $_.Active }) }
$screens = Read-Screens
if ($screens.Count -ne 1) { exit }
$screen = $screens[0]
"""
_READ = _SCREEN + r"""'{0}:{1}' -f $screen.CurrentBrightness, (@($screen.Level | Select-Object -First $screen.Levels) -join ',')"""
_SET = _SCREEN + r"""
$methods = Get-WmiObject -Namespace root\wmi -Class WmiMonitorBrightnessMethods | Where-Object { $_.InstanceName -eq $screen.InstanceName }
[Console]::WriteLine('ready')
if ([Console]::ReadLine() -ne 'send') { exit }
$null = $methods.WmiSetBrightness(1, $wanted)
$tries = 0
while (@(Read-Screens)[0].CurrentBrightness -ne $wanted) {
  if (++$tries -gt 30) { 'no'; exit }
  Start-Sleep -Milliseconds 50
}
'yes'
"""


def _windows(wish: Wish) -> Dimming | None:
    try:
        said = subprocess.run(powershell(_READ), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WINDOWS_ANSWERS_WITHIN_S,
                              check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        now, levels = said.split(":")
        percent = target(wish, int(now), map(int, levels.split(",")))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    command = powershell(f"$wanted = {percent}\n{_SET}")
    return Dimming(percent, partial(_reported, partial(windows_reply, command)))


def for_platform(platform: str) -> Dimmer | None:
    if platform == "win32":
        return _windows
    return _linux if platform == "linux" and shutil.which("busctl") else None
