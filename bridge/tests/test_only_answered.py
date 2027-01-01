"""A task that took no step and got only a reply from its model says so: it is not shown as done."""

import pytest

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_jiuwen_agent import _agent, needs_computer_use  # noqa: F401 - the last is a fixture
from .test_session import Overlay, Scripted


def replies(*, asked=True, step=False):
    async def run(on_event, authorize):
        if asked:
            on_event("model_asked", {})
        if step:
            on_event("tool_call", {"name": "computer_use", "arguments": {"title": "Open the folder", "code": "app.read()"}})
        return "Which report?"

    return run


@pytest.mark.parametrize("run, mode, end", [
    (replies(), "act", {"steps": 0, "result": "answered"}),
    (replies(step=True), "act", {"steps": 1}),
    (replies(asked=False), "act", {"steps": 0}),  # openSkydive did it by itself
    (replies(), "dry", {"steps": 0}),
])
async def test_the_overlay_is_told_that_a_task_only_answered(run, mode, end):
    overlay = Overlay(Scripted(run))
    await overlay.start(mode=mode)
    await overlay.until("done")
    (done,) = overlay.of("done")
    assert done.fields == {"task": "t1", "summary": "Which report?", **end}


@pytest.mark.parametrize("scripted, steps", [
    ([text_reply("Which report?")], 0),
    ([tool_reply(("computer_use", {"title": "Look", "code": "app = computer.app('Calculator'); app.read()"})), text_reply("It shows 7.")], 1),
])
async def test_the_agent_says_once_that_its_model_is_asked(needs_computer_use, scripted, steps):  # noqa: F811
    model, connection, heard = ScriptedModel(scripted), Connection(lambda name, inputs: "Tree: full\n\t1 button 7"), []
    agent = _agent(model, connection)

    async def allow(title, code):
        return None

    try:
        await agent.run("What does Calculator show?", "c1", lambda kind, data: heard.append(kind), allow)
    finally:
        await agent.close()
        model.close()
    assert heard.count("model_asked") == 1 and heard.count("tool_call") == steps
