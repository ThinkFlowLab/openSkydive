from types import SimpleNamespace

import pytest

from openskydive_bridge import instant
from openskydive_bridge.scope import EveryApp


class WindowServer:
    def __init__(self, windows: list[dict[str, object]]) -> None:
        self.windows = windows
        self.released = False

    def handles(self) -> dict[str, object]:
        names = "owner name pid num layer alpha width height bounds".split()
        return dict(cg=self, cf=self, **{f"k_{name}": name for name in names})

    def CGWindowListCopyWindowInfo(self, options: int, relative: int) -> list:
        return self.windows

    def CFArrayGetCount(self, windows: list) -> int:
        return len(windows)

    def CFArrayGetValueAtIndex(self, windows: list, index: int) -> dict:
        return windows[index]

    def CFDictionaryGetValue(self, entry: dict, name: str) -> object:
        return SimpleNamespace(value=entry[name]) if name in entry and name != "bounds" else entry.get(name)

    def CFNumberGetValue(self, value, kind, output) -> bool:
        output._obj.value = value.value
        return True

    def CFStringGetCString(self, value, output, size, encoding) -> bool:
        output.value = value.value.encode()
        return True

    def CFRelease(self, windows: list) -> None:
        self.released = True


def test_window_order_from_native_rows(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    base = dict(owner="Google Chrome", pid=9, layer=0, alpha=1, bounds=dict(width=200, height=140))
    server = WindowServer([
        dict(base, num=0), dict(base, num=-5), dict(base, num=15, bounds=dict(width=251)),
        dict(base, num=16, bounds=dict(height=251)), dict(base, num=17, alpha=0), dict(base, num=2, bounds=dict(width=1, height=500)),
        dict(base, num=3, bounds=dict(width=199, height=140)),
        dict(base, num=4, bounds=dict(width=200, height=139)),
        dict(base, num=1), dict(base, num=6, layer=2), dict(base, num=7, name="Other"),
    ])
    monkeypatch.setattr(instant, "_mac_cg_handles", server.handles)
    monkeypatch.setattr(instant, "_mac_front_state", lambda: ("app", 9))
    read = instant._mac_target_reader(None)
    target = read()
    assert "fixture row 3 199.0 140.0 0" in capsys.readouterr().err
    assert server.released and target == instant.Target("Google Chrome", 1, visible_count=2, mac_rows=(False, False, True, False, True))
    assert instant.target_matches(target, read(), EveryApp()) is None
    server.windows.pop(-2)
    assert instant.target_matches(target, read(), EveryApp()) is not None
    server.windows = [dict(base, num=1)]
    assert read() == instant.Target("Google Chrome", 1, visible_count=1)


@pytest.mark.parametrize("row, count", [(("Browser", 7), None), (("Browser", 7, None, 1), 1)])
def test_window_order_without_popup_details(row, count, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: row)
    foreground = SimpleNamespace(front=lambda: 11, name=lambda pid: None)
    assert instant._mac_target_reader(foreground)() == instant.Target("Browser", 7, visible_count=count)
