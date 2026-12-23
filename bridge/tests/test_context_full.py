"""A task whose conversation outgrows the model's window goes on with a shorter one."""

import pytest

from openskydive_bridge.failure import reason_for

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_jiuwen_agent import CalculatorDriver, _agent, _allow, _press

pytest.importorskip("computer_use_agent")
pytest.importorskip("mcp")

READS = 6
CHARS = 40_000  # one read of a window


def _tree(n: int) -> str:
    return f'Window 0: "Notes {n}"\nTree: full\n' + f"\t{n} text line of read {n}\n".ljust(CHARS, str(n))


def _calls(n: int) -> list[tuple[str, dict]]:
    return [("computer_use", {"title": f"Look {n}", "code": "computer.app('Notes').read()"})]


def _look(n: int) -> dict:
    return tool_reply(*_calls(n))


async def _run(window: int | None):
    model = ScriptedModel([*(_look(n) for n in range(READS)), text_reply("All read.")], window=window)
    trees = iter(range(READS))
    connection = Connection(lambda name, inputs: _tree(next(trees)) if "Look" in inputs["title"] else "ok")
    agent = _agent(model, connection)
    try:
        return model, connection, await agent.run("Read the notes", "c1", lambda kind, data: None, _allow)
    finally:
        await agent.close()
        model.close()


def _tool_texts(request: dict) -> list[str]:
    return [str(m["content"]) for m in request["messages"] if m["role"] == "tool"]


# The system prompt and the tools take about 57,000 bytes of each request; six whole reads take 240,000 more.
@pytest.mark.parametrize("window", [230_000, 160_000, 110_000])
async def test_a_task_goes_on_when_the_model_says_the_conversation_is_too_long(window):
    model, connection, answer = await _run(window)
    assert answer == "All read."
    looks = [inputs["title"] for _, inputs in connection.calls if "Look" in inputs["title"]]
    assert looks == [f"Look {n}" for n in range(READS)]  # no desktop action ran twice
    last = _tool_texts(model.requests[-1])
    assert len(last) == READS and _tree(READS - 1) in last[-1]  # the newest read is whole
    assert "dropped from the model's history" in last[0]
    assert any("Read the notes" in str(m["content"]) for m in model.requests[-1]["messages"] if m["role"] == "user")


async def test_a_conversation_that_fits_is_never_shortened():
    model, _, answer = await _run(None)
    assert answer == "All read." and len(model.requests) == READS + 1
    assert [_tree(n) in text for n, text in enumerate(_tool_texts(model.requests[-1]))] == [True] * READS


async def test_a_request_with_nothing_left_to_cut_fails_with_what_to_do():
    model = ScriptedModel([], window=1_000)
    agent = _agent(model, Connection())
    try:
        with pytest.raises(Exception) as failed:
            await agent.run("Read the notes", "c1", lambda kind, data: None, _allow)
        assert reason_for(failed.value).startswith("The task's conversation grew longer than the model can read")
        assert len(model.requests) == 1
    finally:
        await agent.close()
        model.close()


async def test_every_result_of_the_last_reply_reaches_the_model_whole():
    """One reply made four reads: the model has seen none of them when its next call is refused."""
    looks = [_look(0), _look(1), tool_reply(*(call for n in (2, 3, 4, 5) for call in _calls(n)))]
    model = ScriptedModel([*looks, text_reply("All read.")], window=230_000)
    trees = iter(range(6))
    agent = _agent(model, Connection(lambda name, inputs: _tree(next(trees)) if "Look" in inputs["title"] else "ok"))
    try:
        assert await agent.run("Read the notes", "c1", lambda kind, data: None, _allow) == "All read."
        texts = _tool_texts(model.requests[-1])
        assert [_tree(n) in text for n, text in enumerate(texts)] == [False, False, True, True, True, True]
    finally:
        await agent.close()
        model.close()


async def test_results_the_model_has_not_read_are_cut_when_nothing_else_is_left():
    """One reply made four reads that do not fit together: the task goes on with the newest of them."""
    model = ScriptedModel([tool_reply(*(call for n in range(4) for call in _calls(n))), text_reply("All read.")], window=120_000)
    trees = iter(range(4))
    agent = _agent(model, Connection(lambda name, inputs: _tree(next(trees)) if "Look" in inputs["title"] else "ok"))
    try:
        assert await agent.run("Read the notes", "c1", lambda kind, data: None, _allow) == "All read."
        assert [_tree(n) in text for n, text in enumerate(_tool_texts(model.requests[-1]))] == [False, False, False, True]
    finally:
        await agent.close()
        model.close()


async def _after_a_plan(window: int | None) -> tuple[str, str, list[int]]:
    """The report of a plan as the model first got it and as it stands in the task's last request, and the size in
    bytes of each request."""
    model = ScriptedModel([
        tool_reply(("run_plan", {"app": "Calculator", "steps": [_press(9, "7"), _press(10, "8")]})),
        *(_look(n) for n in range(2)), text_reply("Done.")], window=window)
    calculator, trees = CalculatorDriver(), iter(range(2))

    def driver(name: str, inputs: dict) -> str:
        if "Look" in inputs.get("title", ""):
            return _tree(next(trees))
        said = calculator(name, inputs)
        return f"{said}\n\t99 text {'z' * 9_000}" if "Tree: full" in said else said

    agent = _agent(model, Connection(driver))
    try:
        assert await agent.run("Press 78, then read", "c1", lambda kind, data: None, _allow) == "Done."
        return _tool_texts(model.requests[1])[0], _tool_texts(model.requests[-1])[0], model.sizes
    finally:
        await agent.close()
        model.close()


async def test_a_full_conversation_keeps_a_plan_s_steps_and_drops_its_old_tree():
    # The size of the prompt and the tools depends on the driver's commit, and Linux is pinned to another one than macOS
    # and Windows: a fixed window can have room for the plan's tree on one of them. This one ends just before the request
    # that has the plan's report and the first read.
    _, _, sizes = await _after_a_plan(None)
    first, last, _ = await _after_a_plan(sizes[2] - 1)
    steps, _, tree = first.partition("The app now:")
    assert "Press 7" in steps and "zzz" in tree
    assert last.startswith(steps) and "zzz" not in last


async def test_a_plan_report_in_a_conversation_that_fits_stays_as_it_was():
    first, last, _ = await _after_a_plan(None)
    assert last == first
