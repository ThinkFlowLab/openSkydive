from datetime import time

import pytest

from openskydive_bridge.commands.timers import parse


@pytest.mark.parametrize("words,seconds", [
    ("set a timer for ten minutes", 600), ("Start a timer for twenty-five minutes", 1500),
    ("timer for 5 seconds", 5), ("set a timer for one hour", 3600),
    ("set a timer for seven days", 604800), ("set a timer for 604800 seconds", 604800),
    ("设置一个十分钟的计时器", 600), ("设置两小时的倒计时", 7200), ("倒计时30秒", 30),
    ("设置一个七天的计时器", 604800), ("倒计时1秒", 1),
])
def test_timer_duration(words: str, seconds: int) -> None:
    result = parse(words)
    assert result is not None and result.kind == "timer" and result.seconds == seconds


@pytest.mark.parametrize("words,at", [
    ("set an alarm for 06:30", time(6, 30)), ("set an alarm for 7 pm", time(19)),
    ("set an alarm for 12:05 am", time(0, 5)), ("set an alarm for 12 pm", time(12)),
    ("设置下午3点的闹钟", time(15)), ("设置上午六点半的闹钟", time(6, 30)),
    ("设置23:59的闹钟", time(23, 59)), ("设置00:00的闹钟", time(0)),
])
def test_alarm_uses_wall_time(words: str, at: time) -> None:
    result = parse(words)
    assert result is not None and result.kind == "alarm" and result.at == at


@pytest.mark.parametrize("words,text", [
    ("remind me in ten minutes to Call Dr. Wu", "Call Dr. Wu"),
    ("十分钟后提醒我给小王打电话", "给小王打电话"),
])
def test_reminders_keep_case_without_displaying_text(words: str, text: str) -> None:
    result = parse(words)
    assert result is not None and result.kind == "reminder" and result.seconds == 600
    assert result.text == text and text not in repr(result) and text not in str(result)


@pytest.mark.parametrize("words,kind", [
    ("list my timers", "list"), ("查看计时器", "list"), ("how long is left?", "remaining"),
    ("计时器还剩多久", "remaining"), ("stop the timer", "stop"), ("取消计时器", "stop"),
    ("snooze the timer", "snooze_timer"), ("计时器稍后提醒", "snooze_timer"),
    ("snooze the alarm", "snooze"), ("闹钟稍后提醒", "snooze"),
])
def test_explicit_timer_operations(words: str, kind: str) -> None:
    result = parse(words)
    assert result is not None and result.kind == kind


@pytest.mark.parametrize("words", [
    "倒计时一千零十二秒", "倒计时三四万秒", "三四万秒后提醒我去散步", "倒计时三四分钟",
    "timer for zero hundred seconds", "remind me in zero-thousand seconds to call", "倒计时零百秒",
    "snooze the timer and close mail", "不要计时器稍后提醒",
    "stop", "停止", "cancel", "snooze", "set a timer for 604801 seconds", "倒计时八天", "倒计时0秒",
    "set a timer for 0 seconds", "timer for one two seconds", "timer for -2 hours", "timer for 1.5 hours",
    "set a timer for 3 minutes and delete everything", "don't start a timer for one hour",
    "设置两小时的倒计时然后关机", "set a timer for 3 minutes\nstop", "stop the timer in Notes",
    "remind me in 5 minutes to ", "set an alarm for 25:00", "设置23:60的闹钟", "set an alarm for 00:01 am",
    "set an alarm for 13 pm", "set an alarm for 8", "设置下午13点的闹钟", "timer for 1-2 hours",
    "remind me in 1 minute to call\nthen delete", "remind me in 1 hour to " + "x" * 300,
])
def test_bare_stop_compounds_and_invalid_times_are_not_commands(words: str) -> None:
    assert parse(words) is None


def test_alarm_clock_boundaries() -> None:
    first = parse("set an alarm for 1:59 am")
    assert first is not None and first.at == time(1, 59)
    assert parse("set an alarm for 1:60 am") is None
    assert parse("设置下午十十点的闹钟") is None
    assert parse("设置上午0点的闹钟") is None


def test_reminder_length_limit_preserves_the_whole_text() -> None:
    prefix = "remind me in one minute to "
    reminder = prefix.ljust(160, "x")
    result = parse(reminder)
    assert result is not None and result.text == reminder[len(prefix):]
    assert parse(reminder + "x") is None


@pytest.mark.parametrize("words", ["timer for 3 mİnutes", "remind me in 5 mİnutes to call", "timer for 2 ſeconds"])
def test_unrecognized_units_do_not_crash(words: str) -> None:
    assert parse(words) is None
