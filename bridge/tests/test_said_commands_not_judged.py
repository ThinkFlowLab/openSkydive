"""A command that the user said and openSkydive wrote the step for: Normal mode sends it without asking the user or a model.

A button pressed by its name is still judged: what it does is told by the app, not by the command. The buttons of a video
player are not: openSkydive looks for names whose meaning it knows.
"""

import pytest

import openskydive_bridge.aimed_agent as aimed_agent
import openskydive_bridge.session as session_mod
from openskydive_bridge.chords import DELETE_FOR_GOOD
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.runs_commands import Apps
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

from .test_ask_first import DELETES, NOTHING, Judge, judged
from .test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for
from .test_normal_mode import ran
from .test_press_by_name import FRONT, SAVE, Shop
from .test_tick_by_name import CHROME_FRONT, TABS
from .test_undo_agent import Box, bar, kept, shop

DOCS = Target("Google Chrome", window=101, title="Docs", program="chrome")
SILENT = ""  # as a model that is slow, away or not understood: the step then counts as one that may do harm


class Brain(RecordingPlanner):
    def __init__(self, judge: Judge) -> None:
        super().__init__()
        self.judge = judge


async def command(words, judge, desktop, *, safe=False, front=DOCS, allow=False, apps=None) -> tuple[list[str], list[str]]:
    """The questions that the user was asked, and what reached the model."""
    events: list[Event] = []
    brain = Brain(judge)
    session = Session(brain, lambda _: None, confirm=safe, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: front, runs_commands=apps)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    first = await _wait_for(events, "confirm", "done", "failed")
    if first.type == "confirm":
        await session.handle(Command("answer", {"id": first.fields["id"], "allow": allow}))
        await _wait_for(events, "done", "failed")
    await session.close()
    return [event.fields["question"] for event in events if event.type == "confirm"], judge.tasks + judge.steps + brain.queries


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("words", ["next tab", "下一个标签页", "zoom in", "close this tab"])
async def test_normal_mode_sends_it_and_asks_nobody(monkeypatch, words, platform):
    monkeypatch.setattr(session_mod, "PLATFORM", platform)
    desktop = FakeDesktop()
    assert await command(words, Judge(SILENT, SILENT), desktop) == ([], [])
    assert len(desktop.calls) == 1


async def test_safe_mode_still_asks_the_user_before_it_closes_a_tab(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = FakeDesktop()
    questions, asked = await command("close this tab", Judge(NOTHING), desktop, safe=True)
    assert len(questions) == 1 and asked == [] and desktop.calls == []


@pytest.mark.parametrize("answer, asks", [(NOTHING, 0), (DELETES, 1)])
async def test_a_button_pressed_by_its_name_is_still_judged(monkeypatch, answer, asks):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    judge, desktop = Judge(answer), Shop(*SAVE)
    questions, _ = await command("click save", judge, desktop, front=FRONT, apps=lambda: Apps(open=False))
    assert len(questions) == asks and len(judge.steps) == 1 and desktop.pressed == ([] if asks else [4])


@pytest.mark.parametrize("answer, asks", [(NOTHING, 0), (DELETES, 1)])
@pytest.mark.parametrize("quick", ["", 'observe="none"', 'settle="reported"'])
@pytest.mark.parametrize("words, lines, front, number", [
    ("click save", SAVE, FRONT, 4),
    ("tick rush", ("4 [ ] checkbox Rush",), FRONT, 4),
    ("go to the pull requests tab", ("Region: 3 tab group", *("\t" + line for line in TABS)), CHROME_FRONT, 5),
], ids=["a button", "a box", "a tab"])
async def test_what_is_pressed_by_its_name_is_judged_however_the_driver_clicks(monkeypatch, words, lines, front, number, quick, answer, asks):
    """A driver that can leave out the look after a click changes how it is sent, not what the button does."""
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    monkeypatch.setattr(aimed_agent, "unseen_click", lambda: quick)
    judge, desktop = Judge(answer), Shop(*lines)
    questions, _ = await command(words, judge, desktop, front=front, apps=lambda: Apps(open=False))
    assert len(judge.steps) == 1 and len(questions) == asks and desktop.pressed == ([] if asks else [number])


@pytest.mark.parametrize("words, line", [("skip the ad", "4 button Skip Ad"), ("全屏", "4 button Full screen (f)"), ("exit full screen", "4 button Exit full screen")])
async def test_a_button_of_a_player_is_known_by_name_and_asks_no_model(monkeypatch, words, line):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    judge, desktop = Judge(SILENT, SILENT), Shop(line, "5 button Pause (k)")
    assert await command(words, judge, desktop, front=CHROME_FRONT, apps=lambda: Apps(open=False)) == ([], [])
    assert desktop.pressed == [4]


async def test_an_undo_that_the_user_said_asks_no_model():
    box, judge = Box("Name", "Ada"), Judge(SILENT, SILENT)
    async with bar(shop(box), [kept("Berlin")]) as said:
        said.agent.judge = judge
        await said.says()
    assert box.text == "Berlin" and not [event for event in said.events if event.type == "confirm"]
    assert judge.steps == []


@pytest.mark.parametrize("chord", sorted(DELETE_FOR_GOOD))
async def test_keys_that_delete_for_good_are_asked_about_whoever_wrote_the_step(chord):
    run = judged(Judge(NOTHING, "never"))
    await run.authorize("Go on", f'computer.app("Notes").press_key("{chord}")', as_said=True)
    assert len(run.questions) == 1


async def test_the_step_of_a_model_is_judged_as_before():
    run = judged(Judge(DELETES))
    assert await ran(run, "Go on", 'computer.app("Explorer").press_key("ctrl+tab")')
    assert len(run.questions) == 1
