"""run_plan's look at one element feeds the gate's labels and leaves the task's result checks alone.

The bridge checks some tasks' results itself (task_outcome.TaskOutcome: a Calculator sum, a form's fields, an
unrequested save or send) from the trees it sees. A read of one element ("Element N:", "Tree: full", its line) has
no app header and only that element: read as a whole window, it emptied the Calculator's known keys, so a wrong
digit or a second equals was no longer refused. The element's words still go to the labels the gate judges.
"""

from types import SimpleNamespace

from openskydive_bridge.arbiter import Arbiter
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.task_outcome import TaskOutcome

from .driver_delivery import element_read, element_reply

CALC = 'Window 0, App: "计算器".\nTree: full\n'
TREE = CALC + "4 text 85\n21 button 3 | 22 button 4 | 26 button 等于\n"


def authorizer() -> Authorizer:
    confirmations = Confirmations()
    run = Run("t1", lambda event: None)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    return Authorizer(run, Gate("act", EveryApp(), confirm=False), confirmations, arbiter,
                      on_refused=lambda title, code: None)


def desktop_for(authorize: Authorizer) -> ToolkitDesktop:
    class Connection:
        async def call(self, name, inputs):
            number = element_read(inputs["code"])
            text = element_reply(TREE, number) if number is not None else TREE
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])

    agent = JiuwenAgent({})
    agent._authorize = authorize
    return ToolkitDesktop(SimpleNamespace(connection=Connection(), call=None), agent._gated, saw=agent._saw,
                          look=agent._looked)


async def test_an_element_look_keeps_the_calculator_checks():
    authorize = authorizer()
    authorize.outcome = TaskOutcome("用计算器把当前显示的数字乘以 3", "计算器")
    desktop = desktop_for(authorize)
    wrong = 'computer.app("计算器").element(22).click()'  # digit 4, not in "× 3"
    assert (await desktop.read('computer.app("计算器").read()')).ok
    assert "inconsistent" in authorize.outcome.refusal(wrong, "")
    reply = await desktop.look('computer.app("计算器").element(26).read()')
    assert reply.ok and reply.text.startswith("Element 26:")
    assert "inconsistent" in (authorize.outcome.refusal(wrong, "") or "")  # still known after the look
    assert "button 等于" in authorize._labels.of('computer.app("计算器").element(26).click()')  # the gate's labels

