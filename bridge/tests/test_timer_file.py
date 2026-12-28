import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import kept_file, timer_file
from openskydive_bridge.commands.timers import Request, parse

NOW = datetime(2026, 12, 27, 21, 0)
NOTE = "Call Mia"


def run(path: Path, words: str) -> timer_file.Result:
    request = parse(words)
    assert request is not None
    return timer_file.execute(path, request, NOW, lambda: True)


def test_timer_alarm_and_reminder_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    assert run(path, "list timers").count == 0
    assert not path.exists()
    assert run(path, "set a timer for ten minutes").count == 1
    assert run(path, "how long is left?").seconds == 600
    assert run(path, "设置上午六点半的闹钟").count == 2
    result = run(path, "remind me in two hours to " + NOTE)
    assert result.count == 3 and NOTE not in repr(result)
    rows = timer_file.load(path).timers
    assert rows[0].due == int(NOW.timestamp()) + 600
    assert rows[1].at == "2026-12-28T06:30"
    assert rows[2].text == NOTE and rows[2].due == int(NOW.timestamp()) + 7200
    assert len({row.id for row in rows}) == 3
    assert NOTE not in repr(rows)
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    assert run(path, "取消计时器").count == 2
    assert [row.kind for row in timer_file.load(path).timers] == ["alarm", "reminder"]


def test_reads_the_desktop_protocol_and_snoozes_due_alarm(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    path.write_bytes((Path(__file__).parents[2] / "protocol/timers.json").read_bytes())
    original = timer_file.load(path).timers
    assert run(path, "snooze the alarm").count == 3
    first, alarm, last = timer_file.load(path).timers
    assert first == original[0] and last == original[-1]
    assert alarm.id == original[1].id and alarm.at is None
    assert alarm.due == int(NOW.timestamp()) + 540
    assert run(path, "闹钟稍后提醒").status == "not_ringing"


@pytest.mark.parametrize("data", [
    b"broken", b"x" * 65537, b'{"version":2,"timers":[]}', b'{"version":1,"timers":[{"kind":"timer","id":"a"}]}',
    b'{"version":1,"timers":[{"kind":"alarm","id":"a","at":"2026-02-31T12:15"}]}',
    b'{"version":1,"timers":[{"kind":"timer","id":"a","due":1},{"kind":"timer","id":"a","due":2}]}',
    b'{"version":1,"timers":[{"kind":"timer","id":"a","due":1,"at":"2026-02-10T10:00"}]}',
])
def test_unreadable_records_are_never_replaced(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "timers.json"
    path.write_bytes(data)
    with pytest.raises(timer_file.Unreadable):
        run(path, "timer for 3 minutes")
    assert path.read_bytes() == data


def test_no_silent_replacement_or_ambiguous_cancellation(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    assert run(path, "stop the timer").status == "missing"
    for count in range(1, 21):
        assert run(path, "倒计时30秒").count == count
    original = path.read_bytes()
    assert run(path, "stop the timer").status == "ambiguous"
    assert run(path, "how long is left?").status == "ambiguous"
    assert run(path, "timer for 5 seconds").status == "full"
    assert path.read_bytes() == original


def test_stop_removes_the_last_entry(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "倒计时三分钟")
    assert run(path, "stop the timer").count == 0
    assert not path.exists()


def test_cancellation_prevents_storage(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    request = parse("remind me in 5 minutes to call Mia")
    assert request is not None
    with pytest.raises(InterruptedError):
        timer_file.execute(path, request, NOW, lambda: False)
    assert not path.exists()


def test_failure_does_not_replace_existing_records_or_leave_a_partial_copy(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "timers.json"
    run(path, "timer for ten minutes")
    original = path.read_bytes()
    monkeypatch.setattr(kept_file.os, "replace", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        run(path, "remind me in 10 minutes to " + NOTE)
    assert path.read_bytes() == original
    assert {p.name for p in tmp_path.iterdir()} == {"timers.json", "timers.lock"}


def test_lock_deadline_and_retry_do_not_drop_alarms(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "timers.json"
    run(path, "set an alarm for 20:59")
    original = path.read_bytes()
    assert timer_file.load(path).timers[0].at == "2026-12-28T20:59"
    with path.with_suffix(".lock").open("a+b") as owner:
        release = timer_file._hold(owner)
        try:
            with monkeypatch.context() as patch:
                timer = Mock()
                timer.monotonic.side_effect = [10.0, 10.1, 11.999, 12.0]
                patch.setattr(timer_file, "time", timer)
                with pytest.raises(TimeoutError):
                    run(path, "timer for 10 minutes")
                timer.sleep.assert_called_once_with(pytest.approx(0.001))
        finally:
            release()
    assert path.read_bytes() == original
    assert run(path, "timer for 10 minutes").count == 2


def test_permission_lost_before_replacement_keeps_the_current_schedule(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "timer for 3 minutes")
    contents = path.read_bytes()
    request = parse("remind me in 5 minutes to call Mia")
    assert request is not None
    with pytest.raises(InterruptedError):
        timer_file.execute(path, request, NOW, lambda: len(list(tmp_path.iterdir())) == 2)
    assert path.read_bytes() == contents
    assert len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("at", ["2026-12-27T21:00", "2026-12-27T20:59"])
def test_snooze_an_alarm_that_is_due(tmp_path: Path, at: str) -> None:
    path = tmp_path / "timers.json"
    alarm = timer_file.Entry(id="id", kind="alarm", at=at)
    path.write_text(timer_file.Schedule(version=1, timers=[alarm]).model_dump_json(exclude_none=True))
    assert run(path, "snooze the alarm").status == "ok"
    assert timer_file.load(path).timers[0].due == int(NOW.timestamp()) + 540


def test_legacy_record_without_text_and_exact_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    raw = b'{"version":1,"timers":[{"id":"item","kind":"timer","due":1}]}'
    path.write_bytes(raw.ljust(65536))
    assert timer_file.load(path).timers[0].text == ""
    assert run(path, "how long is left?").seconds == 0
    path.write_bytes(raw.ljust(65537))
    with pytest.raises(timer_file.Unreadable):
        timer_file.load(path)


def test_alarm_for_current_minute_means_tomorrow(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "set an alarm for 21:00")
    run(path, "set an alarm for 21:01")
    assert [timer.at for timer in timer_file.load(path).timers] == ["2026-12-28T21:00", "2026-12-27T21:01"]


def test_desktop_receives_one_time_field_per_entry(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "timer for one second")
    run(path, "set an alarm for 6 am")
    first, second = json.loads(path.read_text())["timers"]
    assert set(first) == {"id", "kind", "due", "text"}
    assert set(second) == {"id", "kind", "at", "text"}


def test_incomplete_duration_request_cannot_write_a_schedule(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    with pytest.raises(ValueError):
        timer_file.execute(path, Request(kind="timer"), NOW, lambda: True)
    assert not path.exists()


def test_last_second_before_alarm_cannot_snooze_it(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "set an alarm for 21:01")
    request = parse("snooze the alarm")
    assert request is not None
    outcome = timer_file.execute(path, request, NOW.replace(second=59), lambda: True)
    assert outcome.status == "not_ringing"


@pytest.mark.parametrize("data", [
    b'{"version":1,"timers":[{"id":"a","kind":"timer","due":null}]}',
    b'{"version":1,"timers":[{"id":"a","kind":"alarm","at":null}]}',
    b'{"version":true,"timers":[]}', b'{"version":1.0,"timers":[]}',
    b'{"version":1,"timers":[{"id":"a","kind":"timer","due":1}],"timers":[]}',
    b'{"version":1,"timers":[{"id":"a","kind":"timer","due":1,"due":2}]}',
    b'{"version":1,"timers":[{"id":"a","kind":"timer","due":1,"at":null}]}',
    b'{"version":1,"timers":[{"id":"a","kind":"alarm","due":null,"at":"2026-12-27T06:30"}]}',
    b'{"version":1,"timers":[{"id":"a","kind":"timer","due":1,"text":"\\udc00"}]}',
    b'\xff\xfe', b'[' * 1600 + b']' * 1600,
])
def test_unreadable_json_stays_intact(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "timers.json"
    path.write_bytes(data)
    with pytest.raises(timer_file.Unreadable):
        run(path, "timer for 10 minutes")
    assert path.read_bytes() == data


def test_snooze_compares_the_wall_clock_before_rounding(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"
    run(path, "set an alarm for 21:01")
    request = parse("snooze the alarm")
    assert request is not None
    outcome = timer_file.execute(path, request, NOW.replace(second=59, microsecond=500000), lambda: True)
    assert outcome.status == "not_ringing"


def test_lock_deadline_expires_before_another_attempt(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "timers.json"
    clock = Mock()
    clock.monotonic.side_effect = [10.0, 10.0, 11.999, 12.0]
    take = Mock(side_effect=[BlockingIOError, Mock()])
    monkeypatch.setattr(timer_file, "time", clock)
    monkeypatch.setattr(timer_file, "_hold", take)
    with pytest.raises(TimeoutError):
        run(path, "timer for 3 minutes")
    take.assert_called_once()
    clock.sleep.assert_called_once_with(pytest.approx(0.001))
    assert not path.exists()


@pytest.mark.parametrize("month,day,hour,offset", [(3, 8, 2, -4), (11, 1, 1, -5)])
def test_alarm_uses_wall_time_across_clock_changes(month: int, day: int, hour: int, offset: int) -> None:
    stamp = datetime(2026, month, day, hour, 30)
    alarm = timer_file.Entry(id="clock", kind="alarm", at=stamp.strftime(timer_file.STAMP))
    zone = timezone(timedelta(hours=offset))
    assert alarm.remaining(stamp.replace(tzinfo=zone, fold=1)) == 0
    assert alarm.remaining(stamp.replace(tzinfo=zone, minute=29, second=59, microsecond=500000)) == 1


@pytest.mark.parametrize("hour,status", [(5, "not_ringing"), (6, "ok"), (7, "ambiguous")])
def test_snooze_chooses_only_a_single_due_alarm(tmp_path: Path, hour: int, status: str) -> None:
    path = tmp_path / "timers.json"
    run(path, "set an alarm for 06:30")
    run(path, "set an alarm for 07:30")
    request = parse("snooze the alarm")
    assert request is not None
    now = datetime(2026, 12, 28, hour, 30)
    before = timer_file.load(path).timers
    result = timer_file.execute(path, request, now, lambda: True)
    assert result.status == status
    first, second = timer_file.load(path).timers
    assert second == before[1]
    if status == "ok":
        assert first.due == int(now.timestamp()) + 540
    else:
        assert first == before[0]


@pytest.mark.parametrize("words,delay", [
    ("timer for 1 second", 1), ("两分钟后提醒我出门", 120), ("snooze the alarm", 540),
])
def test_relative_deadlines_never_round_down(tmp_path: Path, words: str, delay: int) -> None:
    path = tmp_path / "timers.json"
    now = NOW.replace(microsecond=990000)
    request = parse(words)
    assert request is not None
    if request.kind == "snooze":
        run(path, "set an alarm for 21:01")
        now += timedelta(minutes=1)
    result = timer_file.execute(path, request, now, lambda: True)
    assert result.status == "ok"
    assert timer_file.load(path).timers[0].due == int(now.timestamp()) + 1 + delay


@pytest.mark.parametrize("offsets,status", [
    ([], "missing"), ([1], "not_ringing"), ([-1, 0], "ambiguous"), ([0, 1], "ok"),
])
def test_snooze_timer_excludes_ringing_alarms_and_future_timers(tmp_path: Path, offsets: list[int], status: str) -> None:
    path = tmp_path / "timers.json"
    epoch = int(NOW.timestamp())
    items = [timer_file.Entry(id="a", kind="alarm", due=epoch)]
    items.extend(timer_file.Entry(id=str(n), kind="timer", due=epoch + n) for n in offsets)
    path.write_text(timer_file.Schedule(version=1, timers=items).model_dump_json(exclude_none=True))
    assert run(path, "snooze the timer").status == status
    if status == "ok":
        items[1] = items[1].model_copy(update={"due": epoch + 540})
    assert timer_file.load(path).timers == items
