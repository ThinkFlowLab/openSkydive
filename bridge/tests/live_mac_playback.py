"""Test Music with a generated tone on a disposable hosted Mac."""

import asyncio
import base64
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from openskydive_bridge import mac_automation as mac, mac_player
from openskydive_bridge.protocol import Command
from tests.live_desktop import hosted
from tests.live_media import signal
from tests.test_local_answers import _wait_for
from tests.test_mac_player import trial


def state() -> str:
    script = 'tell application "Music" to return (player state as text)'
    return subprocess.check_output(["/usr/bin/osascript", "-e", script], text=True, timeout=4).strip()


def verify(expected: str) -> None:
    assert state() == expected


async def check(words: str, consent: mac.Consent) -> None:
    app = trial("act")
    try:
        await app.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        result = await _wait_for(app._events, "confirm", "done", "failed", timeout=10)
        if consent is mac.Consent.PROMPT:
            assert result.type == "confirm" and "Music" in result.fields["question"]
            await app.session.handle(Command("answer", {"id": result.fields["id"], "allow": False}))
            await _wait_for(app._events, "done")
            assert not app.planner.queries
            print("Verified cancellation before the native prompt for", words)
        else:
            assert result.type == "done"
            if consent is mac.Consent.GRANTED:
                assert not app.planner.queries
            else:
                assert len(app.planner.queries) == 1
                print("Verified one handoff after denied permission for", words)
    finally:
        await app.session.close()


@pytest.mark.asyncio
async def test_mac_player(tmp_path: Path) -> None:
    if sys.platform != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    assert mac_player.running() is None
    tone = tmp_path / "test-tone.wav"
    tone.write_bytes(base64.b64decode(signal()))
    subprocess.run(["/usr/bin/open", "-a", "Music", str(tone)], check=True, timeout=10)
    deadline = time.monotonic() + 15
    while (player := mac_player.running()) is None and time.monotonic() < deadline:
        await asyncio.sleep(.2)
    assert player and player.name == "Music"
    consent = mac.permission(player.bundle, False)
    print("Music permission", consent.name)
    assert consent in {mac.Consent.GRANTED, mac.Consent.PROMPT, mac.Consent.DENIED}
    if consent is mac.Consent.GRANTED:
        while state() != "playing" and time.monotonic() < deadline:
            await asyncio.sleep(.2)
        verify("playing")
    for words, expected in (("pause the music", "paused"), ("play music", "playing"),
                            ("暂停音乐", "paused"), ("播放音乐", "playing")):
        await check(words, consent)
        if consent is mac.Consent.GRANTED:
            verify(expected)
            print("Verified Music", expected, words)
