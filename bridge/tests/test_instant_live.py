"""How qa/live/instant_live.py says commands to the bridge and judges them, with a made-up bridge, browser and clock."""

import json
import os
import queue
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tests import live_path  # noqa: F401 - makes qa/live importable
from instant_commands import STEPS, Step, Tab, Window, nothing, scrolls_a_page, shows
import instant_browser
import instant_live
from instant_live import Clock, Film, Session, ending_in, lines_for, reply_to, say_all, told, warm_up

ONE, TWO = Window(("a", "b"), Tab("One", width=900)), Window(("a", "b"), Tab("Two", width=900))
DONE = {"type": "done", "summary": "Switched."}


class Time:
    def __init__(self) -> None:
        self.at = 100.0
        self.clock = Clock(lambda: self.at, self.sleep)

    def sleep(self, seconds: float) -> None:
        self.at += seconds


class FakeBridge:
    """Answers each request with the next list of events; ``None`` in it is a silence until the time is up."""

    event_takes_s = 1.5

    def __init__(self, time: Time, *answers: list) -> None:
        self.sent, self._answers, self._events, self._time = [], list(answers), [], time
        self.q = SimpleNamespace(get=self._get)

    def send(self, msg: dict) -> None:
        self.sent.append(msg)
        if msg["type"] in ("start", "follow_up"):
            self._events = list(self._answers.pop(0))

    def _get(self, timeout: float) -> tuple[float, str]:
        event = self._events.pop(0) if self._events else None
        self._time.at += timeout if event is None else self.event_takes_s
        if event is None:
            raise queue.Empty
        return self._time.at, json.dumps(event)


class FakeBrowser:
    def __init__(self, *windows: Window, others: tuple = ((),)) -> None:
        self._windows, self._others = list(windows), list(others)

    def window(self) -> Window:
        return self._windows.pop(0) if len(self._windows) > 1 else self._windows[0]

    closed = 0

    def close_others(self) -> None:
        self.closed, self._others = self.closed + 1, [()]

    def extra_rows(self) -> tuple[bool, ...]:
        return (False, True, True)

    def back_to_the_page(self, before: tuple[bool, ...]) -> None:
        assert before == (False, True, True)
        self.returned = getattr(self, "returned", 0) + 1

    def give_the_keyboard(self, control: str) -> None:
        self.given = (control, len(self._windows))

    def others(self) -> list[tuple]:
        return list(self._others.pop(0) if len(self._others) > 1 else self._others[0])


def session(time: Time, bridge: FakeBridge, browser: FakeBrowser, log=lambda line: None, model=None, closes=True) -> Session:
    return Session(bridge, browser, model or SimpleNamespace(requests=[]), time.clock, log, closes)


@pytest.mark.parametrize("event, asks, reply", (
    ({"type": "keys", "active": True}, False, {"type": "keys_ready", "task": "instant"}),
    ({"type": "keys", "active": False}, False, None),
    ({"type": "confirm", "id": "c1"}, True, {"type": "answer", "task": "instant", "id": "c1", "allow": True}),
    ({"type": "confirm", "id": "c1"}, False, None),
    (DONE, True, None),
))
def test_what_the_app_sends_back(event, asks, reply):
    assert reply_to(event, asks) == reply


@pytest.mark.parametrize("event, asks, ending", (
    (DONE, False, ("done", "Switched.")),
    (DONE, True, ("done, and it did not ask first", "Switched.")),
    ({"type": "confirm", "question": "Close it?"}, False, ("a question: Close it?", "")),
    ({"type": "confirm", "question": "Close it?"}, True, None),
    ({"type": "paused", "reason": "your mouse"}, False, ("a pause: your mouse", "")),
    ({"type": "failed", "reason": "no driver"}, False, ("failed: no driver", "")),
    ({"type": "thinking"}, False, None),
))
def test_how_a_command_ends(event, asks, ending):
    assert ending_in(event, asks) == ending


def test_the_first_command_starts_a_task_and_the_next_follows_it():
    step = Step("next tab", shows("Two"), mode="dry")
    assert lines_for(step, None) == [{"type": "start", "task": "instant", "text": "next tab", "mode": "dry"}]
    assert lines_for(step, ("zoom in", "Zoomed.")) == [
        {"type": "set_mode", "mode": "dry"},
        {"type": "follow_up", "task": "instant", "text": "next tab", "previous_request": "zoom in", "previous_summary": "Zoomed."}]


def test_a_command_that_worked():
    time, log = Time(), []
    bridge = FakeBridge(time, [{"type": "keys", "active": True}, DONE], [DONE])
    said = session(time, bridge, FakeBrowser(ONE, ONE, TWO), log.append)
    row = said.say(Step("next tab", shows("Two")))
    assert row == {"words": "next tab", "keyboard_in": "", "mode": "act", "faults": [], "seconds": 3.0, "said": "Switched.", "model_calls": 0,
                   "front": {**vars(TWO.front)}}
    assert [json.loads(line)["type"] for line in log] == ["keys", "done"] and all(line.endswith("\n") for line in log)
    said.say(Step("next tab", shows("Two")))
    assert [line["type"] for line in bridge.sent] == ["start", "keys_ready", "set_mode", "follow_up"]
    assert bridge.sent[-1]["previous_summary"] == "Switched."


def test_a_question_is_answered_once():
    time, ask = Time(), {"type": "confirm", "id": "c", "question": "Close it?"}
    bridge = FakeBridge(time, [ask, DONE], [ask, ask])
    said = session(time, bridge, FakeBrowser(ONE))
    closes = Step("close this tab", shows("One"), asks=True)
    assert said.say(closes)["faults"] == []
    assert said.say(closes)["faults"] == ["it ended with a question: Close it?"]
    assert [line["type"] for line in bridge.sent].count("answer") == 2


def test_a_small_window_of_chromes_is_closed_after_its_command():
    time, browser = Time(), FakeBrowser(ONE)
    said = session(time, FakeBridge(time, [DONE], [DONE]), browser)
    said.say(Step("a", nothing))
    assert not hasattr(browser, "returned")
    said.say(Step("b", nothing, opens_a_bubble=True))
    assert browser.returned == 1


def test_warm_up_returns_to_the_page_after_resetting_zoom() -> None:
    time, browser = Time(), FakeBrowser(ONE)
    warm_up(session(time, FakeBridge(time, [DONE]), browser))
    assert browser.returned == 1


@pytest.mark.parametrize("words", ["zoom in", "放大", "zoom out", "reset zoom", "缩小", "恢复默认大小"])
def test_each_zoom_returns_to_the_page_before_the_next_command(words: str) -> None:
    time, browser = Time(), FakeBrowser(ONE)
    step = next(item for item in STEPS if item.words == words)
    session(time, FakeBridge(time, [DONE]), browser).say(step)
    assert browser.returned == 1


def test_a_small_window_stays_where_openskydive_goes_past_it():
    time, browser = Time(), FakeBrowser(ONE)
    session(time, FakeBridge(time, [DONE]), browser, closes=False).say(Step("b", nothing, opens_a_bubble=True))
    assert not hasattr(browser, "returned")


def test_the_control_gets_the_keyboard_before_the_command_and_is_named():
    time, browser = Time(), FakeBrowser(ONE, ONE, TWO)
    said = session(time, FakeBridge(time, [DONE], [DONE]), browser)
    row = said.say(Step("next tab", shows("Two"), keyboard_in="slider"))
    assert browser.given == ("slider", 2)  # only the window as the run began was looked at
    assert told(3, row) == "PASS  3 'next tab' (act, keyboard in: slider) 1.50 s: Switched."
    browser.given = None
    assert told(4, said.say(Step("a", nothing))).startswith("PASS  4 'a' (act) 1.50 s") and browser.given is None


def test_a_bridge_that_says_nothing_ends_after_forty_seconds():
    time = Time()
    said = session(time, FakeBridge(time, [None]), FakeBrowser(ONE))
    assert said.ending(asks=False) == ("nothing within the time", "") and time.at == 140.0


def test_events_without_an_end_do_not_go_on_for_ever():
    time = Time()
    bridge = FakeBridge(time, [{"type": "thinking"}] * 100)
    bridge.send({"type": "start"})
    assert session(time, bridge, FakeBrowser(ONE)).ending(asks=False)[0] == "nothing within the time"
    assert time.at == 140.5  # the event that began before the end


def test_an_end_that_comes_when_the_time_is_up_is_too_late():
    time = Time()
    bridge = FakeBridge(time, [{"type": "thinking"}] * 4 + [DONE])
    bridge.event_takes_s = 10
    bridge.send({"type": "start"})
    assert session(time, bridge, FakeBrowser(ONE)).ending(asks=False)[0] == "nothing within the time"


def test_the_log_can_be_read_in_chinese():
    time, log = Time(), []
    bridge = FakeBridge(time, [{"type": "done", "summary": "已放大。"}])
    session(time, bridge, FakeBrowser(ONE), log.append).say(Step("放大", nothing))
    assert "已放大。" in log[0]


@pytest.mark.parametrize("step, windows, waited, right", (
    (Step("x", shows("Two")), (ONE, ONE, ONE, TWO), 0.125, True),
    (Step("x", shows("Two")), (ONE,), 8.0, False),
    (Step("x", nothing), (ONE,), 1.0, True),
    (Step("x", nothing), (ONE, ONE, ONE, TWO), 1.0, False),
))
def test_how_long_the_page_is_watched(step, windows, waited, right):
    time = Time()
    said = session(time, FakeBridge(time, [DONE]), FakeBrowser(ONE, *windows))
    row = said.say(step)
    assert (row["faults"] == []) is right
    assert time.at - 101.5 == waited


def test_the_model_and_the_other_window_count():
    time, model = Time(), SimpleNamespace(requests=["before"])
    browser = FakeBrowser(ONE, others=((("Other", 1),), (("Other", 2),)))
    said = session(time, FakeBridge(time, [DONE]), browser, lambda line: model.requests.append(line), model)
    row = said.say(Step("x", nothing))
    assert row["faults"] == ["another window changed", "the model was asked 1 time(s)"] and row["model_calls"] == 1


def picture() -> Image.Image:
    return Image.new("RGBA", (1920, 1200), "red")


def test_every_command_leaves_a_line_and_a_picture(tmp_path, capsys):
    time = Time()
    said = session(time, FakeBridge(time, [DONE], [DONE], [DONE]), FakeBrowser(ONE))
    film = Film(picture, 0.25)
    film.frames = [picture()] * 3
    steps = [Step("a", nothing), Step("下一个", shows("Two")), Step("b", shows("Two"))]
    assert say_all(said, steps, film, picture, tmp_path) == ["下一个", "b"]
    rows = [json.loads(line) for line in (tmp_path / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["words"] for row in rows] == ["a", "下一个", "b"] and rows[0]["film_from_s"] == 0.75
    assert "下一个" in (tmp_path / "steps.jsonl").read_text(encoding="utf-8")
    assert Image.open(tmp_path / "03.png").size == (960, 600)
    assert capsys.readouterr().out.splitlines()[:2] == [
        "PASS  1 'a' (act) 1.50 s: Switched.", "FAIL  2 '下一个' (act) 1.50 s: One is showing, not Two"]


def test_two_faults_are_both_told():
    row = {"faults": ["a", "b"], "words": "x", "keyboard_in": "", "mode": "act", "seconds": 1, "said": "Done."}
    assert told(12, row) == "FAIL 12 'x' (act) 1.00 s: a; b"


def test_the_film_shows_the_screen_until_it_is_saved(tmp_path):
    colours = iter(["red", "green", "blue"] * 1000)
    film = Film(lambda: Image.new("RGB", (1920, 1200), next(colours)), 0.01)
    assert film.daemon and film.seconds == 0
    film.start()
    while len(film.frames) < 4:
        pass
    film.save(tmp_path / "film.gif")
    count = len(film.frames)
    saved = Image.open(tmp_path / "film.gif")
    assert (saved.n_frames, saved.size, saved.info["duration"], saved.info["loop"]) == (count, (960, 600), 10, 0)
    assert not film.is_alive() and film.seconds == round(count * 0.01, 2)


def test_no_picture_is_no_film(tmp_path):
    film = Film(picture, 60)
    film.start()
    film.save(tmp_path / "film.gif")
    assert not (tmp_path / "film.gif").exists()




LATE = {"type": "failed", "reason": "took too long"}


@pytest.mark.parametrize("answers, tries, last", (
    (([DONE],), 1, "warm-up: PASS  1"),
    (([LATE], [LATE], [DONE]), 3, "warm-up: PASS  3"),
    (([LATE], [LATE], [LATE]), 3, "warm-up: FAIL  3 'reset zoom' (act) 1.50 s: it ended with failed: took too long"),
))
def test_the_driver_is_warmed_up_until_a_command_works_or_three_times(capsys, answers, tries, last):
    time = Time()
    bridge = FakeBridge(time, *answers)
    warm_up(session(time, bridge, FakeBrowser(ONE)))
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == tries and lines[-1].startswith(last)
    assert [line["type"] for line in bridge.sent].count("follow_up") == tries - 1

@pytest.mark.parametrize(("final", "valid"), [(900, False), (510, True)])
def test_scroll_distance_after_animation(final: int, valid: bool) -> None:
    def at(offset: int) -> Window:
        return Window(("a", "b"), Tab("Two", scroll=offset, view=600))

    time = Time()
    browser = FakeBrowser(at(0), at(0), *([at(400)] * 14), at(final))
    said = session(time, FakeBridge(time, [DONE]), browser)
    row = said.say(Step("scroll down", scrolls_a_page("down"), keyboard_in="slider"))
    assert (not row["faults"]) == valid
    assert row["front"]["scroll"] == final
    assert time.at == 103.375

def test_continuous_scrolling_has_a_deadline() -> None:
    time = Time()
    windows = [Window(("a", "b"), Tab("Two", scroll=i, view=600)) for i in range(400, 600)]
    before = Window(("a", "b"), Tab("Two", view=600))
    browser = FakeBrowser(before, before, *windows)
    said = session(time, FakeBridge(time, [DONE]), browser)
    with pytest.raises(RuntimeError, match="kept scrolling"):
        said.say(Step("scroll down", scrolls_a_page("down"), keyboard_in="slider"))
    assert time.at == 109.5


@pytest.mark.parametrize("changed", ["value", "text", "other", "none"])
def test_scroll_records_the_graded_frame_and_any_observed_side_effect(changed: str) -> None:
    def at(offset: int, value: str) -> Window:
        return Window(("a", "b"), Tab("Two", scroll=offset, view=600, values=value))

    before, after = at(0, "50"), at(450, "50")
    middle = at(450, "40") if changed == "value" else after
    if changed == "text":
        middle = Window(("a", "b"), Tab("Two", scroll=450, view=600, values="50", text="changed"))
    others = ((), (), (("Other", 100),), ()) if changed == "other" else ((),)
    browser = FakeBrowser(before, before, after, middle, *([after] * 15), at(900, "50"), others=others)
    time = Time()
    row = session(time, FakeBridge(time, [DONE]), browser).say(Step("scroll down", scrolls_a_page("down"), keyboard_in="number"))
    assert bool(row["faults"]) == (changed != "none")
    assert row["front"]["scroll"] == 450


def test_a_command_that_is_alone_is_said_after_the_other_window_closed():
    time = Time()
    browser = FakeBrowser(ONE, others=(("Other",),))
    said = session(time, FakeBridge(time, [DONE], [DONE]), browser)
    said.say(Step("a", nothing))
    assert browser.closed == 0
    assert said.say(Step("b", nothing, alone=True))["faults"] == [] and browser.closed == 1


@pytest.mark.parametrize("minute,valid", [(29, False), (30, True), (31, True), (32, False)])
def test_calendar_reply_uses_the_minute_of_the_command(monkeypatch: pytest.MonkeyPatch, minute: int, valid: bool) -> None:
    times = iter(datetime(2026, 6, 30, 16, value, tzinfo=timezone.utc) for value in (30, 31))
    monkeypatch.setattr(instant_live, "clock_now", lambda: next(times))
    time = Time()
    reply = {"type": "done", "summary": f"Tokyo, 2026-07-01 01:{minute}."}
    trial = session(time, FakeBridge(time, [reply]), FakeBrowser(ONE))
    trial.model.requests.append("previous request")
    step = next(s for s in STEPS if s.words == "what time is it in Tokyo?")
    assert (not trial.say(step)["faults"]) == valid


def test_trial_enables_forecasts_only_for_the_test_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPENSKYDIVE_WEATHER", "off")
    monkeypatch.setenv(instant_browser.VARIABLE, "original")
    monkeypatch.setattr(instant_browser, "ScriptedModel", lambda replies: SimpleNamespace(env={}, close=lambda: None))
    monkeypatch.setattr(instant_browser, "Film", lambda *args: SimpleNamespace(start=lambda: None, save=lambda path: None))
    monkeypatch.setattr(instant_browser, "Browser", lambda *args: SimpleNamespace(close=lambda: None))

    def observe_launch(out: Path, label: str) -> None:
        assert os.environ["OPENSKYDIVE_WEATHER"] == "met.no"
        assert os.environ[instant_browser.VARIABLE] == str(tmp_path / "logs")
        raise RuntimeError("no bridge for this test")

    monkeypatch.setattr(instant_browser, "Bridge", observe_launch)
    with pytest.raises(RuntimeError, match="no bridge for this test"):
        instant_browser.run(tmp_path, ())
    assert os.environ["OPENSKYDIVE_WEATHER"] == "off"
    assert os.environ[instant_browser.VARIABLE] == "original"
