"""After a password that may not be whole, nothing is submitted, and the task does not end with the model's own word that it was typed."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from openskydive_bridge import typed_password
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.code_loop import Worker
from openskydive_bridge.driver import run_step
from openskydive_bridge.messages import Message
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.typed_password import NOT_CONFIRMED

from .test_apps_read_at_start import Bridge, ColdApps
from .test_given_password import CODE, OPEN, PAGE, SAID, YES, its_part, line, reads, told

SENT = "Action [dispatched]: #1 Window 0 / Element 4 / insert. Dispatched the addressed keyboard messages. "
WHOLE = SENT + "The password field took every character."
NOT_WHOLE = SENT + "The password field did not take every character. Do not submit it. Clear the field before typing again."
UNTOLD = SENT + "Whether the password field took every character cannot be told. Look at the field before you submit it."
APP = 'app = computer.app("Chat")\n'
SUBMIT = APP + "app.element(5).click()"
CLEAR = APP + 'app.element(4).press_key("ctrl+a")\napp.element(4).press_key("Delete")'


@pytest.fixture(autouse=True)
def on_windows(monkeypatch):
    monkeypatch.setattr(typed_password.sys, "platform", "win32")


async def typed(said, *, worked=True, run=None):
    """The password was typed, and the driver said this of it."""
    run = run or told()
    assert await run.authorize("Type the password", CODE) is None
    run.authorize.code_ran(CODE, worked, said)
    run.authorize.step_ended("tool_result", {"result": said})
    return run


@pytest.mark.parametrize("said, worked", [
    (NOT_WHOLE, True), (UNTOLD, True), (NOT_WHOLE.replace("insert", "replace"), True), (UNTOLD.replace("insert", "replace"), True),
    (WHOLE, False), ("", False), ("", True), (SENT + "No change was seen in the field, so it may not hold the text.", True),
    (UNTOLD + "\n\n" + WHOLE, True), ("Read the window.\n3 text The password field took every character.", True),
])
@pytest.mark.parametrize("code", [
    SUBMIT, APP + 'app.element(4).press_key("Return")', APP + 'app.press_key("Enter")', APP + 'app.element(4).press_key("space")',
    'computer.press_key("Return")', "computer.click(300, 200)", APP + 'app.element(5).perform_action("AXPress")',
    APP + 'app.element(3).type_text("bob\\n")', APP + 'app.element(3).type_text("bob\\tx")', APP + "app.element(77).click()",
    APP + "for n in (3, 5):\n    app.element(n).click()", APP + 'app.element(3).click()\napp.element(5).click()',
    APP + "press = app.element(5).click\npress()",
])
async def test_nothing_is_submitted_before_the_password_is_known_to_be_whole(said, worked, code):
    run = await typed(said, worked=worked)
    asked = len(run.asked)
    assert await run.authorize("Sign in", code) is not None
    assert run.questions == [] and len(run.asked) == asked


async def test_the_model_is_told_why():
    run = await typed(UNTOLD)
    assert await run.authorize("Sign in", SUBMIT) == NOT_CONFIRMED


@pytest.mark.parametrize("receipt", [WHOLE, WHOLE.replace("insert", "replace"), WHOLE + "\n\n1 image(s) attached as multimodal input."])
async def test_a_whole_password_is_submitted(receipt):
    run = await typed(receipt)
    assert await run.authorize("Sign in", SUBMIT) is None and run.authorize.not_done() is None


@pytest.mark.parametrize("code", [
    APP + "print(app.read())", APP + "app.element(4).click()", APP + "app.element(3).click()", CLEAR,
    APP + "app.element(4).focus()", APP + 'app.scroll(direction="down")', APP + 'app.element(3).type_text("bob")',
])
async def test_the_fields_can_still_be_looked_at_and_put_right(code):
    run = await typed(NOT_WHOLE)
    assert await run.authorize("Look again", code) is None
    run.authorize.code_ran(code, True, WHOLE)  # not the step that typed it
    assert await run.authorize("Sign in", SUBMIT) == NOT_CONFIRMED


async def test_typed_again_and_whole_it_is_submitted():
    run = await typed(NOT_WHOLE)
    assert await run.authorize("Clear the field", CLEAR) is None
    await typed(WHOLE, run=run)
    assert await run.authorize("Sign in", SUBMIT) is None and run.authorize.not_done() is None


async def test_a_new_instruction_meanwhile_does_not_make_it_whole():
    run = await typed(UNTOLD)
    run.authorize.revoke_all()
    assert await run.authorize("Sign in", SUBMIT) == NOT_CONFIRMED


async def test_a_password_that_was_never_sent_holds_nothing_back():
    run = told()
    assert await run.authorize("Type the password", CODE) is None
    run.authorize.before_dispatch(cancelled=True)
    assert run.authorize.not_done() is None and await run.authorize("Sign in", SUBMIT) is None


class Interrupted:
    """A driver whose first call ends as ``how`` says, by both ways that a step is sent."""

    def __init__(self, run, how):
        self.run, self.how, self.codes = run, how, []

    async def call(self, title, code, **_marks):
        self.codes.append(code)
        if self.how == "fails":
            raise RuntimeError("the connection ended")
        if self.how == "stops":
            raise asyncio.CancelledError
        self.run.authorize._arbiter.signal(pause_button("test"))
        await asyncio.sleep(30)

    async def model_call(self, _name, inputs):
        return await self.call(inputs["title"], inputs["code"])

    async def reset(self):
        return SimpleNamespace(isError=False)


async def by_run_step(run, driver, code):
    await run_step(driver, Worker(driver.reset), "Type the password", code, lambda *_: None, run.authorize)


async def by_the_brain(run, driver, code):
    pytest.importorskip("openjiuwen")
    agent = RealAgent({})
    agent._authorize = run.authorize
    agent._worker.set_reset(driver.reset)
    agent.ledger.given(APP + "app.read(full=True)", PAGE)
    assert await run.authorize("Type the password", code) is None
    await agent._limited_call(driver.model_call, "computer_use", {"title": "Type the password", "code": code})


@pytest.mark.parametrize("way", [by_run_step, by_the_brain])
@pytest.mark.parametrize("how", ["is paused", "fails", "stops"])
async def test_a_password_cut_short_stays_unconfirmed_when_a_later_step_is_not_sent(way, how):
    run = told()
    driver = Interrupted(run, how)
    try:
        await asyncio.wait_for(way(run, driver, CODE), 5)
    except (RuntimeError, asyncio.CancelledError):
        assert how != "is paused"
    assert driver.codes == [CODE]
    run.authorize._arbiter.signal(resume_button())
    assert await run.authorize("Look again", APP + "print(app.read())") is None
    run.authorize.before_dispatch(cancelled=True)
    assert await run.authorize("Sign in", SUBMIT) == NOT_CONFIRMED and run.authorize.not_done() is not None


async def test_a_password_step_stopped_before_it_is_sent_holds_nothing_back():
    run = told()
    driver = Interrupted(run, "is paused")

    async def moved():
        return "Not run: the window changed."

    done = await run_step(driver, Worker(driver.reset), "Type the password", CODE, lambda *_: None, run.authorize, recheck_target=moved)
    assert done.outcome == "not_run" and driver.codes == []
    assert run.authorize.not_done() is None and await run.authorize("Sign in", SUBMIT) is None


async def test_a_receipt_for_a_field_the_page_did_not_name_counts_too():
    run = told()
    code = APP + 'app.element(3).type_text("bob")'
    assert await run.authorize("Type the name", code) is None
    run.authorize.code_ran(code, True, NOT_WHOLE)
    assert await run.authorize("Sign in", SUBMIT) == NOT_CONFIRMED


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("worked", [True, False])
async def test_where_the_driver_does_not_count_a_step_that_worked_goes_on(monkeypatch, platform, worked):
    monkeypatch.setattr(typed_password.sys, "platform", platform)
    run = await typed(SENT + "Read the window to verify their effect.", worked=worked)
    assert (await run.authorize("Sign in", SUBMIT) is None) is worked


class Types:
    """An agent that types the password and says that it did."""

    def __init__(self, said):
        self.said = said

    async def judge(self, question):
        return its_part(question, YES)

    async def run(self, query, conversation_id, emit, authorize):
        reads(SimpleNamespace(authorize=authorize))
        authorize.saw(PAGE)
        assert await authorize("Type the password", CODE) is None
        authorize.code_ran(CODE, True, self.said)
        return "The password was entered and you are signed in."

    async def close(self):
        return None


@pytest.mark.parametrize("said, whole", [(WHOLE, True), (NOT_WHOLE, False), (UNTOLD, False)])
async def test_the_user_is_not_told_that_it_was_typed(monkeypatch, said, whole):
    read = ColdApps(OPEN)
    read.warm.set()
    app = Bridge(monkeypatch, read, agent=Types(said))
    app.pipe.write(line(SAID, by_user=True))
    await app.until(lambda: app.said("done") or app.said("failed"))
    assert bool(app.said("done")) is whole
    if not whole:
        told_user = json.dumps(app.said("failed"))
        assert "failed.passwordNotConfirmed" in told_user and "signed in" not in told_user
    await app.close()


def test_the_sentence_has_no_count():
    assert not any(sign.isdigit() for sign in Message("failed.passwordNotConfirmed"))
