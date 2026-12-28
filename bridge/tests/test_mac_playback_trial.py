from unittest.mock import Mock

import pytest

from openskydive_bridge import mac_automation as mac, mac_player
from tests import live_mac_playback as trial

PLAYER = mac_player.Player("Music", "com.apple.Music", 13)


@pytest.mark.asyncio
@pytest.mark.parametrize("consent", [mac.Consent.PROMPT, mac.Consent.DENIED])
async def test_trial_never_sends_after_a_prompt_or_denial(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent) -> None:
    monkeypatch.setattr(mac_player, "running", lambda: PLAYER)
    monkeypatch.setattr(mac, "permission", lambda bundle, ask: consent)
    send = Mock(side_effect=AssertionError("playback"))
    monkeypatch.setattr(mac_player, "send", send)
    for words in ("pause the music", "播放音乐"):
        await trial.check(words, consent)
    send.assert_not_called()


@pytest.mark.parametrize("after", ["stopped", "playing", ""])
def test_a_successful_reply_cannot_substitute_for_paused_playback(monkeypatch: pytest.MonkeyPatch, after: str) -> None:
    monkeypatch.setattr(trial, "state", lambda: after)
    with pytest.raises(AssertionError):
        trial.verify("paused")


@pytest.mark.asyncio
async def test_trial_refuses_a_personal_session(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(trial.subprocess, "run", Mock(side_effect=AssertionError("launch")))
    with pytest.raises(RuntimeError, match="hosted"):
        await trial.test_mac_player(tmp_path)
