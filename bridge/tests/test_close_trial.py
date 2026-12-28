import pytest

from tests import live_typed_close as trial
from tests.test_close_window import Desk
from tests.test_typed_close import ready


@pytest.mark.asyncio
async def test_trial_refuses_a_personal_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await trial.test_close_app()


@pytest.mark.asyncio
@pytest.mark.parametrize("system,app", [("darwin", "Calculator"), ("win32", "Notepad")])
@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize("change", ["closed", "still_open", "different"])
async def test_only_the_named_prompt_gets_a_reply(monkeypatch: pytest.MonkeyPatch, system: str, app: str, language: str, change: str) -> None:
    desk = Desk(("one", app.lower() if system == "win32" else app, 7, 3), came=change)
    told = ready(monkeypatch, desk, system)
    words = trial.request(system, language)
    assert words == ("close " if language == "en" else "关闭") + app
    try:
        if change == "closed":
            await trial.confirm(told, app, words)
        else:
            with pytest.raises(AssertionError):
                await trial.confirm(told, "Other" if change == "different" else app, words)
        assert desk.closes == int(change != "different")
    finally:
        await told.session.close()
