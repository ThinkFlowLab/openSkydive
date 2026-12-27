from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from openskydive_bridge.commands import answers
from openskydive_bridge.instant import answer
from tests.test_local_answers import Told


def at(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)


@pytest.mark.parametrize("instant,words,expected", [
    ("2026-03-08T06:59", "What time is it in New York?", "New York, 2026-03-08 01:59."),
    ("2026-03-08T07:00", "what's the time in New York", "New York, 2026-03-08 03:00."),
    ("2026-01-01T00:15", "what time is it in Los Angeles", "Los Angeles, 2025-12-31 16:15."),
    ("2026-06-30T16:30", "东京现在几点了？", "东京，2026-07-01 01:30。"),
    ("2026-06-30T16:30", "现在北京时间几点", "北京，2026-07-01 00:30。"),
    ("2026-06-30T16:30", "what is the time in London?", "London, 2026-06-30 17:30."),
    ("2026-12-31T23:59", "how many days until 1 January?", "1 day until 2027-01-01."),
    ("2026-12-27T23:00", "how many days until December 24?", "362 days until 2027-12-24."),
    ("2026-12-24T18:00", "how many days until 24 December", "0 days until 2026-12-24."),
    ("2026-12-27T22:00", "距离2027年1月1日还有几天？", "距离 2027-01-01 还有 5 天。"),
    ("2028-02-28T15:00", "到2月29号还有多少天", "距离 2028-02-29 还有 1 天。"),
    ("2024-03-01T14:00", "how many days until 29 February", "1460 days until 2028-02-29."),
    ("2026-12-24T01:00", "how many days until 24 December 2027?", "365 days until 2027-12-24."),
])
def test_local_calendar(instant: str, words: str, expected: str) -> None:
    assert answer(words, None, lambda: at(instant), after_the_model=True) == expected


@pytest.mark.parametrize("words", [
    "what time is it in Springfield", "what time is it in Tokyo and email me", "What's the time in ../Tokyo", "东京几点，打开邮件",
    "how many days until 31 April", "how many days until 1 January 2020", "how many days until 29 February 2027",
    "how many days until 0 January", "how many days until 01/02", "距离13月1日还有几天", "到0月0日还有几天", "到12月24日还有几天并提醒我",
])
def test_other_questions_reach_the_planner(words: str) -> None:
    assert answer(words, None, lambda: at("2026-02-01"), after_the_model=False) is None


def test_a_missing_zone_leaves_the_question_to_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(zone: str) -> None:
        raise ZoneInfoNotFoundError(zone)
    monkeypatch.setattr(answers, "ZoneInfo", missing)
    assert answer("what time is it in Tokyo", None, datetime.now, after_the_model=False) is None


@pytest.mark.asyncio
async def test_calendar_answers_take_no_input_and_need_no_model() -> None:
    result = await Told().says("what time is it in Tokyo?", "伦敦现在几点", "how many days until 24 December?", "到12月24日还有几天")
    assert result.planner.queries == [] and result.desktop.calls == []
    assert len(result.said) == 4 and result.said[0].startswith("Tokyo, ") and result.said[1].startswith("伦敦，")


def test_a_leap_day_after_a_century_boundary() -> None:
    assert answer("how many days until 29 February", None, lambda: at("2096-03-01"), after_the_model=False) == "2920 days until 2104-02-29."


def test_the_date_range_ends_at_the_last_supported_year() -> None:
    assert answer("how many days until 1 January", None, lambda: at("9999-12-31"), after_the_model=False) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words,reply", [("what time is it in Tokyo", "I could not check the time again."), ("东京几点", "无法重新查询时间。")])
async def test_a_zone_lost_during_the_command_stays_local(monkeypatch: pytest.MonkeyPatch, words: str, reply: str) -> None:
    lookups = iter([True, False])

    def zone(name: str) -> ZoneInfo:
        if next(lookups):
            return ZoneInfo(name)
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(answers, "ZoneInfo", zone)
    result = await Told().says(words)
    assert result.said == [reply] and not result.planner.queries and not result.desktop.calls
