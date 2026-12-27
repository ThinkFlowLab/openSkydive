"""The media fixture may touch playback in a disposable hosted job only."""

from unittest.mock import Mock

import pytest

pytest.importorskip("websockets")
from tests import live_media  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.parametrize("runner,actions", [("self-hosted", "true"), ("github-hosted", ""), ("", "true")])
async def test_media_test_refuses_other_computers(monkeypatch, runner: str, actions: str) -> None:
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setattr(live_media, "Browser", lambda *args: pytest.fail("opened a browser"))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_media.test_hosted_playback()


@pytest.mark.parametrize("first, expected", [
    ([False, 5], True), ([False, 6], False), ([True, 5], False), ([False, 4], False),
])
def test_actual_playback_and_track_number_must_match(first: list[int], expected: bool) -> None:
    assert live_media.observed(first, False, 5) is expected


def test_media_probe_waits_for_playback_and_returns_the_page_value() -> None:
    browser = Mock()
    browser._devtools.ask.return_value = {"result": {"value": [True, 5]}}
    assert live_media.Browser.media_probe(browser, "probe") == [True, 5]
    browser._devtools.ask.assert_called_once_with(browser._page_shown.return_value, "Runtime.evaluate",
                                                 {"expression": "probe", "returnByValue": True, "awaitPromise": True})
