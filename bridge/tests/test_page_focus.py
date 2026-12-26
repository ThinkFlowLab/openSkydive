"""How the bridge asks Windows what has the keyboard, with a made-up UI Automation behind real tables of functions."""

import ctypes
from ctypes import CFUNCTYPE, POINTER, c_int, c_long, c_void_p, cast

import pytest

from openskydive_bridge import page_focus

FAILED = -2147467259


class Thing:
    """A COM object: a pointer to a table in which the given places have functions."""

    def __init__(self, **places: object) -> None:
        self._functions = {int(name[1:]): function for name, function in places.items()}
        self._table = (c_void_p * 30)(*(cast(self._functions.get(place), c_void_p).value if place in self._functions else None for place in range(30)))
        self._start = c_void_p(ctypes.addressof(self._table))
        self.pointer = ctypes.addressof(self._start)


class Automation:
    def __init__(self, kind: int, *, no_focus: bool = False, focus_fails: int = 0, kind_fails: int = 0) -> None:
        self.calls: list[object] = []
        released = CFUNCTYPE(c_long, c_void_p)

        def focused(_: int, out: int) -> int:
            cast(out, POINTER(c_void_p))[0] = None if no_focus else self._element.pointer
            return focus_fails

        def control_type(_: int, out: int) -> int:
            cast(out, POINTER(c_int))[0] = kind
            return kind_fails

        asks = CFUNCTYPE(c_long, c_void_p, c_void_p)
        self._element = Thing(_2=released(lambda _: self.calls.append("element released") or 0), _21=asks(control_type))
        self._root = Thing(_2=released(lambda _: self.calls.append("automation released") or 0), _8=asks(focused))

    def OleDLL(self, name: str) -> "Automation":  # noqa: N802 - named as in ctypes
        assert name == "ole32"
        return self

    def CoInitializeEx(self, reserved: None, model: int) -> None:  # noqa: N802
        self.calls.append(("started", model))

    def CoUninitialize(self) -> None:  # noqa: N802
        self.calls.append("ended")

    def CLSIDFromString(self, text: ctypes.c_wchar_p, guid: object) -> None:  # noqa: N802
        self.calls.append(text.value)

    def CoCreateInstance(self, kind: object, outer: None, where: int, face: object, out: object) -> None:  # noqa: N802
        self.calls.append(("made", where))
        cast(out, POINTER(c_void_p))[0] = self._root.pointer


@pytest.fixture
def asked(monkeypatch):
    def ask(automation: Automation) -> int | None:
        monkeypatch.setattr(ctypes, "OleDLL", automation.OleDLL, raising=False)
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", CFUNCTYPE, raising=False)
        monkeypatch.setattr(page_focus.sys, "platform", "win32")
        return page_focus.desktop_focus_reader()()
    return ask


def test_the_kind_of_the_focused_control_is_read_and_everything_is_given_back(asked):
    windows = Automation(50015)
    assert asked(windows) == 50015
    assert windows.calls == [("started", 0), "{ff48dba4-60ef-4201-aa87-54103eef594e}", "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}", ("made", 1),
                             "element released", "automation released", "ended"]


@pytest.mark.parametrize("trouble", ({"no_focus": True}, {"focus_fails": FAILED}, {"kind_fails": FAILED}))
def test_what_windows_does_not_tell_is_unknown(asked, trouble):
    windows = Automation(50030, **trouble)
    assert asked(windows) is None
    assert windows.calls[-2:] == ["automation released", "ended"]


@pytest.mark.parametrize("platform", ("darwin", "linux"))
def test_only_windows_is_asked(monkeypatch, platform):
    monkeypatch.setattr(page_focus.sys, "platform", platform)
    assert page_focus.desktop_focus_reader() is None
