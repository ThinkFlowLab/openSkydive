from unittest.mock import Mock

import pytest

from openskydive_bridge import mac_frames

SCREEN, SECOND = (0, 0, 1024, 768), (1024, 0, 2048, 768)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The window server, with one window 34 whose row is 5. ``missing`` empties what it answers. ``above``: the rows over it."""
    server = Mock(missing="", above=[])
    rows = {5: {"bounds": 11, "onscreen": 12, "pid": 500}}

    def value(row: int | dict, key: str) -> object:
        return 0 if server.missing == key else (row if isinstance(row, dict) else rows[row]).get(key, 0)

    def number(value: float, kind: int, out: object) -> bool:
        assert kind == 6
        out._obj.value = value
        return True

    server.CGWindowListCopyWindowInfo.side_effect = lambda option, window: 0 if server.missing == "list" else 7 if option == 8 else 8
    server.CFArrayGetCount.side_effect = lambda listed: len(server.above) if listed == 8 else int(server.missing != "row")
    server.CFArrayGetValueAtIndex.side_effect = lambda listed, index: server.above[index] if listed == 8 else {(7, 0): 5}[listed, index]
    server.CFDictionaryGetValue.side_effect = value
    server.CFNumberGetValue.side_effect = number
    handles = {"cg": server, "cf": server} | {f"k_{key}": key for key in ("bounds", "onscreen", "pid", "layer", "alpha")}
    monkeypatch.setattr(mac_frames.instant, "_mac_cg_handles", lambda: None if server.missing == "library" else handles)

    def rect(bounds: int, out: object) -> bool:
        x, y, width, height = bounds if isinstance(bounds, tuple) else (79.4, 56, 673, 439)
        out._obj.x, out._obj.y, out._obj.width, out._obj.height = x, y, width, height
        return server.missing != "rect"

    server.CGRectMakeWithDictionaryRepresentation.side_effect = rect
    monkeypatch.setattr(mac_frames.ctypes, "CDLL", lambda path: server)

    def listed(most: int, found: object, count: object) -> int:
        found[0], found[1], count._obj.value = 3, 4, 2
        return int(server.missing == "displays")

    server.CGGetActiveDisplayList.side_effect = listed
    server.CGDisplayBounds.side_effect = lambda display: mac_frames._Rect({3: 1024, 4: 0}[display], 0, 1024, 768)
    return server


def test_read_the_window_server(server: Mock) -> None:
    assert mac_frames.frame(34) == (79, 56, 752, 495) and mac_frames.on_screen(34)
    server.CGWindowListCopyWindowInfo.assert_called_with(8, 34)
    assert [call.args for call in server.CFRelease.call_args_list] == [(7,), (7,)]
    assert mac_frames.displays() == (SCREEN, SECOND)


ALERT = {"pid": 500, "layer": 0, "alpha": 1.0, "bounds": (400, 300, 180, 120)}


@pytest.mark.parametrize("change,covers", [
    ({}, True), ({"layer": 8}, True), ({"alpha": 0.5}, True), ({"pid": 501}, False), ({"layer": 3}, False), ({"layer": 25}, False),
    ({"alpha": 0.0}, False), ({"bounds": (0, -32, 1024, 32)}, False), ({"bounds": (0, 768, 90, 90)}, False), ({"bounds": (0, 767, 90, 90)}, True),
    ({"bounds": (-90, 0, 90, 90)}, False), ({"bounds": (2048, 0, 90, 90)}, False), ({"bounds": (0, -89, 90, 90)}, True),
])
def test_what_covers_a_window(server: Mock, change: dict, covers: bool) -> None:
    server.above = [{**ALERT, "pid": 9}, {**ALERT, **change}]
    assert mac_frames.covered(34) == covers
    assert server.CGWindowListCopyWindowInfo.call_args_list[-1].args[1] == 34


@pytest.mark.parametrize("bounds,covers", [((1100, 300, 100, 100), True), ((500, 300, 100, 100), False), ((2100, 300, 100, 100), False)])
def test_a_dialog_on_a_display_that_does_not_start_at_zero(server: Mock, monkeypatch: pytest.MonkeyPatch, bounds: tuple, covers: bool) -> None:
    monkeypatch.setattr(mac_frames, "displays", lambda: (SECOND,))
    server.above = [{**ALERT, "bounds": bounds}]
    assert mac_frames.covered(34) == covers


def test_nothing_above(server: Mock) -> None:
    assert not mac_frames.covered(34)


@pytest.mark.parametrize("missing", ["library", "list", "row", "bounds", "onscreen", "displays", "rect"])
def test_what_the_window_server_does_not_know(server: Mock, missing: str) -> None:
    server.missing = missing
    if missing == "rect":
        with pytest.raises(OSError):
            mac_frames.frame(34)
        return
    assert (mac_frames.frame(34) is None) == (missing in ("library", "list", "row", "bounds"))
    assert mac_frames.on_screen(34) == (missing in ("bounds", "displays"))
    assert (mac_frames.displays() == ()) == (missing in ("library", "displays"))
