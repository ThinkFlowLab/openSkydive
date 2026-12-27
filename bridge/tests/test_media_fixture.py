"""The media fixture may touch playback in a disposable hosted job only."""

import pytest

from tests import live_media


@pytest.mark.asyncio
@pytest.mark.parametrize("runner,actions", [("self-hosted", "true"), ("github-hosted", ""), ("", "true")])
async def test_media_test_refuses_other_computers(monkeypatch, runner: str, actions: str) -> None:
    monkeypatch.setenv("OSD_OUTPUT_TEST_RUNNER", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setattr(live_media, "Browser", lambda *args: pytest.fail("opened a browser"))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_media.test_hosted_playback()


@pytest.mark.parametrize("first, expected", [
    ([False, 5], True), ([False, 6], False), ([True, 5], False), ([False, 4], False),
])
def test_actual_playback_and_track_number_must_match(first: list[int], expected: bool) -> None:
    assert live_media.observed(first, False, 5) is expected
