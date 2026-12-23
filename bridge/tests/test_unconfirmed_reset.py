"""A driver that does not confirm a worker's reset: a run that must not click runs nothing in that worker."""

import asyncio
import contextlib
import io
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop
from openskydive_bridge.code_loop import WITHHELD_TOLD, Cut, Worker, begin_run
from openskydive_bridge.driver import Driver

from .test_code_check import ThinkingAgent, _clicking, _until, leftover, tool_output  # noqa: F401 - leftover is a fixture
from .test_kept_names import APP, PRESS, Clicked
from .test_session import Overlay

LOOK = "print(app.read().text)"


class Desktop:
    """A driver worker that keeps its names, and whose reset fails while ``failing``."""

    def __init__(self):
        self.failing, self.resets, self.ran = False, 0, []
        self.computer = Clicked()
        self._names = {"computer": self.computer}

    async def call(self, title, code):
        self.ran.append(code)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(code, self._names)
        return {"content": []}

    async def reset(self):
        self.resets += 1
        if not self.failing:
            self._names = {"computer": self.computer}
        return SimpleNamespace(isError=self.failing)

    @contextlib.asynccontextmanager
    async def turn(self):
        yield


class Tasks:
    def __init__(self):
        self.desktop, self.answers = Desktop(), []
        self.agent = Driver(SimpleNamespace(desktop=self.desktop, answer=self.answers.append))
        self.overlay = Overlay(self.agent, confirm=False)
        self.count = 0

    async def run(self, mode, *codes):
        """One task; the outcome of each step and what the user is told at its end."""
        self.count += 1
        before = len(self.answers)
        await self.overlay.start(task=f"t{self.count}", mode=mode)
        for n, code in enumerate(codes):
            self.agent.step(f"{self.count}.{n}", "Go on", code, holds=self.overlay.session._arbiter.epoch)
        self.agent.finish("Finished")
        await self.overlay.until("done", self.count)
        return [answer.outcome for answer in self.answers[before:]], self.overlay.of("done")[-1].fields["summary"]


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_run_that_must_not_click_runs_nothing_until_a_reset_is_confirmed(mode):
    tasks = Tasks()
    tasks.desktop.failing = True
    await tasks.run("act", APP + PRESS)
    ran = len(tasks.desktop.ran)
    assert await tasks.run(mode, LOOK, "press()") == (["not_run", "not_run"], f"Finished\n\n{WITHHELD_TOLD}")
    assert len(tasks.desktop.ran) == ran and tasks.desktop.computer.clicks == 0

    tasks.desktop.failing = False  # nothing else is needed: the next task asks for the reset again
    assert await tasks.run(mode, APP + LOOK) == (["ran"], "Finished")
    await tasks.overlay.session.close()


async def test_a_reset_confirmed_during_the_run_lets_its_later_calls_run_and_nothing_is_told():
    tasks = Tasks()
    tasks.desktop.failing = True
    await tasks.run("act", APP + PRESS)
    failed = tasks.desktop.resets
    real = tasks.desktop.reset

    async def second_time_lucky():
        tasks.desktop.failing = tasks.desktop.resets < failed + 1
        return await real()

    tasks.desktop.reset = second_time_lucky
    outcomes, summary = await tasks.run("dry", APP + LOOK, APP + LOOK)
    assert outcomes == ["not_run", "ran"] and WITHHELD_TOLD not in summary
    await tasks.overlay.session.close()


async def test_a_run_that_may_click_still_runs():
    tasks = Tasks()
    tasks.desktop.failing = True
    await tasks.run("act", APP + PRESS)
    outcomes, summary = await tasks.run("act", LOOK)
    assert outcomes == ["ran"] and WITHHELD_TOLD not in summary
    await tasks.overlay.session.close()


async def test_a_reset_that_never_answers_ends_the_run_and_says_how_to_go_on(monkeypatch):
    monkeypatch.setattr(code_loop, "RESET_WAIT", 0.02)
    tasks = Tasks()
    await tasks.run("act", APP + PRESS)

    async def never():
        await asyncio.Event().wait()

    tasks.desktop.reset = never
    await tasks.run("act", APP + PRESS)
    async with asyncio.timeout(2):
        outcomes, summary = await tasks.run("dry", LOOK, LOOK, LOOK)
    assert outcomes == ["not_run"] * 3
    assert "Start it again" in summary and "quit and restart openSkydive" in summary
    await tasks.overlay.session.close()


async def test_the_built_in_agent_s_run_does_not_click_either(leftover, monkeypatch):  # noqa: F811
    tool_output(monkeypatch)
    driver = leftover()
    real = driver.connection_call

    async def never_reset(name, inputs):
        if name == "computer_use_reset":
            driver.resets += 1
            return SimpleNamespace(isError=True)
        return await real(name, inputs)

    driver.connection_call = never_reset
    agent = ThinkingAgent(driver)
    overlay = Overlay(agent, confirm=False)
    await overlay.start()
    await _clicking(driver)
    agent.go_on.set()
    await overlay.until("done")
    await _until(lambda: driver.resets >= 1)
    assert agent._worker.unconfirmed and not agent._worker.looks_only
    agent.code = LOOK
    calls = driver.calls
    await overlay.start(task="t2", mode="dry")
    await overlay.until("done", 2)
    assert driver.calls == calls
    assert overlay.of("done")[-1].fields["summary"].endswith(WITHHELD_TOLD)
    await overlay.session.close()


async def test_the_worker_withholds_only_in_a_run_that_must_not_click_and_says_so_once():
    async def reset():
        return SimpleNamespace(isError=True)

    async def start():
        return "ran"

    worker = Worker(reset)
    assert worker.told("Done.") == "Done."
    assert await worker.running(start) == "ran"
    await worker.clear()
    assert await worker.running(start) == "ran"
    begin_run(SimpleNamespace(looks_only=True), worker)
    cut = await worker.running(start)
    assert isinstance(cut, Cut) and not cut.started
    assert worker.told("Done.") == f"Done.\n\n{WITHHELD_TOLD}" and worker.told("Done.") == "Done."
    begin_run(None, worker)  # an authorize that does not say
    assert await worker.running(start) == "ran"
