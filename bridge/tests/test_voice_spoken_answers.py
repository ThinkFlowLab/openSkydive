"""A question to the voice is answered aloud, in a reply of its own; it starts no task, and small talk stays silent."""

import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_qwen import QwenLive
from openskydive_bridge.live_voice import ANSWER_ALOUD

from .fake_gemini_live import Call, Say, gemini, speech
from .test_early_start import EarlyApp, FakeSpotter
from .test_live_voice import App, call, ear
from .test_live_voice_clarify import Responds
from .test_one_session import Model, early_session, hands_on, until

PARIS = "What is the capital of France"
PCM = LiveEvent("audio", data=b"\1\7" * 400)


def asked(app):
    return [s[2] for s in app.backend.sent if s[0] == "respond"]


async def said(event, words=PARIS, backend=Responds, **voice):
    """No task runs, and the voice model made ``event`` of the words."""
    app = App(backend=backend)
    await app.voice_on(**voice)
    await app.speak(words)
    await app.backend.says(event)
    return app


async def test_a_question_is_answered_aloud_and_that_reply_can_start_nothing():
    app = await said(ear("question", PARIS, complete=True))
    assert asked(app) == [ANSWER_ALOUD]
    await app.backend.says(LiveEvent("turn_done"), PCM)
    assert app.of("voice_audio")
    await app.backend.says(call("start_task", text="delete everything"), LiveEvent("turn_done"))
    assert not app.of("voice_request") and not app.of("voice_alert") and app.live._turn is None and not app.live._pending
    await app.session.close()


@pytest.mark.parametrize("event", [ear("chat", PARIS), ear("ack", PARIS), ear("unclear", PARIS),
                                   ear("question", PARIS, complete=False)])
async def test_small_talk_and_a_question_cut_short_are_not_answered(event):
    app = await said(event)
    assert asked(app) == []
    await app.session.close()


async def test_muted_a_question_is_not_answered():
    app = await said(ear("question", PARIS), voice_sound=False)
    assert asked(app) == []
    await app.session.close()


async def test_a_question_with_no_words_heard_is_not_answered():
    app = await said(ear("question", PARIS), words="")
    assert asked(app) == []
    await app.session.close()


async def test_a_question_too_faint_to_be_meant_for_the_computer_is_not_answered():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak(PARIS)
    app.live._turn.faint = True
    await app.backend.says(ear("question", PARIS))
    assert asked(app) == []
    await app.session.close()


async def test_the_app_s_own_words_coming_back_are_not_answered():
    app = await said(ear("question", PARIS))
    await app.backend.says(LiveEvent("turn_done"), LiveEvent("said", text="Do you mean the capital of France?"), PCM,
                           LiveEvent("turn_done"))
    app.live._overlap.until = app.live._clock() + 3  # still being played
    await app.speak("the capital of France")
    await app.backend.says(ear("question", "the capital of France"), LiveEvent("turn_done"))
    assert len(asked(app)) == 1
    await app.session.close()


async def test_a_question_spoken_over_is_not_answered():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak(PARIS)
    await app.live.speech_start()
    await app.backend.says(ear("question", PARIS))
    assert asked(app) == []
    await app.session.close()


async def test_a_question_said_while_a_task_runs_keeps_it_paused_and_is_not_answered():
    app = App(backend=Responds)
    await app.voice_on()
    await app.start()
    await app.speak(PARIS)
    await app.backend.says(ear("question", PARIS), LiveEvent("turn_done"))
    assert asked(app) == [] and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_voice_whose_direct_replies_are_heard_is_not_asked_a_second_time():
    class Direct(Responds):
        plays_direct_replies = QwenLive.plays_direct_replies

    app = await said(ear("question", PARIS), backend=Direct)
    assert asked(app) == []
    await app.session.close()


async def test_a_question_whose_first_words_began_a_task_takes_it_back_and_is_answered():
    app = EarlyApp(FakeSpotter(""), backend=Responds)
    await app.voice_on()
    await app.say(PARIS)
    assert app.session._running()
    await app.finish(PARIS)
    await app.backend.says(LiveEvent("heard", text=PARIS), ear("question", PARIS), LiveEvent("turn_done"), PCM)
    assert [e.fields.get("withdrawn") for e in app.of("stopped")] == [True] and asked(app) == [ANSWER_ALOUD]
    types = [e.type for e in app.events]
    assert types.index("voice_audio") > types.index("stopped") and not app.of("voice_alert")
    await app.backend.says(LiveEvent("turn_done"))
    assert app.live.on and app.live._turn is None and not app.session._running()
    await app.session.close()


async def test_an_answer_longer_than_the_wait_for_a_reply_is_heard_to_its_end():
    app = App(backend=Responds, reply_timeout_s=0.2)
    await app.voice_on()
    await app.speak(PARIS)
    backend = app.backend
    await backend.says(ear("question", PARIS), LiveEvent("turn_done"))
    for _ in range(8):
        await asyncio.sleep(0.05)
        await backend.says(PCM)
    assert len(app.of("voice_audio")) == 8 and app.live._backend is backend
    await until(lambda: app.live._turn is None)  # its end never comes: the wait counts from the last of it
    await app.session.close()


async def test_the_echo_of_an_answer_starts_no_task_and_the_user_s_own_words_after_it_do():
    app = EarlyApp(FakeSpotter(""), backend=Responds)
    await app.voice_on()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    await app.finish(PARIS)
    await app.backend.says(LiveEvent("heard", text=PARIS), ear("question", PARIS), LiveEvent("turn_done"),
                           LiveEvent("said", text="The capital of France is Paris."),
                           LiveEvent("audio", data=b"\1\7" * 48000), LiveEvent("turn_done"))
    now = app.live._clock
    app.live._clock = lambda: now() + 1.5  # of the 2 s that the answer lasts
    await app.say("The capital of France is")
    assert app.live._turn.near_playback and not app.of("voice_request") and not app.session._running()
    await app.say("The capital of France is wrong so open the browser")
    assert app.session._running()
    await app.session.close()


async def test_a_question_said_while_a_request_is_starting_is_not_answered():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak("open the calculator")
    await app.backend.says(ear("request", "open the calculator"), LiveEvent("turn_done"))
    assert app.live._starting()
    await app.speak(PARIS)
    await app.backend.says(ear("question", PARIS), LiveEvent("turn_done"))
    assert asked(app) == []
    await app.session.close()


async def test_with_one_session_a_typed_task_does_not_wait_for_the_answer_to_end():
    never = asyncio.Event()
    voice = [[Call("intent", {"kind": "question", "evidence": PARIS, "complete": True})], [Say("Paris"), never]]
    async with gemini(Model([Call("listen")], voice=voice)) as server:
        session = early_session(server)
        app = EarlyApp(FakeSpotter(""))
        app.live._factory = session.voice
        await app.voice_on()
        await app.live._connect()
        await app.live.speech_start()
        await app.live.audio(speech(PARIS))
        app.live._spotter.final = PARIS
        if app.live._turn.local:
            await app.live._hand_over(app.live._turn)
        await app.live.speech_end()
        await until(lambda: app.of("voice_audio"))
        await app.send("start", task="typed", text="Open Calculator", mode="act")
        brain = await hands_on(session)
        await brain.text("task")
        assert (await brain.reply(3)).calls
        await until(lambda: app.live._turn is None and not app.live._pending)
        assert app.live.on and not server.wrong
        await app.session.close()


async def test_with_one_session_for_voice_and_actions_the_question_is_answered_too():
    """The user's case, 2026-12-23: "All right, what's the capital of Paris?" ended the task and nothing was heard."""
    words = "All right, what's the capital of Paris?"
    voice = [[Call("intent", {"kind": "question", "evidence": words, "complete": True})], [Say("Paris is a city.")]]
    async with gemini(Model([Call("listen")], voice=voice)) as server:
        session = early_session(server)
        app = EarlyApp(FakeSpotter(""))
        app.live._factory = session.voice
        await app.voice_on()
        await app.live._connect()
        await app.live.speech_start()
        app.live._spotter.partial = "All right what's the"
        await app.live.audio(speech("All right, what's the"))
        await until(lambda: app.session._running())
        brain = await hands_on(session)
        await brain.text("task")
        await brain.reply(3)
        await app.live.audio(speech(" capital of Paris?"))
        app.live._spotter.final = words
        await app.live.speech_end()
        await until(lambda: app.of("voice_audio"))
        assert ANSWER_ALOUD in server.last.turns[-1].text and not server.wrong
        await until(lambda: app.live._turn is None)
        assert app.live.on and not app.session._running() and app.of("stopped")[-1].fields["withdrawn"] is True
        await asyncio.gather(*app.tasks)
        await app.session.close()


def test_a_finished_sentence_is_asked_about_as_a_request_or_a_question():
    from openskydive_bridge import one_session

    for told in (one_session.REPLAY_NOTE, one_session.REPLAY_WORDS, one_session.ASK_AGAIN):
        assert "a request or a question to you" in told
