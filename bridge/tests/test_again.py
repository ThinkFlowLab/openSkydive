""" "Again" says the last command without a model once more, with every check and question it has when it is said."""

from datetime import datetime
from unittest.mock import Mock

import pytest

from openskydive_bridge import session as session_mod
from openskydive_bridge.commands.again import asks_again
from openskydive_bridge.commands.media import MediaError
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command
from openskydive_bridge.undo_log import Field
from tests.test_local_answers import Told, _wait_for


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.mark.parametrize("words", (
    "again", "Again.", "please do it again", "do that again", "do this again", "once more", "one more time", "do it once more", "do that one more time", "repeat that", "repeat it",
    "再来一次", "再来一次。", "请再来一次", "再来一遍", "再做一次", "再做一遍", "再执行一次", "再一次", "重复一次"))
def test_the_words_for_it(words):
    assert asks_again(words)


@pytest.mark.parametrize("words", (
    "", "do it", "not again", "again and again", "do it again tomorrow", "scroll down again", "again, but slower", "try again", "say that again", "repeat", "redo that", "once",
    "do it twice", "do more", "one more", "一次", "再来", "不要再来一次", "明天再来一次", "再说一次", "再试一次", "重复"))
def test_what_is_for_the_model(words):
    assert not asks_again(words)


@pytest.mark.asyncio
@pytest.mark.parametrize("again", ("again", "再来一次"))
async def test_the_last_command_runs_again_each_time_and_no_older_one(again):
    told = await Told().says("zoom in", "next tab", again, again)
    titles = [title for title, _ in told.desktop.calls]
    assert len(titles) == 4 and titles[0] != titles[1] == titles[2] == titles[3] and not told.planner.queries


@pytest.mark.asyncio
async def test_it_goes_to_the_window_that_is_in_front_now():
    told = Told()
    try:
        await says(told, "start", "next tab")
        told.session._instant_target = lambda: Target("Firefox", window=8, title="Bills", visible_count=1)
        await says(told, "follow_up", "again")
    finally:
        await told.session.close()
    assert ["Firefox" in code for _, code in told.desktop.calls] == [False, True]


@pytest.mark.asyncio
async def test_an_answer_is_worked_out_again(monkeypatch):
    clock = Mock(wraps=datetime)
    clock.now.side_effect = [datetime(2026, 12, 28, 9, minute) for minute in (0, 0, 7, 7)]
    monkeypatch.setattr(session_mod, "datetime", clock)
    assert (await Told().says("what time is it?", "again")).said == ["It is 09:00.", "It is 09:07."]


def with_setting(key: str, change: Mock) -> Told:
    told = Told()
    told.session.use_settings({key: lambda _: change})
    return told


async def says(told: Told, kind: str, words: str, *answers: bool) -> str:
    told._events.clear()
    await told.session.handle(Command(kind, {"task": "t", "text": words, "mode": "act"}))
    for allow in answers:
        question = await _wait_for(told._events, "confirm")
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    ended = await _wait_for(told._events, "done", "failed")
    assert len([event for event in told._events if event.type == "confirm"]) == len(answers)
    return ended.fields.get("summary") or ended.fields["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("first, second, changes", ((True, True, 2), (True, False, 1), (False, True, 1)))
async def test_a_command_that_asked_asks_again_whatever_was_answered(first, second, changes):
    change = Mock(side_effect=lambda allowed: allowed())
    told = with_setting("sleep", change)
    try:
        await says(told, "start", "put the computer to sleep", first)
        await says(told, "follow_up", "again", second)
    finally:
        await told.session.close()
    assert change.call_count == changes and not told.planner.queries


@pytest.mark.asyncio
async def test_a_command_that_failed_is_tried_again():
    told = Told()
    player = Mock()
    player.ask.side_effect = [MediaError("no answer"), True]
    told.session.use_media(player)
    await told.says("next track", "again")
    assert "may or may not" in told.said[0] and told.kinds[-1] == "done" and player.ask.call_count == 2


@pytest.mark.asyncio
async def test_what_was_stopped_is_not_begun_again_without_its_words():
    change = Mock(side_effect=lambda allowed: allowed())
    told = with_setting("sleep", change)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "put the computer to sleep", "mode": "act"}))
        await _wait_for(told._events, "confirm")
        await told.session.handle(Command("stop", {"task": "t"}))
        await says(told, "follow_up", "again")
    finally:
        await told.session.close()
    assert not change.called and len(told.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ("read me the invoice", "open the invoice and pay it"))
async def test_after_the_models_turn_it_is_for_the_model_as_it_was_said(before):
    told = await Told().says("next tab", before, "again")
    assert len(told.desktop.calls) == 1 and len(told.planner.queries) == 2 and told.planner.queries[1].endswith("again")


@pytest.mark.asyncio
async def test_with_nothing_before_it_and_in_another_task_it_is_for_the_model():
    told = Told()
    try:
        await says(told, "start", "again")
        await says(told, "start", "next tab")
        for kind in ("start", "follow_up"):
            told._events.clear()
            await told.session.handle(Command(kind, {"task": "u", "text": "again", "mode": "act"}))
            await _wait_for(told._events, "done")
    finally:
        await told.session.close()
    assert len(told.desktop.calls) == 1 and [query.split()[-1] for query in told.planner.queries] == ["again"] * 3


@pytest.mark.asyncio
async def test_a_task_begun_since_leaves_nothing_to_repeat_in_the_one_before():
    told = Told()
    try:
        await says(told, "start", "next tab")
        told._events.clear()
        await told.session.handle(Command("start", {"task": "u", "text": "zoom in", "mode": "act"}))
        await _wait_for(told._events, "done")
        await says(told, "follow_up", "again")
    finally:
        await told.session.close()
    assert len(told.desktop.calls) == 2 and len(told.planner.queries) == 1


@pytest.mark.asyncio
async def test_when_the_command_can_no_longer_run_here_the_model_gets_again_and_what_came_before():
    told = Told()
    changes = iter((lambda allowed: allowed(), None))
    told.session.use_settings({"headphones": lambda _: next(changes)})
    try:
        said = await says(told, "start", "use my headphones")
        told._events.clear()
        await told.session.handle(Command("follow_up", {"task": "t", "text": "again", "previous_request": "use my headphones", "previous_summary": said}))
        await _wait_for(told._events, "done")
    finally:
        await told.session.close()
    query, = told.planner.queries
    assert query.endswith("again") and query.count("use my headphones") == 1


@pytest.mark.asyncio
async def test_what_took_something_back_is_not_repeated():
    told = Told()
    told.session.use_window_size(lambda kind: lambda allowed: allowed())
    await told.says("left half", "put it back", "again")
    assert len(told.planner.queries) == 1 and told.planner.queries[0].endswith("again")


@pytest.mark.asyncio
async def test_after_typed_text_was_put_back_it_is_for_the_model(monkeypatch):
    told = Told()
    told.session._undo.add(Field("Shop", ("text field Name",), "Orders", "before", "Ada", (0, 5)))
    await told.says("what is 12 * 7", "undo that", "again")
    assert len(told.planner.queries) == 1 and told.planner.queries[0].endswith("again")


@pytest.mark.asyncio
@pytest.mark.parametrize("before, told_as", (("next tab", 'you were asked: "next tab". It ended with: "SECRET"'), ("list timers", None)))
async def test_the_recap_after_it_is_that_of_the_command_it_said_again(tmp_path, before, told_as):
    told = Told()
    told.session.use_timers(tmp_path / "timers.json")
    try:
        await says(told, "start", before)
        await says(told, "follow_up", "again")
        told._events.clear()
        await told.session.handle(Command("follow_up", {"task": "t", "text": "read it", "previous_request": "again", "previous_summary": "SECRET"}))
        await _wait_for(told._events, "done")
    finally:
        await told.session.close()
    query, = told.planner.queries
    assert told_as in query if told_as else "SECRET" not in query


@pytest.mark.asyncio
async def test_a_new_bridge_does_not_tell_the_model_what_an_again_before_it_did():
    told = Told()
    try:
        await told.session.handle(Command("follow_up", {"task": "t", "text": "read it", "previous_request": "again", "previous_summary": "SECRET"}))
        await _wait_for(told._events, "done")
    finally:
        await told.session.close()
    assert len(told.planner.queries) == 1 and "SECRET" not in told.planner.queries[0]
