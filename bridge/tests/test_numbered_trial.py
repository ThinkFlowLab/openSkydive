"""How qa/live/numbered_controls.py finds the number on a control and judges a press, with a made-up session and browser."""

import json
import os
import sys
from pathlib import Path

import pytest

from tests import live_path  # noqa: F401 - makes qa/live importable
from instant_commands import Step, Tab, Window
import numbered_controls
from numbered_controls import GONE, Numbers, Trial, steps, twice

ASKED = {"type": "numbers", "id": "a", "marks": [{"n": 1, "x": 100, "y": 50, "w": 9, "h": 9}, {"n": 2, "x": 300, "y": 50, "w": 9, "h": 9}]}


class Page:
    """Says where the named control is, in its own pixels."""

    def __init__(self, x: float, y: float, scale: float) -> None:
        self.place, self.ran = [x, y, scale], []

    def media_probe(self, code: str) -> object:
        self.ran.append(code)
        return self.place


def test_the_app_says_that_every_number_shows_and_nothing_when_they_go():
    numbers = Numbers()
    assert numbers.answer(ASKED) == {"type": "numbers_shown", "id": "a", "shown": [1, 2]}
    assert numbers.answer({"type": "done"}) is None and len(numbers.marks) == 2
    assert numbers.answer({"type": "numbers", "id": "a", "marks": []}) is None and numbers.marks == []


@pytest.mark.parametrize("system, scale, x", (("darwin", 2.0, 295.0), ("win32", 1.5, 200.0), ("linux", 1.0, 310.0)))
def test_a_control_has_the_number_that_is_nearest_to_it(monkeypatch, system, scale, x):
    monkeypatch.setattr(sys, "platform", system)
    numbers = Numbers()
    numbers.answer(ASKED)
    assert numbers.on(Page(x, 50 if system != "win32" else 50 / 1.5, scale), "second twin") == 2


@pytest.mark.parametrize("marks, x", ((ASKED["marks"], 160.5), ([], 150.0)))
def test_a_control_without_a_number_on_it_ends_the_trial(monkeypatch, capsys, marks, x):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(SystemExit, match=f"No number is on second twin, which is at {x * 2:.0f}, 50"):
        Numbers(marks).on(Page(x, 25, 2.0), "second twin")
    assert f"number {2 if marks else 0} of {len(marks)}" in capsys.readouterr().out


def test_a_number_may_be_as_far_off_as_a_windows_frame(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert Numbers(ASKED["marks"]).on(Page(320.0, 50, 1.0), "second twin") == 2


@pytest.mark.parametrize("pressed, wrong", ((("a", "a"), False), (("a",), True), ((), True), (("a", "a", "a"), True), (("a", "b"), True)))
def test_a_double_click_is_two_presses_of_one_control(pressed, wrong):
    before = Window(("t",), Tab("Two"))
    assert bool(twice("a")(before, before, Window(("t",), Tab("Two", pressed=pressed)))) is wrong


class Said:
    """The session: it takes the numbers away with each press, unless ``stays``, and finds the faults it is given."""

    def __init__(self, numbers: Numbers, stays: bool, faults: list[str]) -> None:
        self.numbers, self.stays, self.faults, self.steps = numbers, stays, faults, []

    def say(self, step: Step) -> dict:
        self.steps.append(step)
        if "show" in step.words or "显示" in step.words:
            self.numbers.marks = list(ASKED["marks"])
        elif not self.stays:
            self.numbers.marks = []
        return {"words": step.words, "keyboard_in": "", "mode": step.mode, "seconds": 0.1, "said": "", "faults": list(self.faults)}


@pytest.fixture
def made(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(numbered_controls, "small", lambda picture: picture)
    monkeypatch.setattr(numbered_controls.ImageGrab, "grab", lambda: type("Picture", (), {"save": lambda self, path: path.touch()})())

    def make(stays: bool, faults: list[str]) -> tuple[Trial, Said, Page]:
        numbers = Numbers()
        said, page = Said(numbers, stays, faults), Page(300, 50, 1.0)
        return Trial(said, page, numbers, tmp_path), said, page

    return make


def test_every_press_is_by_the_number_the_control_has(made, tmp_path):
    trial, said, page = made(False, [])
    steps(trial)
    assert trial.failed == 0 and {"click 2", "点击2", "double-click 2", "右击2"} <= {step.words for step in said.steps}
    assert [step.contains for step in said.steps if step.contains in GONE.values()] == [GONE["en"], GONE["zh"]]
    assert sum("marginLeft" in code for code in page.ran) == 2 and len(list(tmp_path.glob("*.png"))) == len(said.steps)
    assert [step.words for step in said.steps if step.asks_model] == ["click 1"]
    assert sum(step.asks for step in said.steps) == 2


def test_on_linux_every_press_is_asked_about(made, monkeypatch):
    trial, said, _ = made(False, [])
    monkeypatch.setattr(sys, "platform", "linux")
    steps(trial)
    pressed = [step for step in said.steps if step.words.startswith(("click", "点击", "double", "右击")) and not step.asks_model and step.contains not in GONE.values()]
    assert len(pressed) == 6 and all(step.asks for step in pressed)
    assert not any(step.asks for step in said.steps if step not in pressed)


@pytest.mark.parametrize("stays, faults", ((True, []), (False, ["wrong"])))
def test_numbers_that_stay_and_faults_fail_the_trial(made, stays, faults):
    trial, _, _ = made(stays, faults)
    for _ in range(2):
        trial.press("show numbers", "second twin", "click {}", asks=False, contains="")
    assert trial.failed == (2 if stays else 4)
    assert said_last(trial)["faults"] == (["the numbers stayed"] if stays else faults)


def test_another_change_can_be_expected_of_a_press(made):
    trial, said, _ = made(False, [])
    change = twice("second twin")
    trial.press("show numbers", "second twin", "click {}", asks=False, contains="", change=change)
    assert said.steps[-1].change is change


def said_last(trial: Trial) -> dict:
    return trial._rows[-1]


class Opened:
    """The browser, the bridge and the model in one: it counts who was closed, and in which order."""

    env = {"MODEL": "stand-in"}

    def __init__(self, name: str, closed: list[str]) -> None:
        self.name, self.closed, self.sent = name, closed, []

    def close(self) -> None:
        self.closed.append(self.name)

    def send(self, message: dict) -> None:
        self.sent.append(message)


@pytest.mark.parametrize("system, small_windows, failed", (("darwin", True, 0), ("win32", False, 3)))
def test_the_run_answers_the_bridge_and_closes_all_it_opened(monkeypatch, tmp_path, system, small_windows, failed):
    closed: list[str] = []
    browser, bridge, model = (Opened(name, closed) for name in ("browser", "bridge", "model"))
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(numbered_controls, "ScriptedModel", lambda replies: model)
    monkeypatch.setattr(numbered_controls, "Browser", lambda flags, clock: browser)

    def bridge_in(out: Path, task: str) -> Opened:
        assert os.environ["MODEL"] == "stand-in" and str(tmp_path) in os.environ[numbered_controls.VARIABLE]
        return bridge

    def session(*given, closes_small_windows: bool) -> str:
        assert closes_small_windows is small_windows
        for event in (ASKED, {"type": "done"}):
            given[-1](json.dumps(event) + "\n")
        return "session"

    monkeypatch.setattr(numbered_controls, "Bridge", bridge_in)
    monkeypatch.setattr(numbered_controls, "Session", session)
    monkeypatch.setattr(numbered_controls, "warm_up", lambda session: None)
    monkeypatch.setattr(numbered_controls, "steps", lambda trial: trial._rows.extend({"faults": ["wrong"]} for _ in range(failed)))
    monkeypatch.setattr(sys, "argv", ["numbered_controls.py", "--out", str(tmp_path / "new" / "out"), "--chrome-flag=--no-sandbox"])
    monkeypatch.setenv("OPENSKYDIVE_TEST_NAMED", "")
    assert numbered_controls.main() == min(failed, 1)
    (tmp_path / "new" / "out" / "events.jsonl").unlink()
    assert numbered_controls.main() == min(failed, 1), "the folder may be there"
    assert closed == ["bridge", "browser", "model"] * 2 and bridge.sent[0]["shown"] == [1, 2] and len(bridge.sent) == 2


def test_it_says_where_to_put_what_it_keeps(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["numbered_controls.py"])
    with pytest.raises(SystemExit):
        numbered_controls.main()
