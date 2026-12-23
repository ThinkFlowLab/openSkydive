"""Gemini Live over a line that stalls for a while and still looks open: silence from a server that cannot be reached is no
word that nobody spoke. A real socket on this machine to a scripted server; no key, network or sound."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_voice import UNDELIVERED_EN

from .fake_gemini_live import NOISE, Call, FakeGemini, gemini, speech
from .test_live_voice import SLOW, App, Steerable

CHANGE = "改成发给李四"
UNHEARD_WAIT_S = 0.2


class Line:
    """A connection to the server that can stop passing anything on, either way, and go on later."""

    def __init__(self, port: int):
        self.port, self.url = port, ""
        self.up, self.down = asyncio.Event(), asyncio.Event()
        self.up.set()
        self.down.set()
        self.tasks: set[asyncio.Task[None]] = set()
        self.ends: list[asyncio.StreamWriter] = []

    async def _pass_on(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, goes: asyncio.Event) -> None:
        while piece := await reader.read(65536):
            await goes.wait()
            writer.write(piece)
        writer.close()

    async def taken(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        far_reader, far_writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.ends += [writer, far_writer]
        for way in (self._pass_on(reader, far_writer, self.up), self._pass_on(far_reader, writer, self.down)):
            self.tasks.add(asyncio.create_task(way))


    def cut(self) -> None:
        for end in self.ends:
            end.transport.abort()


@asynccontextmanager
async def line_to(url: str) -> AsyncIterator[Line]:
    line = Line(int(url.rsplit(":", 1)[1]))
    server = await asyncio.start_server(line.taken, "127.0.0.1", 0)
    line.url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    try:
        yield line
    finally:
        for task in line.tasks:
            task.cancel()
        server.close()


@asynccontextmanager
async def talking_over_a_task() -> AsyncIterator[tuple[App, Steerable, Line, FakeGemini]]:
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    async with gemini(lambda turn: [Call("intent", {"kind": "change", "evidence": turn.heard})]) as server:
        async with line_to(server.url) as line:
            app = App(agent, backend=lambda: GeminiLive({"GEMINI_API_KEY": "k"}, line.url))
            await app.voice_on()
            await app.start()
            await app.live._connect()
            try:
                yield app, agent, line, server
            finally:
                line.up.set()
                line.down.set()
                await app.session.close()


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", UNHEARD_WAIT_S)
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)


async def until(true, wait_s=3.0):
    async with asyncio.timeout(wait_s):
        while not true():
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("stalled", [("up",), ("down",), ("up", "down")])
async def test_a_change_said_as_the_line_stalls_holds_the_task_and_reaches_it_later(stalled):
    async with talking_over_a_task() as (app, agent, line, _):
        for way in stalled:
            getattr(line, way).clear()
        await app.speak(pcm=speech(CHANGE))
        await asyncio.sleep(3 * UNHEARD_WAIT_S)
        assert app.session._arbiter.paused and not agent.steered
        for way in stalled:
            getattr(line, way).set()
        await until(lambda: agent.steered)
        await until(lambda: not app.session._arbiter.paused)
        assert agent.steered[0].endswith(CHANGE) and not app.of("voice_alert")


async def test_a_line_that_stalls_once_the_server_has_the_sentence_holds_the_task_too():
    async with talking_over_a_task() as (app, agent, line, server):
        server.last.reading.clear()  # it has the sentence, and takes a moment over it
        await app.speak(pcm=speech(CHANGE))
        await asyncio.sleep(UNHEARD_WAIT_S / 2)
        line.down.clear()
        server.last.reading.set()
        await asyncio.sleep(3 * UNHEARD_WAIT_S)
        assert app.session._arbiter.paused and not agent.steered
        line.down.set()
        await until(lambda: agent.steered)


async def test_speech_reported_a_moment_after_a_late_sentence_arrived_is_waited_for():
    async with talking_over_a_task() as (app, agent, line, server):
        line.up.clear()
        await app.speak(pcm=speech(CHANGE))
        await asyncio.sleep(2 * UNHEARD_WAIT_S)
        server.last.reading.clear()  # its pongs come at once; it takes a moment over the sentence
        line.up.set()
        await asyncio.sleep(UNHEARD_WAIT_S / 2)
        server.last.reading.set()
        await until(lambda: agent.steered)
        assert not app.of("voice_alert")


async def test_a_line_that_never_comes_back_ends_in_a_pause_that_is_said():
    async with talking_over_a_task() as (app, _, line, _):
        app.live._reply_timeout_s = 3 * UNHEARD_WAIT_S
        line.up.clear()
        await app.speak(pcm=speech(CHANGE))
        await asyncio.sleep(2 * UNHEARD_WAIT_S)
        line.cut()
        await until(lambda: app.of("voice_intent"))
        assert app.of("voice_intent")[-1].fields["note"] == UNDELIVERED_EN
        assert app.session._arbiter.holder == "voice"


async def test_a_noise_on_a_line_that_works_still_lets_the_task_go_on():
    async with talking_over_a_task() as (app, agent, _, _):
        await app.speak(pcm=NOISE)
        assert app.session._arbiter.paused
        await until(lambda: not app.session._arbiter.paused, wait_s=3 * UNHEARD_WAIT_S)
        assert not app.of("voice_alert") and not agent.steered
