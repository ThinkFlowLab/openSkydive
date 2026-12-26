"""A read of one element changes only the words the gate judges.

A read of one element ("Element N:", "Tree: full", its own line) has no window or app header and shows nothing
around the element. Read as a whole window it undid what the bridge knew from whole reads: that an item belongs to
a context menu, which closes when the person answers a question (authorizer.MENU_CLOSES; Notes' "删除", asked
twice, the note left, 12-21), and the keys the task's result check knows (task_outcome: a wrong digit refused).
That holds for the bridge's own element reads (run_plan's, the computer_use check's) and for the model's own.
"""

import asyncio
import time
from types import SimpleNamespace

from openskydive_bridge import element_check
from openskydive_bridge.authorizer import MENU_CLOSES
from openskydive_bridge.element_check import ElementCheck, Target
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.task_outcome import TaskOutcome

from .test_always_ask import authorizer_for
from .test_menu_closes_on_ask import TREE, press

ITEM = "Element 32:\nTree: full\n32 menu item 删除\nCaptured details available.\n"
CALC = 'Window 0, App: "计算器".\nTree: full\n4 text 85\n21 button 3 | 22 button 4 | 26 button 等于\n'
WRONG = 'computer.app("计算器").element(22).click()'  # digit 4, not in "× 3"


def toolkit_desktop(agent, reply: str) -> ToolkitDesktop:
    class Connection:
        async def call(self, name, inputs):
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=reply)])

    connection = SimpleNamespace(connection=Connection(), call=None)
    return agent._toolkit_desktop(connection) if hasattr(agent, "_toolkit_desktop") else \
        ToolkitDesktop(connection, agent._gated, saw=agent._saw, look=agent._looked)


async def test_the_bridge_s_element_read_keeps_a_menu_item_s_mark():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    authorizer.saw_element(ITEM)
    assert await authorizer("Delete the note", press(32)) == MENU_CLOSES and questions == []


async def test_the_computer_use_check_keeps_a_menu_item_s_mark():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)

    async def look(code):
        assert await authorizer.may_look(code) is None
        return Reply(True, ITEM)

    check = ElementCheck(look, authorizer.labels_of, saw_element=authorizer.saw_element, saw=authorizer.saw,
                         given_back=lambda: authorizer.before_dispatch(cancelled=True))
    note, seen = await check.before([Target("Notes", 32)])
    assert note is None and seen
    assert await authorizer("Delete the note", press(32)) == MENU_CLOSES and questions == []


async def test_run_plan_s_element_look_is_known_by_its_code_not_its_reply():
    # A reply with a line before "Element N:" (Linux writes an OUTCOME paragraph) or another line ending.
    for reply in ("OUTCOME: read.\n" + ITEM, ITEM.replace("\n", "\r\n"), ITEM.replace("32:", "32: ")):
        authorizer, _, questions = authorizer_for(confirm=True)
        authorizer.saw(TREE)
        agent = JiuwenAgent({})
        agent._authorize = authorizer
        assert (await toolkit_desktop(agent, reply).look('computer.app("Notes").element(32).read()')).ok
        assert await authorizer("Delete the note", press(32)) == MENU_CLOSES, repr(reply)


async def test_the_model_s_own_element_read_keeps_the_menu_and_the_result_checks():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    authorizer.saw({"content": [{"type": "text", "text": "OUTCOME: read.\n" + ITEM}]})  # as a tool_result
    assert await authorizer("Delete the note", press(32)) == MENU_CLOSES

    check = TaskOutcome("用计算器把当前显示的数字乘以 3", "计算器")
    check.saw(CALC)
    assert "inconsistent" in check.refusal(WRONG, "")
    for reply in ("Element 26:\nTree: full\n26 button 等于\n", "OUTCOME: read.\nElement 26: \r\nTree: full\r\n26 button 等于\r\n"):
        check.saw(reply)
        assert "inconsistent" in (check.refusal(WRONG, "") or ""), repr(reply)


# ---- the computer_use check's log and time limit --------------------------------------------------------------

async def test_a_call_on_an_element_by_number_that_is_not_checked_is_logged_by_its_shape_only():
    from openskydive_bridge.real_agent import screen

    marks = []
    check = ElementCheck(lambda code: None, lambda n: ["button Next"], saw_element=lambda r: None, saw=lambda r: None,
                         given_back=lambda: None, mark=lambda event, **fields: marks.append((event, fields)))

    async def allow(title, code, **options):
        return None

    for code in ("app.element(5).click()", 'computer.app("Notes").element(n).click()',
                 'computer.app("Notes").element(5, window=w).click()'):
        marks.clear()
        call = await screen({"title": "Click Send", "code": code}, allow, element_check=check)
        assert not isinstance(call, str)
        assert [event for event, _ in marks] == ["call_target"], (code, marks)
        fields = marks[0][1]
        assert fields["checked"] is False and fields["reason"] and fields["elements"] >= 1
        assert "Send" not in repr(fields) and "Notes" not in repr(fields)  # the shape only, no text


async def test_the_check_s_reads_have_one_time_limit(monkeypatch):
    monkeypatch.setattr(element_check, "READ_BUDGET", 0.1, raising=False)

    async def slow(code):
        await asyncio.sleep(1.0)
        return Reply(True, "Element 5:\nTree: full\n5 button Send\n")

    check = ElementCheck(slow, lambda n: ["button Send"], saw_element=lambda r: None, saw=lambda r: None,
                         given_back=lambda: None)
    started = time.monotonic()
    note, _ = await check.before([Target("Notes", 5), Target("Notes", 6)])
    assert time.monotonic() - started < 0.5
    assert note is not None and "could not be read" in note
