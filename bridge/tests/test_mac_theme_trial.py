"""Simulate the hosted Mac appearance checks without changing a preference."""

from unittest.mock import Mock

import pytest

from openskydive_bridge import mac_automation as mac
from tests import live_mac_theme as trial


@pytest.mark.asyncio
@pytest.mark.parametrize("consent", [mac.Consent.PROMPT, mac.Consent.GRANTED, mac.Consent.DENIED])
@pytest.mark.parametrize("words,dark", [("dark mode on", True), ("关闭深色模式", False)])
async def test_trial_checks_the_available_path(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent, words: str, dark: bool) -> None:
    monkeypatch.setattr(mac, "theme_permission", lambda allowed: consent)
    monkeypatch.setattr(mac, "permission", lambda name, ask: pytest.fail("unexpected native prompt"))
    change = Mock(return_value=True)
    monkeypatch.setattr(mac, "change_theme", change)
    read = Mock(return_value=dark)
    monkeypatch.setattr(trial, "current_theme", read)
    await trial.exercise(words, dark, consent)
    if consent is mac.Consent.GRANTED:
        assert change.call_args.args[0] is dark
        read.assert_called_once_with()
        read.return_value = not dark
        with pytest.raises(AssertionError):
            await trial.exercise(words, dark, consent)
    else:
        change.assert_not_called()
        read.assert_not_called()
