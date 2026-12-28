"""Make, run, repeat and delete a routine on a disposable hosted runner, and say "again" after a change of the volume."""

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from openskydive_bridge import __main__, routine_file, timer_file
from openskydive_bridge.commands.sound import NEAR, NoSound
from openskydive_bridge.computer_folders import folder_creator
from openskydive_bridge.computer_sound import output_for
from openskydive_bridge.protocol import Command, Event
from tests.test_local_answers import Told, _wait_for

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("OSD_OUTPUT_TEST_RUNNER") != "github-hosted",
    reason="requires a disposable hosted runner")

WORDS = {
    "en": ("make a routine called morning: ", ("set a timer for ten minutes", "make a folder named OSD-morning in Downloads", "set an alarm for 06:30"),
           "run morning", "again", "delete the routine morning", "OSD-morning"),
    "zh": ("新建名为早晨的例程：", ("设置十分钟的计时器", "在下载里新建名为OSD早晨的文件夹", "设置上午六点半的闹钟"), "运行早晨", "再来一次", "删除例程早晨", "OSD早晨"),
}


async def says(told: Told, words: str, *, asks: bool = False) -> Event:
    told._events.clear()
    kind = "follow_up" if "t" in told.session._conversations else "start"
    await told.session.handle(Command(kind, {"task": "t", "text": words, "mode": "act"}))
    if asks:
        question = await _wait_for(told._events, "confirm", timeout=10)
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
    ended = await _wait_for(told._events, "done", "failed", timeout=30)
    assert not told.planner.queries and not told.desktop.calls
    assert len([event for event in told._events if event.type == "confirm"]) == asks
    return ended


@pytest.mark.asyncio
@pytest.mark.parametrize("language", WORDS)
async def test_a_routine_of_three_steps(tmp_path: Path, language: str) -> None:
    make, steps, run, again, delete, name = WORDS[language]
    (Path.home() / "Downloads").mkdir(exist_ok=True)
    folder = Path.home() / "Downloads" / name
    assert not folder.exists()
    create = folder_creator(sys.platform)
    assert create is not None
    told = Told()
    timers, routines = tmp_path / "timers.json", tmp_path / "routines.json"
    __main__._timers(told.session, {"OPENSKYDIVE_TIMERS_FILE": str(timers)})
    told.session.use_create_folder(create)
    try:
        assert (await says(told, make + ", ".join(steps))).type == "done"
        assert [routine.steps for routine in routine_file.load(routines)] == [list(steps)]
        assert not timers.exists() and not folder.exists()
        began = time.time()
        assert (await says(told, run)).type == "done"
        timer, alarm = timer_file.load(timers).timers
        assert timer.due is not None and began + 600 <= timer.due <= time.time() + 601
        assert alarm.at is not None and alarm.at.endswith("T06:30") and folder.is_dir()
        print("Verified a timer, a folder and an alarm after", run)
        ended = await says(told, again)
        assert ended.type == "failed", ended
        reason = ended.fields["reason"]
        assert reason.values["number"] == 2 and reason.values["step"] == steps[1] and reason.values["left"] == f"“{steps[2]}”"
        assert [entry.kind for entry in timer_file.load(timers).timers] == ["timer", "alarm", "timer"]
        print("Verified that the folder that exists ended the routine at step 2 after", again)
        assert (await says(told, delete, asks=True)).type == "done"
        assert not routines.exists()
        print("Verified a question, no file and zero planner calls after", delete)
    finally:
        await told.session.close()
        if folder.is_dir():
            folder.rmdir()


@pytest.mark.parametrize("set_to, more, again", (("volume to thirty", "louder", "again"), ("音量调到30", "大声一点", "再来一次")))
def test_again_after_a_change_of_the_volume(set_to: str, more: str, again: str) -> None:
    select = output_for(sys.platform)
    assert select is not None
    device = select()
    try:
        before = device.level()
    except NoSound as error:
        if sys.platform != "win32" or str(error) != "Core Audio: 0x80070490":
            raise
        print("Windows reported no default output. The volume was not tried.")
        return

    async def louder_twice() -> None:
        told = Told(sound=device)
        try:
            for words, percent in ((set_to, 30), (more, 40), (again, 50), (again, 60)):
                assert (await says(told, words)).type == "done"
                assert abs(device.level().percent - percent) <= 2 * NEAR, (words, device.level())
                print("Verified", device.level(), "and zero planner calls for", words)
        finally:
            await told.session.close()

    try:
        asyncio.run(louder_twice())
    finally:
        device.set_percent(before.percent, device.level().percent)
        device.set_muted(before.muted)
