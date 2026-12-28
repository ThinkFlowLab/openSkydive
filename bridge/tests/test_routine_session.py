"""Making, showing and deleting a routine: no model is asked, and only commands that need none can be its steps."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import __main__, app_switch, session as session_mod
from openskydive_bridge.commands.sound import Level
from openskydive_bridge.protocol import Command
from openskydive_bridge.routine_file import MOST_ROUTINES, Routine, load, save
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told, _wait_for

pytestmark = pytest.mark.asyncio
MORNING = [Routine(name="morning", steps=["mute", "volume 30"])]


class Speaker:
    def __init__(self) -> None:
        self.now = Level(50, muted=False)

    def level(self) -> Level:
        return self.now

    def set_percent(self, wanted: int, now: int) -> None:
        self.now = Level(wanted, self.now.muted)

    def set_muted(self, muted: bool) -> None:
        self.now = Level(self.now.percent, muted)


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "routines.json"


def with_routines(path: Path, *kept: Routine, **held: object) -> Told:
    save(path, list(kept), lambda: None) if kept else None
    told = Told(**{"sound": Speaker(), **held})
    __main__._timers(told.session, {"OPENSKYDIVE_TIMERS_FILE": str(path.with_name("timers.json"))})
    return told


@pytest.mark.parametrize("words, routine, said", (
    ("make a routine called morning: mute, volume 30, next tab, what time is it, set a timer for ten minutes", ["mute", "volume 30", "next tab", "what time is it", "set a timer for ten minutes"],
     "Saved the routine “morning”. Steps: 5."),
    ("新建名为morning的例程：静音，音量30", ["静音", "音量30"], "已保存例程“morning”，共 2 步。")))
async def test_it_is_saved_in_its_own_words_and_nothing_runs(path, words, routine, said):
    told = await with_routines(path).says(words)
    assert (told.said, load(path)) == ([said], [Routine(name="morning", steps=routine)])
    assert (told.planner.queries, told.desktop.calls, told.sound.now) == ([], [], Level(50, muted=False))
    assert not {"confirm", "task_model"} & set(told.kinds)


@pytest.mark.parametrize("step", (
    "read my mail", "again", "run morning", "show my routines", "delete the routine morning", "remind me in 5 minutes to call Mia", "remind me in 5 fortnights to call Mia",
    "keep scrolling", "volume 130", "use my headphones", "don't mute", "restore this window", "mute and lock the screen"))
@pytest.mark.parametrize("before", ("", "next tab, minimize, "))
async def test_a_step_that_is_no_command_without_the_model_is_named_and_nothing_is_saved(path, step, before):
    told = with_routines(path)
    told.session.use_window_size(lambda kind: pytest.fail("looked at the window"))
    if step == "restore this window" and not before:
        return
    await told.says(f"make a routine called evening: mute, {before}{step}, volume 30")
    assert told.said == [f"“{step}” cannot be a step of a routine. A step is one command that openSkydive runs without a model."]
    assert not path.exists() and not told.planner.queries and told.detail == "nothing changed"


async def test_steps_are_matched_without_looking_at_the_computer(path):
    told = with_routines(path)
    never = Mock(side_effect=AssertionError("looked"))
    told.session.use_settings({"sleep": never, "wifi_off": never})
    told.session.use_dimmer(never)
    told.session.use_switch(never)
    told.session.use_window_size(never)
    told.session.use_folders(never)
    told.session._instant_target = never
    steps = ["put the computer to sleep", "turn wifi off", "dim the screen", "switch to Notes", "restore this window", "open Downloads", "close Notes", "scroll down", "press Save"]
    await told.says("make a routine called evening: " + ", ".join(steps))
    assert told.said == ["Saved the routine “evening”. Steps: 9."]
    assert load(path) == [Routine(name="evening", steps=steps)] and not never.called and "confirm" not in told.kinds


async def test_a_command_that_this_system_does_not_have_is_no_step(path, monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    told = await with_routines(path).says("make a routine called reading: next tab, scroll down")
    assert "“scroll down” cannot be a step" in told.said[0] and not path.exists()


async def test_a_window_command_said_before_is_not_what_a_step_means(path):
    told = with_routines(path)
    told.session.use_window_size(lambda kind: lambda allowed: allowed())
    await told.says("minimize", "make a routine called a: restore this window", "restore this window")
    assert told.said[0] == "Minimized the window." and len(load(path)) == 1 and len(told.planner.queries) == 1


async def test_words_that_can_mean_an_answer_are_steps_all_the_same(path):
    told = await with_routines(path).says("read the invoice", "make a routine called a: what time is it, copy that, volume 30")
    assert len(load(path)[0].steps) == 3 and len(told.planner.queries) == 1


@pytest.mark.parametrize("steps, fits", (("", False), (": ", False), (": " + ", ".join(["mute"] * 10), True), (": " + ", ".join(["mute"] * 11), False)))
async def test_how_many_steps(path, steps, fits):
    told = await with_routines(path).says("make a routine called morning" + steps)
    assert path.exists() == fits and not told.planner.queries
    assert fits or told.said[0].startswith("A routine needs 1 to 10 steps after its name")


async def test_a_name_is_taken_once(path):
    told = await with_routines(path, *MORNING).says("make a routine called Morning: mute")
    assert told.said == ["There is already a routine called “Morning”. Delete it first."] and load(path) == MORNING


@pytest.mark.parametrize("kept, fits", ((MOST_ROUTINES - 1, True), (MOST_ROUTINES, False)))
async def test_how_many_routines(path, kept, fits):
    told = await with_routines(path, *(Routine(name=str(n), steps=["mute"]) for n in range(kept))).says("make a routine called new: mute")
    assert len(load(path)) == MOST_ROUTINES and (told.said == ["You already have 20 routines. Delete one first."]) != fits


@pytest.mark.parametrize("held", ("private", "scope", "all", "background"))
async def test_where_commands_go_to_the_model_none_is_made_and_the_person_is_told(path, held):
    told = with_routines(path, scope=OneApp("Notes") if held == "scope" else Told.scope, confirm_all=held == "all")
    told.session._private = held == "private"
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "make a routine called a: mute", "mode": "act", "background": held == "background"}))
        ended = await _wait_for(told._events, "failed", "done")
    finally:
        await told.session.close()
    assert ended.fields["reason"].startswith("Routines cannot be made or run in Background") and not path.exists() and not told.planner.queries


@pytest.mark.parametrize("words, said", (("show my routines", "Routines: 1.\nmorning: mute, volume 30"), ("查看例程", "你有 1 个例程。\nmorning: mute, volume 30")))
async def test_they_are_shown_also_in_private_mode(path, words, said):
    told = with_routines(path, *MORNING)
    told.session._private = True
    await told.says(words)
    assert told.said == [said] and not told.planner.queries and told.session._instant_agent.aloud(said, "") == ""


async def test_there_are_none_yet(path):
    assert (await with_routines(path).says("show my routines")).said == ["You have no routines yet."]


async def deletes(told: Told, allow: bool, words: str = "delete the routine Morning", between: tuple[str, ...] = ()) -> str:
    await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    question = await _wait_for(told._events, "confirm")
    assert question.fields["question"] in ("Delete the routine “Morning”?", "删除例程“morning”?")
    for kind in between:
        await told.session.handle(Command(kind, {"task": "t"}))
    await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    ended = await _wait_for(told._events, "done", "failed", "stopped")
    await told.session.close()
    return str(ended.fields.get("summary", ended.type))


@pytest.mark.parametrize("allow, said, left", ((True, "Deleted the routine “Morning”.", 1), (False, "Skipped: Delete the routine “Morning”.", 2)))
async def test_one_is_deleted_only_after_a_yes(path, allow, said, left):
    kept = [*MORNING, Routine(name="evening", steps=["mute"])]
    told = with_routines(path, *kept)
    assert await deletes(told, allow) == said and load(path) == kept[-left:] and not told.planner.queries


async def test_the_file_goes_with_the_last_one(path):
    assert await deletes(with_routines(path, *MORNING), True, "删除例程morning") == "已删除例程“morning”。" and not path.exists()


@pytest.mark.parametrize("between, said", ((("pause", "resume"), "Not run: the task was interrupted before anything was sent."), (("stop",), "stopped")))
async def test_a_yes_from_before_a_pause_or_a_stop_deletes_nothing(path, between, said):
    assert await deletes(with_routines(path, *MORNING), True, between=between) == said and load(path) == MORNING


async def test_again_after_a_deletion_does_not_ask_the_model_to_delete(path):
    told = with_routines(path, *MORNING)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "delete the routine morning", "mode": "act"}))
        question = await _wait_for(told._events, "confirm")
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        await _wait_for(told._events, "done")
        told._events.clear()
        await told.session.handle(Command("follow_up", {"task": "t", "text": "again"}))
        await _wait_for(told._events, "done")
    finally:
        await told.session.close()
    assert len(told.planner.queries) == 1 and "morning" not in told.planner.queries[0]


@pytest.mark.parametrize("words", ("delete the routine evening", "delete my workout routine"))
async def test_deleting_what_is_no_routine_here_is_for_the_model(path, words):
    assert len((await with_routines(path, *MORNING).says(words)).planner.queries) == 1


@pytest.mark.parametrize("words", ("make a routine called a: mute", "show my routines", "delete the routine morning"))
@pytest.mark.parametrize("mode", ("act", "dry"))
async def test_a_damaged_file_is_said_and_stays_as_it_is(path, words, mode):
    path.write_text("{damaged")
    told = await with_routines(path, mode=mode).says(words)
    assert not told.planner.queries and path.read_text() == "{damaged"
    assert mode == "dry" or told.said == ["openSkydive could not read or save the routines on this computer."]


@pytest.mark.parametrize("words", ("make a routine called a: mute", "delete the routine morning"))
@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_a_preview_changes_nothing_and_asks_nothing(path, mode, words):
    told = await with_routines(path, *MORNING, mode=mode).says(words)
    assert load(path) == MORNING and told.kinds[-1] == "done" and "confirm" not in told.kinds


@pytest.mark.parametrize("held", ({"instant": False}, {}))
async def test_without_a_place_for_them_or_with_local_commands_off_the_request_is_for_the_model(path, held):
    told = with_routines(path, **held)
    if not held:
        __main__._timers(told.session, {"OPENSKYDIVE_TIMERS_FILE": ""})
    assert len((await told.says("show my routines")).planner.queries) == 1


async def test_words_that_are_still_being_said_make_nothing(path):
    told = with_routines(path)
    await told.session.handle(Command("start", {"task": "t", "text": "make a routine called a: mute", "mode": "act", "early": True}))
    await _wait_for(told._events, "done")
    await told.session.close()
    assert len(told.planner.queries) == 1 and not path.exists()


async def test_the_steps_do_not_go_to_the_model_with_a_later_request(path):
    told = with_routines(path)
    await told.says("make a routine called morning: volume 31")
    words = "make a routine called morning: volume 31", "show my routines", "delete the routine morning"
    for before in words:
        told._events.clear()
        await told.session.handle(Command("follow_up", {"task": "t", "text": "read the invoice", "mode": "act", "previous_request": before, "previous_summary": "volume 31"}))
        await _wait_for(told._events, "done")
    await told.session.close()
    assert len(told.planner.queries) == 3 and "volume 31" not in repr(told.planner.queries) + repr(told.session._asked_in)
