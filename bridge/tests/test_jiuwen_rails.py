"""The jiuwen agent's hint rail: computer-use's hints after each call, history compacted only between turns."""

from types import SimpleNamespace

import pytest

pytest.importorskip("computer_use_agent")

from computer_use_agent.rails import ComputerUseRail  # noqa: E402
from openjiuwen.core.foundation.llm import AssistantMessage, ToolMessage, UserMessage  # noqa: E402

from openskydive_bridge.jiuwen_rails import HintRail  # noqa: E402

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


async def test_computer_uses_own_rail_would_rewrite_this_history_mid_turn():
    """The counterfactual: the rail the default agent cannot remove rewrites earlier replies."""
    context = Context(_history())
    await ComputerUseRail(toolkit=SimpleNamespace(check_desktop=None)).before_model_call(_ctx(context))
    assert context.writes == 1
    assert context.messages[1:] != _history()[1:]


async def test_inside_a_turn_the_history_is_never_rewritten():
    rail = HintRail(toolkit=SimpleNamespace())
    rail._turn_begins = False  # a model call after the turn's first
    context = Context(_history())
    for _ in range(3):
        await rail.before_model_call(_ctx(context))
    assert context.writes == 0
    assert [m.content for m in context.messages] == [m.content for m in _history()]


async def test_a_turn_compacts_once_before_its_first_model_call():
    async def no_check():
        return None

    rail = HintRail(toolkit=SimpleNamespace(check_desktop=no_check))
    await rail.before_invoke(_ctx(None))
    context = Context(_history())
    await rail.before_model_call(_ctx(context))
    await rail.before_model_call(_ctx(context))
    assert context.writes == 1 and rail.compacted_turns == 1
    assert context.messages[-1].content == LONG  # the newest reply stays whole


async def test_a_turn_with_nothing_to_compact_leaves_the_history_alone():
    async def no_check():
        return None

    rail = HintRail(toolkit=SimpleNamespace(check_desktop=no_check))
    await rail.before_invoke(_ctx(None))
    context = Context([UserMessage(content="task"), ToolMessage(content="short", tool_call_id="t")])
    await rail.before_model_call(_ctx(context))
    assert context.writes == 0 and rail.compacted_turns == 0


async def test_screenshots_the_history_no_longer_holds_are_forgotten_between_turns():
    """(review 1, item 13) computer-use's rail keeps each screenshot it saw until its own compaction drops
    it; that compaction runs here once a turn, as the others do."""
    async def no_check():
        return None

    rail = HintRail(toolkit=SimpleNamespace(check_desktop=no_check))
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
    rail = HintRail(toolkit=SimpleNamespace())
    kept = []
    for _ in range(4):
        ctx, asked = _refused(context, RuntimeError("prompt is too long: 210000 tokens > 200000 maximum"))
        await rail.on_model_exception(ctx)
        kept.append((_pictures(context).count("image_url"), bool(asked)))
    assert kept == [(5, True), (3, True), (1, True), (1, False)]
    assert _pictures(context)[-1] == "image_url"  # the newest one


async def test_a_plan_report_keeps_what_each_step_did_and_loses_only_its_old_tree():
    from openjiuwen.core.single_agent.rail.base import ToolCallInputs

    from openskydive_bridge.plan_runner import APP_NOW

    steps = "\n".join(f"{n}. Press key {n}: ran, its check held" for n in range(1, 41))  # past the 800 characters kept
    report = ToolMessage(content=f"{steps}\nAll steps ran.\n\n{APP_NOW}\n\nWindow 0: \"Notes\"\nTree: full\n{LONG}",
                         tool_call_id="plan")
    rail = HintRail(toolkit=SimpleNamespace())
    await rail.after_tool_call(SimpleNamespace(inputs=ToolCallInputs(tool_name="run_plan", tool_msg=report), extra={}))
    context = Context([UserMessage(content="task"), AssistantMessage(content="", tool_calls=[]), report, *_history()[1:]])
    while True:
        ctx, asked = _refused(context, RuntimeError("prompt is too long"))
        await rail.on_model_exception(ctx)
        if not asked:
            break
    kept = context.messages[2].content
    assert steps in kept and "All steps ran." in kept and len(kept) < len(steps) + 1_200


async def test_a_refused_model_call_is_not_taken_for_an_answer_given_while_the_person_speaks():
    from openskydive_bridge.early_speech import SpokenSoFar
    from openskydive_bridge.jiuwen_rails import EarlyRail

    done = []
    ctx = SimpleNamespace(exception=RuntimeError("prompt is too long"), inputs=SimpleNamespace(response=None),
                          push_steering=done.append, request_model_continue=lambda: done.append("again"))
    speech = SpokenSoFar("open")
    speech.hear("open the notes and read")
    await EarlyRail(lambda: speech).after_model_call(ctx)
    assert done == []


async def test_an_error_that_a_shorter_conversation_does_not_help_leaves_it_alone():
    context = Context(_history())
    ctx, asked = _refused(context, RuntimeError("Error code: 429 - rate limit: too many tokens this minute"))
    await HintRail(toolkit=SimpleNamespace()).on_model_exception(ctx)
    assert context.writes == 0 and not asked


async def test_a_full_context_with_no_history_to_shorten_is_left_to_fail():
    ctx, asked = _refused(None, RuntimeError("prompt is too long"))
    await HintRail(toolkit=SimpleNamespace()).on_model_exception(ctx)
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
