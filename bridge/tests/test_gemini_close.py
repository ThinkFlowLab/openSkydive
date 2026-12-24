"""Turning Gemini voice off on a line that no longer answers: the commands behind it do not wait for the line.

The real read loop, session, cloud voice and Gemini connection run here, over a real socket on this machine; only the
server, the line to it and the desktop are stand-ins. No key, network, sound or input.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from websockets.protocol import State

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.server import serve

from .fake_gemini_live import FakeGemini, gemini, speech
from .test_gemini_stalled_line import Line, line_to, until
from .test_live_voice import App

SOON_S = 1.0  # generous: closing itself may take a quarter of a second
VOICE_OFF = {"type": "set_live_voice", "on": False, "why": "switch"}
STOP = {"type": "stop", "task": "t1"}
PAUSE = {"type": "pause", "task": "t1"}
RESUME = {"type": "resume", "task": "t1"}


def start(task: str) -> dict:
    return {"type": "start", "task": task, "text": "Select every row", "mode": "act"}


class Working(FakeAgent):
    """Asks before each step, as an agent does, and counts the steps let through."""

    def __init__(self) -> None:
        super().__init__([])
        self.steps = 0

    async def run(self, query, conversation_id, on_event, authorize):
        while True:
            if await authorize("Selecting the next row", "app.element(2).click()") is None:
                self.steps += 1
            await asyncio.sleep(0.02)


class Bridge:
    def __init__(self, line: Line, server: FakeGemini) -> None:
        self.line, self.server, self.agent = line, server, Working()
        self.app = App(self.agent, backend=lambda: GeminiLive({"GEMINI_API_KEY": "k"}, line.url))
        self._lines: asyncio.Queue[str] = asyncio.Queue()
        self.serving = asyncio.create_task(serve(self._lines.get, self.app.session))

    def send(self, *commands: dict) -> None:
        for command in commands:
            self._lines.put_nowait(json.dumps({"dir": "command", **command}))

    def end(self) -> None:
        self._lines.put_nowait("")

    def ended(self, task: str) -> list[str]:
        return [e.type for e in self.app.events if e.fields.get("task") == task and e.type in ("stopped", "done", "failed")]


@asynccontextmanager
async def bridge_at_work() -> AsyncIterator[Bridge]:
    """Voice on and connected, and a task at work."""
    async with gemini(lambda turn: []) as server, line_to(server.url) as line:
        bridge = Bridge(line, server)
        try:
            bridge.send({"type": "set_live_voice", "on": True})
            await until(lambda: bridge.app.live.on)
            await bridge.app.live._connect()
            bridge.send(start("t1"))
            await until(lambda: bridge.agent.steps >= 3)
            yield bridge
        finally:
            line.up.set()
            line.down.set()
            bridge.end()
            await bridge.serving


async def test_stop_is_told_soon_and_once_after_voice_closes_on_a_silent_line():
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        bridge.send(VOICE_OFF, STOP)
        await until(lambda: bridge.ended("t1"), SOON_S)
        await asyncio.sleep(0.2)
        assert bridge.ended("t1") == ["stopped"]


async def test_a_new_task_begins_soon_after_voice_closes_on_a_silent_line():
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        bridge.send(VOICE_OFF, STOP, start("t2"))
        await until(lambda: any(e.fields.get("task") == "t2" for e in bridge.app.events), SOON_S)
        steps = bridge.agent.steps
        await until(lambda: bridge.agent.steps > steps, SOON_S)


async def test_resume_is_followed_soon_after_voice_closes_on_a_silent_line():
    async with bridge_at_work() as bridge:
        bridge.send(PAUSE)
        await until(lambda: bridge.app.session._arbiter.paused)
        await asyncio.sleep(0.05)
        steps = bridge.agent.steps
        bridge.line.down.clear()
        bridge.send(VOICE_OFF, RESUME)
        await until(lambda: bridge.agent.steps > steps, SOON_S)


@pytest.mark.parametrize("silent", [("down",), ("up",), ("up", "down")], ids=["in", "out", "both"])
async def test_nothing_of_the_connection_is_left_after_it_closes_on_a_silent_line(silent):
    async with gemini(lambda turn: []) as server, line_to(server.url) as line:
        voice = GeminiLive({"GEMINI_API_KEY": "k"}, line.url)
        await voice.open("Listen", (), lambda event: asyncio.sleep(0))
        ws = voice._ws
        await until(lambda: len(line.tasks) == 2)
        ours = {ws.keepalive_task, voice._reader}
        assert not any(task.done() for task in ours)
        for way in silent:
            getattr(line, way).clear()
        await asyncio.wait_for(voice.close(), SOON_S)
        await asyncio.sleep(0.05)
        assert ws.state is State.CLOSED and ws.transport.is_closing() and voice._ws is None
        assert all(task.done() for task in ours)
        line.cut()


# --- what stays as it was ------------------------------------------------------------------------------
async def test_a_line_that_answers_is_closed_with_a_goodbye():
    async with gemini(lambda turn: []) as server, line_to(server.url) as line:
        voice = GeminiLive({"GEMINI_API_KEY": "k"}, line.url)
        await voice.open("Listen", (), lambda event: asyncio.sleep(0))
        ws = voice._ws
        await asyncio.wait_for(voice.close(), SOON_S)
        assert ws.protocol.close_rcvd is not None and ws.close_code == 1000


async def test_a_sentence_still_being_recognised_is_let_go_as_voice_goes_off_not_when_the_line_closes():
    async with bridge_at_work() as bridge:
        bridge.server.last.reading.clear()
        await bridge.app.speak(pcm=speech("open the notes"))
        backend = bridge.app.live._backend
        assert backend.pending
        bridge.line.down.clear()
        bridge.send(VOICE_OFF)
        await until(lambda: not bridge.app.live.on)
        await asyncio.sleep(0)
        assert not backend.pending and backend._on_event is None and backend._reader is None  # before the line is gone
        bridge.server.last.reading.set()
