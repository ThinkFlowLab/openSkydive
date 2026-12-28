"""The steps that another agent sends (MCP) are judged by the user's own model, and never in Private mode.

The model's answers here are written by the test: how often the real model is right is not measured by it.
"""

import asyncio
import json

import pytest

from openskydive_bridge import ask_first, driver
from openskydive_bridge.scope import OneApp

from .test_driving import Desk, Driven, NoModel, command
from .test_normal_mode import CHAT

LOOK = ("Look", 'computer.app("Chat").read(view="tree")')
NEXT = ("Go on", 'computer.app("Chat").element(7).click()')
SEND = ("Send the reply", 'computer.app("Chat").element(7).click()')
POINT = ("Go on", 'computer.click(target=computer.app("Chat").point((10, 20), window=0))')
PASSWORD = ("Go on", 'computer.app("Chat").element(8).type_text("hunter2")')
NO, DELETES, PAYS, UNSURE = ('{"step": "%s"}' % word for word in ("no", "deletes_for_good", "pays", "unsure"))


class Screen(Desk):
    """An app with one window. A read shows it, and an input says only that it ran."""

    def __init__(self, extra="", broken=False):
        super().__init__()
        self.extra, self.broken, self.n = extra, broken, 0

    async def call(self, title, code, *, front_keys=False):
        await super().call(title, code)
        self.n += 1
        text = ""
        if ".read(" in code:
            if self.broken and len(self.calls) > 1:
                raise RuntimeError("no answer")
            text = f'Window 0, App: "Chat"\nTree: full\n\t2 text Draft {self.n}\n\t7 button Next\n{self.extra}'
        return {"content": [{"type": "text", "text": text}], "isError": False}


class Asked(Driven):
    """A driven task in normal mode whose judge gives ``answer``, or waits for it when it is an event."""

    def __init__(self, answer=NO, desk=None, **options):
        super().__init__(desk or Screen(), confirm=options.pop("confirm", False), **options)
        self.questions, self.n = [], 0

        async def judge(question):
            self.questions.append(question)
            if isinstance(answer, asyncio.Event):
                await answer.wait()
                return NO
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.session._agent.judge = judge  # noqa: SLF001
        self.session._runs_commands = lambda: CHAT  # noqa: SLF001 - as the app has it: a step's password is seen by it

    async def goes(self, step):
        """The step's answer, or None when the user is asked about it."""
        self.n += 1
        asked = len(self.of("confirm"))
        await self.step(step, self.n)
        await self.until(lambda: self.answer(self.n) or len(self.of("confirm")) > asked)
        return self.answer(self.n)

    async def answers_with(self, allow):
        await self.send("answer", task="t1", id=self.of("confirm")[-1].fields["id"], allow=allow)
        return await self.answered(self.n)


@pytest.mark.parametrize("step", [NEXT, SEND, POINT])
async def test_a_step_that_the_model_says_is_harmless_is_not_asked_about(step):
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    assert driven.questions == []  # a read is not judged
    assert (await driven.goes(step)).outcome == "ran"
    assert step[1] in driven.questions[0] and "button Next" in driven.questions[0]


@pytest.mark.parametrize("step, normal, safe", [(NEXT, False, False), (POINT, False, True), (SEND, False, True)])
async def test_a_driven_task_follows_the_mode(step, normal, safe):
    for confirm, asked in ((False, normal), (True, safe)):
        driven = Asked(confirm=confirm)
        await driven.begin()
        await driven.goes(LOOK)
        assert (await driven.goes(step) is None) == asked


async def test_what_the_other_agent_says_of_the_task_is_not_taken_for_the_users_words():
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    assert "Dana" not in driven.questions[0] and "The user said" not in driven.questions[0]


@pytest.mark.parametrize("answer", [DELETES, PAYS, UNSURE, "", "never", RuntimeError("down"), "waits"])
async def test_a_step_that_deletes_pays_or_was_not_judged_is_asked_about(answer, monkeypatch):
    monkeypatch.setattr(ask_first, "STEP_S", 0.05)
    driven = Asked(asyncio.Event() if answer == "waits" else answer)
    await driven.begin()
    await driven.goes(LOOK)
    assert await driven.goes(NEXT) is None and driven.questions


async def test_a_payment_is_asked_about_though_the_task_names_it():
    driven = Asked(json.dumps({"step": "pays", "charged": "$5.00", "payee": "Dana"}),
                   Screen("\t9 text Pay Dana $5.00\n"))
    await driven.send("drive", task="t1", text="Pay Dana $5.00", mode="act")
    await driven.goes(LOOK)
    assert await driven.goes(NEXT) is None


async def test_after_an_input_the_app_is_read_again_and_the_other_agent_gets_that_read():
    """A later read of its own says only what changed since the last one, also since the bridge's."""
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    second = await driven.goes(NEXT)
    assert second is not None and second.outcome == "ran" and "Draft 3" in driven.questions[1]
    assert second.content[0]["text"].startswith(driver.READ_FIRST) and "Draft 3" in second.content[0]["text"]
    assert [code for _, code in driven.desk.calls].count(NEXT[1]) == 2


async def test_the_other_agent_gets_that_read_also_when_the_user_skips_the_step():
    driven = Asked(DELETES)
    await driven.begin()
    await driven.goes(LOOK)
    assert await driven.goes(NEXT) is None
    await driven.answers_with(True)
    assert await driven.goes(NEXT) is None
    skipped = await driven.answers_with(False)
    assert skipped.outcome == "not_run" and "Draft 3" in skipped.content[0]["text"]


async def test_a_step_whose_app_could_not_be_read_again_is_asked_about():
    driven = Asked(desk=Screen(broken=True))
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    assert await driven.goes(NEXT) is None and len(driven.questions) == 1


async def test_after_a_read_that_was_given_up_the_app_is_not_read_again_by_itself(monkeypatch):
    """The connection begins a new driver session then: only a read by the other agent tells it the new numbers."""
    monkeypatch.setattr(driver, "LOOK_TIMEOUT", 0.05)
    driven = Asked()
    call, looks = driven.desk.call, []

    async def slow(title, code, **options):
        if title == driver.LOOK_TITLE:
            looks.append(code)
            await asyncio.sleep(60)
        return await call(title, code, **options)

    driven.desk.call = slow
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    for _ in range(2):
        assert await driven.goes(NEXT) is None
        assert (await driven.answers_with(True)).outcome == "ran"
    assert len(looks) == 1


async def test_a_step_in_an_app_that_was_never_read_is_asked_about():
    for confirm in (False, True):
        driven = Asked(confirm=confirm)
        await driven.begin()
        assert await driven.goes(NEXT) is None and driven.questions == [] and driven.desk.calls == []


async def test_no_number_from_before_a_reset_is_judged_by_a_new_read():
    """The driver gives numbers anew after a reset, so the read would show another element under the step's number."""
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    driven.session._driving.worker.fresh = True  # noqa: SLF001 - as a confirmed reset leaves it
    assert await driven.goes(NEXT) is None and len(driven.questions) == 1
    assert len(driven.desk.calls) == 2


async def test_a_password_is_not_sent_to_the_model():
    driven = Asked(desk=Screen("\t8 secure text field Password\n"))
    await driven.begin()
    await driven.goes(LOOK)
    answer = await driven.goes(PASSWORD)
    assert answer is None or answer.outcome == "not_run"
    assert driven.questions == []


async def test_in_private_mode_no_step_is_sent_and_it_is_asked_about_as_in_safe_mode():
    driven = Asked(scope=OneApp("Chat"))
    await driven.begin()
    await driven.goes(LOOK)
    assert await driven.goes(SEND) is None and driven.questions == []


async def test_private_mode_chosen_during_the_task_ends_the_sending():
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    chosen = command("private_mode", on=True)
    driven.session.arrived(chosen)
    await driven.session.handle(chosen)
    assert await driven.goes(SEND) is None and len(driven.questions) == 1


async def test_private_mode_chosen_while_the_model_is_asked_takes_the_question_back():
    asked, ended = [], []
    driven = Asked()

    async def judge(question):
        asked.append(question)
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            ended.append(question)
            raise

    driven.session._agent.judge = judge  # noqa: SLF001
    await driven.begin()
    await driven.goes(LOOK)
    await driven.step(NEXT, 2)
    await driven.until(lambda: asked)
    driven.session.arrived(command("private_mode", on=True))
    await driven.until(lambda: ended and driven.of("confirm"))
    assert driven.answer(2) is None


@pytest.mark.parametrize("step, asked", [(SEND, True), (POINT, True), (NEXT, False)])
async def test_without_a_model_a_driven_step_is_asked_about_as_in_safe_mode(step, asked):
    driven = Asked()
    driven.session._agent.judge = None  # noqa: SLF001
    await driven.begin()
    await driven.goes(LOOK)
    assert (await driven.goes(step) is None) == asked


async def test_the_agent_of_the_app_still_never_runs_for_a_driven_task():
    NoModel.called = False
    driven = Asked()
    await driven.begin()
    await driven.goes(LOOK)
    await driven.goes(NEXT)
    assert not NoModel.called
