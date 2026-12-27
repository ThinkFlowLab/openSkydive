from types import SimpleNamespace

import pytest

pytest.importorskip("computer_use_agent")

from computer_use_agent.history import remember_observations  # noqa: E402
from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall, ToolMessage, UserMessage  # noqa: E402

from openskydive_bridge import id_ledger, long_history, open_first, restart  # noqa: E402
from openskydive_bridge.code_loop import SHOWN  # noqa: E402
from openskydive_bridge.earlier_tasks import LEFT_OUT, leave_out  # noqa: E402
from openskydive_bridge.first_look import exchange, look_code  # noqa: E402
from openskydive_bridge.jiuwen_agent import JiuwenAgent  # noqa: E402
from openskydive_bridge.jiuwen_rails import HintRail  # noqa: E402
from openskydive_bridge.plan_runner import APP_NOW, TREE_CUT  # noqa: E402

from .jiuwen_stand_ins import CONTEXT_FULL, Connection, ScriptedModel, text_reply, tool_reply  # noqa: E402
from .test_jiuwen_rails import Context, unheard  # noqa: E402

FACTS = "\n".join(f"fact {n}: {n * 7919}" for n in range(200))
RECEIPT = "Action [dispatched]: #1 Window 0 / Element 1 / click."
QUIT = "ComputerUseError: target process exited or changed"
UNREAD = "ComputerUseError: this App has no delivered input context\nEffect: none"
PICTURE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


def tree(app, kind="full", size=20_000, window=0):
    header = f'App: "{app}".' if window is None else f'Window {window}: "Doc", App: "{app}"; computer.app("{app}").read(window={window}).'
    return f"{header}\nTree: {kind}\n0 window Doc\n" + "\t1 button\n" * (size // 10)


def shown(app, window, kind="full", why="parent=0, not expanded"):
    others = [f'Window {n}: "Doc {n}" ({why}); window={n}' for n in (1, 2) if n != window]
    return "\n".join([f'App: "{app}".', *others, f"Tree: {kind}", f'Window {window}: "Doc" (current); window={window}']) + "\n\t1 button" * 2_000


def read(*blocks, known=True):
    call = ToolCall(id="c", type="function", name="computer_use", arguments="{}")
    reply = ToolMessage(content="\n\n".join(blocks), tool_call_id=call.id)
    if known:
        remember_observations(reply, {"content": [{"type": "text", "text": block} for block in blocks]})
    return [AssistantMessage(content="", tool_calls=[call]), reply]


def conversation(*reads):
    return [UserMessage(content="task"), *(message for pair in reads for message in pair)]


def replies(messages):
    return [m.content for m in messages if m.role == "tool"]


def was_cut(text):
    return "characters of this earlier observation were dropped" in text


def shorten(messages):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(long_history, "LEAST", 1e-9)
        return long_history.shorten(messages)


def cuts(messages):
    shorten(messages)
    return [was_cut(text) for text in replies(messages)]


def test_the_two_apps_in_use_keep_their_last_whole_tree_and_what_follows_it():
    assert cuts(conversation(read(tree("Old")), read(tree("Mail")), read(tree("Mail")), read(tree("Mail", "diff")), read(tree("Notes")),
                             read(tree("Notes", "diff")), read(tree("Mail", "unchanged")), read("clicked"))) == [True, True] + [False] * 6


def test_each_window_of_an_app_in_use_keeps_its_last_whole_tree():
    first = [read(tree("Mail", window=1)), read(tree("Mail", window=2)), read(tree("Mail", window=1)), read(tree("Mail", "diff", window=2))]
    assert cuts(conversation(*first, read("clicked"))) == [True] + [False] * 4
    assert cuts(conversation(*first, read(tree("Mail", window=None)), read(tree("Mail", "diff", window=1)), read("clicked"))) == [True] + [False] * 6


def test_a_tree_that_a_plan_gave_in_part_is_no_whole_tree():
    report = f"1. Press 7: failed\n{APP_NOW}\n\n{tree('Mail', size=8_000)}\n{TREE_CUT}app.read())"
    messages = conversation(read(tree("Old")), read(tree("Mail")), read(report, known=False), read(tree("Notes")), read("clicked"))
    assert cuts(messages) == [True, False, False, False, False]


@pytest.mark.parametrize("kind", ["full (window menu only)", "partial (stopped)", "not requested"])
def test_a_read_of_less_than_the_window_is_no_whole_tree(kind):
    messages = conversation(read(tree("Mail")), read(tree("Mail", kind)), read(tree("Notes")), read("clicked"))
    assert cuts(messages) == [False] * 4


def test_what_was_cut_stays_as_it_is_the_next_time():
    messages = conversation(read(tree("Old"), RECEIPT), read(RECEIPT, tree("Old", "partial"), known=False), read(tree("Mail")), read(tree("Notes")),
                            read("clicked"))
    assert cuts(messages) == [True, True, False, False, False]
    left = replies(messages)
    assert not shorten(messages) and replies(messages) == left


@pytest.mark.parametrize("why", ["parent=0, not expanded", "outside read scope"])
def test_windows_of_one_app_are_told_apart_when_only_the_app_is_in_the_first_line(why):
    assert cuts(conversation(read(tree("Old")), read(shown("Mail", 1)), read(shown("Mail", 1)), read(shown("Mail", 2, why=why)),
                             read(shown("Mail", 1, "diff")), read(tree("Notes")), read("clicked"))) == [True, True] + [False] * 5


def test_the_last_apps_of_a_reply_are_the_ones_used_last():
    assert cuts(conversation(read(tree("Mail")), read(tree("Old")), read(tree("Old", "diff"), tree("Mail", "diff")), read(tree("Notes")),
                             read("clicked"))) == [False, True, False, False, False]


def test_a_reply_may_show_more_than_one_app():
    assert cuts(conversation(read(tree("Notes")), read(tree("Mail")), read(tree("Mail"), tree("Notes")), read(tree("Notes", "diff")),
                             read(tree("Mail", "diff")), read("clicked"))) == [True, True] + [False] * 4


def test_a_window_without_a_title_is_cut_too():
    bare = [read(tree(app).replace(': "Doc", App', ", App")) for app in ("Old", "Mail", "Notes")]
    assert cuts(conversation(*bare, read("clicked"))) == [True, False, False, False]


def test_a_short_old_read_stays():
    assert cuts(conversation(read(tree("Old", size=600)), read(tree("Older", size=2_000)), read(tree("Mail")), read(tree("Notes")),
                             read("clicked"))) == [False, True, False, False, False]


def test_a_conversation_is_shortened_again_with_what_is_in_use_then():
    messages = conversation(read(tree("Mail")), read(tree("Notes")), read(tree("Files")), read("clicked"))
    assert cuts(messages) == [True, False, False, False]
    messages += [*read(tree("Mail", "diff")), *read(tree("Files", "diff")), *read("clicked")]
    assert cuts(messages) == [True, True, False, False, False, False, False]


def test_replies_the_model_has_not_read_stay_whole_however_many():
    messages = conversation(read(tree("Old", size=60_000)), read(tree("Mail")))
    messages += [read(tree(app))[1] for app in ("Notes", "Files", "Music", "Maps")]
    assert cuts(messages) == [True] + [False] * 5


def test_errors_printed_text_and_a_read_of_one_element_stay_whole():
    error, printed = "ComputerUseError: no such element " + "e" * 40_000, "p" * 40_000
    element = "Element 3:\nTree: full\n" + "\t1 button\n" * 4_000
    messages = conversation(read(error, tree("Old")), read(printed), read(printed, known=False), read(element), read(element, known=False),
                            read(tree("Old"), element, known=False), read(tree("Mail")), read(tree("Notes")), read("clicked"))
    messages.insert(1, ToolMessage(content=[{"type": "text", "text": tree("Old")}], tool_call_id="x"))
    blocks = messages[1].content
    shorten(messages)
    given, first, *rest = replies(messages)
    beside = rest.pop(4)
    assert was_cut(beside) and beside.endswith(element)
    assert given == blocks and first.startswith(error) and was_cut(first)
    assert rest == [printed, printed, element, element, tree("Mail"), tree("Notes"), "clicked"]


def test_a_plan_report_loses_only_its_tree():
    steps = "\n".join(f"{n}. Press key {n}: ran, its check held" for n in range(1, 41))
    messages = conversation(read(f"{steps}\n{APP_NOW}\n\n{tree('Old')}", known=False), read(tree("Mail")), read(tree("Notes")), read("clicked"))
    assert cuts(messages) == [True, False, False, False] and replies(messages)[0].startswith(f"{steps}\n{APP_NOW}\n\nWindow 0")


def test_the_last_pictures_stay():
    messages = conversation(*(read(f"shot {n}") for n in range(6)), read("shot"))
    for n in range(7, 0, -1):
        messages.insert(2 * n + 1, UserMessage(content=[PICTURE]))
    shorten(messages)
    assert [block["type"] for m in messages if isinstance(m.content, list) for block in m.content] == ["text"] * 2 + ["image_url"] * 5


@pytest.mark.parametrize("messages", [[UserMessage(content="task")], [UserMessage(content="task"), AssistantMessage(content="Done.")],
                                      conversation(read("short")), conversation(read(tree("Mail")), read(tree("Notes")))])
def test_with_nothing_to_cut_the_conversation_stays(messages):
    before = [m.content for m in messages]
    assert not shorten(messages) and [m.content for m in messages] == before


def test_a_tree_that_was_cut_is_left_out_with_the_rest_when_the_next_task_begins():
    messages = conversation(read(tree("Old"), RECEIPT), read(tree("Mail")), read(tree("Notes")), read("clicked"))
    assert cuts(messages)[0]
    messages.append(UserMessage(content="another task"))
    assert leave_out(messages, "run_plan") and replies(messages)[0] == f"{LEFT_OUT}\n\n{RECEIPT}"


async def test_a_long_reply_without_a_tree_can_still_be_cut_for_a_model_that_refuses_it():
    messages = conversation(read("begin"), read(FACTS * 60, known=False), read("clicked"), read("typed"))
    shorten(messages)
    context = Context(messages)
    await HintRail(SimpleNamespace(), unheard).on_model_exception(
        SimpleNamespace(context=context, exception=Exception(CONTEXT_FULL), request_retry=lambda: None))
    assert was_cut(replies(context.messages)[1])


def windows():
    return conversation(*(read(tree(f"App {n}", size=60_000)) for n in range(6)), read("clicked"))


def answered(tokens):
    return SimpleNamespace(inputs=SimpleNamespace(response=SimpleNamespace(usage_metadata=SimpleNamespace(input_tokens=tokens, output_tokens=1))))


def long_rail(shortens=True):
    async def shortened():
        told.append("driver")

    told = []
    rail = HintRail(SimpleNamespace(), shortened, shortens=shortens, mark=lambda event, **fields: told.append((event, fields)))
    return rail, told


async def writes_after(rail, *tokens):
    out = []
    for n in tokens:
        context = Context(windows())
        await rail.after_model_call(answered(n))
        await rail.before_model_call(SimpleNamespace(context=context))
        out.append(context.writes)
    return out


async def test_a_conversation_is_shortened_at_the_limit_and_a_reply_without_its_tokens_shortens_nothing():
    rail, told = long_rail()
    assert await writes_after(rail, 89_999, 90_000, 0, 60_000, 130_000) == [0, 1, 0, 0, 1]
    assert told == [part for n in (90_000, 130_000) for part in (("history_shortened", {"prompt_tokens": n}), "driver")]


@pytest.mark.parametrize("size, writes", [(101_000, 0), (103_000, 1)])
@pytest.mark.parametrize("tokens", [90_000, 900_000])
async def test_nothing_is_cut_until_half_of_the_conversation_goes(size, writes, tokens):
    rail, told = long_rail()
    messages = conversation(*(read(tree(app, size=size)) for app in ("Old", "Older")), *(read(tree(app, size=100_000)) for app in ("Mail", "Notes")),
                            read("clicked"))
    context, before = Context(messages), replies(messages)
    await rail.after_model_call(answered(tokens))
    await rail.before_model_call(SimpleNamespace(context=context))
    assert context.writes == writes and [was_cut(text) for text in replies(context.messages)] == [bool(writes)] * 2 + [False] * 3
    assert replies(messages) == before and bool(told) is bool(writes)


async def test_the_driver_is_not_told_when_only_pictures_go():
    rail, told = long_rail()
    messages = conversation(*(read(f"shot {n}") for n in range(30)))
    for n in range(30, 0, -1):
        messages.insert(2 * n + 1, UserMessage(content=[PICTURE]))
    context = Context(messages)
    await rail.after_model_call(answered(90_000))
    await rail.before_model_call(SimpleNamespace(context=context))
    assert context.writes == 1 and told == [("history_shortened", {"prompt_tokens": 90_000})]


async def test_a_rail_not_asked_to_shorten_changes_nothing():
    rail, told = long_rail(shortens=False)
    assert await writes_after(rail, 100_000) == [0] and not told


@pytest.mark.parametrize("env, shortens", [
    ({"OPENSKYDIVE_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k", "OPENSKYDIVE_MODEL": "claude-haiku-5-5"}, False),
    ({"OPENSKYDIVE_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "anthropic/claude-sonnet-5.5"}, True), (None, False)],
    ids=["Anthropic", "OpenRouter", "live"])
def test_only_a_model_whose_reasoning_is_not_signed_over_the_conversation_has_it_shortened(monkeypatch, env, shortens):
    from openskydive_bridge import live_brain
    from .test_live_brain import ENV, FakeWire

    given, real = [], JiuwenAgent._rails
    monkeypatch.setattr(JiuwenAgent, "_rails", lambda self, toolkit, shortens=False: given.append(shortens) or real(self, toolkit, shortens))
    monkeypatch.setattr(live_brain, "QwenWire", lambda env: FakeWire([]))
    JiuwenAgent({**(env or ENV), "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off"})._build()
    assert given == [shortens]


class Replies(Connection):
    async def call(self, name, inputs):
        from mcp.types import CallToolResult, TextContent

        if "code" not in inputs:
            return await super().call(name, inputs)
        self.calls.append((name, dict(inputs)))
        blocks = self.answer(inputs["code"])
        return CallToolResult(isError=any("ComputerUseError" in block for block in blocks),
                              content=[TextContent(type="text", text=block) for block in blocks])


async def a_long_task(tmp_path, first, first_look=None, tokens=90_000, then=("print(1)",)):
    async def allow(title, code):
        return None

    async def may_look(code):
        return None

    def answer(code):
        if "list_apps" in code:
            return ["'Old' 1 window(s)\n'Mail' 1 window(s)"]
        if "facts" in code:
            return first
        app = next((app for app in ("Old", "Mail", "Notes", "Files") if app in code), None)
        return ["clicked"] if "click" in code else [tree(app, size=200_000 if app == "Mail" else 20_000)] if app else ["ok"]

    allow.may_look = may_look
    codes = [] if first_look else ['computer.app("Old").press_key("enter")  # facts']
    codes += [f'computer.app("{app}").read(full=True)' for app in ("Mail", "Notes", "Files")]
    long_after = len(codes)
    codes += then
    model = ScriptedModel([tool_reply(("computer_use", {"title": f"Step {n}", "code": code})) for n, code in enumerate(codes)]
                          + [text_reply("Done.")])
    for n, reply in enumerate(model.replies[:-1]):
        reply["tool_calls"][0]["id"] = f"call_{n}"
    model.tokens = lambda: tokens if len(model.requests) == long_after else 1
    agent = JiuwenAgent({**model.env, "OPENSKYDIVE_RUN_LOGS": str(tmp_path)})
    looks = [first_look]
    if first_look:
        agent.took_first_look = lambda: looks.pop() if looks else None
    agent._agent = agent._build()
    agent._agent.toolkit.connection = connection = Replies(answer)
    forgotten = []

    async def forget(kinds):
        forgotten.append((kinds, len(model.requests)))
        return SimpleNamespace(isError=False)

    agent._worker.set_forget(forget)
    try:
        assert await agent.run("Look", "c1", lambda kind, data: None, allow) == "Done."
    finally:
        await agent.close()
        model.close()
    log = "".join(path.read_text(encoding="utf-8") for path in tmp_path.rglob("*.jsonl"))
    said = [[m["content"] for m in request["messages"] if m["role"] == "tool"] for request in model.requests]
    return said, forgotten, log.count('"history_shortened"'), connection


@pytest.mark.parametrize("error, note", [("ComputerUseError: no such element", ""), (QUIT, restart.RESTART_NOTE), (UNREAD, id_ledger.UNREAD_READ)],
                         ids=["no note", "restarted", "read again"])
async def test_a_reply_loses_its_trees_and_keeps_its_error_and_what_openskydive_added(error, note, tmp_path):
    said, *_ = await a_long_task(tmp_path, [FACTS, tree("Old"), RECEIPT, error])
    given, left = said[1][0], said[-1][0]
    assert [text for text in (FACTS, RECEIPT, error, note) if text not in given or text not in left] == []
    assert left.count("characters of this earlier observation were dropped") == given.count("Tree: full") and len(left) < len(given) - 18_000


@pytest.mark.parametrize("note", [open_first.OPENED_NOTE, open_first.UNFINISHED_NOTE], ids=["opened", "unfinished"])
async def test_the_first_look_keeps_whose_call_it_was(note, tmp_path):
    note = open_first.noted(note, "Old")
    said, *_ = await a_long_task(tmp_path, [], first_look=exchange(look_code("Old"), "Open Old", tree("Old").strip() + note))
    assert was_cut(said[-1][0]) and said[-1][0].endswith(note) and len(said[-1][0]) < 2_000


@pytest.mark.parametrize("tokens, shortens", [(90_000, 1), (89_999, 0)])
async def test_the_driver_forgets_what_it_showed_and_an_element_of_a_cut_tree_is_still_clicked(tokens, shortens, tmp_path):
    said, forgotten, marks, connection = await a_long_task(
        tmp_path, [tree("Old")], tokens=tokens, then=('computer.app("Old").element(1).click()',))
    assert [was_cut(text) for text in said[-1][:2]] == [bool(shortens)] * 2 and marks == shortens
    assert not any(was_cut(text) for texts in said[:4] for text in texts)
    assert [n for kinds, n in forgotten if kinds == (SHOWN,)] == [4] * shortens
    assert any("element(1).click()" in inputs["code"] for _, inputs in connection.calls)
