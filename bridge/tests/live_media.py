"""Compare the player's actual playback and track after commands on a disposable runner."""

import base64
import io
import math
import os
import sys
import time
import wave
from contextlib import closing

import pytest

from tests import live_path  # noqa: F401
from instant_live import Clock
from instant_pages import Browser
from openskydive_bridge.computer_media import computer_media
from openskydive_bridge.protocol import Command
from tests.test_instant import _wait_for
from tests.test_local_answers import Told

_RATE = 8000
_START = """
const tone = new Audio('data:audio/wav;base64,AUDIO');
tone.loop = true;
const media = navigator.mediaSession;
let track = 5;
const skip = by => {
  track += by;
  media.metadata = new MediaMetadata({title: 'Track ' + track});
};
media.setActionHandler('play', () => tone.play());
media.setActionHandler('pause', () => tone.pause());
media.setActionHandler('nexttrack', () => skip(1));
media.setActionHandler('previoustrack', () => skip(-1));
tone.onplaying = tone.onpause = () => media.playbackState = tone.paused ? 'paused' : 'playing';
skip(0);
tone.play().then(() => true)
"""
_OBSERVE = "[!tone.paused && tone.currentTime > 0, track]"


def signal() -> str:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(_RATE)
        out.writeframes(bytes(128 + round(20 * math.sin(2 * math.pi * 220 * n / _RATE)) for n in range(_RATE * 30)))
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def observed(value: object, playing: bool, track: int) -> bool:
    return value == [playing, track]


def check(browser: Browser, playing: bool, track: int) -> None:
    browser._until(lambda: observed(browser.media_probe(_OBSERVE), playing, track), f"expected playing={playing} on track {track}")


@pytest.mark.asyncio
async def test_hosted_playback() -> None:
    if os.getenv("OSD_OUTPUT_TEST_RUNNER") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires a GitHub hosted runner")
    player = computer_media(sys.platform)
    assert player is not None
    with closing(Browser(("--autoplay-policy=no-user-gesture-required",), Clock(time.monotonic, time.sleep))) as browser:
        assert browser.media_probe(_START.replace("AUDIO", signal())) is True
        check(browser, True, 5)
        for words, playing, track in (("pause the music", False, 5), ("播放音乐", True, 5), ("next song", True, 6), ("上一首", True, 5)):
            told = Told()
            told.session.use_media(player)
            try:
                await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
                ended = await _wait_for(told._events, "done", "failed", "incomplete", timeout=24)
                assert ended.type == "done", ended
                assert not told.planner.queries and not told.desktop.calls
                check(browser, playing, track)
                print(words, playing, track)
            finally:
                await told.session.close()
        browser.quit()
