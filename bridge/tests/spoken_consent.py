"""One spoken answer to one question on screen, from the read-out of the question to what the bar says of the answer: a
fake voice that reads questions aloud and sends transcripts in pieces, as Gemini does, and a clock of the test's own."""

import asyncio

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_port import LiveEvent

from .test_live_voice import App
from .test_live_voice_answer import Overlay, until
from .test_live_voice_sound import Says
from .test_local_words import FakeSpotter

LOUD = b"\x00\x20" * 320
STEP = "发送：把新建文件夹重命名为123"
READ = "这一步需要你确认：要发送，把新建文件夹重命名为123吗？"
READ_S = 4.0

# When the answer begins, from the start of the read-out.
WHILE_READ, JUST_AFTER, LATER = 1.5, READ_S + 0.4, READ_S + 5
TIMES = {"while it is read": WHILE_READ, "just after": JUST_AFTER, "seconds later": LATER}


class ReadsOut(Says):
    name = "gemini"
    transcript_in_pieces = True

    def bind_question(self, question):
        self.question = question

    def bind_card(self, card):
        self.card = card


class Asked:
    """A task that waits at a question which the voice has begun to read aloud."""

    def __init__(self, refuse=False, read=READ, step=STEP, voice=b"\1\7" * int(24_000 * READ_S)):
        self.voice = voice  # the sound of the read-out, 24 kHz
        self.now, self.refuse, self.read, self.step = 100.0, refuse, read, step

    async def __aenter__(self):
        self.spotter = FakeSpotter("")
        self.app = App(FakeAgent([(self.step, "app.element(5).click()")]), backend=ReadsOut, clock=lambda: self.now,
                       spotter=self.spotter)
        self.app.live.providers = {"gemini": self.app.live._factory}
        self.overlay = Overlay(self.app, refuse=self.refuse)
        await self.app.voice_on(voice_provider="gemini", voice_answers=True)
        await self.app.live._connect()
        await self.app.start()
        await until(self.app, "confirm")
        for _ in range(100):
            if any(sent[0] == "say" for sent in self.app.backend.sent):
                break
            await asyncio.sleep(0.005)
        self.began, self.reading = self.now, True
        await self.app.backend.says(LiveEvent("said", text=self.read), LiveEvent("audio", data=self.voice))
        return self

    async def __aexit__(self, *_):
        await self.app.session.close()

    async def says(self, words, *, at=None, local=None, seconds=None, kind="answer", evidence=None, sound=None, **more):
        """The user says ``words`` ``at`` seconds after the read-out began, and the ear calls it ``kind``. ``sound``: what the
        microphone hears of it, at 16 kHz."""
        blocks = [LOUD] * 1000 if sound is None else [sound[i:i + 640] for i in range(0, len(sound) - 639, 640)]
        seconds = seconds if sound is None else len(blocks) / 50
        if at is not None:
            self.now = max(self.now, self.began + at)
        if self.reading and self.now >= self.began + READ_S:
            await self._read_to_the_end()
        self.spotter.final = self.spotter.partial = words.rstrip("。") if local is None else local
        live, seconds = self.app.live, seconds or max(0.4, 0.17 * len(words))
        await live.speech_start()
        for frame in range(1, round(seconds * 50) + 1):
            self.now += 0.02
            await live.audio(blocks[(frame - 1) % len(blocks)], speech_s=frame / 50)
        self.now += 0.5
        await live.speech_end()
        if self.reading:
            await self._read_to_the_end()
        args = {"kind": kind, "evidence": words if evidence is None else evidence, **more}
        if kind == "answer":
            args.setdefault("answer", "allow")
        await self.app.backend.says(LiveEvent("heard", text=words), LiveEvent("call", call_id="c1", name="intent", args=args),
                                    LiveEvent("turn_done"))
        await asyncio.sleep(0.02)

    async def _read_to_the_end(self):
        self.reading = False
        await self.app.backend.says(LiveEvent("turn_done"))

    @property
    def allowed(self):
        return [event.fields["allow"] for event in self.app.of("voice_answer")]

    @property
    def alerts(self):
        return [event.fields["text"] for event in self.app.of("voice_alert")]

    @property
    def why(self):
        """The reasons in the run log, oldest first."""
        return [fields.get("why") for event, fields in self.app.marks if event == "live_intent" and not fields["done"]]
