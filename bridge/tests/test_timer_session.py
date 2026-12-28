from pathlib import Path

import pytest

from openskydive_bridge import timer_file
from openskydive_bridge.protocol import Command
from tests.test_instant import _said, _wait_for
from tests.test_local_answers import Told
from tests.test_session import CLICK, READ, Overlay, Steerable

SECRET = "Meet Mina"
REMIND = "remind me in two hours to " + SECRET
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


@pytest.mark.parametrize("words", ["remind me in zero hundred seconds to ", "三四万秒后提醒我", "remind me in 8 days to "])
async def test_invalid_reminder_stays_local(tmp_path: Path, words: str) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.says(words + SECRET)
    assert not path.exists() and not trial.planner.queries
    assert SECRET not in repr(trial._events)


async def test_unreadable_schedule_stays_intact(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    path.write_text(SECRET)
    trial.session.use_timers(path)
    await trial.says(REMIND)
    assert "failed" in trial.kinds and SECRET not in repr(trial._events)
    assert path.read_text() == SECRET and not trial.planner.queries


async def test_reminder_while_an_agent_runs_is_not_a_model_instruction(tmp_path: Path) -> None:
    agent = Steerable([READ, CLICK], step_delay=0.02)
    overlay = Overlay(agent)
    path = tmp_path / "timers.json"
    overlay.session.use_timers(path)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("follow_up", task="t1", text=REMIND)
    assert overlay.of("steer")[-1].fields["state"] == "not_taken"
    await overlay.until("done")
    assert not agent.instructions and not path.exists()
    await overlay.session.close()


async def test_partial_speech_neither_schedules_nor_sends_a_reminder(tmp_path: Path) -> None:
    trial = Told()
    path = tmp_path / "timers.json"
    trial.session.use_timers(path)
    await trial.session.handle(Command("start", {"task": "t", "text": REMIND, "mode": "act", "early": True}))
    await _wait_for(trial._events, "failed")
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


@pytest.mark.parametrize("words", ["stop the timer", "how long is left?", "闹钟稍后提醒"])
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
