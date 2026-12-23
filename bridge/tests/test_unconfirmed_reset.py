"""A driver that does not confirm a worker's reset: a run that must not click runs nothing in that worker."""

import asyncio
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop
from openskydive_bridge.code_loop import WITHHELD_TOLD, Cut, Worker, begin_run

from .driven_tasks import DrivenTasks
from .test_code_check import ThinkingAgent, _clicking, _until, leftover, tool_output  # noqa: F401 - leftover is a fixture
from .test_kept_names import APP, PRESS
from .test_session import Overlay

LOOK = "print(5)"


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_run_that_must_not_click_runs_no_step_until_a_reset_is_confirmed(mode):
    driven = DrivenTasks(confirm=False)
    driven.desk.failing = True
    await driven.task("act", APP + PRESS)
    ran = len(driven.desk.ran)
    assert await driven.task(mode, LOOK, "press()") == (["not_run", "not_run"], f"Finished\n\n{WITHHELD_TOLD}")
    assert len(driven.desk.ran) == ran and driven.clicks == 0

    driven.desk.failing = False  # nothing else is needed: the next task asks for the reset again
    assert await driven.task(mode, LOOK) == (["ran"], "Finished")
    await driven.session.close()


async def test_a_reset_confirmed_during_the_run_lets_its_later_steps_run_and_nothing_is_told():
    driven = DrivenTasks(confirm=False)
    driven.desk.failing = True
    await driven.task("act", APP + PRESS)
    failed, real = driven.desk.resets, driven.desk.reset

    async def second_time_lucky():
        driven.desk.failing = driven.desk.resets < failed + 1
        return await real()

    driven.desk.reset = second_time_lucky
    outcomes, summary = await driven.task("dry", LOOK, LOOK)
    assert outcomes == ["not_run", "ran"] and WITHHELD_TOLD not in summary
    await driven.session.close()


async def test_a_run_that_may_click_still_runs():
    driven = DrivenTasks(confirm=False)
    driven.desk.failing = True
    await driven.task("act", APP + PRESS)
    outcomes, summary = await driven.task("act", LOOK)
    assert outcomes == ["ran"] and WITHHELD_TOLD not in summary
    await driven.session.close()


async def test_a_task_after_a_stopped_one_is_not_told_what_that_one_could_not_do():
    driven = DrivenTasks(confirm=False)
    driven.desk.failing = True
    await driven.task("act", APP + PRESS)
    await driven.send("drive", task="stopped", text="Go on", mode="dry")
    await driven.step(("Look", LOOK), number=99, task="stopped")
    assert (await driven.answered(99)).outcome == "not_run"
    await driven.send("stop", task="stopped")
    await driven.until(lambda: driven.of("stopped"))
    _, summary = await driven.task("act", LOOK)
    assert WITHHELD_TOLD not in summary
    driven.desk.failing = False
    assert await driven.task("dry") == ([], "Finished")  # a run that calls for nothing is told nothing
    await driven.session.close()


async def test_a_reset_that_never_answers_ends_the_run_and_says_how_to_go_on(monkeypatch):
    monkeypatch.setattr(code_loop, "RESET_WAIT", 0.02)
    driven = DrivenTasks(confirm=False)

    async def never():
        await asyncio.Event().wait()

    driven.desk.reset = never
    await driven.task("act", APP + PRESS)
    outcomes, summary = await driven.task("dry", LOOK, LOOK, LOOK)
    assert outcomes == ["not_run"] * 3
    assert "Start the task again" in summary and "quit and restart openSkydive" in summary
    await driven.session.close()


async def test_only_the_newest_reset_can_confirm(monkeypatch):
    """A Stop's reset outlasts the wait, the next call asks for another, and then the first one answers."""
    monkeypatch.setattr(code_loop, "RESET_WAIT", 0.01)
    answers = [asyncio.get_running_loop().create_future() for _ in range(3)]
    asked = []

    async def reset():
        asked.append(answers[len(asked)])
        return await asked[-1]

    async def start():
        return "ran"

    worker = Worker(reset)
    worker.kept.note(APP + PRESS)
    await worker.running(start)
    await worker.clear()
    await worker.running(start)
    assert len(asked) == 2 and worker.unconfirmed
    answers[0].set_result(SimpleNamespace(isError=False))
    await asyncio.sleep(0.01)
    assert worker.unconfirmed and worker.kept.used_by("press()")
    await worker.clear()
    answers[2].set_result(SimpleNamespace(isError=False))
    await asyncio.sleep(0.01)
    assert not worker.unconfirmed and not worker.kept.used_by("press()")


async def test_a_late_answer_does_not_say_the_worker_was_reset(monkeypatch):
    """Two resets under way at once: the first one's answer says nothing about the second."""
    first, second = (asyncio.get_running_loop().create_future() for _ in range(2))
    waiting = [first, second]

    async def reset():
        return await waiting.pop(0)

    worker = Worker(reset)
    await worker.running(lambda: asyncio.sleep(0))
    clearing = asyncio.ensure_future(worker.clear())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    cut = asyncio.ensure_future(worker.reset())
    await asyncio.sleep(0)
    first.set_result(SimpleNamespace(isError=False))
    await clearing
    assert worker.unconfirmed and worker.cleared_note() == code_loop.NOT_CLEARED_SAID
    second.set_result(SimpleNamespace(isError=False))
    await cut
    assert not worker.unconfirmed and worker.cleared_note() is None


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


async def test_what_the_first_instruction_could_not_do_is_told_when_the_next_one_makes_no_call():
    """The built-in agent begins a run for each instruction of a task, all with the task's one authorize."""
    async def reset():
        return SimpleNamespace(isError=True)

    worker, task = Worker(reset), SimpleNamespace(looks_only=True)
    await worker.running(lambda: asyncio.sleep(0))
    await worker.clear()
    begin_run(task, worker)
    assert isinstance(await worker.running(lambda: asyncio.sleep(0)), Cut)
    begin_run(task, worker)  # a new instruction
    assert worker.told("Done.") == f"Done.\n\n{WITHHELD_TOLD}"
    assert isinstance(await worker.running(lambda: asyncio.sleep(0)), Cut)
    begin_run(SimpleNamespace(looks_only=True), worker)  # another task
    assert WITHHELD_TOLD not in worker.told("Done.")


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
