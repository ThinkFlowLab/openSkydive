"""Stop and pause while an earlier command still waits: they halt the task as they are read, not in their turn.

The real read loop, session, cloud voice and Gemini connection run here, over a real socket on this machine; only the
server, the line to it and the desktop are stand-ins. No key, network, sound or input.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace

import pytest

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.protocol import parse_command
from openskydive_bridge.server import serve

from .fake_gemini_live import gemini
from .test_gemini_stalled_line import Line, line_to, until
from .test_live_voice import App

STEP_S = 0.05
HALT_WITHIN_S = 0.5  # generous: a stop that is read halts the task before its next step
WATCH_S = 1.0
STOP = {"type": "stop", "task": "t1"}
PAUSE = {"type": "pause", "task": "t1"}
VOICE_OFF = {"type": "set_live_voice", "on": False, "why": "switch"}
DEVICE_LOST = {"type": "voice_device_failed", "reason": "The microphone was unplugged"}
PRIVATE = {"type": "private_mode", "on": True}


class Clicks(FakeAgent):
    """Asks before each step, as an agent does, and notes when the step was let through."""

    def __init__(self) -> None:
        super().__init__([])
        self.at: list[float] = []

    async def run(self, query, conversation_id, on_event, authorize):
        while True:
            if await authorize("Selecting the next row", "app.element(2).click()") is None:
                self.at.append(asyncio.get_running_loop().time())
            await asyncio.sleep(STEP_S)


class Bridge:
    def __init__(self, line: Line) -> None:
        self.line, self.agent = line, Clicks()
        self.app = App(self.agent, backend=lambda: GeminiLive({"GEMINI_API_KEY": "k"}, line.url))
        self._lines: asyncio.Queue[str] = asyncio.Queue()
        self._serving = asyncio.create_task(serve(self._lines.get, self.app.session))

    def send(self, *commands: dict) -> float:
        """Write the commands as the app does, one line each; the time they were sent."""
        for command in commands:
            self._lines.put_nowait(json.dumps({"dir": "command", **command}))
        return asyncio.get_running_loop().time()

    async def begin(self) -> None:
        """Voice on and connected, and a task at work."""
        self.send({"type": "set_live_voice", "on": True})
        await until(lambda: self.app.live.on)
        await self.app.live._connect()
        self.send({"type": "start", "task": "t1", "text": "Select every row", "mode": "act"})
        await until(lambda: len(self.agent.at) >= 3)

    def steps_after(self, moment: float) -> int:
        return sum(at > moment for at in self.agent.at)

    async def end(self) -> None:
        self.line.up.set()
        self.line.down.set()
        self._lines.put_nowait("")
        await self._serving


@asynccontextmanager
async def bridge_at_work() -> AsyncIterator[Bridge]:
    async with gemini(lambda turn: []) as server, line_to(server.url) as line:
        bridge = Bridge(line)
        try:
            await bridge.begin()
            yield bridge
        finally:
            await bridge.end()


async def steps_too_late(bridge: Bridge, *commands: dict) -> int:
    sent = bridge.send(*commands)
    await asyncio.sleep(WATCH_S)
    return bridge.steps_after(sent + HALT_WITHIN_S)


# --- the line to the voice server is silent ------------------------------------------------------------
@pytest.mark.parametrize("halt", [STOP, PAUSE], ids=["stop", "pause"])
@pytest.mark.parametrize("before", [VOICE_OFF, DEVICE_LOST, PRIVATE], ids=["voice_off", "device_lost", "private_mode"])
async def test_the_task_halts_while_voice_still_closes_on_a_silent_line(before, halt):
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        assert await steps_too_late(bridge, before, halt) == 0


# --- controls ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("halt", [STOP, PAUSE], ids=["stop", "pause"])
async def test_the_task_halts_at_once_on_a_silent_line_when_nothing_waits_before(halt):
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        assert await steps_too_late(bridge, halt) == 0


@pytest.mark.parametrize("before", [VOICE_OFF, DEVICE_LOST, PRIVATE], ids=["voice_off", "device_lost", "private_mode"])
async def test_the_task_halts_behind_a_voice_that_closes_on_a_line_that_works(before):
    async with bridge_at_work() as bridge:
        assert await steps_too_late(bridge, before, STOP) == 0


async def test_the_task_goes_on_without_a_stop():
    async with bridge_at_work() as bridge:
        assert await steps_too_late(bridge, VOICE_OFF) > 0  # so the steps counted above are the task's own


async def test_the_hold_that_does_not_come_as_a_command_works_while_voice_still_closes():
    """What the hands-off watch and voice use: they reach the arbiter without the read loop."""
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        bridge.send(VOICE_OFF)
        await until(lambda: not bridge.app.live.on)
        assert bridge.app.session._voice_hands().pause()
        held = asyncio.get_running_loop().time()
        await asyncio.sleep(HALT_WITHIN_S)
        assert bridge.steps_after(held) == 0


# --- what the commands before and after a halt may not undo ------------------------------------------------
RESUME = {"type": "resume", "task": "t1"}


@pytest.mark.parametrize("commands", [
    pytest.param([RESUME, PAUSE], id="resume then pause"),
    pytest.param([PAUSE, RESUME, PAUSE], id="pause, resume, pause"),
    pytest.param([RESUME, STOP], id="resume then stop"),
])
async def test_an_earlier_resume_does_not_let_go_of_a_later_halt(commands):
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        assert await steps_too_late(bridge, PAUSE, VOICE_OFF, *commands) == 0
        bridge.line.down.set()  # the commands get their turn
        await until(lambda: not bridge.app.session._ahead)
        turn = asyncio.get_running_loop().time()
        await asyncio.sleep(4 * STEP_S)
        assert bridge.steps_after(turn) == 0


async def test_a_resume_after_the_pause_lets_the_task_go_on():
    async with bridge_at_work() as bridge:
        assert await steps_too_late(bridge, VOICE_OFF, PAUSE, RESUME) > 0


async def test_a_stop_for_another_task_halts_nothing_before_its_turn():
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        assert await steps_too_late(bridge, VOICE_OFF, {"type": "stop", "task": "t0"}) > 0


async def test_a_stale_stop_also_leaves_the_current_task_running_when_handled():
    # Exercise dispatch itself, independently of how fast a voice connection closes.
    app = App()
    try:
        await app.start()
        await app.send("stop", task="t0")
        assert app.session._running()
        assert not app.of("stopped")
        await app.send("stop", task="t1")
        assert [event.fields["task"] for event in app.of("stopped")] == ["t1"]
    finally:
        await app.session.close()


async def test_a_task_begun_behind_a_halt_of_the_last_one_runs():
    async with bridge_at_work() as bridge:
        start = {"type": "start", "task": "t2", "text": "Select every column", "mode": "act"}
        assert await steps_too_late(bridge, VOICE_OFF, STOP, start) > 0


class Asks(FakeAgent):
    """Asks the user about one step, and notes whether it was let through."""

    def __init__(self) -> None:
        super().__init__([])
        self.answers: list[str | None] = []

    async def run(self, query, conversation_id, on_event, authorize):
        self.answers.append(await authorize("Sending the reply", "app.element(2).click()", risky=True))
        await asyncio.sleep(30)


def command(**fields):
    return parse_command(json.dumps({"dir": "command", **fields}))


START = {"type": "start", "task": "t1", "text": "x", "mode": "act"}


@pytest.mark.parametrize("halt", [None, STOP, PAUSE], ids=["nothing", "stop", "pause"])
async def test_a_yes_before_a_late_read_halt_runs_nothing(halt):
    app = App(agent := Asks())
    session = app.session
    await session.handle(command(**START))
    await until(lambda: any(event.type == "confirm" for event in app.events))
    question = next(event for event in app.events if event.type == "confirm").fields["id"]
    if halt is not None:
        session.arrived(command(**halt))
    await session.handle(command(type="answer", task="t1", id=question, allow=True))
    await asyncio.sleep(4 * STEP_S)
    assert (None in agent.answers) == (halt is None)
    await session.close()


class EndsWhenHalted(FakeAgent):
    """Ends by itself once its call is cut, as a model does that answers the note of the cut call."""

    def __init__(self, fails: bool) -> None:
        super().__init__([])
        self.fails, self.over = fails, False

    async def run(self, query, conversation_id, on_event, authorize):
        await authorize.held()
        self.over = True
        if self.fails:
            raise RuntimeError("the call was cut")
        return "Finished."


@pytest.mark.parametrize("fails", [False, True], ids=["answers", "fails"])
async def test_a_task_that_ends_before_the_stop_s_turn_was_stopped(fails):
    app = App(agent := EndsWhenHalted(fails))
    session = app.session
    await session.handle(command(**START))
    await asyncio.sleep(0)
    session.arrived(halt := command(**STOP))
    await until(lambda: agent.over)
    await asyncio.sleep(0.02)
    ends = ("done", "failed", "stopped")
    assert not [event for event in app.events if event.type in ends]
    await session.handle(halt)
    assert [event.type for event in app.events if event.type in ends] == ["stopped"] and not session._last_request
    await session.close()


async def test_private_mode_halts_a_realtime_brain_as_it_is_read():
    app = App(agent := Clicks())
    session = app.session
    session._task_model = ("a realtime model", True)
    await session.handle(command(**START))
    await until(lambda: len(agent.at) >= 3)
    session.arrived(private := command(**PRIVATE))
    steps = len(agent.at)
    await asyncio.sleep(4 * STEP_S)
    assert len(agent.at) == steps
    await session.handle(private)
    assert app.events[-1].type == "failed"
    await session.close()


@pytest.mark.parametrize("telling_fails", [False, True])
async def test_a_step_sent_before_a_pause_counts_as_sent_before_it(telling_fails):
    """A driven task: the step is refused after Resume, as when the pause was read after it (``Driver._carry_out``)."""
    holds = []
    app = App(Clicks())
    session = app.session
    commands = [parse_command(json.dumps({"dir": "command", **command})) for command in (
        {"type": "start", "task": "t1", "text": "x", "mode": "act"},
        {"type": "step", "task": "t1", "id": "s1", "title": "Click", "code": "app.element(2).click()"}, PAUSE,
        {"type": "step", "task": "t1", "id": "s2", "title": "Click", "code": "app.element(2).click()"})]
    await session.handle(commands[0])
    session._driver_of = lambda task: SimpleNamespace(step=lambda *args, holds: seen.append(holds))
    if telling_fails:
        def paused(**_):
            raise RuntimeError("the question could not be taken back")
        session._authorize.paused = paused
    seen, before = holds, session._arbiter.epoch
    for command in commands[1:]:
        with pytest.raises(RuntimeError) if telling_fails and command.type == "pause" else nullcontext():
            session.arrived(command)
    for command in commands[1:]:
        await session.handle(command)
    assert holds == [before, before + 1] and session._arbiter.epoch == before + 1
    await session.close()


async def test_private_mode_closes_the_screen_to_voice_as_it_is_read():
    async with bridge_at_work() as bridge:
        bridge.line.down.clear()
        bridge.send(VOICE_OFF, {"type": "private_mode", "on": False}, PRIVATE)
        await until(lambda: bridge.app.session._private)
        bridge.line.down.set()
        await until(lambda: not bridge.app.session._ahead)
        assert bridge.app.session._private
