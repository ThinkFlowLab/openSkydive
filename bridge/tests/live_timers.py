"""Use the system clock and a temporary schedule for each local command."""

import time
from datetime import datetime
from pathlib import Path

import pytest

from openskydive_bridge import __main__, timer_file
from tests.test_local_answers import Told

_EN = (
    "set a timer for ten minutes", "list timers", "how long is left?", "stop the timer",
    "set an alarm for 06:30", "remind me in two hours to Call Mia", "snooze the alarm", "snooze the timer",
)
_ZH = (
    "设置十分钟的计时器", "查看计时器", "计时器还剩多久", "取消计时器",
    "设置上午六点半的闹钟", "两小时后提醒我给小米打电话", "闹钟稍后提醒", "计时器稍后提醒",
)


async def _commands(path: Path, *words: str) -> Told:
    trial = Told()
    __main__._timers(trial.session, {"OPENSKYDIVE_TIMERS_FILE": str(path)})
    await trial.says(*words)
    assert not trial.planner.queries and not trial.desktop.calls
    assert trial.kinds.count("done") == len(words)
    assert "failed" not in trial.kinds
    return trial


@pytest.mark.asyncio
@pytest.mark.parametrize("language,words,note", [("en", _EN, "Call Mia"), ("zh", _ZH, "给小米打电话")])
async def test_local_schedule(tmp_path: Path, language: str, words: tuple[str, ...], note: str) -> None:
    path = tmp_path / "timers.json"
    before = time.time()
    trial = await _commands(path, *words[:3])
    timer, = timer_file.load(path).timers
    assert timer.kind == "timer" and timer.due is not None
    assert before + 600 <= timer.due <= time.time() + 601
    assert trial.said[0].code == "done.scheduleTimer"
    listing = trial.said[1]
    if listing.code == "done.scheduleList":
        assert listing.values == {"count": 1}
    else:
        assert listing.code == "done.scheduleDetails"
        assert listing.values["timers"] == datetime.fromtimestamp(timer.due).strftime("%Y-%m-%d %H:%M:%S")
    assert trial.said[-1].code == "done.scheduleRemaining"
    assert timer.due - int(time.time()) <= trial.said[-1].values["seconds"] <= timer.due - int(before)
    await _commands(path, words[3])
    assert not path.exists()
    before = time.time()
    trial = await _commands(path, *words[4:6])
    alarm, reminder = timer_file.load(path).timers
    assert alarm.kind == "alarm" and alarm.at is not None and alarm.at.endswith("T06:30")
    assert reminder.kind == "reminder" and reminder.text == note
    assert reminder.due is not None and before + 7200 <= reminder.due <= time.time() + 7201
    assert note not in repr(trial._events)
    path.write_bytes((Path(__file__).parents[2] / "protocol/timers.json").read_bytes())
    before = time.time()
    await _commands(path, words[6])
    first, snoozed, last = timer_file.load(path).timers
    assert first.kind == "timer" and last.kind == "reminder"
    assert snoozed.kind == "alarm" and snoozed.at is None and snoozed.due is not None
    assert before + 540 <= snoozed.due <= time.time() + 541
    before = time.time()
    trial = await _commands(path, words[7])
    delayed, unchanged, note_row = timer_file.load(path).timers
    assert trial.said[0].code == "done.scheduleSnoozeTimer"
    assert delayed.id == first.id and delayed.kind == "timer" and delayed.due is not None
    assert before + 540 <= delayed.due <= time.time() + 541
    assert unchanged == snoozed and note_row == last
    print(language, "eight local schedule requests, zero planner calls")
