import asyncio
import threading
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import __main__, timer_file
from openskydive_bridge.arbiter import voice_soft_hold
from openskydive_bridge.commands.timers import Request
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import follows
from openskydive_bridge.protocol import Command
from tests.test_instant import _said, _wait_for
from tests.test_live_voice import App, call
from tests.test_local_answers import Told
from tests.test_session import CLICK, READ, Overlay, Steerable

SECRET = "Meet Mina"
REMIND = "remind me in two hours to " + SECRET
TRANSLATE = "请把“十分钟后提醒我”翻译成英文"
pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("words", [REMIND, "十分钟后提醒我" + SECRET, "remind me in zero hundred seconds to " + SECRET])
async def test_new_bridge_keeps_reminder_out_of_model_recap(words: str) -> None:
    trial = Told()
    await _said(trial.session, trial._events, "follow_up", "describe the active page", previous_request=words, previous_summary=SECRET)
    assert len(trial.planner.queries) == 1 and "describe the active page" in trial.planner.queries[0]
    assert SECRET not in trial.planner.queries[0]
    await trial.session.close()


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("words", [REMIND, "十分钟后提醒我" + SECRET])
async def test_only_the_local_schedule_receives_reminder_text(tmp_path: Path, private: bool, words: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.session.handle(Command("private_mode", {"on": private}))
    await _said(trial.session, trial._events, "start", words)
    assert timer_file.load(path).timers[0].text == SECRET
    assert SECRET not in repr(trial._events) + repr(trial.session._last_request)
    assert not trial.planner.queries and not trial.desktop.calls
    await _said(trial.session, trial._events, "follow_up", "describe the active page", previous_request=words)
    assert len(trial.planner.queries) == 1 and "describe the active page" in trial.planner.queries[0]
    assert SECRET not in trial.planner.queries[0]
    await trial.session.close()


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_keeps_the_schedule_unchanged(tmp_path: Path, mode: str) -> None:
    trial = Told(mode=mode)
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says(REMIND)
    assert not path.exists() and not trial.planner.queries
    assert "done" in trial.kinds and SECRET not in repr(trial._events)


@pytest.mark.parametrize("allow", [True, False])
async def test_always_ask_before_scheduling(tmp_path: Path, allow: bool) -> None:
    trial = Told(confirm_all=True)
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.session.handle(Command("start", {"task": "t", "text": REMIND, "mode": "act"}))
    question = await _wait_for(trial._events, "confirm")
    assert not path.exists() and SECRET not in repr(question)
    await trial.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    await _wait_for(trial._events, "done", "failed")
    assert path.exists() == allow and not trial.planner.queries
    await trial.session.close()


async def test_local_timer_lifecycle(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says("set a timer for ten minutes", "list timers", "how long is left?", "取消计时器")
    assert "1" in trial.said[1] and "seconds" in trial.said[2]
    assert not path.exists() and not trial.planner.queries and not trial.desktop.calls


@pytest.mark.parametrize("words", ["remind me in zero hundred seconds to ", "三四万秒后提醒我", "几分钟后提醒我", "请在 20 分钟后 提醒 我", "remind me in 8 days to "])
async def test_invalid_reminder_stays_local(tmp_path: Path, words: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says(words + SECRET)
    assert not path.exists() and not trial.planner.queries
    assert SECRET not in repr(trial._events)


@pytest.mark.parametrize("words,seconds,answer", [
    ("remind me in an hour to ", 3600, "Reminder set."), ("remind me in 2 hrs to ", 7200, "Reminder set."),
    ("两个小时后提醒我", 7200, "已设置提醒。"), ("半小时后提醒我", 1800, "已设置提醒。"),
])
async def test_everyday_duration_saves_a_reminder_without_the_model(tmp_path: Path, words: str, seconds: int, answer: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    before = datetime.now().timestamp()
    await trial.says(words + SECRET)
    after = datetime.now().timestamp()
    assert trial.said == [answer] and not trial.planner.queries
    entry, = timer_file.load(path).timers
    assert entry.kind == "reminder" and entry.text == SECRET and SECRET not in repr(trial._events)
    assert entry.due is not None and before <= entry.due - seconds <= after + 1


async def test_unreadable_schedule_stays_intact(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    path.write_text(SECRET)
    trial.session.use_timers(path)
    await trial.says(REMIND)
    assert "failed" in trial.kinds and SECRET not in repr(trial._events)
    assert path.read_text() == SECRET and not trial.planner.queries


@pytest.mark.parametrize("text,taken", [(REMIND, False), ("Use the PDF format", True), (TRANSLATE, True)])
@pytest.mark.parametrize("available", [True, False])
async def test_steering_only_sends_ordinary_instructions(available: bool, tmp_path: Path, text: str, taken: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = Steerable([READ, CLICK], step_delay=0.02)
    overlay = Overlay(agent)
    path = tmp_path / "timers.json"
    __main__._timers(overlay.session, {"OPENSKYDIVE_TIMERS_FILE": str(path) if available else ""})
    callback = Mock(return_value=True)
    monkeypatch.setattr(overlay.session, "_voice_steer_sent", callback)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("follow_up", task="t1", text=text, steer=True)
    await overlay.until("done")
    assert callback.call_args.args[1] is taken
    assert agent.instructions == ([text] if taken else [])
    assert not path.exists()
    await overlay.session.close()


async def test_partial_speech_neither_schedules_nor_sends_a_reminder(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.session.handle(Command("start", {"task": "t", "text": REMIND, "mode": "act", "early": True}))
    await _wait_for(trial._events, "failed")
    if trial.session._worker is not None:
        await trial.session._worker
    assert not path.exists() and not trial.planner.queries and SECRET not in repr(trial._events)
    await trial.session.close()


@pytest.mark.parametrize("words,answer", [
    ("设置上午六点半的闹钟", "已设置闹钟。"), ("set an alarm for 12:45", "Alarm set."),
    ("设置两分钟的计时器", "已设置计时器。"), ("查看计时器", "共有 0 项计时、闹钟或提醒。"),
])
async def test_scheduling_in_both_languages(tmp_path: Path, words: str, answer: str) -> None:
    trial = Told()
    trial.session.use_timers(tmp_path / "timers.json")
    await trial.says(words)
    assert trial.said == [answer] and not trial.planner.queries


@pytest.mark.parametrize("words", ["stop the timer", "how long is left?", "闹钟稍后提醒", "snooze the timer", "计时器稍后提醒"])
async def test_missing_entry_reports_failure_locally(tmp_path: Path, words: str) -> None:
    trial = Told()
    trial.session.use_timers(tmp_path / "timers.json")
    await trial.says(words)
    assert "failed" in trial.kinds and not trial.planner.queries


async def test_bare_stop_and_other_requests_do_not_change_schedule(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says("stop", "describe the active page")
    assert not path.exists() and len(trial.planner.queries) == 2


async def test_cancel_during_confirmation(tmp_path: Path) -> None:
    trial = Told(confirm_all=True)
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.session.handle(Command("start", {"task": "t", "text": REMIND, "mode": "act"}))
    question = await _wait_for(trial._events, "confirm")
    await trial.session.handle(Command("stop", {"task": "t"}))
    await trial.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
    await trial.session.close()
    assert not path.exists() and not trial.planner.queries


async def test_instant_off_keeps_reminders_private_and_does_not_schedule(tmp_path: Path) -> None:
    trial = Told(instant=False)
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says(REMIND)
    assert not path.exists() and not trial.planner.queries and "failed" in trial.kinds


async def test_instant_off_preserves_normal_requests(tmp_path: Path) -> None:
    trial = Told(instant=False)
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says("set a timer for two hours")
    assert not path.exists() and len(trial.planner.queries) == 1


async def test_recap_preserves_ordinary_requests() -> None:
    trial = Told()
    await _said(trial.session, trial._events, "follow_up", "describe it", previous_request="open Notes", previous_summary="Opened Notes")
    assert "open Notes" in trial.planner.queries[0] and "Opened Notes" in trial.planner.queries[0]
    await trial.session.close()


@pytest.mark.parametrize("words", [REMIND, "十分钟后提醒我" + SECRET, "set a timer for five minutes"])
async def test_an_unavailable_desktop_schedule_keeps_requests_local(words: str) -> None:
    trial = Told()
    __main__._timers(trial.session, {"OPENSKYDIVE_TIMERS_FILE": ""})
    await trial.says(words, "describe the active page")
    assert trial.kinds.count("failed") == 1
    assert len(trial.planner.queries) == 1 and "describe the active page" in trial.planner.queries[0]
    assert SECRET not in repr(trial.planner.queries) + repr(trial._events)
    assert "schedule" in trial.said[0] or "计时安排" in trial.said[0]


async def test_only_a_configured_desktop_enables_the_route(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    absent = Told()
    __main__._timers(absent.session, {})
    await absent.says("set a timer for five minutes")
    assert len(absent.planner.queries) == 1
    trial = Told()
    __main__._timers(trial.session, {"OPENSKYDIVE_TIMERS_FILE": str(path)})
    await trial.says("set a timer for five minutes")
    assert path.exists() and not trial.planner.queries


@pytest.mark.parametrize("voice", [True, False])
async def test_pause_cancels_pending_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, voice: bool) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    execute = timer_file.execute

    def blocked(path: Path, request: Request, now: datetime, allowed: timer_file.Allowed) -> timer_file.Result:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(2)
        return execute(path, request, now, allowed)

    monkeypatch.setattr(timer_file, "execute", blocked)
    await trial.session.handle(Command("start", {"task": "t", "text": REMIND, "mode": "act"}))
    await asyncio.wait_for(started.wait(), 2)
    if voice:
        assert trial.session._arbiter.signal(voice_soft_hold())
    else:
        await trial.session.handle(Command("pause", {"task": "t"}))
    release.set()
    await _wait_for(trial._events, "failed")
    if trial.session._worker is not None:
        await trial.session._worker
    assert not path.exists()
    await trial.session.close()


@pytest.mark.parametrize("said,action", [("停", "pause"), ("取消", "stop")])
async def test_reminder_honors_voice_pause_before_start(tmp_path: Path, said: str, action: str) -> None:
    app = App()
    path = tmp_path / "timers.json"
    app.session._answers = True
    app.session.use_timers(path)
    words = "十分钟后提醒我去散步"
    try:
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        assert app.of("voice_request")[-1].fields["text"] == words
        await app.speak(said)
        await app.backend.says(call(action), LiveEvent("turn_done"))
        await app.send("start", task="t1", text=words, mode="act")
        assert app.session._arbiter.holder == "voice"
    finally:
        await app.session.close()
    assert not path.exists()


@pytest.mark.parametrize("words", [
    follows("read a document", REMIND), follows("read a document", "十分钟后提醒我" + SECRET),
    "remind  me in two hours to " + SECRET,
])
async def test_delayed_reminder_and_unusual_spacing_stay_local(tmp_path: Path, words: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await _said(trial.session, trial._events, "start", words)
    assert not trial.planner.queries and timer_file.load(path).timers[0].text == SECRET
    await _said(trial.session, trial._events, "follow_up", "describe the active page", previous_request=words)
    assert len(trial.planner.queries) == 1 and SECRET not in trial.planner.queries[0]
    await trial.session.close()

@pytest.mark.parametrize("words", [TRANSLATE, "解释一下‘五秒后提醒我’的意思", "第十段写着十分钟后提醒我，请打开它"])
@pytest.mark.parametrize("kind", ["start", "follow_up"])
async def test_quoted_reminder_is_an_ordinary_request(tmp_path: Path, words: str, kind: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await _said(trial.session, trial._events, kind, words)
    assert len(trial.planner.queries) == 1 and words in trial.planner.queries[0]
    assert not path.exists()
    await trial.session.close()


async def test_recap_keeps_quoted_reminder_without_a_schedule() -> None:
    trial = Told()
    await _said(trial.session, trial._events, "follow_up", "describe it", previous_request=TRANSLATE, previous_summary="Translation")
    assert TRANSLATE in trial.planner.queries[0] and "Translation" in trial.planner.queries[0]
    await trial.session.close()


@pytest.mark.parametrize("words,labels", [
    ("list timers", ("Timers", "Alarms", "Reminders")),
    ("查看计时器", ("计时器", "闹钟", "提醒")),
])
async def test_list_shows_each_local_deadline_without_reminder_text(tmp_path: Path, words: str, labels: tuple[str, ...]) -> None:
    path = tmp_path / "timers.json"
    path.write_bytes((Path(__file__).parents[2] / "protocol/timers.json").read_bytes())
    original = path.read_bytes()
    trial = Told()
    trial.session.use_timers(path)
    await trial.says(words)
    answer = trial.said[0]
    assert len(answer.splitlines()) == 4 and "3" in answer.splitlines()[0]
    for line, label in zip(answer.splitlines()[1:], labels, strict=True):
        assert line.startswith(label)
    for stamp in (1798304400, 1798305600):
        assert datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S") in answer
    assert "2026-12-27 06:30" in answer
    assert "call Mia" not in repr(trial._events)
    assert not trial.planner.queries and not trial.desktop.calls
    assert path.read_bytes() == original


async def test_list_keeps_multiple_timers_in_one_group(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    trial = Told()
    trial.session.use_timers(path)
    await trial.says("set a timer for ten minutes", "set a timer for two hours", "list timers")
    entries = timer_file.load(path).timers
    times = [datetime.fromtimestamp(row.due).strftime("%Y-%m-%d %H:%M:%S") for row in entries if row.due is not None]
    assert len(times) == 2
    assert trial.said[-1] == f"Scheduled items 2.\nTimers {times[0]}, {times[1]}.\nAlarms 0.\nReminders 0."
    assert not trial.planner.queries


@pytest.mark.parametrize("words", ["list timers", "查看计时器", follows("check email", "list my timers")])
async def test_schedule_details_stay_out_of_follow_up_recaps(words: str) -> None:
    trial = Told()
    summary = "Timers 2027-01-03 18:02:49"
    await _said(trial.session, trial._events, "follow_up", "describe it", previous_request=words, previous_summary=summary)
    assert len(trial.planner.queries) == 1 and summary not in trial.planner.queries[0]
    await trial.session.close()

@pytest.mark.parametrize("words", ["list timers", "查看计时器"])
async def test_collapsed_summary_counts_alarms_without_timers(tmp_path: Path, words: str) -> None:
    trial = Told()
    trial.session.use_timers(tmp_path / "timers.json")
    await trial.says("set an alarm for 12:45", words)
    assert "1" in trial.said[-1].splitlines()[0]
