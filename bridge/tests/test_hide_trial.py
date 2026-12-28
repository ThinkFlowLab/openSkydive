from unittest.mock import Mock

import pytest

from tests import live_hide
from tests.test_switch_app import NOTES


@pytest.mark.parametrize("running,front,hidden", [
    (True, 423, True), (False, 423, False), (True, NOTES.pid, False), (True, None, False),
])
def test_an_app_must_still_run_behind_another_app(monkeypatch: pytest.MonkeyPatch, running: bool, front: int | None, hidden: bool) -> None:
    monkeypatch.setattr(live_hide, "lookup", lambda _: NOTES if running else None)
    foreground = Mock()
    foreground.front.return_value = front
    assert live_hide.behind(foreground, NOTES) is hidden


@pytest.mark.asyncio
async def test_trial_refuses_a_personal_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_hide, "PLATFORM", "darwin")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="hosted Mac"):
        await live_hide.test_hide_app(monkeypatch)
