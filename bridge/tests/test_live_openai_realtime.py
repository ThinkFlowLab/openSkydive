"""Offline checks for the GPT Realtime ear (OpenAI) under the voice rules: calls wait for the user's words, the
task state picks the tools, tool results are silent. No test here reaches the network."""
import asyncio
import base64
import json
from array import array

import pytest

from openskydive_bridge import live_openai_realtime as oai
from openskydive_bridge import realtime_backend
from openskydive_bridge.live_openai_realtime import OpenAIRealtime, Upsampler
from openskydive_bridge.live_port import INSTRUCTIONS, INTENT_TOOL, TOOLS


class Sink:
    def __init__(self):
        self.sent = []
        self.events = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        pass

    async def emit(self, event):
        self.events.append(event)

    def kinds(self):
        return [e.kind for e in self.events if e.kind not in ("progress", "usage")]

    def types(self):
        return [m["type"] for m in self.sent]


def backend(running=None, paused=None):
    g = OpenAIRealtime({"OPENAI_API_KEY": "k"})
    g._instructions, g._tools = INSTRUCTIONS, TOOLS
    g.ws = sink = Sink()
    g.emit = sink.emit
    if running is not None:
        g.bind_task_state(running, paused or (lambda: False))
    return g, sink


async def say(g, item="i1", response="r1"):
    await g.speech_start()
    await g.audio(bytes(640))
    await g.speech_end()
    await g.receive({"type": "input_audio_buffer.committed", "item_id": item})
    await g.receive({"type": "response.created", "response": {"id": response}})


def call(name, args=None, call_id="c1", response="r1"):
    return {"type": "response.function_call_arguments.done", "response_id": response, "call_id": call_id,
            "name": name, "arguments": json.dumps(args or {})}


def words(text, item="i1", usage=None):
    return {"type": "conversation.item.input_audio_transcription.completed", "item_id": item, "transcript": text,
            **({"usage": usage} if usage else {})}


def done(response="r1", usage=None):
    return {"type": "response.done", "response": {"id": response, "status": "completed",
                                                  **({"usage": usage} if usage else {})}}


def test_the_provider_is_selectable_and_the_preview_stays():
    assert isinstance(realtime_backend.create_backend({"OPENAI_API_KEY": "k"}, provider="openai"), OpenAIRealtime)
    assert type(realtime_backend.create_backend({}, provider="gpt-live")).__name__ == "GPTLive"
    assert oai.available({"OPENAI_API_KEY": " k "}) and not oai.available({})


async def test_tool_results_are_silent():
    g, sink = backend()
    await g.tool_result("c1", "pause", "paused")
    assert sink.sent == [{"type": "conversation.item.create", "item": {
        "type": "function_call_output", "call_id": "c1", "output": "paused"}}]


async def test_a_sentence_is_committed_and_answered_with_audio_at_24k():
    g, sink = backend()
    await g.speech_start()
    await g.audio(array("h", range(320)).tobytes())
    await g.speech_end()
    assert sink.types() == ["input_audio_buffer.append", "input_audio_buffer.commit", "response.create"]
    assert len(base64.b64decode(sink.sent[0]["audio"])) == 2 * 480  # 320 samples at 16 kHz are 480 at 24 kHz


async def test_a_call_that_beats_the_transcript_waits_for_the_words():
    g, sink = backend()
    await say(g)
    await g.receive(call("start_task", {"text": "model words"}))
    await g.receive(done())
    assert sink.kinds() == []  # held, and the reply's end waits with it
    await g.receive(words("打开计算器"))
    assert sink.kinds() == ["heard", "call", "turn_done"]
    assert sink.events[[e.kind for e in sink.events].index("heard")].text == "打开计算器"


async def test_words_first_then_the_call_goes_at_once():
    g, sink = backend()
    await say(g)
    await g.receive(words("wait"))
    await g.receive(call("pause"))
    await g.receive(done())
    assert sink.kinds() == ["heard", "call", "turn_done"]


async def test_a_call_with_no_words_goes_after_a_short_wait_and_is_judged_unheard(monkeypatch):
    monkeypatch.setattr(OpenAIRealtime, "words_wait_s", 0.01)
    g, sink = backend()
    await say(g)
    await g.receive(call("steer", {"text": "x"}))
    await g.receive(done())
    await asyncio.sleep(0.05)
    assert sink.kinds() == ["call", "turn_done"]  # no heard: LiveVoice refuses it as unheard
    await g.receive(words("late"))  # the given-up sentence's late words join nothing
    assert sink.kinds() == ["call", "turn_done"]


async def test_a_failed_transcription_ends_the_wait_at_once():
    g, sink = backend()
    await say(g)
    await g.receive(call("stop"))
    await g.receive(done())
    await g.receive({"type": "conversation.item.input_audio_transcription.failed", "item_id": "i1"})
    assert sink.kinds() == ["call", "turn_done"]


async def test_a_sentence_spoken_over_drops_its_audio_and_lets_live_voice_judge_its_call():
    g, sink = backend()
    await say(g)
    g.pending[0].item = "continuation"  # a question back: the one reply that is played
    await g.receive({"type": "response.output_audio.delta", "response_id": "r1",
                     "delta": base64.b64encode(bytes(4)).decode()})
    g.interrupt_playback()
    await asyncio.sleep(0)
    assert sink.types()[-1] == "response.cancel"
    await g.receive({"type": "response.output_audio.delta", "response_id": "r1",
                     "delta": base64.b64encode(bytes(4)).decode()})
    await g.receive(call("steer", {"text": "x"}, call_id="c1"))
    assert [e.kind for e in sink.events if e.kind == "audio"] == ["audio"]  # the late audio is dropped
    await g.receive(done())
    assert sink.kinds() == ["audio", "call", "turn_done"]  # a continuation's call does not wait for words


async def test_a_request_spoken_over_waits_for_its_words_and_goes_on():
    g, sink = backend()
    await say(g)
    await g.receive(call("start_task", {"text": "x"}))
    await g.receive(done())
    await g.speech_start()  # the next sentence begins 0.2 s later (a long request split by a breath)
    assert sink.kinds() == []
    await g.receive(words("打开备忘录"))
    assert sink.kinds() == ["heard", "call", "turn_done"]  # LiveVoice decides what of it still counts


async def test_the_next_sentence_s_words_and_call_wait_until_the_one_before_is_answered():
    g, sink = backend()
    await say(g, "i1", "r1")
    await g.speech_start()  # spoken over: the first reply keeps only a hold
    await g.audio(bytes(640))
    await g.speech_end()
    await g.receive({"type": "input_audio_buffer.committed", "item_id": "i2"})
    await g.receive(words("改成蓝色", item="i2"))
    assert sink.kinds() == []
    await g.receive(done("r1"))
    assert sink.kinds() == ["turn_done", "heard"]
    await g.receive({"type": "response.created", "response": {"id": "r2"}})
    await g.receive(call("steer", {"text": "x"}, response="r2"))
    await g.receive(done("r2"))
    assert sink.kinds() == ["turn_done", "heard", "call", "turn_done"]


async def test_calls_sent_twice_get_one_result():
    g, sink = backend()
    await say(g)
    await g.receive(words("pause"))
    await g.receive(call("pause"))
    await g.receive(call("pause"))
    assert sink.kinds() == ["heard", "call"]


async def test_the_task_state_picks_tools_and_rules_before_a_sentence():
    running = [False]
    g, sink = backend(lambda: running[0])
    g._configured = g._state()
    await say(g)
    await g.receive(done())
    assert "session.update" not in sink.types()
    running[0] = True
    sink.sent.clear()
    await g.speech_start()
    update = sink.sent[0]
    assert update["type"] == "session.update" and update["session"]["type"] == "realtime"
    names = {t["name"] for t in update["session"]["tools"]}
    assert {"steer", "pause", "stop", "resume"} <= names and "answer" not in names
    assert "A task is already active" in update["session"]["instructions"]


async def test_idle_has_no_control_kinds_and_a_question_on_screen_gives_answer():
    g, sink = backend(lambda: True)
    g._tools = (INTENT_TOOL,)
    g.bind_question(lambda: ("c1", "Allow the click?"))
    await g.speech_start()
    kinds = [(m["type"], m.get("item", {}).get("content", [{}])[0].get("text", "")) for m in sink.sent]
    assert any("request, change, answer, stop" in m["session"]["instructions"]
               for m in sink.sent if m["type"] == "session.update")
    assert ("conversation.item.create", oai.QUESTION_NOTE + "Allow the click?") in kinds
    g2, sink2 = backend(lambda: False)
    g2._tools = (INTENT_TOOL,)
    await g2.speech_start()
    session = sink2.sent[0]["session"]
    assert {t["name"] for t in session["tools"]} == {"intent"}
    assert "Kinds that apply now: request, cancel_queued, question, chat, ack, unclear." in session["instructions"]


async def test_respond_lets_the_model_speak_once_more_for_the_same_sentence():
    g, sink = backend()
    await say(g)
    await g.receive(words("点那个"))
    await g.receive(call("start_task", {"text": "点那个"}))
    await g.respond("c1", "start_task", "ask which one")
    sink.sent.clear()
    await g.receive(done())
    assert sink.types() == ["response.create"]
    await g.receive({"type": "response.created", "response": {"id": "r2"}})
    await g.receive({"type": "response.output_audio_transcript.delta", "response_id": "r2", "delta": "哪一个？"})
    await g.receive(done("r2"))
    assert sink.kinds() == ["heard", "call", "turn_done", "said", "turn_done"]


async def test_usage_is_priced_with_the_transcription():
    g, sink = backend()
    await say(g)
    usage = {"input_tokens": 411, "output_tokens": 13, "input_token_details": {
        "text_tokens": 373, "audio_tokens": 38, "image_tokens": 0, "cached_tokens": 0},
        "output_token_details": {"text_tokens": 13, "audio_tokens": 0}}
    await g.receive(words("pause", usage={"type": "tokens", "input_tokens": 40, "output_tokens": 5,
                                          "input_token_details": {"audio_tokens": 40}}))
    await g.receive(call("pause"))
    await g.receive(done(usage=usage))
    billed = [e.usd for e in sink.events if e.kind == "usage"]
    expected = (373 * 4 + 38 * 32 + 13 * 24) / 1e6 + (40 * 3 + 5 * 5) / 1e6
    assert len(billed) == 1 and abs(billed[0] - expected) < 1e-12


async def test_cached_tokens_are_cheaper():
    usage = {"input_tokens": 1000, "output_tokens": 0, "input_token_details": {
        "text_tokens": 1000, "cached_tokens": 800, "cached_tokens_details": {"text_tokens": 800}}}
    assert abs(oai.cost_usd(usage) - (200 * 4 + 800 * 0.4) / 1e6) < 1e-12


async def test_a_cancel_with_nothing_to_cancel_is_harmless():
    g, sink = backend()
    await g.receive({"type": "error", "error": {"code": "response_cancel_not_active"}})
    try:
        await g.receive({"type": "error", "error": {"code": "other"}})
    except ConnectionError:
        pass
    else:
        raise AssertionError("an unknown error closes the connection")


async def test_keep_alive_sends_the_current_settings_and_no_turn():
    g, sink = backend(lambda: False)
    await g.keep_alive()
    assert sink.types() == ["session.update"]


async def test_a_sentence_needs_speech_and_pictures_go_once_while_speaking():
    g, sink = backend()
    await g.speech_start()
    try:
        await g.speech_end()
    except ValueError:
        pass
    else:
        raise AssertionError("a sentence needs speech")
    await g.speech_start()
    await g.frame(b"\xff\xd8x")
    assert sink.sent == []  # no picture before the speech
    await g.audio(bytes(640))
    await g.frame(b"\xff\xd8x")
    await g.frame(b"\xff\xd8y")
    images = [m for m in sink.sent if m["type"] == "conversation.item.create"]
    assert len(images) == 1 and images[0]["item"]["content"][0]["type"] == "input_image"


def test_upsampling_is_seamless_across_blocks():
    whole = array("h", range(0, 3000, 3)).tobytes()
    one = Upsampler()(whole)
    split = Upsampler()
    two = split(whole[:300]) + split(whole[300:])
    assert one == two
    assert abs(len(one) // 2 - len(whole) // 2 * 3 // 2) <= 2


async def test_late_words_while_a_given_up_call_is_passed_on_end_the_sentence_once(monkeypatch):
    monkeypatch.setattr(OpenAIRealtime, "words_wait_s", 0.01)
    g, sink = backend()
    slow = asyncio.Event()

    async def emit(event):
        sink.events.append(event)
        if event.kind == "call":
            await slow.wait()  # LiveVoice yields while it acts on the call
    g.emit = emit
    await say(g, "i1", "r1")
    await g.receive(call("steer", {"text": "x"}))
    await g.receive(done())
    await asyncio.sleep(0.05)  # given up: the call is being passed on
    await g.receive(words("late", item="i1"))
    slow.set()
    await asyncio.sleep(0.01)
    assert sink.kinds() == ["call", "turn_done"] and not g.pending


async def test_close_bills_a_reply_that_waited_for_words():
    g, sink = backend()
    await say(g)
    await g.receive(call("pause"))
    await g.receive(done(usage={"input_tokens": 100, "output_tokens": 0}))
    await g.close()
    assert [round(e.usd, 6) for e in sink.events if e.kind == "usage"] == [0.0004]


async def test_only_the_reply_the_user_is_owed_is_played():
    g, sink = backend()
    await say(g)
    audio = {"type": "response.output_audio.delta", "response_id": "r1", "delta": base64.b64encode(bytes(4)).decode()}
    await g.receive(audio)  # small talk, or speech next to a call: never played
    await g.receive({"type": "response.output_audio_transcript.delta", "response_id": "r1", "delta": "好的"})
    await g.receive(words("点那个"))
    await g.receive(call("start_task", {"text": "点那个"}))
    await g.respond("c1", "start_task", "ask which one")
    await g.receive(done())
    await g.receive({"type": "response.created", "response": {"id": "r2"}})
    await g.receive({**audio, "response_id": "r2"})  # the question back is played
    await g.receive(done("r2"))
    assert [e.kind for e in sink.events if e.kind in ("audio", "said")] == ["said", "audio"]


async def test_an_empty_final_transcript_is_the_word_of_no_speech_before_the_turn_ends():
    # Measured 2026-12-21: silence, hiss, noise and a knock, 10 of 10, each got transcription.completed with "" (and
    # speech always words): the positive word that there was no speech in the sentence (P0 contract, 298de1be).
    g, sink = backend()
    await say(g)
    await g.receive(words(""))
    await g.receive(done())
    kinds = [(e.kind, e.text) for e in sink.events if e.kind != "usage"]
    assert ("progress", "no_speech") in kinds and ("heard", "") not in kinds
    assert kinds.index(("progress", "no_speech")) < kinds.index(("turn_done", ""))


async def test_a_call_on_an_empty_transcript_goes_after_the_word_of_no_speech():
    g, sink = backend()
    await say(g)
    await g.receive(call("pause"))  # on silence the model once called pause (measured): LiveVoice judges it
    await g.receive(done())
    await g.receive(words("  "))
    kinds = [(e.kind, e.text) for e in sink.events if e.kind != "usage"]
    assert [k for k, _ in kinds if k != "progress"] == ["call", "turn_done"]
    assert kinds.index(("progress", "no_speech")) < [k for k, _ in kinds].index("call")


async def test_a_failed_transcription_or_none_at_all_is_no_word_of_no_speech(monkeypatch):
    monkeypatch.setattr(OpenAIRealtime, "words_wait_s", 0.01)
    g, sink = backend()
    await say(g)
    await g.receive(done())
    await g.receive({"type": "conversation.item.input_audio_transcription.failed", "item_id": "i1"})
    await say(g, "i2", "r2")
    await g.receive(call("steer", {"text": "x"}, response="r2"))
    await g.receive(done("r2"))
    await asyncio.sleep(0.05)  # no transcript in time: missing words are no evidence
    assert ("progress", "no_speech") not in [(e.kind, e.text) for e in sink.events]


async def test_a_transcript_sent_twice_is_heard_once():
    g, sink = backend()
    await say(g)
    await g.receive(words("wait"))
    await g.receive(words("go on"))
    assert [e.text for e in sink.events if e.kind == "heard"] == ["wait"]


@pytest.mark.parametrize("kind, refused", [("invalid_request_error", True), ("server_error", False), (None, False)])
async def test_a_session_the_server_refuses_does_not_open(monkeypatch, kind, refused):
    """Only a request it does not take says something about the settings it was given (``SetupRefused``)."""
    import websockets

    from openskydive_bridge.live_port import SetupRefused

    class Refusing(Sink):
        transport = None

        async def recv(self):
            answers = [{"type": "error", "error": {"type": kind, "code": "invalid_value"}}, {"type": "session.updated"}]
            self.asked = getattr(self, "asked", -1) + 1
            return json.dumps(answers[self.asked])

    async def connect(url, **_):
        return Refusing()

    monkeypatch.setattr(websockets, "connect", connect)
    with pytest.raises(ConnectionError) as raised:
        await OpenAIRealtime({"OPENAI_API_KEY": "k"}).open(INSTRUCTIONS, TOOLS, Sink().emit)
    assert isinstance(raised.value, SetupRefused) is refused
