from pathlib import Path

import pytest

from tests import live_x11_windows


@pytest.mark.asyncio
async def test_no_personal_desktop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(live_x11_windows, "PLATFORM", "linux")
    with pytest.raises(RuntimeError, match="manual hosted"):
        await live_x11_windows.test_size_and_next_window(tmp_path)


@pytest.mark.parametrize("told,found", [
    ("_NET_WM_STATE(ATOM) = _NET_WM_STATE_MAXIMIZED_VERT, _NET_WM_STATE_MAXIMIZED_HORZ, _NET_WM_STATE_FOCUSED", live_x11_windows.MAXIMIZED),
    ("_NET_WM_STATE(ATOM) = _NET_WM_STATE_HIDDEN", live_x11_windows.HIDDEN), ("_NET_WM_STATE:  not found.", set()),
])
def test_read_what_xprop_prints(told: str, found: set[str]) -> None:
    assert live_x11_windows.states(told) == found
