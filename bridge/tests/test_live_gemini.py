"""Offline checks for Gemini Live under the voice rules: calls wait for the user's words, the task state picks the
tools, tool results are silent. No test here reaches the network."""
import asyncio
import base64
import json

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_port import INSTRUCTIONS, INTENT_TOOL, TOOLS, LiveEvent
from openskydive_bridge.model_config import ConfigError


class Sink:
    def __init__(self):
        self.sent = []
        self.events = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        pass

    async def ping(self):
        pong = asyncio.get_running_loop().create_future()
        pong.set_result(0.0)
        return pong

    async def emit(self, event):
        self.events.append(event)

    def kinds(self):
        return [e.kind for e in self.events if e.kind not in ("progress", "usage")]


@pytest.fixture(autouse=True)
def words_settle_at_once(monkeypatch):
    """Most tests here send their events back to back: the wait for more of a sentence's words is 0 unless a test
    sets it (live it is WORDS_SETTLE_S)."""
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)


def backend(running=None, paused=None):
    g = GeminiLive({"GEMINI_API_KEY": "k"})
    g._instructions, g._tools = INSTRUCTIONS, TOOLS
    g._ws = sink = Sink()
    g._on_event = sink.emit
    if running is not None:
        g.bind_task_state(running, paused or (lambda: False))
    return g, sink


def call(name, args=None, call_id="c1"):
    return {"toolCall": {"functionCalls": [{"id": call_id, "name": name, "args": args or {}}]}}


WORDS = lambda text: {"serverContent": {"inputTranscription": {"text": text}}}  # noqa: E731
DONE = {"serverContent": {"turnComplete": True}}


SPEECH = {"voiceActivity": {"type": "ACTIVITY_START"}}  # the server found speech in the activity


async def say(g, voiced=True):
    await g.speech_start()
    await g.audio(bytes(640))
    if voiced:
        await g.receive(SPEECH)
    await g.speech_end()


async def test_tool_results_are_silent_and_scheduling_sits_beside_the_response():
    g, sink = backend()
    await g.tool_result("c1", "pause", "paused")
    response = sink.sent[-1]["toolResponse"]["functionResponses"][0]
    assert response == {"id": "c1", "name": "pause", "response": {"result": "paused"}, "scheduling": "SILENT"}


async def test_a_call_that_beats_the_transcript_waits_for_the_words():
    g, sink = backend()
    await say(g)
    await g.receive(call("start_task", {"text": "model words"}))
    assert sink.kinds() == []  # held
    await g.receive(WORDS("打开计算器"))
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "call", "turn_done"]
    assert sink.events[[e.kind for e in sink.events].index("heard")].text == "打开计算器"


async def test_words_first_then_the_call_goes_at_once():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("wait"))
    await g.receive(call("pause"))
    assert sink.kinds() == ["heard", "call"]


async def test_a_call_with_no_words_goes_after_a_short_wait_and_is_judged_unheard(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 0.01)
    g, sink = backend()
    await say(g)
    await g.receive(call("steer", {"text": "blue"}))
    await g.receive(DONE)
    assert sink.kinds() == []
    await asyncio.sleep(0.05)
    assert sink.kinds() == ["call", "turn_done"]  # no heard: LiveVoice refuses it ("Didn't catch that")


async def test_words_after_the_reply_ended_still_decide_the_waiting_call(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 5)
    g, sink = backend()
    await say(g)
    await g.receive(call("stop"))
    await g.receive(DONE)
    await g.receive(WORDS("cancel the task"))
    assert sink.kinds() == ["heard", "call", "turn_done"]
    await g.close()


async def test_a_sentence_spoken_over_still_passes_its_call_on_for_live_voice_to_judge():
    # v7, 2026-12-21: a request said just before the next sentence was lost here; LiveVoice decides now (as for Qwen).
    g, sink = backend()
    await say(g)
    await g.speech_start()  # the user speaks again before the reply
    await g.receive(WORDS("打开计算器"))
    await g.receive(call("start_task", {"text": "打开计算器"}))
    assert sink.kinds() == ["heard", "call"]
    g2, sink2 = backend()
    await say(g2)
    await g2.speech_start()
    await g2.receive(call("pause"))
    await g2.receive(DONE)
    assert sink2.kinds() == ["call", "turn_done"]


async def test_the_next_sentence_s_words_wait_until_the_one_before_is_answered():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("first"))
    await say(g)  # spoken over: the first reply is cut
    await g.receive(WORDS("second"))
    assert [e.text for e in sink.events if e.kind == "heard"] == ["first"]
    await g.receive(DONE)
    assert [e.text for e in sink.events if e.kind == "heard"] == ["first", "second"]


async def test_words_that_belong_to_no_ended_sentence_never_join_the_next(monkeypatch):
    # Gemini transcribes only after a sentence's end: a piece heard while one is said is an older sentence's late word
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 0.01)
    g, sink = backend()
    await say(g)
    await g.receive(call("start_task", {"text": "x"}))
    await g.receive(DONE)
    await asyncio.sleep(0.05)  # given up: no words came
    await g.speech_start()
    await g.audio(bytes(640))
    await g.receive(WORDS("可以"))  # its late word, while the next sentence is said
    await g.speech_end()
    await g.receive(WORDS("打开备忘录"))
    assert [e.text for e in sink.events if e.kind == "heard"] == ["打开备忘录"]


async def test_a_reply_owed_after_respond_that_never_comes_does_not_take_the_next_sentence_s():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("点那个"))
    await g.receive(call("steer", {"text": "x"}))
    await g.respond("c1", "steer", "ask which one")
    await g.receive(DONE)
    assert g.pending[0].continuation
    await say(g)  # the question never came; the user speaks again
    assert sink.kinds() == ["heard", "call", "turn_done", "turn_done"]  # the owed reply ended unanswered
    await g.receive(WORDS("红色那个"))
    await g.receive(call("steer", {"text": "red"}, call_id="c2"))
    assert sink.kinds()[-2:] == ["heard", "call"]
    await g.close()


async def test_calls_with_no_id_are_not_taken_for_one_sent_twice():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("wait"))
    await g.receive(call("pause", call_id=""))
    await g.receive(call("stop", call_id=""))
    await g.receive(DONE)  # a stop waits for the end of the reply (S-1)
    assert sink.kinds() == ["heard", "call", "call", "turn_done"]  # both reach LiveVoice, which answers the second


async def test_the_task_state_picks_tools_and_rules_before_a_sentence():
    running = [False]
    g, sink = backend(running=lambda: running[0])
    g._configured = g._state()
    running[0] = True
    progress = "2 of 5 steps"
    g.bind_progress(lambda: progress)
    await g.speech_start()
    update = next(m["contextUpdate"] for m in sink.sent if "contextUpdate" in m)
    names = [f["name"] for f in update["tools"]["tools"][0]["functionDeclarations"]]
    assert {"steer", "pause", "stop"} <= set(names) and "answer" not in names
    assert "Current task state: running" in update["systemInstruction"]["parts"][0]["text"]
    notes = [m["clientContent"]["turns"][0]["parts"][0]["text"] for m in sink.sent if "clientContent" in m]
    assert notes == [live_gemini.PROGRESS_NOTE + progress]
    await g.audio(bytes(640))
    await g.speech_end()
    sink.sent.clear()
    await g.speech_start()  # nothing changed: nothing told again
    assert [list(m) for m in sink.sent] == [["realtimeInput"]]


async def test_idle_has_no_control_kinds_and_a_question_on_screen_gives_answer():
    g, sink = backend(running=lambda: False)
    g._tools = (INTENT_TOOL,)
    told, tools = g._rules(g._state())
    assert [t["name"] for t in tools] == ["intent"]
    assert "Kinds that apply now: request, cancel_queued, question, chat, ack, unclear." in told
    g2, _ = backend(running=lambda: True)
    g2._tools = (INTENT_TOOL,)
    g2.bind_question(lambda: ("q1", "Allow deleting the file?"))
    told, tools = g2._rules(g2._state())
    assert [t["name"] for t in tools] == ["intent"] and "kind answer with answer allow" in told
    assert "request, change, answer, stop" in told


async def test_text_to_read_out_is_sent_as_a_turn_of_its_own_and_its_reply_is_played():
    g, sink = backend()
    await g.say("Tell the user: 130,543")
    assert [m["realtimeInput"] for m in sink.sent] == [{"activityStart": {}}, {"text": "Tell the user: 130,543"}, {"activityEnd": {}}]
    await g.receive(AUDIO)
    await g.receive(DONE)
    assert [k for k in sink.kinds() if k != "said"] == ["audio", "turn_done"] and not g.pending
    await g.close()


@pytest.mark.parametrize("ends", [[{"serverContent": {"interrupted": True}}, DONE], [DONE], []])
async def test_an_answer_said_before_the_text_is_read_out_keeps_its_own_reply(ends):
    g, sink = backend()
    await g.say("Read this question")
    await say(g)
    for late in ends:  # the end of the reply that was cut, once the answer is already said
        await g.receive(late)
    assert len(g.pending) == 1 and not g.pending[0].interrupted
    await g.receive(WORDS("stop"))
    await g.receive(call("stop"))
    await g.receive(DONE)
    assert sink.kinds() == ["turn_done", "heard", "call", "turn_done"] and not g.pending
    await g.close()


async def test_respond_lets_the_model_speak_once_more_for_the_same_sentence():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("点那个按钮"))
    await g.receive(call("steer", {"text": "x"}))
    await g.respond("c1", "steer", "ask which one")
    assert sink.sent[-1]["toolResponse"]["functionResponses"][0]["scheduling"] == "WHEN_IDLE"
    await g.receive(DONE)
    assert len(g.pending) == 1 and g.pending[0].continuation
    await g.receive(call("steer", {"text": "y"}, call_id="c2"))  # held? no: the owed reply's call goes on  # a continuation's call is not held
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "call", "turn_done", "call", "turn_done"]


AUDIO = {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": base64.b64encode(b"ab").decode()}}]},
                           "outputTranscription": {"text": "hi"}}}


async def test_small_talk_and_speech_next_to_a_call_are_never_played():
    # v7, 2026-12-21: Gemini spoke to "嗯" and next to its calls. Its words still count, as a length in the log.
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("打开计算器"))
    await g.receive(call("start_task", {"text": "打开计算器"}))
    await g.receive(AUDIO)
    await g.receive(DONE)
    assert "audio" not in sink.kinds() and "said" in sink.kinds()


async def test_playback_cut_here_drops_the_rest_of_the_owed_reply():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("点那个按钮"))
    await g.receive(call("steer", {"text": "x"}))
    await g.respond("c1", "steer", "ask which one")
    await g.receive(DONE)
    await g.receive(AUDIO)  # the question back: played
    g.interrupt_playback()
    await g.receive(AUDIO)
    assert sink.kinds()[-3:] == ["turn_done", "said", "audio"]


async def test_the_server_cut_ends_the_reply_and_its_usage_is_counted():
    g, sink = backend()
    await say(g)
    await g.receive({"serverContent": {"interrupted": True}})
    await g.receive({"serverContent": {"turnComplete": True}, "usageMetadata": {"promptTokenCount": 10}})
    assert [e.kind for e in sink.events if e.kind != "progress"] == ["usage", "turn_done"]
    assert not g.pending


async def test_activity_end_is_the_commit_and_go_away_is_said():
    g, sink = backend()
    await g.receive({"voiceActivity": {"type": "ACTIVITY_END"}})
    await g.receive({"goAway": {"timeLeft": "50s"}})
    assert sink.events == [LiveEvent("progress", text="committed"), LiveEvent("going_away", reason="50s")]


async def test_keep_alive_sends_the_current_rules_and_no_turn():
    g, sink = backend(running=lambda: False)
    await g.keep_alive()
    assert list(sink.sent[-1]) == ["contextUpdate"]


async def test_a_sentence_needs_speech_and_pictures_go_once_while_speaking():
    g, sink = backend()
    await g.speech_start()
    with pytest.raises(ValueError):
        await g.speech_end()
    await g.speech_start()
    await g.frame(b"before audio")
    await g.audio(bytes(640))
    await g.frame(b"one")
    await g.frame(b"two")
    frames = [m for m in sink.sent if "video" in m.get("realtimeInput", {})]
    assert len(frames) == 1


async def test_a_sentence_the_server_found_no_speech_in_ends_with_no_reply(monkeypatch):
    # v8.1, 2026-12-21: such a sentence got nothing back; the ear waited 8 s, then closed, and the next one was lost.
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.01)
    g, sink = backend()
    await say(g, voiced=False)
    await asyncio.sleep(0.05)
    assert sink.kinds() == ["turn_done"] and not g.pending


async def test_a_sentence_with_speech_found_after_its_end_is_not_given_up(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.05)
    g, sink = backend()
    await say(g, voiced=False)
    await g.receive(SPEECH)  # late: all of it had not reached the server yet
    await asyncio.sleep(0.1)
    assert sink.kinds() == [] and len(g.pending) == 1
    await g.receive(WORDS("继续"))
    await g.receive(call("resume"))
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "call", "turn_done"]


async def test_an_unheard_sentence_behind_one_still_answered_ends_in_its_place(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.01)
    g, sink = backend()
    await say(g)
    await say(g, voiced=False)  # a noise, said before the first one's reply
    await asyncio.sleep(0.05)
    assert sink.kinds() == [] and len(g.pending) == 2
    await g.receive(WORDS("打开计算器"))
    await g.receive(call("start_task", {"text": "打开计算器"}))
    await g.receive(DONE)  # the first one's reply: the unheard one ends right after it
    assert sink.kinds() == ["heard", "call", "turn_done", "turn_done"] and not g.pending


async def test_an_unheard_sentence_says_no_speech_just_before_it_ends(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.01)
    g, sink = backend()
    await say(g, voiced=False)
    await asyncio.sleep(0.05)
    assert [(e.kind, e.text) for e in sink.events if e.kind in ("progress", "turn_done")] == [
        ("progress", "no_speech"), ("turn_done", "")]


async def test_a_sentence_that_got_a_call_is_not_given_up_as_unheard(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.01)
    g, sink = backend()
    await say(g, voiced=False)
    await g.receive(call("start_task", {"text": "open notes"}))
    await asyncio.sleep(0.05)
    assert len(g.pending) == 1 and "turn_done" not in sink.kinds()
    await g.close()


async def test_speech_with_no_words_is_not_no_speech(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 0.01)
    g, sink = backend()
    await say(g)  # ACTIVITY_START came: someone spoke, though no words come
    await g.receive(DONE)
    await asyncio.sleep(0.05)
    assert "no_speech" not in [e.text for e in sink.events if e.kind == "progress"]
    assert sink.kinds() == ["turn_done"]


@pytest.mark.parametrize("args", [{"kind": "answer", "answer": "allow", "evidence": "可以"},
                                  {"kind": "resume", "evidence": "可以"}, {"kind": "stop", "evidence": "可以"},
                                  {"kind": "cancel_queued", "evidence": "可以"}])
async def test_an_answer_a_resume_or_a_stop_waits_for_all_of_the_sentences_words(args):
    # Re-review S-1 (2026-12-22): Gemini sends the transcript in pieces. "可以" came, the call went and approved, and
    # "等一下再说吗？" came after it. A call that lets something go on or end waits for the end of the reply.
    g, sink = backend()
    await say(g)
    await g.receive(call("intent", args))
    await g.receive(WORDS("可以"))
    assert "call" not in sink.kinds()
    await g.receive(WORDS("等一下再说吗？"))
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "heard", "call", "turn_done"]


async def test_a_pause_goes_at_its_first_words():
    g, sink = backend()
    await say(g)
    await g.receive(call("intent", {"kind": "pause", "evidence": "停"}))
    await g.receive(WORDS("停"))
    assert sink.kinds() == ["heard", "call"]


@pytest.mark.parametrize("kind", ["answer", "resume", "stop", "cancel_queued"])
async def test_a_decisive_call_after_the_reply_ended_waits_for_the_transcript_to_settle(kind, monkeypatch):
    # Delta review S-C (2026-12-22): toolCall, turnComplete, then the transcript in pieces; the call went at "可以".
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.05)
    g, sink = backend()
    await say(g)
    await g.receive(call("intent", {"kind": kind, "answer": "allow", "evidence": "可以"}))
    await g.receive(DONE)
    await g.receive(WORDS("可以"))
    assert "call" not in sink.kinds()
    await asyncio.sleep(0.02)
    await g.receive(WORDS("等一下再说吗？"))
    assert "call" not in sink.kinds()
    await asyncio.sleep(0.1)
    assert sink.kinds() == ["heard", "heard", "call", "turn_done"]


async def test_words_that_settled_before_the_reply_ended_let_the_call_go_at_its_end(monkeypatch):
    # Measured live, 2026-12-22 (Gemini, 9 of 9): the transcript came in one piece 0.3-0.5 s before toolCall, and
    # turnComplete came at once after the call, with no tool response yet.
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.05)
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("继续"))
    await asyncio.sleep(0.08)
    await g.receive(call("intent", {"kind": "resume", "evidence": "继续"}))
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "call", "turn_done"]


@pytest.mark.parametrize("code, refused", [(1007, True), (1008, False), (1011, False)])
async def test_a_connection_closed_on_the_setup_says_whether_the_settings_were_refused(monkeypatch, code, refused):
    """1007: a value it does not take, such as a language code. A refused key (1008) or a server error is none of that."""
    import websockets
    from websockets.frames import Close

    from openskydive_bridge.live_port import SetupRefused

    class Closing(Sink):
        transport = None

        async def recv(self):
            raise websockets.ConnectionClosedError(Close(code, "no"), None)

    async def connect(url, **_):
        return Closing()

    monkeypatch.setattr(websockets, "connect", connect)
    with pytest.raises(ConnectionError) as raised:
        await GeminiLive({"GEMINI_API_KEY": "k"}).open(INSTRUCTIONS, TOOLS, Sink().emit)
    assert isinstance(raised.value, SetupRefused) is refused


@pytest.mark.parametrize("url", ["wss://relay.example/ws/live", "ws://127.0.0.1:18521/u1/ws/live", "ws://localhost:18521/ws"])
def test_the_live_server_can_be_another(url):
    assert live_gemini.address({"OPENSKYDIVE_GEMINI_URL": url}) == url


def test_without_an_address_google_is_asked():
    assert live_gemini.address({}) == live_gemini.address({"OPENSKYDIVE_GEMINI_URL": " "}) == live_gemini.URL


@pytest.mark.parametrize("url", ["ws://relay.example/ws", "https://127.0.0.1/ws", "wss://me:secret@relay.example/ws", "wss://relay.example/ws?key=1"])
async def test_an_address_the_key_may_not_go_to_opens_no_connection(url, monkeypatch):
    async def connect(*args, **kwargs):
        raise AssertionError("dialled")

    monkeypatch.setattr(live_gemini, "connect", connect)
    backend = live_gemini.GeminiLive({"GEMINI_API_KEY": "k", "OPENSKYDIVE_GEMINI_URL": url})
    with pytest.raises(ConfigError, match="OPENSKYDIVE_GEMINI_URL"):
        await backend.open("", (), None)


@pytest.mark.parametrize("url, direct", [("ws://127.0.0.1:9/x", True), ("ws://localhost:9/x", True), ("wss://gateway.example/x", False)])
async def test_a_server_on_this_computer_is_reached_without_a_proxy(monkeypatch, url, direct):
    import websockets
    seen = {}

    async def connect(address, **how):
        seen.update(how)
        raise OSError

    monkeypatch.setattr(websockets, "connect", connect)
    with pytest.raises(ConnectionError):
        await live_gemini._dial({"GEMINI_API_KEY": "k"}, url, live_gemini.DEFAULT_MODEL)
    assert (seen["proxy"] is None) == direct


async def test_the_key_does_not_follow_a_redirect():
    asked = []

    async def server(reader, writer, answer):
        head = await reader.readuntil(b"\r\n\r\n")
        asked.append(head.decode().lower())
        writer.write(answer)
        await writer.drain()
        writer.close()

    other = await asyncio.start_server(lambda r, w: server(r, w, b"HTTP/1.1 404 No\r\n\r\n"), "127.0.0.1", 0)
    moved = f"HTTP/1.1 302 Found\r\nLocation: ws://127.0.0.1:{other.sockets[0].getsockname()[1]}/x\r\n\r\n".encode()
    first = await asyncio.start_server(lambda r, w: server(r, w, moved), "127.0.0.1", 0)
    async with other, first:
        with pytest.raises(ConnectionError):
            await live_gemini._dial({"GEMINI_API_KEY": "k"}, f"ws://127.0.0.1:{first.sockets[0].getsockname()[1]}/x", live_gemini.DEFAULT_MODEL)
    assert len(asked) == 1 and "x-goog-api-key: k" in asked[0]


@pytest.mark.parametrize(("sent", "code"), [
    ({"turnCompleteReason": "MALFORMED_FUNCTION_CALL"}, "MALFORMED_FUNCTION_CALL"), ({}, "none"),
    ({"turnCompleteReason": "the user said open Notepad"}, "other"), ({"turnCompleteReason": 7}, "other"),
])
async def test_the_end_of_a_reply_says_why_the_server_ended_it(sent, code):
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("open Notepad"))
    await g.receive({"serverContent": {"turnComplete": True, **sent}})
    assert sink.events[-1] == LiveEvent("turn_done", end_code=code)


async def test_the_end_of_the_next_reply_does_not_replace_why_this_one_ended(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 0.01)
    g, sink = backend()
    await say(g)
    await g.receive(call("steer", {"text": "blue"}))  # waits for its words
    for code in ("NEED_MORE_INPUT", "RESPONSE_REJECTED"):
        await g.receive({"serverContent": {"turnComplete": True, "turnCompleteReason": code}})
    await asyncio.sleep(0.05)
    assert sink.events[-1] == LiveEvent("turn_done", end_code="NEED_MORE_INPUT")


async def test_a_reply_with_no_call_ends_once_the_words_have_settled(monkeypatch):
    # LiveVoice may carry out a sentence that the model called nothing for (lost_words.py): all of it, not its first piece.
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.05)
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("打开记事本"))
    await g.receive(DONE)
    await asyncio.sleep(0.02)
    await g.receive(WORDS("，先不要写"))
    assert "turn_done" not in sink.kinds()
    await asyncio.sleep(0.1)
    assert sink.kinds() == ["heard", "heard", "turn_done"]


async def test_a_reply_with_no_call_ends_at_once_when_its_words_came_long_before(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.05)
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("打开记事本"))
    await asyncio.sleep(0.08)
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "turn_done"]
