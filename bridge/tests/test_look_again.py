"""After the driver's worker is reset in a run (a pause, a stop of a call, a call cut at its limit), every element
number the model has is gone, and so are its variables. The bridge reads again the app the model was working in and
gives that read as the model's own call before the next model call (``RealAgent.look_again``), so the model does not
spend that call on a read it must make anyway (Mac 12-22: after "continue" the first step was always a read, about
3.5 s later)."""

import json
from types import SimpleNamespace

import pytest

from openskydive_bridge.first_look import look_again_code
from openskydive_bridge.id_ledger import IdLedger

READ = 'app = computer.app("计算器")\napp.read(view="tree", full=True)'
TREE = 'Window 0, App: "计算器"\nTree: full\n10 button 7'


def test_after_a_reset_the_ledger_names_the_app_last_read_until_it_is_read_again():
    ledger = IdLedger()
    assert ledger.read_again() is None  # nothing read yet
    ledger.given(READ, TREE)
    ledger.plan()
    assert ledger.read_again() is None  # no reset: the numbers hold
    ledger.renew()
    assert ledger.read_again() == "计算器"  # as the read's header names it
    ledger.given(READ, TREE)
    assert ledger.read_again() is None  # read in the new session
    ledger.renew()
    ledger.forget()  # a new task: what the last one read is not this one's to read
    assert ledger.read_again() is None


def test_a_run_plan_s_report_counts_as_the_app_s_read():
    ledger = IdLedger()
    ledger.given_plan("Calculator", 'Window 0, App: "Calculator"\nTree: full\n10 button 7')
    ledger.plan()
    ledger.renew()
    assert ledger.read_again() == "Calculator"


class Toolkit:
    def __init__(self):
        self.calls = []

    async def call(self, name, inputs):
        self.calls.append(inputs)
        return SimpleNamespace(success=True, data={"content": TREE}, error=None)


def agent_reading(app_read=True):
    from openskydive_bridge.real_agent import RealAgent

    agent = RealAgent({})
    agent._toolkit = toolkit = Toolkit()
    raw = toolkit.call
    toolkit.call = lambda name, inputs: agent._limited_call(raw, name, inputs)  # as RealAgent._refresh_apps wires it
    agent._offers_look = True
    asked = []

    async def authorize(title, code):
        asked.append(title)
        return None

    agent._authorize = authorize
    if app_read:
        agent.ledger.given(READ, TREE)
    agent.ledger.plan()
    return agent, asked


async def test_after_a_reset_the_app_is_read_again_through_the_model_s_own_checks_and_given_once():
    agent, asked = agent_reading()
    await agent.look_again()
    assert agent._toolkit.calls == [] and agent.took_first_look() is None  # no reset: nothing to read
    agent.session += 1  # a pause reset the worker
    await agent.look_again()
    code = look_again_code("计算器")
    assert asked == ["Read 计算器 again"] and agent._toolkit.calls == [{"title": "Read 计算器 again", "code": code}]
    call, reply = agent.took_first_look()
    assert json.loads(call["arguments"])["code"] == code and reply["tool_call_id"] == call["id"]
    assert "Tree: full" in reply["content"] and "numbers" in reply["content"]  # said: the numbers are new
    agent.ledger.plan()
    assert agent.ledger.current({("s", "计算器")})  # the model's next calls may use its numbers
    await agent.look_again()
    assert len(agent._toolkit.calls) == 1  # once


async def test_nothing_is_read_again_with_no_app_read_or_when_refused():
    agent, asked = agent_reading(app_read=False)
    agent.session += 1
    await agent.look_again()
    assert agent._toolkit.calls == [] and asked == []

    agent, asked = agent_reading()

    async def refuse(title, code):
        return "Not run: Private mode shares only Notes"

    agent._authorize = refuse
    agent.session += 1
    await agent.look_again()
    assert agent._toolkit.calls == [] and agent.took_first_look() is None


async def test_the_rail_reads_after_the_hold_lets_go_and_before_the_call_is_planned():
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.jiuwen_rails import FirstLookRail, HoldRail, LookAgainRail, PlanningRail

    assert HoldRail.priority > LookAgainRail.priority > PlanningRail.priority > FirstLookRail.priority
    looked = []

    async def look_again():
        looked.append(1)

    rail = LookAgainRail(look_again)
    await rail.before_model_call(SimpleNamespace(context=None))
    await rail.before_model_call(SimpleNamespace(context=object()))
    assert looked == [1]


def test_an_app_read_by_one_of_its_names_may_be_clicked_by_another_the_listing_gives():
    """Mac 12-22: the model read 计算器 and clicked through "Calculator" (both names of one app in the opening
    listing); the ledger took them for two apps and refused the click as stale."""
    click = 'app = computer.app("Calculator")\napp.element(10).click()'
    ledger = IdLedger()
    ledger.given(READ, TREE)
    ledger.plan()
    assert ledger.stale(click)  # nothing says they are one app
    ledger.know_apps([("计算器", 1, ("Calculator",)), ("备忘录", 1, ("Notes",))])
    assert not ledger.stale(click)
    assert ledger.stale('app = computer.app("Notes")\napp.element(10).click()')  # another app's numbers are not these
    ledger.renew()
    ledger.plan()
    assert ledger.stale(click)  # a new driver session still renumbers


def test_a_name_two_apps_share_joins_neither():
    ledger = IdLedger()
    ledger.know_apps([("Chrome", 1, ("Helper",)), ("Code", 1, ("Helper",))])
    ledger.given('app = computer.app("Chrome")\napp.read(view="tree", full=True)', 'Window 0, App: "Chrome"\nTree: full\n1 x')
    ledger.plan()
    assert ledger.stale('app = computer.app("Helper")\napp.element(1).click()')


async def test_the_rail_waits_for_the_hold_again_after_the_read():
    """Review 12-22: a pause during the read must not let the model be asked while paused (HoldRail's reason)."""
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.jiuwen_rails import LookAgainRail

    order = []

    async def look_again():
        order.append("look")

    async def admitted():
        order.append("admitted")

    rail = LookAgainRail(look_again, lambda: admitted)
    await rail.before_model_call(SimpleNamespace(context=object()))
    assert order == ["look", "admitted"]


async def test_an_app_no_longer_running_is_not_read_again_nor_opened():
    """Review 12-22: a read by name opens an app that is not running (restart.py); the task may have quit it."""
    agent, asked = agent_reading()
    agent.session += 1
    code = look_again_code("计算器")
    assert "is_running" in code and code.index("is_running") < code.index("computer.app(")
    from openskydive_bridge.code_check import check
    from openskydive_bridge.code_loop import may_send_input

    assert check(code) is None and not may_send_input(code)  # checked as a read, as the first look is

    async def not_running(name, inputs):
        agent._toolkit.calls.append(inputs)
        return SimpleNamespace(success=True, data={"content": "'计算器' is not running"}, error=None)

    agent._toolkit.call = lambda name, inputs: agent._limited_call(not_running, name, inputs)
    await agent.look_again()
    assert agent._toolkit.calls and agent.took_first_look() is None  # nothing read: nothing given
    assert agent.ledger.notice()  # the model's next result still says the numbers are new


async def test_the_qwen_brain_makes_its_own_looks():
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    agent = JiuwenAgent({"OPENSKYDIVE_BRAIN": "qwen-omni"})
    agent._toolkit = Toolkit()
    agent.ledger.given(READ, TREE)
    agent.ledger.plan()
    agent.session += 1
    await agent.look_again()
    assert agent._toolkit.calls == []
