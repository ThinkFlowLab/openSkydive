"""Short spoken commands told on this machine (local_words.py) and how cloud voice acts on them (live_voice.py).
No test here loads a model or reaches the network: a fake spotter says what was heard."""

import asyncio

import pytest

from openskydive_bridge.live_port import PAUSE, RESUME, STOP, LiveEvent
from openskydive_bridge.live_voice import HELD_NOT_CAUGHT, NOT_CAUGHT
from openskydive_bridge.voice_decide import hold

from .test_live_voice import App, Steerable, call, ear, SLOW


# RFC v2 (the user's decision, 2026-12-21): the one word table left, HOLD, for a hard pause at once. Seven words, a
# short sentence (at most four syllables); no sound-alikes, no politeness lists. Everything else is the ear's.
@pytest.mark.parametrize("heard, held", [
    ("停", True), ("停一下", True), ("请停一下", True), ("先停一下吧", False), ("暂停", True), ("等一下", True),
    ("stop", True), ("STOP", True), ("Stop for a moment.", True), ("wait", True), ("hold on", True),
    ("okay, pause", True),
    # longer than a command: a sentence, the ear's
    ("停车场在哪里", False), ("等一下换成第二个", False), ("暂停按钮在哪里", False), ("Stop by the store and buy milk", False),
    # no holding word: the ear's (a misheard one is caught by the soft hold and the default pause)
    ("听一下", False), ("轻一点", False), ("继续", False), ("取消", False), ("不做了", False), ("go on", False),
    ("cancel", False), ("嗯", False), ("", False), ("OK", False), ("waiting", False),
])
def test_hold_is_the_one_word_table(heard, held):
    assert hold(heard) is held


class FakeSpotter:
    """Says what a test wants heard: ``text`` grows as audio comes, ``final`` at the end."""

    def __init__(self, final="", partial=None, fails=False):
        self.final, self.partial, self.fails = final, partial if partial is not None else final, fails
        self.begun = self.fed = 0

    def begin(self):
        self.begun += 1

    def accept(self, pcm):
        if self.fails:
            raise RuntimeError("broken")
        self.fed += len(pcm)
        return self.partial

    def finish(self):
        return self.final


async def spoken(app, pieces=2):
    await app.live.speech_start()
    for _ in range(pieces):
        await app.live.audio(b"\1" * 640)
    await app.live.speech_end()


def to_model(app):
    return [s for s in app.backend.sent if s[0] in ("speech_start", "audio", "speech_end")] if app.backends else []


async def test_a_short_stop_is_done_here_and_no_model_hears_it():
    app = App(spotter=FakeSpotter("停一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert app.session._arbiter.holder == "voice"  # the spoken pause, not the speaking hold
    assert to_model(app) == []
    assert app.of("voice_intent")[-1].fields == {"intent": PAUSE, "text": "", "heard": "停一下", "done": True, "note": ""}
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_short_go_on_after_a_voice_pause_is_the_ears():
    # RFC v2 (the user's decision, 2026-12-21): going on is decided by the ear only, never by this machine's words.
    app = App(spotter=FakeSpotter("停一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    app.live._spotter.final = app.live._spotter.partial = "好的继续吧"
    await spoken(app)
    assert app.session._arbiter.holder == "voice"
    assert ("speech_end",) in to_model(app)  # the ear gets the sentence
    await app.session.close()


@pytest.mark.parametrize("said", ["嗯", "嗯嗯", "好的", "继续"])
async def test_a_backchannel_or_a_go_on_under_the_speaking_hold_is_the_ears(said):
    # RFC v2: no word list reads "嗯" or "继续" here; the ear's ack (or resume) lets the speaking hold go.
    app = App(spotter=FakeSpotter(said))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) in to_model(app)
    kind = "resume" if said == "继续" else "ack"
    await app.backend.says(LiveEvent("heard", text=said), ear(kind, said), LiveEvent("turn_done"))
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


async def test_a_backchannel_with_a_holding_sound_still_holds():
    app = App(spotter=FakeSpotter("好的停"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_cancel_is_the_ears_and_a_pause():
    # RFC v2: "取消" is no HOLD word: the ear's stop pauses the task (a stop is a pause); nothing ends it here.
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) in to_model(app)
    await app.backend.says(LiveEvent("heard", text="取消"), ear("stop", "取消"), LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_local_cancel_the_transcript_does_not_confirm_leaves_the_task_held():
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="轻一点"), LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"  # held, not stopped
    await app.session.close()


async def test_a_local_cancel_with_no_transcript_stays_held():
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_sentence_that_is_no_command_goes_to_the_model_from_its_first_piece():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("打开设置把亮度调低一点", partial="打开"))
    await app.voice_on()
    await app.start()
    await spoken(app, pieces=3)
    assert to_model(app) == [("speech_start",), ("audio", 640), ("audio", 640), ("audio", 640), ("speech_end",)]
    await app.backend.says(LiveEvent("heard", text="打开设置把亮度调低一点"), LiveEvent("turn_done"))
    # The ear made no call for it: not delivered, so the task stays paused (P0, 2026-12-21; it used to go on).
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_long_sentence_is_handed_over_while_it_is_spoken():
    app = App(spotter=FakeSpotter("open the settings and turn the brightness down", partial="open the settings and turn"))
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    assert to_model(app) == [("speech_start",), ("audio", 640)]  # five words: no command, no more waiting
    await app.live.audio(b"\1" * 640)
    assert to_model(app)[-1] == ("audio", 640) and len(to_model(app)) == 3
    await app.session.close()


async def test_a_missed_stop_keeps_the_task_paused_when_the_model_does_nothing():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("轻一点"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="轻一点"), ear("unclear", "轻一点"), LiveEvent("turn_done"))
    assert agent.steered == []
    assert app.session._arbiter.holder == "voice"  # the default pause (RFC v2)
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_short_status_question_answered_aloud_keeps_the_task_paused_as_not_delivered():
    # "做到哪了？" is four characters: it kept the task "Paused by voice" until "continue" as not caught (package H,
    # 2026-12-21). The P0 rule (later that day, the user's decision): a question is answered and the task stays
    # paused until "continue", told as not delivered, not as a word not caught.
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("做到哪了"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) in to_model(app)
    await app.backend.says(LiveEvent("heard", text="做到哪了？"), LiveEvent("said", text="正在画矩形。"),
                           LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    assert not any(e.fields.get("note") == HELD_NOT_CAUGHT for e in app.of("voice_intent"))
    await app.session.close()


async def test_a_short_holding_question_still_keeps_the_task_paused():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("等吗"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="等吗？"), LiveEvent("said", text="好的。"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_missed_stop_keeps_the_task_paused_when_no_reply_comes():
    app = App(spotter=FakeSpotter("嗯哼"))  # no backchannel: "嗯" alone lets go here
    app.session.live._reply_timeout_s = 0.01
    await app.voice_on()
    await app.start()
    await spoken(app)
    await asyncio.sleep(0.05)
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_missed_stop_that_the_model_heard_right_is_paused_by_the_model():
    app = App(spotter=FakeSpotter("挺一点"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="停一下"), call("pause"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_broken_spotter_sends_nothing_of_the_sentence_to_the_model():
    # It may have been "停": a short command never leaves the computer, also when the recognizer fails on it
    # (external review, 2026-12-19); test_live_voice_review.py checks the task stays paused.
    app = App(spotter=FakeSpotter("停一下", fails=True))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert to_model(app) == []
    await app.session.close()


async def test_without_a_spotter_every_sentence_goes_to_the_model_as_before():
    app = App()
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert to_model(app) == [("speech_start",), ("audio", 640), ("audio", 640), ("speech_end",)]
    await app.session.close()


async def test_a_spoken_go_on_never_ends_a_pause_your_hands_or_the_button_made():
    from openskydive_bridge.arbiter import pause_button

    app = App(spotter=FakeSpotter("继续"))
    await app.voice_on()
    await app.start()
    app.session._arbiter.signal(pause_button("Paused"))
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), call("resume"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused
    assert app.of("voice_intent")[-1].fields["done"] is False
    await app.session.close()


async def test_a_command_told_here_is_not_in_what_a_later_connection_is_told():
    app = App(spotter=FakeSpotter("停一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert "停一下" not in app.live._summary()
    await app.session.close()




class LateRecognizer:
    """Stands for sherpa-onnx: writes a sentence's last syllable only once a second of silence came after it."""

    def __init__(self):
        self.silence = 0

    def create_stream(self):
        return self

    def accept_waveform(self, _rate, samples):
        self.silence = 0 if any(samples) else self.silence + len(samples)

    def input_finished(self):
        pass

    def is_ready(self, _stream):
        self.ready = not getattr(self, "ready", False)
        return self.ready

    def decode_stream(self, _stream):
        pass

    def get_result(self, _stream):
        return "算一下十二乘以八" if self.silence >= 16000 else "算一下十二乘以"


def test_the_last_syllable_of_a_sentence_is_written_down(monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    from types import SimpleNamespace

    from openskydive_bridge import local_words
    monkeypatch.setitem(__import__("sys").modules, "sherpa_onnx", SimpleNamespace(
        OnlineRecognizer=SimpleNamespace(from_transducer=lambda **_: LateRecognizer())))
    for name in ("encoder.onnx", "decoder.onnx", "joiner.onnx"):
        (tmp_path / name).touch()
    spotter = local_words.SherpaSpotter(tmp_path)
    spotter.begin()
    spotter.accept(np.full(1600, 5000, np.int16).tobytes())
    assert spotter.finish() == "算一下十二乘以八"
