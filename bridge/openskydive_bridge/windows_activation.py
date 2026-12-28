"""One foreground request in a short-lived Windows process."""

import ctypes
import sys
from collections.abc import Callable
from ctypes import wintypes


def ask(target: int, previous: int, front: Callable[[], int | None], activate: Callable[[int], int]) -> str:
    if (front() or 0) != previous:
        return "foreground changed"
    return "accepted" if activate(target) else "denied"


def run(user: ctypes.CDLL, args: list[str]) -> None:
    target, previous = map(int, args)
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = wintypes.HWND
    user.SetForegroundWindow.argtypes = [wintypes.HWND]
    user.SetForegroundWindow.restype = wintypes.BOOL
    print(ask(target, previous, user.GetForegroundWindow, user.SetForegroundWindow))


if __name__ == "__main__":
    run(ctypes.WinDLL("user32"), sys.argv[1:])
