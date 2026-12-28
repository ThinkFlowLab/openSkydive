"""Verify System Events or the local permission question on a disposable hosted Mac."""

import asyncio
import os
import subprocess
import sys

import pytest

from openskydive_bridge import mac_automation as mac
from openskydive_bridge.computer_appearance import appearance_control
from openskydive_bridge.protocol import Command
from tests.live_desktop import hosted, prompts
from tests.test_local_answers import Told, _wait_for


def current_theme() -> bool:
    script = 'tell application "System Events" to get dark mode of appearance preferences'
    value = subprocess.check_output(["/usr/bin/osascript", "-e", script], text=True, timeout=3).strip()
    assert value in ("true", "false"), value
    return value == "true"


async def exercise(words: str, dark: bool, consent: mac.Consent) -> None:
    told = Told()
    told.session.use_appearance(appearance_control("darwin", {}))
    try:
        await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        result = await _wait_for(told._events, "confirm", "done", "failed", timeout=10)
        if consent is mac.Consent.PROMPT:
            assert result.type == "confirm" and "System Events" in result.fields["question"]
            await told.session.handle(Command("answer", {"id": result.fields["id"], "allow": False}))
            await _wait_for(told._events, "done")
            assert not told.planner.queries
            print("Verified cancellation before the native prompt for", words)
        elif consent is mac.Consent.GRANTED:
            assert result.type == "done" and not told.planner.queries
            assert current_theme() is dark
            print("Verified the desktop preference for", words)
        else:
            assert result.type == "done" and len(told.planner.queries) == 1
            assert "System Events" in result.fields["summary"]
            print("Verified a single handoff to the model stand-in for", words)
    finally:
        await told.session.close()


@pytest.mark.asyncio
async def test_mac_appearance() -> None:
    if sys.platform != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    consent = await asyncio.wait_for(asyncio.to_thread(mac.theme_permission, lambda: True), 8)
    assert consent in {mac.Consent.GRANTED, mac.Consent.PROMPT, mac.Consent.DENIED}, consent
    print("System Events permission", consent.name)
    for language in ("en", "zh"):
        enable, disable, _, _ = prompts(language)
        await exercise(enable, True, consent)
        await exercise(disable, False, consent)
