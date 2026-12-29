"""A password that the user gave passes the same checks as a step of run_plan's and as code of the model's own."""

from types import SimpleNamespace

import pytest

from openskydive_bridge import typed_password
from openskydive_bridge.authorizer import NOT_THE_WINDOW, THEIRS_TO_TYPE
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.plan_runner import PlanRun
from openskydive_bridge.typed_password import NOT_CONFIRMED

from .driver_delivery import element_read, element_reply
from .test_given_password import CODE, FOCUS, PAGE, SAID, YES, focuses
from .test_password_not_confirmed import NOT_WHOLE, SENT, SUBMIT, UNTOLD, WHOLE

TYPE = {"kind": "type", "title": "Type the password", "element": 4, "label": "Password", "text": "Blue-Fox7", "expect": {"kind": "none"}}
SIGN_IN = {"kind": "click", "title": "Sign in", "element": 5, "label": "Sign in", "expect": {"kind": "none"}}


class Driver:
    """Shows the page, and answers the step that types with ``said``."""

    def __init__(self, run, said):
        self.run, self.said, self.sent = run, said, []
        self.connection = SimpleNamespace(call=self.read)

    async def read(self, name, arguments):
        number = element_read(arguments["code"])
        text = PAGE if number is None else element_reply(PAGE, number)
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])

    async def call(self, name, arguments):
        self.sent.append("type" if "type_text" in arguments["code"] else "sign in")
        said = self.said if self.sent[-1] == "type" else "Action [dispatched]: #1 Window 0 / Element 5 / click."
        self.run.authorize.step_ended("tool_result", {"result": said})
        return SimpleNamespace(success=True, data={"content": said}, error=None)


def agent_of(run):
    agent = JiuwenAgent({})
    agent._authorize = run.authorize  # noqa: SLF001
    of_password = run.authorize.ask_first.judge

    async def judge(question):  # whether the task may delete or pay is asked too: it does not
        return '{"answer": "never"}' if "`never`" in question else await of_password(question)
    run.authorize.ask_first.judge = judge
    return agent


async def by(route, run, said):
    """What was sent, and what the model is told, when the password and then the sign-in go this way."""
    agent, driver = agent_of(run), Driver(run, said)
    if route == "plan":
        desktop = agent._toolkit_desktop(driver)  # noqa: SLF001
        first = await PlanRun(desktop)({"app": "Chat", "steps": [TYPE, SIGN_IN]})
        # A plan that stopped: the model tries the sign-in on its own.
        after = None if first.complete else await PlanRun(desktop)({"app": "Chat", "steps": [SIGN_IN]})
        return driver.sent, first.text + ("" if after is None else after.text)
    agent.ledger.given('app = computer.app("Chat")\napp.read(full=True)', PAGE)  # the model read the window first
    agent.ledger.plan()
    told = []
    for title, each in (("Type the password", CODE), ("Sign in", SUBMIT)):
        note = await agent._gated(title, each)  # noqa: SLF001
        if note is None:
            await agent._limited_call(driver.call, "computer_use", {"title": title, "code": each})  # noqa: SLF001
        told.append(note or "")
    return driver.sent, "\n".join(told)


@pytest.fixture(autouse=True)
def on_windows(monkeypatch):
    monkeypatch.setattr(typed_password.sys, "platform", "win32")


both = pytest.mark.parametrize("route", ["code", "plan"])


@both
async def test_a_whole_password_is_typed_once_its_field_has_the_focus_and_then_submitted(monkeypatch, route):
    run = focuses(monkeypatch)
    sent, told = await by(route, run, WHOLE)
    assert sent == ["type", "sign in"] and run.questions == [] and len(run.asked) == 2, told
    assert run.looks.count(FOCUS) == 1 and not run.authorize._password.unconfirmed  # noqa: SLF001


@both
@pytest.mark.parametrize("said", [NOT_WHOLE, UNTOLD, "", SENT + "No change was seen in the field.", UNTOLD + "\n\n" + WHOLE])
async def test_a_password_not_known_to_be_whole_is_not_submitted(monkeypatch, route, said):
    run = focuses(monkeypatch)
    sent, told = await by(route, run, said)
    assert sent == ["type"] and NOT_CONFIRMED in told and run.authorize.not_done() is not None


@both
@pytest.mark.parametrize("more", [
    {"said": "Log in to Notes, the password is Blue-Fox7"}, {"said": "Sign in at other.example, the password is Blue-Fox7"},
    {"said": "Log in to Chat, the password is Red-Fox7"}, {"answer": YES.replace("yes", "no")}, {"answer": OSError("no answer")},
    {"after": PAGE.replace("Sign in", "Delete account")}, {"after": PAGE.replace("4 secure", "6 secure")}, {"after": ""},
])
async def test_a_password_for_another_place_or_a_window_that_changed_is_not_typed(monkeypatch, route, more):
    run = focuses(monkeypatch, **more)
    sent, told = await by(route, run, WHOLE)
    assert "type" not in sent and run.questions == []
    assert THEIRS_TO_TYPE in told or NOT_THE_WINDOW in told
    assert SAID not in told



CLICK = {"kind": "click", "title": "Click the field", "element": 4, "label": "Password", "expect": {"kind": "screen_change"}}
UNNAMED = {"kind": "type", "title": "Type the password", "window": 0, "text": "Blue-Fox7", "expect": {"kind": "none"}}
AT_FIELD = PAGE.replace("secure text field", "secure text field (text-input, reports focus)")


@pytest.mark.parametrize(("steps", "typed"), [([CLICK, UNNAMED], True), ([UNNAMED], False)])
async def test_typing_that_names_no_field_is_checked_for_the_field_the_plan_clicked_or_not_done(monkeypatch, steps, typed):
    run = focuses(monkeypatch)
    seen = []

    class Clicked(Driver):
        async def read(self, name, arguments):
            number = element_read(arguments["code"])
            page = AT_FIELD if steps[0] is UNNAMED or self.sent else PAGE
            text = page if number is None else element_reply(page, number)
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])

        async def call(self, name, arguments):
            seen.append(arguments["code"])
            return await super().call(name, arguments)
    done = await PlanRun(agent_of(run)._toolkit_desktop(Clicked(run, WHOLE)))({"app": "Chat", "steps": steps})  # noqa: SLF001
    into = [code for code in seen if "type_text" in code]
    assert run.questions == [] and done.complete is typed, done.text
    assert ["element(4)" in code for code in into] == ([True] if typed else [])
    assert run.looks.count(FOCUS) == (1 if typed else 0)
