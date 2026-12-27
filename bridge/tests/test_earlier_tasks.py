"""A new task no longer brings along the windows that the tasks before it read (earlier_tasks.py)."""

import base64
import json

import pytest

pytest.importorskip("computer_use_agent")
pytest.importorskip("mcp")

from computer_use_agent.history import remember_observations  # noqa: E402
from computer_use_agent.outcome import MARKER  # noqa: E402
from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall, ToolMessage, UserMessage  # noqa: E402

from openskydive_bridge import earlier_tasks  # noqa: E402
from openskydive_bridge.earlier_tasks import EARLIER_NOTE, LEFT_OUT, leave_out  # noqa: E402
from openskydive_bridge.code_loop import CLEARED_SAID, NAMES_GONE, NAMES_GONE_SAID  # noqa: E402
from openskydive_bridge.id_ledger import RENUMBERED_SAID, STALE_IDS  # noqa: E402
from openskydive_bridge.open_first import UNFINISHED_NOTE, noted  # noqa: E402
from openskydive_bridge.plan_runner import APP_NOW  # noqa: E402
from openskydive_bridge.preamble import with_preamble  # noqa: E402
from openskydive_bridge.restart import with_apps  # noqa: E402

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply  # noqa: E402
from .test_jiuwen_agent import _agent, _allow  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 60).decode()


def tree(name: str, size: int = 20_000) -> str:
    """A made-up window as the driver writes one."""
    head = f'Window 0: "{name}", App: "{name}"; computer.app(\'{name}\').read(window=0).\nTree: full\n0 window {name}\n'
    return head + "".join(f"\t{n} text line {n} of {name}\n" for n in range(1, size // 30))


def read(n: int, code: str = "computer.app('Notes').read(full=True)") -> dict:
    return tool_reply(("computer_use", {"title": f"Look {n}", "code": code}))


def request(text: str) -> str:
    return with_apps(with_preamble("act", text), "'Notes' 1 window(s)\n'Mail' 2 window(s)")


class Authorize:
    """One task's own authorizer, as the session makes one for each."""

    async def __call__(self, title, code):
        return None

    async def may_look(self, code):
        return None


def said(asked: dict, role: str) -> list[str]:
    return [json.dumps(m["content"], ensure_ascii=False) for m in asked["messages"] if m["role"] == role]


async def run_tasks(replies, tasks, answer, between=lambda agent: None):
    model, connection = ScriptedModel(replies), Connection(answer)
    agent = _agent(model, connection)
    try:
        for n, words in enumerate(tasks):
            await agent.run(words, "c1", lambda kind, data: None, Authorize())
            between(agent)
        return model, connection, agent
    finally:
        await agent.close()
        model.close()


async def test_a_new_task_has_the_earlier_request_steps_and_results_and_not_the_windows():
    model, _, _ = await run_tasks(
        [read(1), text_reply("The total is 42."), read(2), text_reply("Done.")],
        [request("Add up the notes"), request("Write that down")],
        lambda name, inputs: "printed: 42\n\n" + tree("Notes"))
    last_of_first, first_of_second, last = model.requests[1], model.requests[2], model.requests[3]
    assert "line 9 of Notes" in said(last_of_first, "tool")[-1]
    [old] = said(first_of_second, "tool")
    assert "line 9 of Notes" not in old and "printed: 42" in old and LEFT_OUT in old
    users = said(first_of_second, "user")
    assert "Add up the notes" in users[0] and "window(s)" not in users[0] and len(users[0]) < 100
    assert "Use no window or element number from before this message" in users[-1] and "Write that down" in users[-1]
    calls = [c["function"]["arguments"] for m in first_of_second["messages"] for c in m.get("tool_calls") or []]
    assert any("Look 1" in c for c in calls)
    assert any("The total is 42." in text for text in said(first_of_second, "assistant"))
    assert "line 9 of Notes" in said(last, "tool")[-1]  # what this task read is whole


async def test_a_change_to_a_running_task_leaves_nothing_out():
    """One read in the turn, and one that came after its last model call and is the same task's next turn."""
    pushed = []

    def answer(name, inputs):
        if "Look 1" in inputs["title"]:
            pushed[0]("Use the second line instead")
        return tree(f"Notes {inputs['title']}")

    model, connection = ScriptedModel([read(1), read(2), text_reply("Done."), text_reply("Done again.")]), Connection(answer)
    agent = _agent(model, connection)
    pushed.append(agent.steer)
    original, late = agent._steering.take, ["And say it in one word"]
    agent._steering.take = lambda: [late.pop()] if late else original()
    try:
        await agent.run(request("Read the notes"), "c1", lambda kind, data: None, Authorize())
    finally:
        await agent.close()
        model.close()
    assert len(model.requests) == 4, [said(r, "tool")[-1][-300:] for r in model.requests[1:]]
    for asked in model.requests[1:]:
        assert all("line 9 of Notes" in text for text in said(asked, "tool"))
        assert not any("left out" in text for text in said(asked, "user"))


async def test_an_element_number_of_an_earlier_task_is_not_used():
    model, connection, _ = await run_tasks(
        [read(1), text_reply("Read."), read(2, "computer.app('Notes').element(7).click()"), text_reply("Done.")],
        ["Read the notes", "Click it"],
        lambda name, inputs: "Clicked." if "click" in inputs["code"] else tree("Notes"))
    assert not any("click" in inputs["code"] for _, inputs in connection.calls)
    assert STALE_IDS[:60] in said(model.requests[-1], "tool")[-1]


async def test_only_what_the_last_task_added_changes_when_a_new_one_begins():
    """The provider's cache holds a conversation up to its first change."""
    replies = [r for n in range(4) for r in (read(n), text_reply(f"Done {n}."))]
    model, _, _ = await run_tasks(replies, [request(f"Task {n}") for n in range(4)],
                                  lambda name, inputs: "x" * 1_400 + "\n\n" + tree("Notes") + "\n\n" + "y" * 1_400)
    firsts = [model.requests[2 * n]["messages"] for n in range(4)]
    for before, after in zip(firsts, firsts[1:]):
        assert after[:len(before) - 1] == before[:-1]


def history(*results, images=0) -> list:
    messages = [UserMessage(content=request("The old task"))]
    for n, content in enumerate(results):
        messages += [AssistantMessage(content="", tool_calls=[ToolCall(id=f"c{n}", type="function", name="computer_use", arguments="{}")]),
                     ToolMessage(content=content, tool_call_id=f"c{n}")]
        if images:
            url = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}}
            messages.append(UserMessage(content=[{"type": "text", "text": "Image loaded from tool: 1"}, url] * images))
    return [*messages, AssistantMessage(content="Finished."), UserMessage(content="The new task")]


def test_errors_and_outcomes_that_are_not_confirmed_stay():
    error = "ComputerUseError: the window did not take the text\nEffect: possible"
    messages = history(MARKER + error + "\n\n" + tree("Mail"), tree("Mail") + noted(UNFINISHED_NOTE, "Mail"))
    assert leave_out(messages, "run_plan")
    first, second = (m.content for m in messages if m.role == "tool")
    assert MARKER.strip() in first and error in first and "line 9" not in first
    assert "may still be opening" in second and "line 9" not in second


def test_window_text_that_the_code_printed_is_cut_and_the_receipts_after_it_stay():
    printed = "".join(f"  row {n} of the list\n" for n in range(600))
    messages = history(printed + "Action #1 [dispatched]\nEffect: possible")
    assert leave_out(messages, "run_plan")
    [text] = [m.content for m in messages if m.role == "tool"]
    assert len(text) < earlier_tasks.KEEP_CHARS + 200 and "row 3 of" in text and "characters left out" in text
    assert "Action #1 [dispatched]\nEffect: possible" in text


SENT = "to Bob sent, to Carol failed"


@pytest.mark.parametrize("before", ("", f"{CLEARED_SAID} {RENUMBERED_SAID}\n\n"))
@pytest.mark.parametrize("between", ("\n", "\n\n"))
@pytest.mark.parametrize("noted", (True, False))
def test_what_the_code_printed_after_a_window_stays(before, between, noted):
    """After a stop, a pause or a failure the bridge puts a note before the result, and computer-use then does not say where
    the window is in it. What was sent must not go with the window: the next task would send it again."""
    window = tree("Mail").rstrip("\n")
    messages = history(before + window + between + SENT)
    if noted:
        parts = [window, SENT] if between == "\n\n" else [window + between + SENT]
        remember_observations(messages[2], {"content": [{"type": "text", "text": part} for part in parts]})
    assert leave_out(messages, "run_plan")
    [text] = [m.content for m in messages if m.role == "tool"]
    assert SENT in text and before in text and LEFT_OUT in text and "line 9" not in text


def test_the_end_of_a_long_print_stays_as_its_beginning_does():
    printed = "".join(f"row {n} of the list\n" for n in range(600))
    messages = history("Checked the list\n" + printed + SENT, "x" * 9_000 + SENT)
    assert leave_out(messages, "run_plan")
    first, second = (m.content for m in messages if m.role == "tool")
    assert first.startswith("Checked the list\nrow 0 of") and first.endswith(SENT) and "row 300 of" not in first
    assert second.startswith("xxx") and second.endswith(SENT) and "characters left out" in second
    assert max(len(first), len(second)) < earlier_tasks.KEEP_CHARS + 100


async def test_a_new_task_is_told_one_thing_about_the_old_numbers():
    model, _, agent = await run_tasks([read(1), text_reply("Read."), text_reply("Done.")],
                                      ["Read the notes", "And now?"], lambda name, inputs: tree("Notes"))
    asked = said(model.requests[-1], "user")[-1]
    assert "Use no window or element number from before this message" in asked
    assert NAMES_GONE in asked and NAMES_GONE_SAID not in asked and "are as they were" not in asked


def test_a_plan_s_report_keeps_its_steps():
    steps = "\n".join(f"{n}. Press key {n}: ran, its check held" for n in range(1, 60))
    messages = history(f"{steps}\n\n{APP_NOW}\n\n{tree('Notes')}")
    messages[1].tool_calls[0].name = "run_plan"
    assert leave_out(messages, "run_plan")
    assert messages[2].content.rstrip() == f"{steps}\n\n{APP_NOW}\n\n{LEFT_OUT}"


def test_the_windows_are_found_where_computer_use_noted_them():
    result = ToolMessage(content="the answer: 7\n\n" + tree("Notes") + "\n\nthe end", tool_call_id="c0")
    remember_observations(result, {"content": [{"type": "text", "text": part} for part in ("the answer: 7", tree("Notes"), "the end")]})
    messages = history("x")
    messages[2] = result
    assert leave_out(messages, "run_plan")
    assert messages[2].content == f"the answer: 7\n\n{LEFT_OUT}\n\nthe end"


def test_screenshots_go_and_a_picture_the_person_gave_stays():
    given = UserMessage(content=[{"type": "text", "text": "like this"},
                                 {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}}])
    messages = [given, *history("ok", "ok", images=2)]
    assert leave_out(messages, "run_plan")
    assert messages[0] == given
    assert sum(isinstance(m.content, list) for m in messages) == 1


def test_a_first_task_is_left_as_it_is():
    messages = [UserMessage(content=request("The first task"))]
    assert not leave_out(messages, "run_plan") and messages[0].content == request("The first task")


def test_an_instruction_given_before_the_first_model_call_belongs_to_the_new_task():
    messages = [*history(tree("Notes")), UserMessage(content="[STEERING] in blue")]
    assert leave_out(messages, "run_plan")
    assert [m.content for m in messages[-2:]] == [EARLIER_NOTE + "The new task", "[STEERING] in blue"]


async def nine_tasks(whole_after_action: bool = False) -> list[tuple[int, int]]:
    """Nine tasks in a row, each a look, an action with a picture, a check and an answer, in made-up windows. The characters
    and the pictures of each model call. ``whole_after_action``: the check reads the whole window, not what changed."""
    from mcp.types import CallToolResult, ImageContent, TextContent

    class Desktop(Connection):
        async def call(self, name, inputs):
            result = await super().call(name, inputs)
            if "click" in inputs.get("code", ""):
                result = CallToolResult(isError=False, content=[
                    *result.content, ImageContent(type="image", mimeType="image/png", data=PNG)])
            return result

    def answer(name, inputs):
        code, app = inputs["code"], f"App {inputs['title'].split()[-1]}"
        if "click" in code:
            return "Action #1 [dispatched]\n\n" + tree(app, 900).replace("Tree: full", "Tree: diff")
        return tree(app, 15_000) if "full=True" in code else tree(app, 300).replace("Tree: full", "Tree: diff")

    check = "full=True" if whole_after_action else ""
    replies = [reply for n in range(9) for reply in (
        read(n, f"computer.app('App {n}').read(full=True)"), read(n, f"computer.app('App {n}').click('OK')"),
        read(n, f"computer.app('App {n}').read({check})"), text_reply(f"Task {n} is done."))]
    model, connection = ScriptedModel(replies), Desktop(answer)
    agent = _agent(model, connection)
    try:
        for n in range(9):
            await agent.run(request(f"Do task {n}"), "c1", lambda kind, data: None, Authorize())
    finally:
        await agent.close()
        model.close()
    assert len(model.requests) == 36
    counts = []
    for asked in model.requests:
        parts = [part for m in asked["messages"] for part in (m["content"] if isinstance(m["content"], list) else [m])]
        pictures = sum(part.get("type") == "image_url" for part in parts)
        words = [part.get("text") or part.get("content") or "" for part in parts if part.get("type") != "image_url"]
        calls = [c["function"]["arguments"] for m in asked["messages"] for c in m.get("tool_calls") or ()]
        counts.append((sum(map(len, [*words, *calls])), pictures))
    return counts


async def test_nine_tasks_in_a_row_do_not_add_up():
    counts = await nine_tasks()
    first, ninth = counts[:4], counts[-4:]
    for (before, _), (after, pictures) in zip(first, ninth):
        assert after - before < 12_000 and pictures <= 1  # eight earlier tasks, less than one window's text
