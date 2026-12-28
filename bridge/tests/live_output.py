"""Exercise the hosted runner's output device and restore the initial settings."""

import asyncio
import os
import sys
from datetime import datetime

import pytest

from openskydive_bridge.commands.sound import NEAR, Level, NoSound, Sound
from openskydive_bridge.computer_sound import output_for
from tests.test_local_answers import Told

COMMANDS = (("volume to thirty", 30, False), ("louder", 40, False), ("小声一点", 30, False),
            ("静音", 30, True), ("unmute", 30, False))


@pytest.mark.asyncio
async def test_local_answers_on_the_runner() -> None:
    start = datetime.now()
    result = await Told().says("what time is it?", "今天几号", "12 times 7", "80的15%", "5 miles in km")
    times = (start, datetime.now())
    assert result.planner.queries == [] and result.desktop.calls == []
    assert result.said[0] in {f"It is {at:%H:%M}." for at in times}
    assert result.said[1] in {
        f"今天是 {at.year} 年 {at.month} 月 {at.day} 日，星期{'一二三四五六日'[at.weekday()]}。" for at in times
    }
    assert result.said[2:] == ["84.", "12。", "8.04672 km."]


def verify(actual: Level, expected: Level) -> None:
    assert actual.muted == expected.muted
    assert abs(actual.percent - expected.percent) <= NEAR


async def exercise_commands(device: Sound) -> None:
    for words, percent, muted in COMMANDS:
        result = await Told(sound=device).says(words)
        assert result.kinds[-1] == "done" and not result.planner.queries
        verify(device.level(), Level(percent, muted))


def check_output(device: Sound) -> None:
    before = device.level()
    try:
        # A timed-out volume write can finish in the executor while the loop shuts down.
        asyncio.run(exercise_commands(device))
    finally:
        device.set_muted(True)
        device.set_percent(before.percent, device.level().percent)
        assert abs(device.level().percent - before.percent) <= NEAR
        if not before.muted:
            device.set_muted(False)
        verify(device.level(), before)


@pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("OSD_OUTPUT_TEST_RUNNER") != "github-hosted",
    reason="requires a disposable hosted runner",
)
def test_hosted_output() -> None:
    select = output_for(sys.platform)
    assert select is not None
    device = select()
    try:
        device.level()
    except NoSound as error:
        if sys.platform != "win32" or str(error) != "Core Audio: 0x80070490":
            raise
        for words, _, _ in COMMANDS:
            result = asyncio.run(Told(sound=device).says(words))
            assert len(result.planner.queries) == 1
        print("Windows reported no default output. All requests reached the model stand-in.")
        return
    check_output(device)
