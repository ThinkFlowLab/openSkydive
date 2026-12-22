"""A spoken task that starts on its first words: through the real DeepAgent, and through the session and cloud voice."""

import asyncio

import pytest

from openskydive_bridge.early_speech import NOT_YET, STARTED
from openskydive_bridge.live_port import LiveEvent

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_jiuwen_agent import _allow, _messages, _until
from .test_live_voice import App, Steerable, call
from .test_local_words import FakeSpotter

OPEN = ("computer_use", {"title": "Open Calculator", "code": 'app = computer.app("Calculator")\napp.read()'})
TYPE = ("computer_use", {"title": "Type the name", "code": 'computer.app("Calculator").type_text("Nora")'})
LISTEN = ("listen", {})


# ---- the agent -----------------------------------------------------------------------------------
@pytest.fixture
def needs_computer_use():
    pytest.importorskip("computer_use_agent")
    pytest.importorskip("mcp")


def agent_with(replies, connection, delay=0.0):
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    model = ScriptedModel(replies, delay)
    agent = JiuwenAgent({**model.env, "OPENSKYDIVE_EARLY_START": "1"})
    agent._agent = agent._build()
    agent._agent.toolkit.connection = connection
    agent.ledger.given('computer.app("Calculator").read(full=True)', "Tree: full")
    return agent, model


def ran(connection):
    return [inputs["title"] for _, inputs in connection.calls if inputs["title"] in ("Open Calculator", "Type the name")]


async def test_the_app_opens_while_the_person_speaks_and_the_rest_runs_after(needs_computer_use):
    connection = Connection(lambda name, inputs: "Tree: full\n\t1 text 0")
    agent, model = agent_with([tool_reply(OPEN), tool_reply(LISTEN), tool_reply(TYPE), text_reply("It is 11.")],
                              connection)
    agent.expect_more("Open Calculator and")
    run = asyncio.create_task(agent.run(STARTED + "Open Calculator and", "e1", lambda kind, data: None, _allow))
    try:
        await _until(lambda: ran(connection) == ["Open Calculator"])
        await _until(lambda: len(model.requests) == 2)
        await asyncio.sleep(0.2)
        assert ran(connection) == ["Open Calculator"] and not run.done()
        assert agent.steer("Open Calculator, and add 5 and 6.")
        assert await asyncio.wait_for(run, 5) == "It is 11."
    finally:
        run.cancel()
        await agent.close()
        model.close()
    assert ran(connection) == ["Open Calculator", "Type the name"]
    told = [m for m in _messages(model.requests[2]) if m["role"] == "tool"][-1]["content"]
    assert "has finished speaking" in told and "add 5 and 6." in told
    assert "STEERING" not in str(model.requests[2]["messages"])  # told once, by the listener


SUBMIT = ("computer_use", {"title": "Submit the form", "code": 'computer.app("Calculator").click(3)'})


async def test_typing_runs_while_the_person_speaks_and_submitting_waits(needs_computer_use):
    connection = Connection(lambda name, inputs: "Tree: full")
    agent, model = agent_with([tool_reply(TYPE), tool_reply(SUBMIT), tool_reply(LISTEN), tool_reply(SUBMIT),
                               text_reply("Done.")], connection)
    agent.expect_more("Add five and")
    run = asyncio.create_task(agent.run("Add five and", "e2", lambda kind, data: None, _allow))
    try:
        await _until(lambda: len(model.requests) == 3)
        assert [i["title"] for _, i in connection.calls if i["title"] in ("Type the name", "Submit the form")] == ["Type the name"]
        assert NOT_YET in str(_messages(model.requests[2]))
        agent.steer("Add five and six, then submit.")
        await asyncio.wait_for(run, 5)
    finally:
        run.cancel()
        await agent.close()
        model.close()
    assert [i["title"] for _, i in connection.calls if i["title"] == "Submit the form"] == ["Submit the form"]


async def test_an_answer_before_the_person_has_finished_does_not_end_the_task(needs_computer_use):
    connection = Connection(lambda name, inputs: "Tree: full")
    agent, model = agent_with([tool_reply(OPEN), text_reply("Calculator is open."), tool_reply(TYPE),
                               text_reply("It is 11.")], connection)
    agent.expect_more("Open Calculator and")
    run = asyncio.create_task(agent.run("Open Calculator and", "e3", lambda kind, data: None, _allow))
    try:
        await _until(lambda: len(model.requests) == 2)
        await asyncio.sleep(0.2)
        assert not run.done()
        agent.steer("Open Calculator and add 5 and 6.")
        assert await asyncio.wait_for(run, 5) == "It is 11."
    finally:
        run.cancel()
        await agent.close()
        model.close()
    assert "add 5 and 6." in str(_messages(model.requests[2])[-1])


async def test_the_whole_sentence_said_while_the_model_thinks_reaches_its_next_call(needs_computer_use):
    connection = Connection(lambda name, inputs: "Tree: full")
    agent, model = agent_with([tool_reply(OPEN), tool_reply(TYPE), text_reply("It is 11.")], connection, delay=0.3)
    agent.expect_more("Open Calculator and")
    run = asyncio.create_task(agent.run("Open Calculator and", "e4", lambda kind, data: None, _allow))
    try:
        await _until(lambda: len(model.requests) == 1)
        agent.steer("Open Calculator and add 5 and 6.")
        await asyncio.wait_for(run, 5)
    finally:
        run.cancel()
        await agent.close()
        model.close()
    assert "add 5 and 6." in str(_messages(model.requests[1]))


async def test_without_the_switch_there_is_no_listen_tool_and_no_early_start(needs_computer_use):
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    model = ScriptedModel([text_reply("Hi.")])
    agent = JiuwenAgent(model.env)
    agent._agent = agent._build()
    agent._agent.toolkit.connection = Connection()
    try:
        await agent.run("Hello", "e5", lambda kind, data: None, _allow)
    finally:
        await agent.close()
        model.close()
    assert "listen" not in [t["function"]["name"] for t in model.requests[0]["tools"]]


# ---- the session and cloud voice -----------------------------------------------------------------
class Early(Steerable):
    """An agent that can start on the first words."""

    def __init__(self):
        super().__init__([("Reading", "app.read()")] * 3, step_delay=30)
        self.first, self.heard = None, []

    def expect_more(self, words):
        self.first = words

    def hear(self, words):
        self.heard.append(words)


class EarlyApp(App):
    """The overlay's side too: it submits a voice request as a start, marked early when the request is."""

    def __init__(self, spotter, agent=None):
        super().__init__(agent or Early(), spotter=spotter, early_start=True)
        self.tasks = []
        emit = self.session._emit

        def relay(event):
            emit(event)
            if event.type == "voice_request" and event.fields["submit"]:
                early = {"early": True} if event.fields.get("early") else {}
                self.tasks.append(asyncio.get_running_loop().create_task(
                    self.send("start", task=f"v{len(self.tasks)}", text=event.fields["text"], mode="act", **early)))

        self.session._emit = self.session.live._emit = relay

    async def say(self, *partials):
        await self.live.speech_start()
        for words in partials:
            self.live._spotter.partial = words
            await self.live.audio(b"\1" * 640)
            await asyncio.sleep(0.01)

    async def finish(self, words):
        self.live._spotter.final = words
        if self.live._turn.local:  # long enough for the model by now
            await self.live._hand_over(self.live._turn)
        await self.live.speech_end()


async def early_app(agent=None):
    app = EarlyApp(FakeSpotter(""), agent)
    await app.voice_on()
    return app


async def test_the_task_starts_on_the_first_words_and_the_agent_hears_the_rest():
    app = await early_app()
    await app.say("Open", "Open Calculator", "Open Calculator and", "Open Calculator and add 5")
    assert [e.fields.get("early") for e in app.of("voice_request")] == [True]
    assert app.session._running() and app.session._agent.first == "Open Calculator and"
    assert app.session._agent.heard == ["Open Calculator and add 5"]
    assert not app.session._arbiter.paused  # the opening sentence does not hold its own task
    await app.finish("Open Calculator and add 5 and 6")
    await app.backend.says(LiveEvent("heard", text="Open Calculator and add 5 and 6."),
                           call("start_task", text="Open Calculator and add 5 and 6."), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert len(app.of("voice_request")) == 1  # the same task, not a second one
    assert not app.of("voice_queue") or not app.of("voice_queue")[-1].fields.get("texts")
    assert app.session._agent.steered[-1].endswith("Open Calculator and add 5 and 6.")
    assert app.session._running()
    await app.session.close()


async def test_a_sentence_the_voice_model_takes_for_no_task_ends_what_began():
    app = await early_app()
    await app.say("Mum I will", "Mum I will call you")
    assert app.session._running()
    await app.finish("Mum I will call you back")
    await app.backend.says(LiveEvent("heard", text="Mum, I will call you back."), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert not app.session._running() and app.session._agent.steered == []
    await app.session.close()


async def test_a_stop_word_or_a_short_sentence_starts_nothing_early():
    for words in ("wait a moment", "Open Calculator", "uh uh uh"):
        app = await early_app()
        await app.say(words)
        assert not app.of("voice_request"), words
        await app.session.close()


async def test_a_sentence_said_while_a_task_runs_holds_it_as_before():
    app = await early_app()
    await app.start()
    await app.say("Open Calculator and add")
    assert not app.of("voice_request") and app.session._arbiter.holder == "voice_soft"
    await app.session.close()


async def test_the_next_sentence_after_an_early_one_is_a_change_and_holds_the_hands():
    app = await early_app()
    await app.say("Open Calculator and add 5")
    await app.finish("Open Calculator and add 5")
    await app.backend.says(LiveEvent("heard", text="Open Calculator and add 5."), call("start_task", text="x"),
                           LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    await app.say("no use six")
    assert app.session._arbiter.holder == "voice_soft"
    await app.session.close()


async def test_an_agent_that_cannot_listen_starts_after_the_sentence_as_before():
    app = await early_app(Steerable([("Reading", "app.read()")] * 3, step_delay=30))
    await app.say("Open Calculator and add 5")
    assert not app.of("voice_request")
    await app.session.close()


async def test_early_start_is_off_unless_it_is_turned_on():
    app = App(Early(), spotter=FakeSpotter("Open Calculator and add"))
    await app.voice_on()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    assert not app.of("voice_request")
    await app.session.close()


def command(kind, text, **fields):
    from openskydive_bridge.protocol import Command

    return Command(kind, {"task": "t1", "text": text, **fields})


async def test_a_request_after_a_finished_task_starts_early_too():
    agent = Early()
    session = App(agent).session
    asked = []
    agent.run = lambda query, *rest: asked.append(query) or asyncio.sleep(0, "Done.")
    await session._start(command("start", "Open Mail", mode="act"))
    await _until(lambda: not session._running())
    assert agent.first is None
    await session._follow_up(command("follow_up", "Open Calculator and", early=True))
    await _until(lambda: len(asked) == 2)
    assert agent.first == "Open Calculator and" and STARTED in asked[1] and STARTED not in asked[0]
    await session.close()


@pytest.mark.parametrize("early", [True, False])
async def test_a_finished_task_is_remembered_by_the_whole_sentence_it_was_asked_with(early):
    agent, over = Early(), asyncio.Event()
    session = App(agent).session

    async def run(*_):
        await over.wait()
        return "Done."

    agent.run = run
    await session._start(command("start", "Open Calculator and", mode="act", **({"early": True} if early else {})))
    assert session._steer(command("follow_up", "Open Calculator and add 5 and 6.", steer=True))
    assert session._steer(command("follow_up", "Make it 7.", steer=True))  # a change is not the request
    over.set()
    await _until(lambda: not session._running())
    assert session._last_request == ("Open Calculator and add 5 and 6." if early else "Open Calculator and")
    await session.close()
