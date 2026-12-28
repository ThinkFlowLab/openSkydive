"""A routine does its steps as if each were said now, and ends at the first that is not done. No model is asked."""

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import messages, session as session_mod
from openskydive_bridge.commands.sound import Level
from openskydive_bridge.instant import Target
from openskydive_bridge.instant_agent import InstantAgent
from openskydive_bridge.local_agent import LocalAgent
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.routine_file import Routine, save
from openskydive_bridge.routine_run import NOT_DONE, done
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told, _wait_for
from tests.test_routine_session import path, with_routines  # noqa: F401 - a fixture

NEEDS_MODEL = "This command needs a model right now."


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


def morning(path: Path, *steps: str, **held: object) -> Told:
    return with_routines(path, Routine(name="morning", steps=list(steps)), **held)


def switches(told: Told, **changes: object) -> dict[str, Mock]:
    """Settings that can be changed, each with what its change does."""
    made = {key: Mock(side_effect=does) for key, does in changes.items()}
    told.session.use_settings({key: lambda _, key=key: made[key] for key in made})
    return made


def takes(allowed) -> bool:
    return allowed()


async def begins(told: Told, words: str = "run morning", **fields: object) -> None:
    told._events.clear()
    await told.session.handle(Command("start", {"task": "t", "text": words, "mode": told.mode, **fields}))


async def ended(told: Told) -> Event:
    return await _wait_for(told._events, "done", "failed", "stopped")


async def answers(told: Told, allow: bool) -> None:
    question = await _wait_for(told._events, "confirm")
    told._events.remove(question)
    await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))


@pytest.mark.asyncio
@pytest.mark.parametrize("words, ran", (("run morning", "Ran the routine “morning”."), ("Run the Morning routine", "Ran the routine “morning”."), ("运行morning", "已运行例程“morning”。")))
async def test_the_steps_run_in_order_and_each_says_what_it_did(path, words, ran):
    told = await morning(path, "volume 31", "next tab", "what is 12 * 7", "mute").says(words)
    assert told.said == [f"{ran}\n\nThe volume is at 31%.\n\nShortcut sent.\n\n84.\n\nThe computer's sound is muted. Your microphone setting is unchanged."]
    assert told.sound.now == Level(31, muted=True) and [title for title, _ in told.desktop.calls] == ["Switch to next tab"]
    assert not told.planner.queries and not {"confirm", "task_model"} & set(told.kinds) and told.kinds.count("done") == 1


@pytest.mark.asyncio
async def test_each_step_goes_to_the_window_that_is_in_front_then(path):
    told = morning(path, "use my headphones", "next tab")

    def switch(allowed) -> bool:
        told.session._instant_target = lambda: Target("Firefox", window=8, title="Bills", visible_count=1)
        return allowed()

    switches(told, headphones=switch)
    await told.says("run morning")
    assert "Firefox" in told.desktop.calls[0][1] and told.kinds[-1] == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("allow, changed", ((True, True), (False, False)))
async def test_a_step_that_asks_when_said_alone_asks_in_the_routine(path, allow, changed):
    told = morning(path, "volume 31", "turn wifi off", "mute")
    made = switches(told, wifi_off=takes)
    try:
        await begins(told)
        await answers(told, allow)
        end = await ended(told)
    finally:
        await told.session.close()
    assert made["wifi_off"].called == changed and told.sound.now == Level(31, muted=changed)
    if not allow:
        assert end.fields["reason"] == "The routine “morning” ended at step 2, “turn wifi off”. Skipped: Turn Wi-Fi off. Steps that did not run: “mute”."
        assert end.fields["detail"] != "nothing changed"


def fails(allowed) -> bool:
    return False


def unsure(allowed) -> bool:
    raise TimeoutError


def breaks(allowed) -> bool:
    raise ValueError("broken")


@pytest.mark.asyncio
@pytest.mark.parametrize("does, why", (
    (fails, "openSkydive could not finish this command: Use the headphones for sound."), (unsure, "This command may or may not have run: Use the headphones for sound."), (breaks, "broken")))
async def test_a_step_that_fails_ends_it_and_the_rest_is_named(path, does, why):
    told = morning(path, "volume 31", "use my headphones", "mute", "next tab")
    switches(told, headphones=does)
    await told.says("run morning")
    assert told.said == [f"The routine “morning” ended at step 2, “use my headphones”. {why} Steps that did not run: “mute”, “next tab”."]
    assert told.kinds[-1] == "failed" and not told.desktop.calls and not told.planner.queries and told.sound.now == Level(31, muted=False)


@pytest.mark.asyncio
async def test_the_last_step_leaves_nothing_to_name(path):
    told = morning(path, "volume 31", "use my headphones")
    switches(told, headphones=fails)
    await told.says("运行morning")
    assert told.said[0].startswith("例程“morning”在第 2 步“use my headphones”结束。") and "未执行" not in told.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ("no window", "no longer a command", "a request for the model", "handed over"))
async def test_a_step_that_would_need_the_model_ends_it_and_no_model_is_asked(path, why):
    told = morning(path, {"no window": "next tab", "no longer a command": "use my headphones", "a request for the model": "read my mail", "handed over": "turn on dark mode"}[why], "mute")
    if why == "no window":
        told.session._instant_target = lambda: None
    if why == "handed over":
        told.session.use_appearance(Mock(side_effect=not_allowed))
    await told.says("run morning")
    assert NEEDS_MODEL in told.said[0] and "Steps that did not run: “mute”" in told.said[0] and not told.planner.queries and not told.sound.now.muted


def not_allowed(*_: object) -> bool:
    raise session_mod.mac_player.mac.AccessDenied


@pytest.mark.asyncio
async def test_a_browser_that_is_gone_when_the_key_is_sent_does_not_hand_the_step_to_the_model(path):
    told = morning(path, "next tab", "mute")

    async def gone(title: str, code: str, **more: object) -> dict[str, object]:
        return {"content": [{"type": "text", "text": "INSTANT_ABORT: missing"}], "isError": False}

    told.desktop.call = gone
    await told.says("run morning")
    assert "ended at step 1" in told.said[0] and NEEDS_MODEL in told.said[0] and not told.planner.queries and not told.sound.now.muted


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ("evening", "mute"))
async def test_a_routine_is_no_step_of_one_even_when_the_file_says_so(path, name):
    save(path, [Routine(name="morning", steps=[f"run {name}", "next tab"]), Routine(name=name, steps=["mute"])], lambda: None)
    told = await with_routines(path).says("run morning")
    assert NEEDS_MODEL in told.said[0] and not told.planner.queries and not told.sound.now.muted


@pytest.mark.asyncio
async def test_a_name_that_is_a_command_does_not_change_the_command(path):
    told = await with_routines(path, Routine(name="mute", steps=["volume 31"])).says("run mute", "mute", "show my routines")
    assert told.said[0].startswith("Ran the routine “mute”.") and told.said[1].startswith("The computer's sound is muted") and told.sound.now == Level(31, muted=True)


@pytest.mark.asyncio
async def test_again_runs_the_whole_routine_again(path):
    told = await morning(path, "next tab", "zoom in").says("run morning", "again", "再来一次")
    assert len(told.desktop.calls) == 6 and not told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("run tests", "run evening", "morning"))
async def test_what_is_no_routine_here_is_for_the_model(path, words):
    assert len((await morning(path, "mute").says(words)).planner.queries) == 1


@pytest.mark.asyncio
async def test_a_damaged_file_leaves_run_to_the_model(path):
    path.write_text("{")
    assert len((await with_routines(path).says("run tests")).planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ("private", "scope", "all", "background"))
async def test_where_commands_go_to_the_model_it_does_not_begin(path, held):
    told = morning(path, "mute", scope=OneApp("Notes") if held == "scope" else Told.scope, confirm_all=held == "all")
    told.session._private = held == "private"
    try:
        await begins(told, background=held == "background")
        end = await ended(told)
    finally:
        await told.session.close()
    assert end.fields["reason"].startswith("Routines cannot be made or run in Background") and not told.sound.now.muted and not told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, said", (
    ("dry", "Run the routine “morning”\n\nDry run: Set the volume (nothing clicked or pressed).\n\nDry run: Turn Wi-Fi off (nothing clicked or pressed)."),
    ("guide", "Run the routine “morning”\n\nPress the volume keys to set the volume.\n\nTurn Wi-Fi off")))
async def test_a_preview_goes_through_every_step_and_does_none(path, mode, said):
    told = morning(path, "volume 31", "turn wifi off", mode=mode)
    made = switches(told, wifi_off=takes)
    await told.says("run morning")
    assert told.said == [said] and not made["wifi_off"].called and "confirm" not in told.kinds and told.sound.now == Level(50, muted=False)


@pytest.mark.asyncio
async def test_private_mode_that_was_on_before_does_not_end_it(path):
    told = morning(path, "use my headphones")
    made = switches(told, headphones=takes)
    for on in (True, False):
        await told.session.handle(Command("private_mode", {"on": on}))
    await told.says("run morning")
    assert made["headphones"].called and told.kinds[-1] == "done"


@pytest.mark.parametrize("mode, background, kind, shown", (("act", False, LocalAgent, True), ("act", False, InstantAgent, False), ("act", True, LocalAgent, False), ("dry", False, LocalAgent, False)))
def test_only_a_command_that_may_bring_its_app_forward_does(mode, background, kind, shown):
    session, show = Told().session, Mock()
    session._mode, session._background, session._show = mode, background, show
    assert session._shower_for(object.__new__(kind)) is (show if shown else None)


class Slow:
    """A change that waits until the test lets it go on."""

    def __init__(self) -> None:
        self.began, self.goes = asyncio.Event(), asyncio.Event()

    def __call__(self, told: Told, words: str = "use my headphones"):
        without_model = told.session._without_model

        async def waits(command: Command) -> bool:
            if command.text == words:
                self.began.set()
                await self.goes.wait()
            return await without_model(command)

        told.session._without_model = waits
        return self


BETWEEN = {
    "stop": (("stop",), "stopped", ""), "pause": (("pause", "resume"), "failed", "Not run: the task was interrupted before anything was sent."),
    "private": (("on",), "failed", NEEDS_MODEL), "private and back": (("on", "off"), "failed", "Not run: the task was interrupted before anything was sent.")}


@pytest.mark.asyncio
@pytest.mark.parametrize("halt", BETWEEN)
async def test_what_halts_a_task_while_a_step_is_found_ends_it_before_that_step(path, halt):
    does, kind, why = BETWEEN[halt]
    told = morning(path, "volume 31", "use my headphones", "mute")
    made = switches(told, headphones=takes)
    slow = Slow()(told)
    try:
        await begins(told)
        await asyncio.wait_for(slow.began.wait(), 2)
        for one in does:
            command = Command("private_mode", {"on": one == "on"}) if one in ("on", "off") else Command(one, {"task": "t"})
            told.session.arrived(command)
            await told.session.handle(command)
        slow.goes.set()
        end = await ended(told)
    finally:
        await told.session.close()
    assert end.type == kind and why in end.fields.get("reason", "")
    assert not made["headphones"].called and told.sound.now == Level(31, muted=False) and not told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("halt, kind, muted", (("pause", "done", True), ("private", "failed", False), ("private and back", "failed", False), ("gone", None, False)))
async def test_between_two_steps_a_pause_waits_and_private_mode_or_a_lost_app_ends_it(path, halt, kind, muted):
    told = morning(path, "use my headphones", "mute")

    def then(allowed) -> bool:
        went = allowed()
        match halt:
            case "pause":
                loop.call_soon_threadsafe(told.session.arrived, pause)
            case "gone":
                told.session.input_ended()
        return went

    loop, pause = asyncio.get_running_loop(), Command("pause", {"task": "t"})
    switches(told, headphones=then)
    perform = told.session._perform

    async def between(command: Command, privacy: int, words: str, *rest: object) -> str:
        if words == "mute" and halt.startswith("private"):
            await told.session.handle(Command("private_mode", {"on": True}))
            if halt.endswith("back"):
                await told.session.handle(Command("private_mode", {"on": False}))
        return await perform(command, privacy, words, *rest)

    told.session._perform = between
    try:
        await begins(told)
        if halt == "pause":
            await _wait_for(told._events, "paused")
            await told.session.handle(pause)
            await asyncio.sleep(0.05)
            assert not told.sound.now.muted
            await told.session.handle(Command("resume", {"task": "t"}))
        end = await ended(told)
    finally:
        await told.session.close()
    assert told.sound.now.muted == muted and not told.planner.queries and (kind is None or end.type == kind)


@pytest.mark.asyncio
async def test_what_a_routine_did_does_not_go_to_the_model_with_a_later_request(path):
    told = morning(path, "volume 31")
    await told.says("run morning")
    for before, kept in (("run morning", False), ("run tests", True)):
        told._events.clear()
        await told.session.handle(Command("start", {"task": "u", "text": "mute", "mode": "act"}))
        await _wait_for(told._events, "done")
        told._events.clear()
        await told.session.handle(Command("follow_up", {"task": "u", "text": "read the invoice", "mode": "act", "previous_request": before, "previous_summary": "volume 31"}))
        await _wait_for(told._events, "done")
        assert ("volume 31" in told.planner.queries[-1]) == kept
    await told.session.close()
    assert told.session._last_request == "read the invoice" and "volume 31" not in repr(told.session._asked_in)


@pytest.mark.asyncio
async def test_what_again_ran_does_not_go_to_the_model_with_a_later_request(path):
    told = morning(path, "volume 31")
    await told.says("run morning", "again")
    told._events.clear()
    await told.session.handle(Command("follow_up", {"task": "t", "text": "read the invoice", "previous_request": "again", "previous_summary": "volume 31"}))
    await _wait_for(told._events, "done")
    await told.session.close()
    assert len(told.planner.queries) == 1 and "31" not in told.planner.queries[0]


def test_every_sentence_that_says_that_nothing_was_done_ends_a_routine():
    sentences = json.loads(Path(messages.__file__).with_name("messages.json").read_text("utf-8"))["done"]
    assert {name for name, text in sentences.items() if text.startswith(("Not run", "Skipped"))} | {"noForecast", "timeUnavailable"} <= NOT_DONE <= sentences.keys()


@pytest.mark.parametrize("result, is_done", (
    (Message("done.reload"), True), (Message("done.shortcutSent"), True), (Message("voiceSaid.windowClosed", name="Notes"), True), (Message("done.interrupted"), False), ("Not run: the user chose Skip.", False),
    (Message("failed.agentFailed"), False), (Message("paused.byHands"), False), (Message("done.and", summary=Message("done.reload"), note=Message("done.notCleared")), False),
    (Message("done.and", summary=Message("done.reload"), note=Message("done.newTab")), True), (Message("done.and", summary=Message("done.interrupted"), note=Message("done.newTab")), False)))
def test_what_counts_as_done(result, is_done):
    assert done(result) is is_done
