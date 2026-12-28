"""Where a window is on the screen, as each system tells it."""

import ctypes
from types import SimpleNamespace

import pytest

from openskydive_bridge import window_place, x11
from tests.test_x11 import FakeLib


class User32:
    def __init__(self, found: bool) -> None:
        self.found, self.asked = found, []
        self.GetWindowRect = lambda window, rect: self._fill(window, rect)

    def _fill(self, window: int, rect) -> int:
        self.asked.append(window)
        rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = -1900, 10, -900, 710
        return int(self.found)


class Call:
    """A C function that ctypes can be told the types of."""

    def __init__(self, does) -> None:
        self.does = does

    def __call__(self, *given):
        return self.does(*given)


@pytest.mark.parametrize("found, place", ((True, (-1900, 10, 1000, 700)), (False, None)))
def test_windows(monkeypatch, found, place):
    user32 = User32(found)
    user32.GetWindowRect = Call(user32._fill)
    monkeypatch.setattr(window_place, "_user32", lambda: user32)
    assert window_place.for_platform("win32")(77) == place and user32.asked == [77]


def test_windows_without_its_library_tells_nothing(monkeypatch):
    monkeypatch.setattr(window_place, "_user32", lambda: None)
    assert window_place.for_platform("win32") is None


class Mac:
    """CoreGraphics with a list of windows, and CoreFoundation, which counts what is let go."""

    def __init__(self, listed: int, *, rows: int = 1, bounds: int = 5, reads: bool = True) -> None:
        self.listed, self.asked, self.released = listed, [], []

        def fill(given, rect) -> bool:
            assert given == bounds
            rect._obj.x, rect._obj.y, rect._obj.w, rect._obj.h = 10.5, 20, 300, 200
            return reads

        def windows(which: int, window: int) -> int:
            self.asked.append((which, window))
            return listed

        cg = SimpleNamespace(CGWindowListCopyWindowInfo=windows, CGRectMakeWithDictionaryRepresentation=Call(fill))
        cf = SimpleNamespace(CFArrayGetCount=lambda array: rows, CFArrayGetValueAtIndex=lambda array, at: 3 + at,
                             CFDictionaryGetValue=lambda row, key: bounds if (row, key) == (3, "bounds") else 0, CFRelease=self.released.append)
        self.handles = {"cg": cg, "cf": cf, "k_bounds": "bounds"}


@pytest.mark.parametrize("mac, place", (
    (Mac(9), (10.5, 20, 300, 200)), (Mac(9, rows=0), None), (Mac(9, bounds=0), None), (Mac(9, reads=False), None), (Mac(0), None),
), ids=("there", "closed", "no bounds", "not a rectangle", "no list"))
def test_a_mac(monkeypatch, mac, place):
    monkeypatch.setattr(window_place, "_mac_cg_handles", lambda: mac.handles)
    assert window_place.for_platform("darwin")(42) == place
    assert mac.asked == [(8, 42)] and mac.released == ([9] if mac.listed else [])


def test_a_mac_without_its_library_tells_nothing(monkeypatch):
    monkeypatch.setattr(window_place, "_mac_cg_handles", lambda: None)
    assert window_place.for_platform("darwin")(42) is None


class Placed(FakeLib):
    """An X server with one window, 640 by 480, whose corner is at 30, 40."""

    geometry = translates = 1
    fails = False

    def XGetGeometry(self, display, window, root, x, y, width, height, border, depth):  # noqa: N802
        if self.fails:
            x11._count_error(None, None)
        x._obj.value = y._obj.value = 5  # inside its frame
        width._obj.value, height._obj.value = 640, 480
        return self.geometry

    def XTranslateCoordinates(self, display, window, root, left, top, x, y, child):  # noqa: N802
        assert (left, top) == (0, 0) and window != root
        x._obj.value, y._obj.value = 30, 40
        return self.translates


@pytest.mark.parametrize("change, place", (({}, (30, 40, 640, 480)), ({"geometry": 0}, None), ({"translates": 0}, None), ({"fails": True}, None)))
def test_x11(monkeypatch, change, place):
    lib = Placed()
    for name, value in change.items():
        setattr(lib, name, value)
    display = x11.Display(lib)
    monkeypatch.setattr(x11, "open_display", lambda: display)
    assert window_place.for_platform("linux")(0x500) == place
    display.close()
    assert display.place(0x500) is None


def test_without_an_x_display_nothing_tells(monkeypatch):
    monkeypatch.setattr(x11, "open_display", lambda: None)
    assert window_place.for_platform("linux") is None


def test_another_system_has_no_reader():
    assert window_place.for_platform("aix") is None
