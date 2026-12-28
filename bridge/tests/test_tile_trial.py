from unittest.mock import Mock

import pytest

from tests import live_tile


@pytest.mark.asyncio
async def test_no_personal_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await live_tile.test_move_notepad()


@pytest.mark.parametrize("event", ["wrong", "gone", "width", "same"])
def test_verify_position(monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    view = Mock()
    target = (31, 56)
    view.named_window.return_value = None if event == "gone" else target
    view.active.return_value = (31, 57) if event == "wrong" else target
    box = (0, 0, 640, 800)
    monkeypatch.setattr(live_tile.window_tile, "bounds", lambda handle: (0, 0, 641, 800) if event == "width" else box)
    assert live_tile.observed(view, target, box) == (event == "same")


@pytest.mark.parametrize("area", [(0, 0, 801, 720), (-801, 43, 0, 800)])
def test_complementary_halves(area: tuple[int, int, int, int]) -> None:
    left, right = live_tile.halves(area)
    assert left[2] == right[0] == area[0] + 400
    assert left[1::2] == right[1::2] == area[1::2]
    assert (left[0], right[2]) == (area[0], area[2])
