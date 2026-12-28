"""Questions that a clock or arithmetic answers: which words they are, what is answered, and what is for the model."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pytest

from openskydive_bridge import commands, session as session_mod
from openskydive_bridge.commands.answers import converted, written
from openskydive_bridge.commands.sound import Sound
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import answer, match
from openskydive_bridge.local_agent import ANSWERS_WITHIN_S
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp, Scope
from openskydive_bridge.session import Session
from openskydive_bridge.undo_log import Field
from tests.test_commands import CHROME
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for


def clock() -> datetime:
    return datetime(2026, 12, 6, 16, 4)


@pytest.mark.parametrize("words, answered", (
    ("What time is it?", "It is 16:04."), ("what's the time now", "It is 16:04."), ("现在几点了？", "现在是 16:04。"),
    ("what day is it today?", "Today is Sunday, 2026-12-06."), ("what's the date", "Today is Sunday, 2026-12-06."),
    ("今天星期几", "今天是 2026 年 12 月 6 日，星期日。"),
    ("What is 12 times 7?", "84."), ("12*7", "84."), ("12 plus 7", "19."), ("3 - 5 =", "-2."), ("3-5=", "-2."), ("10 divided by 4", "2.5."),
    ("minus 3 minus minus 5", "2."), ("what is 1 / 3", "0.333333."), ("how much is 3 - 5?", "-2."), ("1 / 4 =", "0.25."), ("1,25 + 1", "2.25."), ("0.1 + 0.2", "0.3."), ("1,5 + 1", "2.5."), ("0 times -5", "0."),
    ("what is 12 x 7", "84."), ("calculate 100/4", "25."), ("work out 9-11", "-2."), ("12乘以7等于多少？", "84。"), ("7-2等于几", "5。"), ("6 multiplied by 7", "42."),
    ("1000000 times 5", "5000000."), ("999999999999 * 999999999999", "999999999998000000000001."),
    ("15 % of 80", "12."), ("what's 7.5 percent of 200?", "15."), ("80的百分之15是多少", "12。"), ("80的15%", "12。"),
    ("convert 5 miles to km", "8.04672 km."), ("5 miles in km", "8.04672 km."), ("how much is 100 fahrenheit in celsius?", "37.777778 °C."),
    ("20 °C in °F", "68 °F."), ("20 degrees celsius in fahrenheit", "68 °F."), ("20℃等于多少℉", "68 °F。"), ("5公里是多少英里", "3.106856 mi。"),
    ("1 mL to L", "0.001 l."), ("calculate 12×7", "84."), ("12 × 7 =", "84."),
    ("2 hours in minutes", "120 min."), ("48 hours in days", "2 d."),
))
def test_what_is_answered(words, answered):
    assert answer(words, None, clock, after_the_model=False) == answered


@pytest.mark.parametrize("words", (
    "what is 7 / 0", "7 divided by 0", "5 miles in kilos", "5 celsius in km", "what time is it in Tokyo tomorrow", "what is the meaning of life", "12 times", "1 2 3", "5",
    "1 Mm to m", "1 ML to L", "5 m in Mm", "5 litres in ML", "1920×1080", "800 × 600",
    "3 - 5", "10 - 12", "9 / 11", "24 / 7", "555 - 1234", "1 / 3", "how much is 24/7", "1,5000 + 1", "12,3456 + 1",
    "24/7", "9/11", "what is 9/11?", "what is 24/7", "7-11", "2026-12", "1920x1080", "1920 x 1080", "what is 1920x1080", "3-2",
    "1,500 + 200", "what is 10% of 1,500", "1,234.5 + 1", "5² + 3", "½ + 1", "5公里是英里",
    "12 *\n7", "12 *\r7", f"12 *{' ' * 76}7", "①+②",
    "don't tell me what time it is", "what is 12 times 7 and why", "set a timer for 5 minutes", "what's the time and the date",
))
def test_what_is_for_the_model(words):
    assert answer(words, None, clock, after_the_model=False) is None


@pytest.mark.parametrize("words, can_mean_it", (
    ("what's the date?", True), ("what is the time?", True), ("几点?", True), ("几点了", True), ("what time is it?", False), ("what's the time now", False),
    ("what's the date today", False), ("what's today's date", False), ("what day is it", False), ("现在几点", False), ("今天几号", False), ("12 * 7", False)))
def test_the_date_of_what_the_model_just_told_is_for_the_model(words, can_mean_it):
    assert answer(words, None, clock, after_the_model=False) is not None
    assert (answer(words, None, clock, after_the_model=True) is None) is can_mean_it


def test_the_longest_request_that_is_one():
    assert answer(f"12 *{' ' * 75}7", None, clock, after_the_model=False) == "84."


@pytest.mark.parametrize("day, name, chinese", [
    (7, "Monday", "一"), (8, "Tuesday", "二"), (9, "Wednesday", "三"), (10, "Thursday", "四"), (11, "Friday", "五"), (12, "Saturday", "六"),
    (13, "Sunday", "日")])
def test_every_day_of_the_week(day, name, chinese):
    said = [answer("what's today's date", language, lambda: datetime(2026, 12, day), after_the_model=False) for language in ("English", "Chinese")]
    assert said == [f"Today is {name}, 2026-12-{day:02}.", f"今天是 2026 年 12 月 {day} 日，星期{chinese}。"]


@pytest.mark.parametrize("value, text", (
    ("12.500000", "12.5"), ("100", "100"), ("0", "0"), ("-0", "0"), ("0.0000001", "0.0000001"), ("0.00000123456789", "0.00000123457"),
    ("1.23456789", "1.234568"), ("0.99999999", "1"), ("-0.5", "-0.5")))
def test_a_number_is_written_short(value, text):
    assert written(Decimal(value)) == text


@pytest.mark.parametrize("value, unit, wanted, result", (
    (20, "°C", "°F", 68), (68, "°F", "°C", 20), (5, "°C", "°C", 5), (1, "°C", "m", None), (1, "m", "°F", None), (1, "m", "kg", None),
    (1, "km", "m", 1000), (1, "lb", "g", Decimal("453.59237")), (1, "d", "h", 24), (1, "l", "ml", 1000)))
def test_units(value, unit, wanted, result):
    assert converted(Decimal(value), unit, wanted) == result


def test_no_sentence_is_both_a_shortcut_and_a_question():
    assert all(answer(words, None, clock, after_the_model=False) is None and match(words) is not None for words in ("next tab", "scroll down", "undo", "tab 3"))
    assert all(match(words) is None for words in ("what time is it?", "12 * 7", "5 miles in km"))
    assert not commands.ALL.keys() & commands.QUESTIONS.keys()


@dataclass
class Told:
    mode: str = "act"
    scope: Scope = EveryApp()
    confirm_all: bool = False
    instant: bool = True
    sound: Sound | None = None

    def __post_init__(self) -> None:
        self._events, self.kinds, self.said = [], [], []
        self.planner, self.desktop = RecordingPlanner(), FakeDesktop()
        self.session = Session(self.planner, lambda _: None, confirm=True, confirm_all=self.confirm_all, scope=self.scope, instant=self.instant,
                               driving=Driving(self.desktop, lambda _: None), instant_target=lambda: CHROME)
        if self.sound is not None:
            self.session.use_output(lambda: self.sound)
        self.session._emit = self.session._to_the_app(_auto_ack_keys(self.session, self._events))

    async def says(self, *requests: str) -> "Told":
        try:
            for words in requests:
                self._events.clear()
                await self.session.handle(Command("follow_up" if self.said else "start", {"task": "t", "text": words, "mode": self.mode}))
                ended = await _wait_for(self._events, "done", "failed", "incomplete", timeout=ANSWERS_WITHIN_S + 1)
                self.kinds += [event.type for event in self._events]
                self.said.append(ended.fields.get("summary") or ended.fields["reason"])
                self.detail = ended.fields.get("detail")
            self.kept = [field.before for field in self.session._undo.fields]
        finally:
            await self.session.close()
        return self


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ({}, {"mode": "dry"}, {"mode": "guide"}, {"scope": OneApp("Notes")}, {"confirm_all": True}))
@pytest.mark.parametrize("words", ("What is 12 times 7?", "calculate 12 times 7"))
async def test_an_answer_needs_no_model_no_step_and_no_question(held, words):
    told = await Told(**held).says(words)
    assert (told.said, told.planner.queries, told.desktop.calls) == (["84."], [], [])
    assert not {"confirm", "step", "task_model"} & set(told.kinds)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, options", (("What is 12 times 7?", {"instant": False}), ("what is 7 / 0", {})))
async def test_what_is_turned_off_or_cannot_be_worked_out_is_for_the_model(words, options):
    told = await Told(**options).says(words)
    assert len(told.planner.queries) == 1 and words in told.planner.queries[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ("_private", "_brain_stopped"))
async def test_while_the_app_keeps_the_request_from_the_brain_nothing_is_answered(held):
    told = Told()
    setattr(told.session, held, True)
    assert "84." not in (await told.says("What is 12 times 7?")).said


@pytest.mark.asyncio
async def test_words_that_are_still_being_said_are_no_question_yet():
    told = Told()
    await told.session.handle(Command("start", {"task": "t", "text": "What is 12 times 7?", "mode": "act", "early": True}))
    await told.says("zoom out")
    assert len(told.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("words, keys, asked", (("copy that", 1, 1), ("zoom out", 2, 0)))
async def test_words_that_can_mean_the_answer_go_to_the_model_right_after_it(words, keys, asked):
    told = await Told().says("zoom in", "What is 12 times 7?", words)
    assert (len(told.desktop.calls), len(told.planner.queries)) == (keys, asked)


@pytest.mark.asyncio
@pytest.mark.parametrize("before, asked", (("read me the invoice", 2), ("zoom in", 0), ("what time is it?", 0)))
async def test_right_after_the_models_turn_the_date_can_be_that_of_its_answer(before, asked):
    assert len((await Told().says(before, "what's the date?")).planner.queries) == asked


@pytest.mark.asyncio
async def test_what_the_request_before_an_answer_typed_can_still_be_put_back():
    told = Told()
    told.session._undo.add(Field("Shop", ("text field Name",), "Orders", "before", "Ada", (0, 5)))
    await told.says("What is 12 times 7?")
    assert told.kept == ["before"]
