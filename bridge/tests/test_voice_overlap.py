"""Interruptions and short acknowledgements, with synthetic PCM and no external services."""
import base64

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.speech_detect import SpeechDetector
from .test_gpt_live_preview import LOUD, OLD, QUIET, setup, until
from .test_live_qwen import Offline
from .test_live_voice import App, call
from .test_local_words import FakeSpotter, to_model


def played(events):
    return [base64.b64decode(e.fields["pcm"]) for e in events if e.type == "voice_audio"]


@pytest.mark.parametrize("reply", ["嗯嗯", "哦，好的。", "Mm-hmm.", "uh huh"])
async def test_acknowledgement_keeps_audio_only_and_never_opens_a_new_turn(reply):
    spotter = FakeSpotter("说一下今天的安排")
    app = App(spotter=spotter, detector=SpeechDetector())
    try:
        await app.voice_on()
        await app.speak()
        await app.backend.says(LiveEvent("audio", data=OLD))
        sent = to_model(app)
        cuts = len(app.of("voice_cut"))
        spotter.final, spotter.partial = reply, ""
        for block in [LOUD] * 4:
            await app.live.listen(block)
        await app.backend.says(LiveEvent("audio", data=OLD))
        for block in [QUIET] * 25:
            await app.live.listen(block)
        await app.backend.says(LiveEvent("audio", data=OLD), call("start_task", text="Open the calculator"))
        assert to_model(app) == sent
        assert len(app.of("voice_cut")) == cuts
        first, soft, last = played(app.events)
        assert first == last == OLD and 0 < int.from_bytes(soft[:2], "little") < 16384
        assert not app.of("voice_request") and not app.live._turn
    finally:
        await app.session.close()


@pytest.mark.parametrize("words", ["嗯，停一下", "嗯，换成上个月的记录", "嗯？", "no, wait", ""])
async def test_uncertain_speech_or_a_correction_still_cuts_the_old_reply(words):
    spotter = FakeSpotter("说一下今天的安排")
    app = App(spotter=spotter, detector=SpeechDetector())
    try:
        await app.voice_on()
        await app.start()
        await app.speak()
        await app.backend.says(LiveEvent("audio", data=OLD))
        cuts = len(app.of("voice_cut"))
        spotter.final, spotter.partial = words, "嗯"
        for block in [LOUD] * 4 + [QUIET] * 25:
            await app.live.listen(block)
        assert app.session._arbiter.paused
        assert len(app.of("voice_cut")) == cuts + 1
        await app.backend.says(LiveEvent("audio", data=OLD))
        assert played(app.events) == [OLD]
    finally:
        await app.session.close()


async def test_preview_listens_through_a_backchannel_but_still_holds_the_desktop():
    voice, peer, events, pauses = setup()
    voice._spotter = FakeSpotter("嗯嗯", partial="嗯")
    try:
        voice.feed(QUIET)
        await until(lambda: voice._backend is not None)
        await peer.emit(LiveEvent("audio", data=OLD))
        frames = [LOUD] * 5 + [QUIET] * 15
        for frame in frames:
            voice.feed(frame)
        await until(lambda: len(peer.uplink) == len(frames))
        assert peer.uplink == frames and pauses == [1]
        assert not peer.muted and not any(e.type == "voice_cut" for e in events)
        await peer.emit(LiveEvent("audio", data=OLD))
        assert played(events) == [OLD, OLD]
        voice._spotter = FakeSpotter("停一下")
        for frame in [LOUD] * 3:
            voice.feed(frame)
        await until(lambda: len(peer.uplink) == len(frames) + 3)
        assert peer.muted and pauses == [1, 1]
        assert [e.type for e in events].count("voice_cut") == 1
    finally:
        await voice.turn_off()


async def test_qwen_keeps_the_same_reply_through_an_ack_then_cancels_on_stop():
    spotter = FakeSpotter("说一下今天的安排")
    app = App(spotter=spotter, detector=SpeechDetector())
    q = Offline({"DASHSCOPE_REGION": "cn-beijing"})
    app.live.providers = {"qwen": lambda: q}
    try:
        await app.voice_on(voice_provider="qwen")
        await app.speak()
        await q.receive(dict(type="response.created", response=dict(id="old")))
        audio = dict(type="response.audio.delta", response_id="old", delta=base64.b64encode(OLD).decode())
        await q.receive(audio)
        q.ws.sent.clear()
        spotter.final, spotter.partial = "嗯嗯", "嗯"
        for frame in [LOUD] * 5 + [QUIET] * 25:
            await app.live.listen(frame)
        await q.receive(audio)
        assert not q.ws.sent and played(app.events) == [OLD, OLD]
        spotter.final = spotter.partial = "停一下"
        for frame in [LOUD] * 2:
            await app.live.listen(frame)
        await until(lambda: q.ws.sent)
        assert [m["type"] for m in q.ws.sent] == ["response.cancel"]
        await q.receive(audio)
        assert played(app.events) == [OLD, OLD]
    finally:
        await app.session.close()


@pytest.mark.parametrize("ended", [False, True])
async def test_old_speech_cannot_cancel_a_task_during_or_after_an_ack(ended):
    spotter = FakeSpotter("说一下今天的安排")
    app = App(spotter=spotter, detector=SpeechDetector())
    try:
        await app.voice_on()
        await app.start()
        await app.speak()
        await app.backend.says(LiveEvent("audio", data=OLD))
        spotter.final = spotter.partial = "嗯嗯"
        for block in [LOUD] * 4 + [QUIET] * (25 if ended else 0):
            await app.live.listen(block)
        await app.backend.says(call("stop"))
        assert app.session._arbiter.paused
        assert not any(e.fields["intent"] == "stop" for e in app.of("voice_intent"))
    finally:
        await app.session.close()


async def test_preview_silent_track_cannot_start_a_probe_and_close_forgets_it():
    voice, peer, events, _ = setup()
    voice._spotter = FakeSpotter("嗯嗯")
    try:
        voice.feed(QUIET)
        await until(lambda: voice._backend is not None)
        await peer.emit(LiveEvent("audio", data=bytes(960)))
        for block in [LOUD] * 3 + [QUIET] * 15:
            voice.feed(block)
        await until(lambda: len(peer.uplink) == 18)
        assert [e.type for e in events].count("voice_cut") == 1
        await peer.emit(LiveEvent("audio", data=OLD))
        voice.feed(LOUD)
        voice.feed(LOUD)
        await until(lambda: len(peer.uplink) == 20)
        assert voice._overlap.checking
    finally:
        await voice.turn_off()
    assert not voice._overlap.checking


async def test_empty_partial_cannot_keep_playing_indefinitely():
    voice, peer, events, _ = setup()
    voice._spotter = FakeSpotter("停", partial="")
    try:
        voice.feed(QUIET)
        await until(lambda: voice._backend is not None)
        await peer.emit(LiveEvent("audio", data=OLD))
        for _ in range(25):
            voice.feed(LOUD)
        await until(lambda: len(peer.uplink) == 25)
        assert peer.muted and [e.type for e in events].count("voice_cut") == 1
    finally:
        await voice.turn_off()
