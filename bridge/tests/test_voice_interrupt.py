"""Drive the real voice, authorization and desktop call paths with no network or native input."""
import asyncio
import base64
import threading

import pytest

from openskydive_bridge import live_openai
from openskydive_bridge.live_voice import LiveVoice
from openskydive_bridge.speech_detect import SpeechDetector
from .test_driving import CLICK, SEND, Desk, Driven
from .test_gpt_live_preview import LOUD, QUIET, Peer
from .test_live_voice import FakeBackend
from .test_local_words import FakeSpotter
from .test_session import PRESS_ESC


async def microphone(driven, *frames):
    for pcm in frames:
        await driven.send("voice_pcm", pcm=base64.b64encode(pcm).decode())


async def begin(monkeypatch, provider="gpt-live", desk=None, *, confirm=False):
    driven = Driven(desk, confirm=confirm)
    session = driven.session
    live = session.live = LiveVoice(FakeBackend, session._voice_hands(), driven.events.append,
                                     detector_factory=SpeechDetector)
    live.providers = {"gpt-live": Peer, "gemini": FakeBackend, "qwen": FakeBackend}
    monkeypatch.setattr(live_openai, "installed", lambda: True)
    options = {"voice_continuous": True} if provider == "gpt-live" else {}
    await driven.send("set_live_voice", on=True, voice_provider=provider, **options)
    assert live.on
    await microphone(driven, QUIET)
    await driven.until(lambda: live._input is not None)
    await driven.begin()
    return driven


@pytest.mark.parametrize("provider", ["gpt-live", "gemini", "qwen"])
@pytest.mark.parametrize("resume", [False, True])
async def test_speech_while_releasing_esc_invalidates_the_key_step(monkeypatch, provider, resume):
    driven = await begin(monkeypatch, provider)
    try:
        await driven.step(PRESS_ESC)
        await driven.until(lambda: driven.of("keys") or driven.answer(1))
        assert driven.of("keys")
        await microphone(driven, LOUD, LOUD)
        await driven.until(lambda: driven.of("paused"))
        if resume:
            await driven.send("resume", task="t1")
        await driven.send("keys_ready", task="t1")
        answer = await driven.answered(1)
        assert not driven.desk.calls and answer.outcome == "not_run"
        assert [e.fields["active"] for e in driven.of("keys")] == [True, False]
        assert not driven.of("step")
    finally:
        await driven.session.close()


async def test_voice_arriving_after_authorization_before_dispatch_cannot_race_a_click(monkeypatch):
    driven = await begin(monkeypatch)
    try:
        # The input pump wakes after approval but before the task scheduled to call the desktop.
        def approved(*_):
            for _ in range(2):
                driven.session.live.feed(LOUD)

        driven.session._authorize._on_allowed = approved
        await driven.step(CLICK)
        await driven.until(lambda: driven.of("paused"))
        answer = await driven.answered(1)
        assert not driven.desk.calls
        assert answer.outcome == "not_run" and not driven.of("step")
        driven.session._authorize._on_allowed = lambda *_: None
        await driven.send("resume", task="t1")
        await driven.step(CLICK, 2)
        assert (await driven.answered(2)).outcome == "ran"
        assert driven.desk.calls == [CLICK]
    finally:
        await driven.session.close()


async def test_an_interruption_after_yes_invalidates_the_pending_send(monkeypatch):
    driven = await begin(monkeypatch, confirm=True)
    try:
        await driven.step(SEND)
        await driven.until(lambda: driven.of("confirm"))
        await driven.send("answer", task="t1", id=driven.of("confirm")[0].fields["id"], allow=True)
        hands = driven.session._voice_hands()
        assert hands.soft_hold() and hands.release_soft_hold()
        assert (await driven.answered(1)).outcome == "not_run"
        assert not driven.desk.calls and not driven.of("step")
    finally:
        await driven.session.close()


async def test_interrupting_again_during_a_reset_neither_restarts_it_nor_claims_input_ran(monkeypatch):
    release = asyncio.Event()

    class Clearing(Desk):
        resets = 0

        async def reset(self):
            self.resets += 1
            await release.wait()

    driven = await begin(monkeypatch, desk=Clearing())
    try:
        hands = driven.session._voice_hands()
        assert hands.pause()
        await driven.until(lambda: driven.desk.resets)
        assert hands.resume()
        await driven.step(PRESS_ESC)
        await driven.until(lambda: driven.of("keys"))
        await driven.send("keys_ready", task="t1")
        # Let the pending step enter the worker while the old reset is still in flight.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert hands.pause()
        await driven.until(lambda: driven.answer(1) or driven.desk.resets > 1)
        release.set()
        assert (await driven.answered(1)).outcome == "not_run"
        assert driven.desk.resets == 1 and not driven.desk.calls
        assert [e.fields["active"] for e in driven.of("keys")] == [True, False]
        assert not driven.of("step")
    finally:
        release.set()
        await driven.session.close()


async def test_closing_after_resume_finishes_the_reset_before_the_driver_disconnects(monkeypatch):
    entered, finish = asyncio.Event(), asyncio.Event()

    class Closing(Desk):
        resets = 0

        async def reset(self):
            self.resets += 1
            if self.resets == 2:
                entered.set()
                await finish.wait()

    driven = await begin(monkeypatch, desk=Closing())
    await microphone(driven, LOUD, LOUD)
    await driven.until(lambda: driven.desk.resets == 1)
    await driven.send("resume", task="t1")
    await driven.step(CLICK)
    assert (await driven.answered(1)).outcome == "ran"
    closing = asyncio.create_task(driven.session.close())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert not closing.done()
    finally:
        finish.set()
        await closing
    assert driven.desk.resets == 2


class SlowDesktop(Desk):
    """The driver keeps sending input until reset, even while the cancelled RPC unwinds."""

    def __init__(self, late_result):
        super().__init__()
        self.late_result = late_result
        self.unwinding = asyncio.Event()
        self.finish = asyncio.Event()
        self.reset_seen = asyncio.Event()
        self.resets = 0

    async def call(self, title, code):
        if self.calls:
            return await super().call(title, code)
        self.calls.append((title, code))
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.unwinding.set()
            await self.finish.wait()
            if self.late_result:
                return {"content": [], "isError": False}
            raise

    async def reset(self):
        self.resets += 1
        self.reset_seen.set()


@pytest.mark.parametrize("late_result", [False, True])
async def test_voice_resets_the_running_worker_before_the_rpc_finishes_unwinding(monkeypatch, late_result):
    desk = SlowDesktop(late_result)
    driven = await begin(monkeypatch, desk=desk)
    try:
        await driven.step(CLICK)
        await driven.until(lambda: desk.calls)
        await driven.step(CLICK, 2)
        await microphone(driven, LOUD, LOUD)
        await asyncio.wait_for(desk.unwinding.wait(), 1)
        await asyncio.wait_for(desk.reset_seen.wait(), 1)
        desk.finish.set()
        assert (await driven.answered(1)).is_error
        assert desk.resets == 1 and desk.calls == [CLICK]
        assert driven.session._arbiter.paused
        await driven.send("resume", task="t1")
        assert (await driven.answered(2)).outcome == "not_run"
        assert desk.calls == [CLICK]  # resume cannot replay a queued click from before the interruption
        await driven.step(CLICK, 3)
        assert (await driven.answered(3)).outcome == "ran"
        assert desk.calls == [CLICK, CLICK]
    finally:
        desk.finish.set()
        await driven.session.close()


@pytest.mark.parametrize("provider", ["gpt-live", "qwen"])
async def test_first_local_transcript_never_delays_reset(monkeypatch, provider):
    reset = threading.Event()
    observed = []

    class DelayedWords(FakeSpotter):
        def accept(self, pcm):
            observed.append(reset.wait(0.5))
            return ""

    class Running(Desk):
        async def reset(self):
            reset.set()

    driven = await begin(monkeypatch, provider, Running(slow=20))
    driven.session.live._spotter = DelayedWords()
    try:
        await driven.step(CLICK)
        await driven.until(lambda: driven.desk.calls)
        await microphone(driven, LOUD, LOUD)
        await driven.until(lambda: observed)
        assert observed == [True]
        assert (await driven.answered(1)).is_error
    finally:
        reset.set()
        await driven.session.close()


@pytest.mark.parametrize("provider", ["gpt-live", "qwen"])
async def test_switching_off_while_the_decoder_runs_discards_the_incomplete_stream(monkeypatch, provider):
    entered, finish = threading.Event(), threading.Event()

    class DelayedWords(FakeSpotter):
        def accept(self, pcm):
            entered.set()
            finish.wait(1)
            return "继续"

    driven = await begin(monkeypatch, provider)
    live = driven.session.live
    live._spotter = DelayedWords()
    try:
        await microphone(driven, LOUD, LOUD)
        await driven.until(entered.is_set)
        await driven.send("set_live_voice", on=False)
        assert live._spotter is None
        assert not driven.of("voice_intent")
    finally:
        finish.set()
        await driven.session.close()
