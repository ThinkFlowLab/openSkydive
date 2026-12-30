"""The person's voice in the MiniCPM session that the brain uses too (``minicpm_voice``), against a stand-in server."""

import asyncio
import struct
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("websockets", reason="the live extra has it")

from openskydive_bridge import __main__ as bridge_main, minicpm_session, minicpm_voice
from openskydive_bridge.chat_wire import BROKE_OFF, ConnectionClosedByModel
from openskydive_bridge.live_asr_chat import CONTEXT_HEAD
from openskydive_bridge.live_brain import BRAIN_PROMPT, BRAIN_TOOLS
from openskydive_bridge.live_port import INTENT_TOOL, ONE_HEARING, REPLACED
from openskydive_bridge.minicpm_session import URL_VARIABLE
from openskydive_bridge.minicpm_voice import SharedMiniCpm

from .fake_minicpm import Second, loudness, minicpm

LOUD = struct.pack("<h", 16384) * 16000  # one second at half of full scale


class Recognizer:
    def __init__(self, *sentences):
        self.sentences = list(sentences)

    def begin(self): ...

    def accept(self, pcm16):
        return ""

    def finish(self):
        return self.sentences.pop(0)


async def until(ready, most=3.0):
    async with asyncio.timeout(most):
        while not ready():
            await asyncio.sleep(0.005)


async def heard(server, *sentences, running=False):
    """An open voice, its session, and the events it told."""
    shared, events = SharedMiniCpm({URL_VARIABLE: server.url}, lambda: Recognizer(*sentences)), []

    async def tell(event):
        events.append(event)

    voice = shared.voice()
    voice.bind_task_state(running if callable(running) else lambda: running)
    await voice.open("You are the voice.", (INTENT_TOOL,), tell)
    return shared, voice, events


async def say(voice, seconds=1):
    await voice.speech_start()
    await voice.audio(LOUD * seconds)
    await voice.speech_end()


def ended(events):
    return [e for e in events if e.kind == "turn_done"]


def intent(kind="request", evidence="open mail"):
    return {"kind": kind, "evidence": evidence, "complete": True, "grave": False}


def answers(server, call_id):
    return [m["content"] for _, m in server.told if m.get("tool_call_id") == call_id]


async def test_a_sentence_is_heard_written_down_and_judged_by_the_model():
    async with minicpm(Second(), Second(calls=[("v1", "intent", intent())])) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [e.kind for e in events] == ["heard", "call", "usage", "turn_done"]
    assert (events[0].text, events[0].reason) == ("open mail", ONE_HEARING)
    assert (events[1].call_id, events[1].name, events[1].args) == ("v1", "intent", intent())
    assert loudness(server.units[0]) == 0.5
    told = [(n, m["content"]) for n, m in server.told if m["type"] == "input.standalone_event"]
    assert len(told) == 1 and told[0][0] == 1 and "open mail" in told[0][1]  # after all of the sound


async def test_nothing_is_decided_while_the_person_still_speaks():
    script = Second(calls=[("v1", "click", {"app": 1, "element": 2})]), Second(calls=[("v2", "intent", intent())])
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [e.call_id for e in events if e.kind == "call"] == ["v2"]
    assert answers(server, "v1") == [minicpm_voice.STILL_SPEAKING]


async def test_an_action_for_an_answer_is_not_run_and_the_model_is_asked_again():
    script = Second(), Second(calls=[("v1", "click", {"app": 1, "element": 2})]), Second(calls=[("v2", "intent", intent())])
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [(e.call_id, e.name, e.args) for e in events if e.kind == "call"] == [("v2", "intent", intent())]
    assert answers(server, "v1") == [minicpm_voice.NOT_RUN]


async def test_a_second_action_for_an_answer_makes_the_sentence_unclear():
    click = {"app": 1, "element": 2}
    async with minicpm(Second(), Second(calls=[("v1", "click", click)]), Second(calls=[("v2", "click", click)])) as server:
        shared, voice, events = await heard(server, "mum I will call you")
        await say(voice)
        await until(lambda: ended(events))
        await voice.tool_result("", "intent", "Not understood.")
        await voice.close()
    unclear = {"kind": "unclear", "evidence": "mum I will call you", "complete": True, "grave": True}
    assert [(e.name, e.args) for e in events if e.kind == "call"] == [("intent", unclear)]
    assert answers(server, "v2") == [minicpm_voice.NOT_RUN] and answers(server, "") == []


async def test_a_sentence_that_asks_for_nothing_ends_with_no_call():
    async with minicpm() as server:
        shared, voice, events = await heard(server, "mum I will call you back")
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [e.kind for e in events] == ["heard", "usage", "turn_done"]


async def test_a_sound_with_no_words_is_not_put_to_the_model():
    async with minicpm() as server:
        shared, voice, events = await heard(server, "")
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [(e.kind, e.text) for e in events] == [("progress", "no_speech"), ("usage", ""), ("turn_done", "")]
    assert [m for _, m in server.told if m["type"] == "input.standalone_event"] == []


async def test_a_sentence_spoken_over_ends_without_a_reply():
    held = asyncio.Event()
    script = Second(), Second(calls=[("v1", "intent", intent())], after=held), Second(), Second(calls=[("v2", "intent", intent())])
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "open mail", "no open notes")
        await say(voice)
        await until(lambda: len(server.units) == 2)
        await voice.speech_start()
        held.set()
        await voice.audio(LOUD)
        await voice.speech_end()
        await until(lambda: len(ended(events)) == 2)
        await voice.close()
    assert [e.reason for e in ended(events)] == [REPLACED, ""]
    assert [e.call_id for e in events if e.kind == "call"] == ["v2"]


async def test_the_task_goes_on_in_the_session_that_heard_it():
    """Opening one takes 9 to 21 seconds on a Mac."""
    script = Second(), Second(calls=[("v1", "intent", intent())]), Second(calls=[("b1", "click", {"element": 1})])
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: ended(events))
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.text("Open Mail")
        reply = await brain.reply(3)
        assert server.connections == 1
        await voice.close()
        await brain.close()
    assert [c["id"] for c in reply.calls] == ["b1"]
    assert [t["function"]["name"] for t in server.setup["system"]["tools"]] == [*(t["name"] for t in BRAIN_TOOLS), "intent"]


async def test_after_a_task_the_voice_gets_a_session_that_forgot_it():
    """Nothing closes the brain's side when a task ends."""
    runs = [True]
    async with minicpm(Second(calls=[("b1", "finish", {})])) as server:
        shared, voice, events = await heard(server, running=lambda: runs[0])
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.text("Open Mail")
        await brain.reply(3)
        await asyncio.sleep(2 * minicpm_voice.FORGET_LOOK_S)
        assert server.connections == 1
        runs[0] = False
        await until(lambda: server.connections == 2)
        with pytest.raises(ConnectionClosedByModel):  # a follow-up opens another, from the task's record
            await brain.text("And close it")
        await voice.close()


async def test_a_voice_that_connects_again_leaves_a_running_task_its_session():
    async with minicpm(Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared, voice, events = await heard(server, running=True)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.text("Open Mail")
        await voice.close()
        again = shared.voice()
        again.bind_task_state(lambda: True)
        await again.open("You are the voice.", (INTENT_TOOL,), voice._emit)
        reply = await brain.reply(3)
        await again.close()
    assert server.connections == 1 and [c["id"] for c in reply.calls] == ["b1"]


async def test_voice_turned_off_while_a_tasks_session_opens_does_not_fail_the_task():
    async with minicpm(Second(), Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared, voice, events = await heard(server, running=True)
        server.slow = asyncio.Event()
        brain = shared.brain()
        opening = asyncio.create_task(brain.open(BRAIN_PROMPT, (*BRAIN_TOOLS, {"name": "watch", "description": "", "parameters": {}})))
        await until(lambda: server.connections == 2)
        await voice.close()
        server.slow.set()
        await opening
        await brain.text("Open Mail")
        reply = await brain.reply(3)
        await brain.close()
    assert [c["id"] for c in reply.calls] == ["b1"]


async def test_a_session_lost_between_sentences_is_opened_again_for_the_next():
    async with minicpm(Second(), Second(hangs_up=True)) as server:
        shared, voice, events = await heard(server, "open mail", "open mail")
        await say(voice)
        await until(lambda: events and events[-1].kind == "closed")
        server.script, server.done = [Second(calls=[("v1", "intent", intent())])], len(server.units)
        await voice.speech_start()
        await voice.speech_end()
        await until(lambda: ended(events))
        await voice.close()
    assert server.connections == 2 and [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_a_closed_voice_answers_no_more_sentences():
    async with minicpm(Second(), Second(hangs_up=True)) as server:
        shared, voice, events = await heard(server, "open mail", "open notes")

        async def tell(event):
            events.append(event)
            if event.kind == "closed":
                await voice.close()  # as LiveVoice does

        voice._emit = tell
        await say(voice)
        await voice.speech_start()
        await voice.speech_end()
        await until(lambda: any(e.kind == "closed" for e in events))
        await asyncio.sleep(0.1)
    assert [e.text for e in events if e.kind == "heard"] == ["open mail"]


async def test_a_task_that_starts_again_from_a_record_gets_a_new_session():
    async with minicpm() as server:
        shared, voice, events = await heard(server)
        first, second = shared.brain(), shared.brain()
        await first.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await first.text("Open Mail")
        await first.close()
        await second.open(BRAIN_PROMPT, BRAIN_TOOLS)
        assert server.connections == 2
        await second.close()
        await voice.close()


async def test_an_action_the_task_was_waiting_for_waits_for_the_person():
    """The person speaks while the task's model thinks: what it decided before is not run, and it decides again after them."""
    held = asyncio.Event()
    script = (Second(begins="b1", after=held), Second(calls=[("b1", "click", {"element": 1})]),
              Second(calls=[("v1", "intent", intent("change", "no the other one"))]), Second(calls=[("b2", "click", {"element": 2})]))
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "no the other one", running=True)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        asked = asyncio.create_task(brain.reply(5))
        await until(lambda: len(server.units) == 1)
        await voice.speech_start()
        held.set()
        await voice.audio(LOUD)
        await voice.speech_end()
        reply = await asked
        await voice.close()
        await brain.close()
    assert [c["id"] for c in reply.calls] == ["b2"]
    assert [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_the_voices_tool_is_refused_when_nobody_spoke():
    """Text on the screen can ask for it."""
    async with minicpm(Second(calls=[("x1", "intent", intent())]), Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared, voice, events = await heard(server)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        reply = await brain.reply(3)
        await voice.close()
        await brain.close()
    assert [c["id"] for c in reply.calls] == ["b1"]
    assert answers(server, "x1") == [minicpm_voice.NOBODY_SPOKE] and events == []


async def test_a_lost_connection_is_told():
    async with minicpm(Second(), Second(hangs_up=True)) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: any(e.kind == "closed" for e in events))
        await voice.close()
    assert events[-1].reason == "ConnectionClosedByModel" and events[-1].text


def test_the_bridge_gives_the_local_voice_to_the_model_that_acts(monkeypatch):
    env = {"OPENSKYDIVE_BRAIN": "minicpm-live", "OPENSKYDIVE_AGENT": "jiuwen"}
    monkeypatch.setattr(bridge_main, "os", SimpleNamespace(environ=env))
    session = bridge_main._one_session(SimpleNamespace(fake=False, private_app=None))
    assert isinstance(session, SharedMiniCpm)
    voices = bridge_main._voices(session)
    assert list(voices) == ["asr-chat"] and voices["asr-chat"]().name == "minicpm"
    assert bridge_main._one_session(SimpleNamespace(fake=False, private_app="Mail")) is None
    env[URL_VARIABLE] = "ws://example.com/v1/realtime"
    assert bridge_main._one_session(SimpleNamespace(fake=False, private_app=None)) is None  # each task says why


async def test_voice_turned_off_in_a_sentence_leaves_the_task_its_model():
    async with minicpm(Second(), Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared, voice, events = await heard(server, running=True)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await voice.speech_start()
        await voice.audio(LOUD)
        await until(lambda: len(server.units) == 1)
        await voice.close()
        reply = await brain.reply(3)
        await brain.close()
    assert [c["id"] for c in reply.calls] == ["b1"] and server.connections == 1


async def test_a_sentence_said_while_the_next_session_opens_is_judged_in_it():
    runs = [True]
    async with minicpm(Second(calls=[("v1", "intent", intent())])) as server:
        shared, voice, events = await heard(server, "open mail", running=lambda: runs[0])
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.text("Open Notes")
        server.slow = asyncio.Event()
        runs[0] = False
        await until(lambda: server.connections == 2)
        await voice.speech_start()
        await voice.speech_end()
        await asyncio.sleep(0.05)
        assert ended(events) == []
        server.slow.set()
        await until(lambda: ended(events))
        await voice.close()
    assert [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def after_a_task(server, *sentences):
    """A voice whose task has just used the session; setting ``runs[0]`` to False ends the task."""
    runs = [True]
    shared, voice, events = await heard(server, *sentences, running=lambda: runs[0])
    brain = shared.brain()
    await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
    await brain.text("Open Notes")
    return runs, shared, voice, events


async def test_a_task_that_ends_while_a_sentence_is_judged_leaves_it_the_session():
    held = asyncio.Event()
    async with minicpm(Second(), Second(calls=[("v1", "intent", intent())], after=held)) as server:
        runs, shared, voice, events = await after_a_task(server, "open mail")
        await say(voice)
        await until(lambda: len(server.units) == 2)
        runs[0] = False
        await asyncio.sleep(2 * minicpm_voice.FORGET_LOOK_S)
        held.set()
        await until(lambda: ended(events))
        await until(lambda: server.connections == 2)
        await voice.close()
    assert [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_voice_goes_off_at_once_while_a_new_session_opens():
    async with minicpm() as server:
        runs, shared, voice, events = await after_a_task(server)
        server.slow = asyncio.Event()
        runs[0] = False
        await until(lambda: server.connections == 2)
        async with asyncio.timeout(1):
            await voice.close()


async def test_a_sentence_after_a_task_that_never_got_its_session_is_judged():
    script = [Second(calls=[("v1", "intent", intent())])]
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "open mail")
        server.slow, brain = asyncio.Event(), shared.brain()
        opening = asyncio.create_task(brain.open(BRAIN_PROMPT, (*BRAIN_TOOLS, {"name": "watch", "description": "", "parameters": {}})))
        await until(lambda: server.connections == 2)
        opening.cancel()
        await asyncio.wait({opening})
        server.slow.set()
        await voice.speech_start()
        await voice.speech_end()
        await until(lambda: ended(events))
        await voice.close()
    assert [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_a_question_open_when_the_session_closes_is_answered_at_once():
    async with minicpm(Second(after=asyncio.Event())) as server:
        brain = SharedMiniCpm({URL_VARIABLE: server.url}, Recognizer).brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        asked = asyncio.create_task(brain.reply(30))
        await until(lambda: len(server.units) == 1)
        await brain.close()
        with pytest.raises(ConnectionClosedByModel):
            await asyncio.wait_for(asked, 1)


async def test_a_voice_that_closes_late_leaves_the_next_one_its_session():
    async with minicpm(Second(calls=[("v1", "intent", intent())])) as server:
        shared, late, _ = await heard(server, "open mail")
        events = []

        async def tell(event):
            events.append(event)

        voice = shared.voice()
        await voice.open("You are the voice.", (INTENT_TOOL,), tell)
        await late.close()
        await voice.speech_start()
        await voice.speech_end()
        await until(lambda: ended(events))
        await voice.close()
    assert server.connections == 1 and [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_a_slow_recognizer_does_not_keep_the_microphone_waiting():
    """LiveVoice drops a sentence whose sound waits for more than a second."""

    may_write = threading.Event()

    class Slow(Recognizer):
        written = 0

        def accept(self, pcm16):
            may_write.wait(5)
            Slow.written += 1
            return ""

        def finish(self):
            return f"{Slow.written} parts"

    async with minicpm() as server:
        shared, events = SharedMiniCpm({URL_VARIABLE: server.url}, Slow), []

        async def tell(event):
            events.append(event)

        voice = shared.voice()
        await voice.open("You are the voice.", (INTENT_TOOL,), tell)
        await voice.speech_start()
        for _ in range(10):
            await voice.audio(LOUD[:640])
        await voice.speech_end()
        assert Slow.written == 0
        may_write.set()
        await until(lambda: ended(events))
        await voice.close()
    assert events[0].text == "10 parts"


def words_told(server):
    return [m["content"] for _, m in server.told if m["type"] == "input.standalone_event" and minicpm_voice.MARK in m["content"]]


@pytest.mark.parametrize("state,task,extra,missing", [
    ({}, "No desktop task runs.", {"request", "chat"}, {"stop", "change", "answer"}),
    ({"running": True}, "A desktop task runs.", {"request", "stop", "change", "pause"}, {"answer"}),
    ({"running": True, "paused": True}, "The person paused the desktop task.", {"stop", "resume"}, {"answer"}),
    ({"running": True, "question": ("q1", "Send it?")}, "A desktop task runs.", {"stop", "answer"}, set()),
    ({"number": True}, "No desktop task runs.", {"change", "answer"}, {"stop", "resume"}),
])
async def test_the_model_is_told_the_words_the_task_and_what_they_can_be(state, task, extra, missing):
    async with minicpm(Second(), Second(calls=[("v1", "intent", intent())])) as server:
        shared, voice, events = await heard(server, "open mail")
        voice.bind_task_state(lambda: state.get("running", False), lambda: state.get("paused", False))
        voice.bind_question(lambda: state.get("question"))
        voice.bind_number(lambda: state.get("number", False))
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    told, = words_told(server)
    kinds = set(told.rsplit(": ", 1)[1].rstrip(".").split(", "))
    assert '"open mail"' in told and task in told and extra <= kinds and not missing & kinds


async def test_the_words_go_out_only_once_the_model_has_all_of_the_sound():
    held = asyncio.Event()
    async with minicpm(Second(after=held)) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: any(e.kind == "heard" for e in events))
        await asyncio.sleep(3 * minicpm_session.DRAIN_LOOK_S)
        assert words_told(server) == []
        held.set()
        await until(lambda: words_told(server))
        await voice.close()


async def test_a_sentence_gives_the_task_its_full_time_to_answer():
    held = asyncio.Event()
    script = Second(), Second(after=held), Second(), Second(calls=[("v1", "intent", intent("chat"))])
    async with minicpm(*script) as server:
        shared, voice, events = await heard(server, "never mind", running=True)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        asked = asyncio.create_task(brain.reply(5))
        await until(lambda: len(server.units) == 2)
        await voice.speech_start()
        held.set()
        await voice.audio(LOUD)
        await voice.speech_end()
        assert (await asked).calls == []
        await voice.close()
    assert len(server.units) == 4 + minicpm_session.QUIET_UNITS


async def test_a_model_that_never_judges_ends_the_voice_with_a_reason(monkeypatch):
    monkeypatch.setattr(minicpm_voice, "JUDGE_S", 0.1)
    async with minicpm(Second(), Second(after=asyncio.Event())) as server:
        shared, voice, events = await heard(server, "open mail")
        await say(voice)
        await until(lambda: any(e.kind == "closed" for e in events))
        await voice.close()
    assert (events[-1].reason, events[-1].text) == ("TimeoutError", BROKE_OFF)


async def test_what_came_before_and_status_notes_are_no_requests():
    async with minicpm() as server:
        shared, voice, events = await heard(server)
        await voice.context("The person asked for Mail.")
        await voice.note("Step 2 of 3")
        await until(lambda: len(server.told) == 2)
        await voice.close()
    said = [m["content"] for _, m in server.told if "content" in m]
    assert said == [f"{CONTEXT_HEAD}\nThe person asked for Mail.", minicpm_voice.STATUS + "Step 2 of 3"]
    assert not voice.accepts_frame() and server.units == []


async def test_a_session_that_opens_before_its_task_runs_is_kept_for_it():
    runs = [False]
    async with minicpm(Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared, voice, events = await heard(server, running=lambda: runs[0])
        server.slow, brain = asyncio.Event(), shared.brain()
        opening = asyncio.create_task(brain.open(BRAIN_PROMPT, (*BRAIN_TOOLS, {"name": "watch", "description": "", "parameters": {}})))
        await until(lambda: server.connections == 2)
        await asyncio.sleep(2 * minicpm_voice.FORGET_LOOK_S)
        runs[0] = True
        server.slow.set()
        await opening
        await brain.text("Open Mail")
        assert [c["id"] for c in (await brain.reply(3)).calls] == ["b1"]
        await voice.close()
        await brain.close()


async def test_a_brain_that_closes_late_leaves_the_next_task_its_session():
    async with minicpm(Second(calls=[("b1", "click", {"element": 1})])) as server:
        shared = SharedMiniCpm({URL_VARIABLE: server.url}, Recognizer)
        late, brain = shared.brain(), shared.brain()
        await late.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await late.close()
        assert [c["id"] for c in (await brain.reply(3)).calls] == ["b1"]
        await brain.close()
        assert not shared.wire.alive


async def test_a_brain_that_closes_leaves_the_voice_its_session():
    async with minicpm(Second(), Second(calls=[("v1", "intent", intent())])) as server:
        shared, voice, events = await heard(server, "open mail", running=True)
        brain = shared.brain()
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.close()
        await say(voice)
        await until(lambda: ended(events))
        await voice.close()
    assert [e.call_id for e in events if e.kind == "call"] == ["v1"]


async def test_the_words_of_a_voice_that_closed_are_not_the_next_ones():
    may_write, heard_by_both = threading.Event(), []

    class Slow(Recognizer):
        def begin(self):
            heard_by_both.clear()

        def accept(self, pcm16):
            may_write.wait(5)
            heard_by_both.append(pcm16)
            return ""

        def finish(self):
            return f"{len(heard_by_both)} parts"

    recognizer = Slow()
    async with minicpm() as server:
        shared, events = SharedMiniCpm({URL_VARIABLE: server.url}, lambda: recognizer), []

        async def tell(event):
            events.append(event)

        first, second = shared.voice(), shared.voice()
        await first.open("You are the voice.", (INTENT_TOOL,), tell)
        await first.speech_start()
        for _ in range(10):
            await first.audio(LOUD[:640])
        await asyncio.sleep(0.05)
        closing = asyncio.create_task(first.close())
        await asyncio.sleep(0.05)
        may_write.set()
        await closing
        await second.open("You are the voice.", (INTENT_TOOL,), tell)
        await second.speech_start()
        await second.audio(LOUD[:640])
        await second.speech_end()
        await until(lambda: ended(events))
        await second.close()
    assert [e.text for e in events if e.kind == "heard"] == ["1 parts"]


async def test_the_session_stays_until_a_sentences_result_is_passed_on():
    runs = [True]
    async with minicpm(Second(), Second(calls=[("v1", "intent", intent("stop"))])) as server:
        shared, voice, _ = await heard(server, "stop the task now", running=lambda: runs[0])
        brain, seen = shared.brain(), []

        async def tell(event):
            if event.kind == "call":
                runs[0] = False
                await asyncio.sleep(3 * minicpm_voice.FORGET_LOOK_S)
                seen.append(server.connections)
                await voice.tool_result(event.call_id, event.name, "stopped")

        voice._emit = tell
        await brain.open(BRAIN_PROMPT, BRAIN_TOOLS)
        await brain.text("Open Mail")
        await say(voice)
        await until(lambda: server.connections == 2, 5)
        await voice.close()
    assert seen == [1] and answers(server, "v1") == ["stopped"]
