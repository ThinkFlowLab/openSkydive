import pytest

from openskydive_bridge.mac_frames import Box
from tests import live_mac_window

SCREEN, START = (0, 0, 1024, 768), (79, 56, 752, 495)


@pytest.mark.asyncio
async def test_no_personal_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await live_mac_window.test_place_a_window("en")
    with pytest.raises(RuntimeError, match="manual hosted"):
        await live_mac_window.test_two_apps_side_by_side()


@pytest.mark.parametrize("box,sides", [
    ((0, 31, 513, 708), ["left"]), ((512, 31, 1024, 708), ["right"]), ((229, 31, 1024, 710), ["right"]), ((0, 31, 1024, 708), []), ((90, 31, 700, 708), []),
])
def test_the_side_of_a_wide_window(box: Box, sides: list[str]) -> None:
    assert [half for half in ("left", "right") if live_mac_window.on_side(box, SCREEN, half)] == sides


@pytest.mark.parametrize("box,place", [
    (SCREEN, "full"), (START, "start"), ((80, 56, 752, 496), "start"), ((0, 31, 513, 708), "left"), ((512, 31, 1024, 708), "right"),
    ((0, 31, 1024, 708), "filled"), ((0, 31, 600, 708), "elsewhere"), ((400, 31, 1024, 708), "elsewhere"), ((90, 90, 700, 700), "elsewhere"),
])
def test_name_the_place(box: Box, place: str) -> None:
    assert live_mac_window.place_of(box, START, SCREEN).startswith(place)


@pytest.mark.parametrize("box,free", [((79, 56, 735, 478), True), (START, True), (SCREEN, False), ((0, 31, 1024, 708), False), ((0, 31, 513, 708), False)])
def test_a_window_after_full_screen(box: Box, free: bool) -> None:
    assert live_mac_window.is_window(box, SCREEN) == free
