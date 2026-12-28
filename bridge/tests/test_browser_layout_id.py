"""Read the keyboard layout on the Mac main thread."""

import ctypes
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge import instant


@pytest.mark.parametrize("system,main,source,layout", [
    ("darwin", True, 10, 11), ("darwin", True, 10, 0), ("darwin", True, 0, 0),
    ("linux", True, 10, 11), ("darwin", False, 10, 11),
])
def test_read_and_release_the_current_layout(monkeypatch: pytest.MonkeyPatch, system: str, main: bool, source: int, layout: int) -> None:
    def copy(ref: int, buf: ctypes.Array[ctypes.c_char], size: int, encoding: int) -> bool:
        assert ref == 11 and size == len(buf) and encoding == 0x08000100
        buf.value = b"com.apple.keylayout.Italian"
        return True

    api, foundation = Mock(), Mock()
    api.TISCopyCurrentKeyboardLayoutInputSource.return_value = source
    api.TISGetInputSourceProperty.return_value = layout
    foundation.CFStringGetCString.side_effect = copy
    handles = Mock(return_value={"cf": foundation})
    monkeypatch.setattr(instant, "_mac_cg_handles", handles)
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(instant, "threading", SimpleNamespace(current_thread=lambda: main, main_thread=lambda: True))
    monkeypatch.setattr(instant, "ctypes", SimpleNamespace(c_void_p=Mock(), CDLL=lambda path: api, create_string_buffer=ctypes.create_string_buffer))
    permitted = main and system == "darwin"
    assert instant._mac_layout() == ("com.apple.keylayout.Italian" if permitted and layout else "")
    assert handles.call_count == int(permitted)
    assert foundation.CFRelease.call_count == int(bool(permitted and source))
    assert api.TISGetInputSourceProperty.call_count == int(bool(permitted and source))
    assert foundation.CFStringGetCString.call_count == int(bool(permitted and layout))
