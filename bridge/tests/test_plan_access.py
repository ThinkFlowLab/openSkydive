"""The bridge's hour-long ChatGPT token: asked of the app when a model call needs it, and never written down."""

import asyncio
import json
import logging

import pytest

from openskydive_bridge.fake_agent import DEMO_SCRIPT, FakeAgent
from openskydive_bridge.messages import Message
from openskydive_bridge.plan_access import PlanAccess, PlanProblem
from openskydive_bridge.protocol import Command, Event, parse_command
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.server import serve
from openskydive_bridge.session import Session

NOW = 1_790_000_000.0
TOKEN = "fake-access-token"


class App:
    """The app's side: it keeps the questions, and answers when told to."""

    def __init__(self):
        self.now = NOW
        self.asked: list[Event] = []
        self.access = PlanAccess(self.asked.append, lambda: self.now)

    def answer(self, number: int, token: str = TOKEN, lasts: int = 3600, problem: str = "", **say: object) -> None:
        line = {"dir": "command", "type": "model_access", "id": self.asked[number].fields["id"], "token": token,
                "expires_at": int(self.now) + lasts, "problem": problem, **say}
        command = parse_command(json.dumps(line))
        assert command is not None
        self.access.given(command)


async def asking(app: App, calls: int = 1) -> list[asyncio.Task[str]]:
    waiting = [asyncio.create_task(app.access.token()) for _ in range(calls)]
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return waiting


async def test_many_calls_ask_once_and_all_get_the_token():
    app = App()
    waiting = await asking(app, 5)
    assert [(event.type, event.fields["refused"]) for event in app.asked] == [("model_access_wanted", 0)]
    app.answer(0)
    assert await asyncio.gather(*waiting) == [TOKEN] * 5
    assert await app.access.token() == TOKEN and len(app.asked) == 1


async def test_a_token_near_its_end_is_asked_for_again():
    app = App()
    [first] = await asking(app)
    app.answer(0)
    await first
    app.now = NOW + 3600 - 301
    assert await app.access.token() == TOKEN and len(app.asked) == 1
    app.now = NOW + 3600 - 300  # the app renews from here, and gives the old one while OpenAI cannot be reached
    [second] = await asking(app)
    app.answer(1, token="fake-token-2", lasts=100)  # all that the app has: still good for this call
    assert await second == "fake-token-2" and len(app.asked) == 2


async def test_a_refused_token_is_named_by_its_end_and_not_used_again():
    app = App()
    [first] = await asking(app)
    app.answer(0)
    await first
    app.access.refused(TOKEN)
    [second] = await asking(app)
    assert app.asked[1].fields["refused"] == int(NOW) + 3600
    app.answer(1, token="fake-token-2", lasts=7200)
    assert await second == "fake-token-2"
    app.access.refused(TOKEN)  # a late answer to a call that still had the first one
    assert await app.access.token() == "fake-token-2" and len(app.asked) == 2
    app.now = NOW + 7200
    [third] = await asking(app)
    app.answer(2)
    assert app.asked[2].fields["refused"] == 0 and await third == TOKEN  # OpenAI has taken the second one


async def test_why_there_is_no_token_is_told_in_the_apps_words_and_the_next_call_asks_again():
    app = App()
    waiting = await asking(app, 2)
    sentence = Message("chatgpt.signInAgain")
    app.answer(0, token="", lasts=0, problem=str(sentence), say={"problem": sentence.say})
    for each in waiting:
        with pytest.raises(PlanProblem) as told:
            await each
        assert told.value.args[0] == sentence and told.value.args[0].code == "chatgpt.signInAgain"
    [again] = await asking(app)
    app.answer(1)
    assert await again == TOKEN


async def test_an_answer_that_comes_at_once_is_taken():
    app = App()
    app.access = PlanAccess(lambda event: (app.asked.append(event), app.answer(-1))[0], lambda: app.now)
    assert await asyncio.wait_for(app.access.token(), 1) == TOKEN


async def test_an_answer_to_an_earlier_question_is_not_taken():
    app = App()
    [waiting] = await asking(app)
    app.access.given(Command("model_access", {"id": "a0", "token": "another", "expires_at": int(NOW) + 3600, "problem": ""}))
    await asyncio.sleep(0)
    assert not waiting.done()
    app.answer(0)
    assert await waiting == TOKEN


async def test_no_answer_ends_the_wait_with_a_reason(monkeypatch):
    app = App()
    with monkeypatch.context() as soon:  # only the first wait: the next one is answered, however slow the clock's steps
        soon.setattr("openskydive_bridge.plan_access.WAIT_S", 0.01)
        with pytest.raises(PlanProblem) as told:
            await app.access.token()
    assert told.value.args[0].code == "chatgpt.noAnswer"
    [again] = await asking(app)
    app.answer(1)
    assert await again == TOKEN


async def test_a_wait_that_lasts_is_told_once_and_so_is_its_end(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.plan_access.SLOW_S", 0.01)
    app, told = App(), []
    app.access.on_wait = told.append
    waiting = await asking(app, 2)
    assert told == []
    await asyncio.sleep(0.03)
    assert told == [True]
    app.answer(0)
    await asyncio.gather(*waiting)
    assert told == [True, False]
    app.now = NOW + 7200
    [quick] = await asking(app)
    app.answer(1)
    await quick
    await asyncio.sleep(0.03)
    assert told == [True, False]


async def test_a_person_sees_why_the_task_waits_for_its_sign_in(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.plan_access.SLOW_S", 0.01)
    app = App()

    class Asks(FakeAgent):
        async def run(self, query, conversation_id, on_event, authorize) -> str:
            return await app.access.token() and "Done."

    events: list[Event] = []
    session = Session(Asks(DEMO_SCRIPT, step_delay=0), events.append, scope=EveryApp(), plan_access=app.access)
    app.access.on_wait(True)  # no task: nobody to tell
    assert events == []
    await session.handle(Command("start", {"task": "t1", "text": "Go", "mode": "act"}))
    await asyncio.sleep(0.05)
    assert events[-1].type == "step" and events[-1].fields["title"].code.startswith("chatgpt.waiting") and events[-1].fields["dry"] is False
    app.answer(0)
    await asyncio.sleep(0.05)
    assert [event.type for event in events[-2:]] == ["thinking", "done"]


async def test_a_stopped_call_ends_its_wait_and_leaves_the_others_theirs():
    app = App()
    stopped, other = await asking(app, 2)
    stopped.cancel()
    await asyncio.sleep(0)
    app.answer(0)
    assert stopped.cancelled() and await other == TOKEN


async def test_the_answer_is_taken_while_another_command_is_at_work(caplog):
    caplog.set_level(logging.DEBUG)
    app = App()
    events: list[Event] = []
    session = Session(FakeAgent(DEMO_SCRIPT, step_delay=0), events.append, scope=EveryApp(), plan_access=app.access)
    [waiting] = await asking(app)
    line = json.dumps({"dir": "command", "type": "model_access", "id": app.asked[0].fields["id"], "token": TOKEN,
                       "expires_at": int(NOW) + 3600, "problem": ""})
    lines = iter(['{"dir":"command","type":"set_mode","mode":"act"}', line])
    held = asyncio.Event()

    async def slow(_: Command) -> None:
        await held.wait()

    session._commands["set_mode"] = slow

    async def read() -> str:
        if (each := next(lines, None)) is not None:
            return each
        assert await waiting == TOKEN  # while set_mode still holds up every other command
        held.set()
        return ""

    await asyncio.wait_for(serve(read, session), 5)
    assert TOKEN not in caplog.text and TOKEN not in repr(events) and TOKEN not in repr(app.asked)
