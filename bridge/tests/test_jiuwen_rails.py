"""The jiuwen agent's hint rail: computer-use's hints after each call, history compacted only between turns."""

from types import SimpleNamespace

import pytest

pytest.importorskip("computer_use_agent")

from computer_use_agent.rails import ComputerUseRail  # noqa: E402
from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall, ToolMessage, UserMessage  # noqa: E402

from openskydive_bridge.jiuwen_rails import HintRail  # noqa: E402
from openskydive_bridge.plan_runner import APP_NOW  # noqa: E402

LONG = "x" * 60_000  # three of these pass computer-use's 150k-character budget for tool replies


class Context:
    def __init__(self, messages):
        self.messages = list(messages)
        self.writes = 0

    def get_messages(self):
        return list(self.messages)

    def set_messages(self, messages):
        self.messages = list(messages)
        self.writes += 1


def _history():
    messages = [UserMessage(content="task")]
    for i in range(4):
        messages.append(AssistantMessage(content="", tool_calls=[]))
        messages.append(ToolMessage(content=LONG, tool_call_id=f"t{i}"))
    return messages


def _ctx(context):
    return SimpleNamespace(context=context, inputs=None, extra={})


async def unheard():
    pass


async def test_computer_uses_own_rail_would_rewrite_this_history_mid_turn():
    """The counterfactual: the rail the default agent cannot remove rewrites earlier replies."""
    context = Context(_history())
    await ComputerUseRail(toolkit=SimpleNamespace(check_desktop=None)).before_model_call(_ctx(context))
    assert context.writes == 1
    assert context.messages[1:] != _history()[1:]


async def test_inside_a_turn_the_history_is_never_rewritten():
    rail = HintRail(SimpleNamespace(), unheard)
    rail._turn_begins = False  # a model call after the turn's first
    context = Context(_history())
    for _ in range(3):
        await rail.before_model_call(_ctx(context))
    assert context.writes == 0
    assert [m.content for m in context.messages] == [m.content for m in _history()]


async def test_a_turn_compacts_once_before_its_first_model_call():
    async def no_check():
        return None

    rail = HintRail(SimpleNamespace(check_desktop=no_check), unheard)
    await rail.before_invoke(_ctx(None))
    context = Context(_history())
    await rail.before_model_call(_ctx(context))
    await rail.before_model_call(_ctx(context))
    assert context.writes == 1 and rail.compacted_turns == 1
    assert context.messages[-1].content == LONG  # the newest reply stays whole


async def test_a_turn_with_nothing_to_compact_leaves_the_history_alone():
    async def no_check():
        return None

    rail = HintRail(SimpleNamespace(check_desktop=no_check), unheard)
    await rail.before_invoke(_ctx(None))
    context = Context([UserMessage(content="task"), ToolMessage(content="short", tool_call_id="t")])
    await rail.before_model_call(_ctx(context))
    assert context.writes == 0 and rail.compacted_turns == 0


async def test_screenshots_the_history_no_longer_holds_are_forgotten_between_turns():
    """(review 1, item 13) computer-use's rail keeps each screenshot it saw until its own compaction drops
    it; that compaction runs here once a turn, as the others do."""
    async def no_check():
        return None

    rail = HintRail(SimpleNamespace(check_desktop=no_check), unheard)
    rail._hints._image_scopes["Image loaded from window: gone"] = ("scope", "data:image/png;base64,AAAA")
    await rail.before_invoke(_ctx(None))
    await rail.before_model_call(_ctx(Context([UserMessage(content="task")])))
    assert rail._hints._image_scopes == {}


def _refused(context, error):
    asked = []
    return SimpleNamespace(context=context, exception=error, request_retry=lambda: asked.append(True)), asked


def _pictures(context):
    return [block["type"] for m in context.messages if m.role == "user" and isinstance(m.content, list) for block in m.content]


async def test_a_model_that_finds_the_conversation_too_long_is_asked_again_with_fewer_pictures_each_time():
    url = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    messages = [UserMessage(content="task")]
    for i in range(6):  # fewer than a turn's first call would drop
        messages += [AssistantMessage(content="", tool_calls=[]), ToolMessage(content="read", tool_call_id=f"t{i}"),
                     UserMessage(content=[url])]
    context = Context(messages)
    rail = HintRail(SimpleNamespace(), unheard)
    kept = []
    for _ in range(4):
        ctx, asked = _refused(context, RuntimeError("prompt is too long: 210000 tokens > 200000 maximum"))
        await rail.on_model_exception(ctx)
        kept.append((_pictures(context).count("image_url"), bool(asked)))
    assert kept == [(5, True), (3, True), (1, True), (1, False)]
    assert _pictures(context)[-1] == "image_url"  # the newest one


async def test_the_driver_is_told_when_window_text_is_cut_and_only_then():
    """A later read may say only what changed since a text that the model no longer has."""
    told = []

    async def shortened():
        told.append(1)

    async def no_check():
        return None

    rail = HintRail(SimpleNamespace(check_desktop=no_check), shortened)
    for history, expected in ((_history()[:3], 0), (_history(), 1)):
        await rail.before_invoke(_ctx(Context([])))
        await rail.before_model_call(_ctx(Context(history)))
        assert len(told) == expected
    ctx, asked = _refused(Context(_history()), RuntimeError("prompt is too long"))
    await rail.on_model_exception(ctx)
    assert asked and len(told) == 2


async def test_a_plan_report_keeps_what_each_step_did_and_loses_only_its_old_tree():
    steps = "\n".join(f"{n}. Press key {n}: ran, its check held" for n in range(1, 41))  # past the 800 characters kept
    report = ToolMessage(content=f"{steps}\nAll steps ran.\n\n{APP_NOW}\n\nWindow 0: \"Notes\"\nTree: full\n{LONG}",
                         tool_call_id="plan")
    rail = HintRail(SimpleNamespace(), unheard)
    asked = ToolCall(id="plan", type="function", name="run_plan", arguments="{}")
    context = Context([UserMessage(content="task"), AssistantMessage(content="", tool_calls=[asked]), report, *_history()[1:]])
    while True:
        ctx, asked = _refused(context, RuntimeError("prompt is too long"))
        await rail.on_model_exception(ctx)
        if not asked:
            break
    kept = context.messages[2].content
    assert steps in kept and "All steps ran." in kept and len(kept) < len(steps) + 1_200


async def test_an_error_that_a_shorter_conversation_does_not_help_leaves_it_alone():
    context = Context(_history())
    ctx, asked = _refused(context, RuntimeError("Error code: 429 - rate limit: too many tokens this minute"))
    await HintRail(SimpleNamespace(), unheard).on_model_exception(ctx)
    assert context.writes == 0 and not asked


async def test_a_full_context_with_no_history_to_shorten_is_left_to_fail():
    ctx, asked = _refused(None, RuntimeError("prompt is too long"))
    await HintRail(SimpleNamespace(), unheard).on_model_exception(ctx)
    assert not asked


async def test_the_picture_rail_keeps_the_newest_picture_and_changes_nothing():
    import base64
    import io

    from PIL import Image

    from openskydive_bridge.jiuwen_rails import PictureRail
    from openskydive_bridge.voice_screen import LatestPicture

    out = io.BytesIO()
    Image.new("RGB", (800, 600), (0, 0, 255)).save(out, "PNG")
    url = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    messages = [UserMessage(content="task"),
                ToolMessage(content=[{"type": "text", "text": "window"}, {"type": "image_url", "image_url": {"url": url}}],
                            tool_call_id="t0")]
    context = Context(messages)
    latest = LatestPicture()
    rail = PictureRail(latest)
    await rail.before_invoke(_ctx(context))
    await rail.before_model_call(_ctx(context))
    assert context.writes == 0
    assert Image.open(io.BytesIO(latest.take())).size == (480, 360)
    await rail.after_invoke(_ctx(context))
    assert latest.take() is None


async def test_a_plan_s_result_passes_the_hints_without_an_error():
    rail = HintRail(SimpleNamespace(), unheard)

    async def nothing(ctx):
        pass

    rail._hints = SimpleNamespace(after_tool_call=nothing)
    await rail.after_tool_call(SimpleNamespace(inputs=SimpleNamespace(
        tool_name="run_plan", tool_msg=ToolMessage(content="1. Press 7 -> ok", tool_call_id="p"))))


async def test_a_keypad_on_one_line_is_still_a_tree_to_later_compactions():
    """computer-use finds a reply's trees by where they begin and end, and only while the reply is the one it saw."""
    from computer_use_agent.history import _digest, _observation_history

    tree = ("Window 0, App: \"pad\"; computer.app('application:1a').read(window=0).\nTree: full\n0 window Pad\n\t"
            + " | ".join(f"{i} button {i - 1}" for i in range(1, 11)))
    text = "receipt\n\n" + tree
    message = ToolMessage(content=text, tool_call_id="t")
    message.metadata["computer_use_observations"] = {
        "digest": _digest(text), "observations": [(9, len(text), _digest(tree))]}
    rail = HintRail(SimpleNamespace(), unheard)

    async def seen(ctx):
        return None

    rail._hints = SimpleNamespace(after_tool_call=seen)
    await rail.after_tool_call(SimpleNamespace(inputs=SimpleNamespace(
        tool_msg=message, tool_name="computer_use", tool_args={"code": "app.read()"})))
    (start, end, digest), = _observation_history(message)["observations"]
    assert message.content[:start] == "receipt\n\n" and end == len(message.content)
    assert "on-screen keys" in message.content[start:end] and digest == _digest(message.content[start:end])


async def test_the_keys_with_their_numbers_are_not_dropped_for_a_later_line_without_them():
    from computer_use_agent.history import _digest, compact_observations

    tree = ("Window 0, App: \"pad\"; computer.app('application:1a').read(window=0).\nTree: full\n0 window Pad\n\t"
            + " | ".join(f"{i} button {i - 1}" for i in range(1, 11)))
    rail = HintRail(SimpleNamespace(), unheard)

    async def seen(ctx):
        return None

    rail._hints = SimpleNamespace(after_tool_call=seen)
    messages = []
    for code in ("app.read()", "app.read()", 'app.type_text("1", window=0)'):
        messages.append(ToolMessage(content=tree, tool_call_id="t", metadata={
            "computer_use_observations": {"digest": _digest(tree), "observations": [(0, len(tree), _digest(tree))]}}))
        await rail.after_tool_call(SimpleNamespace(inputs=SimpleNamespace(
            tool_msg=messages[-1], tool_name="computer_use", tool_args={"code": code})))
    assert ["9 button 8" in m.content for m in messages] == [False, True, False]
    compact_observations(messages)
    assert "9 button 8" in messages[1].content


async def test_a_keypad_in_the_first_look_is_one_line_and_the_model_s_next_read_lists_its_keys():
    """12-25: the calculator the bridge had read was given as 28 numbered buttons, and the model pressed them one by
    one; in a read of its own they are one line that says they can be typed (screen_keys.py)."""
    from openskydive_bridge.first_look import exchange, look_code
    from openskydive_bridge.jiuwen_rails import FirstLookRail
    from openskydive_bridge.screen_keys import ScreenKeys

    from .test_screen_keys import CALC, READ, SHORT

    given = []
    context = SimpleNamespace(get_messages=lambda: [], set_messages=given.extend)
    keys = ScreenKeys()
    await FirstLookRail(lambda: exchange(look_code("win32calc"), "Read win32calc", CALC), keys).before_model_call(
        SimpleNamespace(context=context))
    assert given[-1].content == SHORT
    assert keys.show([CALC], *READ) == [CALC]


@pytest.mark.parametrize("closed", [True, False], ids=["opened", "running"])
async def test_the_model_s_first_view_of_a_keypad_says_to_type_on_it(closed):
    """Through the agent's own rails: an opened Calculator given as thirty numbered buttons was pressed key by key, so
    the time won by opening it first was lost again (12-25, Windows)."""
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.open_first import Hints

    from .test_open_first import RUNNING, Toolkit, act, agent_with, authorizing
    from .test_screen_keys import CALC, READ, SHORT

    listed = "'win32calc' 0 window(s), also 'Calculator'"
    toolkit = Toolkit(read=CALC, running=RUNNING if closed else listed.replace(" 0 ", " 1 "), closed=listed if closed else "")
    words, sent, given, rails = "Open Calculator and work out 12*7", [], [], {}
    hints = Hints()
    hints.remember(words, "Calculator", False)
    agent = agent_with(toolkit, sent, hints=hints, kind=JiuwenAgent)

    class Agent:
        async def invoke(self, inputs):
            context = SimpleNamespace(get_messages=lambda: [], set_messages=given.extend)
            rails.update({type(rail).__name__: rail for rail in agent._rails(toolkit)})
            await rails["FirstLookRail"].before_model_call(SimpleNamespace(context=context))
            return {"output": "done"}

    agent._agent = Agent()
    await agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words))
    seen = given[-1].content
    assert seen.startswith(SHORT) and "button 7" not in seen
    assert 'typed all at once with app.type_text("...", window=0) as the characters of a keyboard' in seen
    assert "such as + - * / =" in seen
    assert rails["HintRail"].screen_keys.show([CALC], *READ) == [CALC]  # "read again to click one" holds


@pytest.mark.parametrize("live", [False, True])
async def test_a_read_keypad_is_one_line_for_every_agent_but_the_live_model(live):
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .test_open_first import RUNNING, Toolkit, agent_with
    from .test_screen_keys import CALC, SHORT

    async def seen(ctx):
        return None

    toolkit = Toolkit(read=CALC, running=RUNNING, closed="")
    agent = agent_with(toolkit, [], kind=JiuwenAgent)
    agent._brain = object() if live else None
    rail = next(rail for rail in agent._rails(toolkit) if isinstance(rail, HintRail))
    rail._hints = SimpleNamespace(after_tool_call=seen)
    message = ToolMessage(content=CALC, tool_call_id="t")
    await rail.after_tool_call(SimpleNamespace(inputs=SimpleNamespace(
        tool_msg=message, tool_name="computer_use", tool_args={"code": "print(app.read())"})))
    assert message.content == (CALC if live else SHORT)
