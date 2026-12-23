"""Cloud voice asks "which one?" aloud. When the voice model's reply ends without a sound, the bar shows the question (seen
live with Gemini, 2026-12-23: it made a second call in place of the question)."""

import asyncio
import json

import pytest

from openskydive_bridge.live_voice import CLARIFY_EN, CLARIFY_ZH
from openskydive_bridge.one_session import OneSession

from .fake_gemini_live import Call, Say, gemini, speech
from .test_live_gemini import AUDIO, DONE
from .test_live_gemini import call as gemini_call
from .test_live_voice import SLOW, App, Steerable
from .test_voice_owed_replies import (REALTIME, VAGUE, WHICH, Offline, RealtimeServer, begin, gemini_reply, started,
                                      voice)

ENDINGS = {"another kind": {"kind": "unclear"}, "the same again": {"kind": "request", "needs_which": True}, "nothing": None}


def alerts(app):
    return [event.fields["text"] for event in app.of("voice_alert")]


async def ends(server, ear, ending, sounds=False):
    """The reply that owes the question: ``sounds`` or not, a call or none, then its end."""
    call = None if ending is None else {"evidence": VAGUE, **ending}
    if server is None:
        for message in [*([AUDIO] if sounds else []), *([gemini_call("intent", call, "c2")] if call else []), DONE]:
            await ear.receive(message)
        return
    reply = {"response_id": server.replies[0]}
    if sounds:
        for kind in ("response.audio.delta", "response.output_audio.delta"):  # Qwen's name for it and OpenAI's
            await ear.receive({"type": kind, "delta": "AQABAA==", **reply})
    if call:
        await ear.receive({"type": "response.function_call_arguments.done", "call_id": "again", "name": "intent",
                           "arguments": json.dumps(call), **reply})
    await server.finish()


async def asked(provider, running=False, words=VAGUE, **fields):
    """A vague sentence was said, and the reply that owes "which one?" is next."""
    server = None if provider == "gemini" else RealtimeServer(REALTIME[provider])
    ear = server.ear if server else Offline({"GEMINI_API_KEY": "k"})
    if server:
        server.words = [words, WHICH]
    app = await voice(provider, ear, running)
    app.live.sound = fields.get("sound", True)
    await begin(app, words)
    await app.live.speech_end()
    if server:
        await server.answer(words, "request", needs_which=True)
        await server.finish()
    else:
        await gemini_reply(ear, words, "c1", "request", needs_which=True)
    return app, server, ear


@pytest.mark.parametrize("ending", ENDINGS.values(), ids=ENDINGS)
@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("provider", [*REALTIME, "gemini"])
async def test_a_question_that_was_not_said_is_shown_and_the_next_sentence_answers_it(provider, running, ending):
    app, server, ear = await asked(provider, running)
    assert alerts(app) == []
    await ends(server, ear, ending)
    assert alerts(app) == [CLARIFY_ZH] and not app.of("voice_audio")
    assert app.live._turn is None and started(app, running) == []
    assert app.session._arbiter.paused is running
    await begin(app, WHICH)
    await app.live.speech_end()
    kind = "change" if running else "request"
    if server:
        await server.answer(WHICH, kind)
        await server.finish()
    else:
        await gemini_reply(ear, WHICH, "c3", kind)
    await asyncio.sleep(0.02)
    assert [text.endswith(f"{VAGUE}，{WHICH}") for text in started(app, running)] == [True] and alerts(app) == [CLARIFY_ZH]
    await app.session.close()


@pytest.mark.parametrize("ending", ENDINGS.values(), ids=ENDINGS)
@pytest.mark.parametrize("provider", [*REALTIME, "gemini"])
async def test_a_question_that_was_said_is_not_shown(provider, ending):
    app, server, ear = await asked(provider)
    await ends(server, ear, ending, sounds=True)
    assert app.of("voice_audio") and alerts(app) == [] and app.live._turn is None
    await app.session.close()


async def test_sound_beside_the_first_call_is_not_the_question():
    server = RealtimeServer(REALTIME["qwen"])
    server.words = [VAGUE]
    app = await voice("qwen", server.ear, False)
    await begin(app, VAGUE)
    await app.live.speech_end()
    await server.catch_up()
    await server.ear.receive({"type": "response.audio.delta", "delta": "AQABAA==", "response_id": server.replies[0]})
    await server.answer(VAGUE, "request", needs_which=True)
    await server.finish()
    await ends(server, server.ear, None)
    assert app.of("voice_audio") and alerts(app) == [CLARIFY_ZH]
    await app.session.close()


async def test_it_is_shown_in_the_language_that_it_would_have_been_said_in():
    app, server, ear = await asked("gemini", words="click it")
    await ends(server, ear, ENDINGS["another kind"])
    assert alerts(app) == [CLARIFY_EN]
    await app.session.close()


async def test_with_the_sound_off_it_is_shown_once():
    app, _, ear = await asked("gemini", sound=False)
    assert alerts(app) == [CLARIFY_ZH] and app.live._turn is None and not ear.pending
    await app.session.close()


@pytest.mark.parametrize("ending", ENDINGS.values(), ids=ENDINGS)
async def test_it_is_not_shown_once_the_user_talks_again(ending):
    app, server, ear = await asked("gemini")
    await begin(app, WHICH)
    await ends(server, ear, ending)
    assert alerts(app) == []
    await app.session.close()


@pytest.mark.parametrize("begun", [False, True])
async def test_it_is_shown_once_when_the_connection_goes_before_it_is_said_to_its_end(begun):
    app, _, ear = await asked("gemini")
    if begun:
        await ear.receive(AUDIO)
    await app.live._close()
    assert alerts(app) == [CLARIFY_ZH]
    await app.session.close()


@pytest.mark.parametrize("ending", ENDINGS.values(), ids=ENDINGS)
@pytest.mark.parametrize("provider", [*REALTIME, "gemini"])
async def test_it_is_not_shown_for_a_task_that_was_stopped(provider, ending):
    app, server, ear = await asked(provider, running=True)
    await app.send("stop", task="t1")
    assert not app.session._running()
    await ends(server, ear, ending)
    assert CLARIFY_ZH not in alerts(app) and app.live._turn is None
    await app.session.close()


async def test_it_is_not_shown_for_a_task_that_was_stopped_before_the_connection_went():
    app, _, _ = await asked("gemini", running=True)
    await app.send("stop", task="t1")
    await app.live._close()
    assert alerts(app) == []
    await app.session.close()


async def test_an_answer_that_is_too_short_shows_no_question():
    app, server, ear = await asked("gemini")
    await ends(server, ear, None)
    await begin(app, "好")
    await app.live.speech_end()
    await gemini_reply(ear, "好", "c3", "request")
    assert len(alerts(app)) == 2 and alerts(app)[1] != CLARIFY_ZH
    await app.session.close()


@pytest.mark.parametrize("last", [[Call("intent", {"kind": "unclear", "evidence": VAGUE}, id="again")],
                                  [Call("intent", {"kind": "request", "evidence": VAGUE, "needs_which": True}, id="again")],
                                  [], [Say("哪一个？")]], ids=[*ENDINGS, "said"])
async def test_with_one_session_for_voice_and_actions_it_is_shown_too(last):
    def model(turn):
        return last if turn.texts else [Call("intent", {"kind": "request", "evidence": turn.heard, "needs_which": True})]

    async with gemini(model) as server:
        app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW))
        app.live.providers = {"gemini": OneSession({"GEMINI_API_KEY": "k"}, url=server.url).voice}
        await app.voice_on(voice_provider="gemini")
        await app.live.speech_start()
        await app.live.audio(speech(VAGUE))
        await app.live.speech_end()
        async with asyncio.timeout(3):
            while app.live._turn is not None:
                await asyncio.sleep(0.01)
        spoken = any(isinstance(step, Say) for step in last)
        assert alerts(app) == ([] if spoken else [CLARIFY_ZH]) and bool(app.of("voice_audio")) is spoken
        assert not app.of("voice_request") and not server.wrong
        await app.session.close()
