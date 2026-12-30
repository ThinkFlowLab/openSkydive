"""Where a test page's browser window goes, so that all of it is on the screen.

Chrome keeps a window that is larger than the screen in some starts and shrinks it in others, and a button
past the edge is out of reach until the page is zoomed or moved: GitHub's Mac has 1024 x 768 points.
"""

import json
import subprocess
import sys
from dataclasses import dataclass
from functools import cache

MAC_SCREEN = """ObjC.import("AppKit"); const s = $.NSScreen.screens.objectAtIndex(0), f = s.frame, v = s.visibleFrame;
JSON.stringify([v.origin.x, f.size.height - v.origin.y - v.size.height, v.size.width, v.size.height])"""
WINDOWS_SCREEN = """Add-Type -AssemblyName System.Windows.Forms; $a = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea;
ConvertTo-Json -Compress @($a.X, $a.Y, $a.Width, $a.Height)"""


@dataclass(frozen=True)
class Area:
    """In the browser's own units, from the top left of the main screen."""

    x: int
    y: int
    width: int
    height: int


def fitted(wanted: Area, screen: Area) -> Area:
    """The wanted window moved, and only then made smaller, until all of it is on the screen."""
    width, height = min(wanted.width, screen.width), min(wanted.height, screen.height)
    return Area(max(screen.x, min(wanted.x, screen.x + screen.width - width)),
                max(screen.y, min(wanted.y, screen.y + screen.height - height)), width, height)


@cache
def usable_screen() -> Area | None:
    """The main screen without the menu bar, Dock and taskbar.
    ponytail: None on Linux, whose checks run on a 1920 x 1080 screen; read _NET_WORKAREA if one gets a smaller screen."""
    match sys.platform:
        case "darwin":
            command = ["osascript", "-l", "JavaScript", "-e", MAC_SCREEN]
        case "win32":
            command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SCREEN]
        case _:
            return None
    answer = subprocess.run(command, capture_output=True, check=True, timeout=30).stdout
    return Area(*(round(number) for number in json.loads(answer)))


def window_flags(wanted: Area) -> list[str]:
    """Chrome's and Edge's flags for a window at this place, or as near to it as the screen allows."""
    screen = usable_screen()
    place = wanted if screen is None else fitted(wanted, screen)
    return [f"--window-position={place.x},{place.y}", f"--window-size={place.width},{place.height}"]
