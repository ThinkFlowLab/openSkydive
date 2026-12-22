"""The jiuwen agent's own rails. They need openJiuwen and computer-use, so import this module only once they load."""

from computer_use_agent.history import compact_observations, compact_screenshots, trim_screenshots, trim_tool_text
from computer_use_agent.rails import ComputerUseRail
from openjiuwen.core.single_agent.rail.base import AgentRail


class HintRail(AgentRail):
    """computer-use's guidance after each ``computer_use`` call, with history compacted only between turns.

    ``ComputerUseRail`` does two things: after a call it appends hints to that call's own reply
    (a still frame, the same failure again) and remembers the trees it saw; before every model
    call it rewrites earlier replies. The first only adds to the newest message and is kept, by
    passing the framework's events on to a ``ComputerUseRail``. The second is not passed on.
    Instead, the same compactions run once, before a turn's first model call: the turn's own
    messages are not signed yet, and the cached prefix changes at most once a turn.
    """

    def __init__(self, toolkit):
        super().__init__()
        self._hints = ComputerUseRail(toolkit)
        self._turn_begins = False
        self.compacted_turns = 0

    async def before_invoke(self, ctx):
        self._turn_begins = True
        await self._hints.before_invoke(ctx)

    async def after_tool_call(self, ctx):
        await self._hints.after_tool_call(ctx)

    async def before_model_call(self, ctx):
        if not self._turn_begins or ctx.context is None:
            return
        self._turn_begins = False
        messages = list(ctx.context.get_messages())
        changed = compact_observations(messages)
        changed |= trim_screenshots(messages)
        # ComputerUseRail remembers each screenshot it saw (with its data URL) and forgets one only
        # in its own compaction, which is not passed on: run it here, as ComputerUseRail does.
        if self._hints._image_scopes:
            self._hints._image_scopes, images = compact_screenshots(messages, self._hints._image_scopes)
            changed |= images
        changed |= trim_tool_text(messages)
        if changed:
            ctx.context.set_messages(messages)
            self.compacted_turns += 1


class PlanningRail(AgentRail):
    """Each model call starts what its reply's calls are planned on (id_ledger.IdLedger.plan): the reads given to the
    model so far, in the driver session then. openJiuwen runs a reply's calls after it, in order."""

    def __init__(self, ledger, brain=None):
        super().__init__()
        from .id_ledger import planning

        self._plan = planning(ledger, brain)  # a realtime brain behind the model plans at its own model calls

    async def before_model_call(self, ctx):
        self._plan()


class TimingRail(AgentRail):
    """Each model call and tool call of a run, timed into the run log; names and times only, no content.

    It runs after the other rails (lowest priority) so that a model call's time is the call's own,
    not the compaction before it.
    """

    priority = 0

    def __init__(self, log):
        super().__init__()
        self._log = log  # the run's RunLog, looked up at each call
        self._model_calls = 0
        self._model_started = 0.0
        self._tool_started = 0.0

    async def before_invoke(self, ctx):
        self._model_calls = 0

    async def before_model_call(self, ctx):
        log = self._log()
        self._model_calls += 1
        self._model_started = log.now()
        log.mark("model_call_started", n=self._model_calls)

    async def after_model_call(self, ctx):
        log = self._log()
        log.mark("model_call_ended", n=self._model_calls, ms=log.ms_since(self._model_started),
                 **_usage(getattr(getattr(ctx, "inputs", None), "response", None)))

    async def before_tool_call(self, ctx):
        self._tool_started = self._log().now()

    async def after_tool_call(self, ctx):
        log = self._log()
        name = getattr(ctx.inputs, "tool_name", "") or ""
        log.mark("tool_call", name=name, ms=log.ms_since(self._tool_started),
                 skipped=bool(ctx.extra.get("_skip_tool")))


def _usage(reply) -> dict:
    """What a model call's reply says about the call, no words: the model that answered, its provider when the
    client keeps it, the generation id (OpenRouter's gen-..., to look the call up there) and the tokens."""
    if reply is None:
        return {}
    fields = {}
    for key, value in (("model", getattr(reply, "response_model", None)),
                       ("provider", (getattr(reply, "provider_metadata", None) or {}).get("provider")),
                       ("generation", getattr(reply, "response_id", None))):
        if isinstance(value, str) and value:
            fields[key] = value
    usage = getattr(reply, "usage_metadata", None)
    if usage is not None:
        for key, name in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"),
                          ("reasoning_tokens", "reasoning_tokens"), ("cached_tokens", "cache_tokens")):
            value = getattr(usage, name, None)
            if isinstance(value, int):
                fields[key] = value
    return fields


class PictureRail(AgentRail):
    """Before each model call, keeps the newest picture in what the model is given (``voice_screen.LatestPicture``):
    what cloud voice may be shown with a sentence while the task runs. It reads the messages and changes nothing."""

    priority = 1

    def __init__(self, latest):
        super().__init__()
        self._latest = latest

    async def before_invoke(self, ctx):
        self._latest.forget()

    async def before_model_call(self, ctx):
        if ctx.context is None:
            return
        from openjiuwen.core.foundation.llm.model_clients.base_model_client import BaseModelClient

        self._latest.seen(BaseModelClient._convert_messages_to_dict(list(ctx.context.get_messages())))

    async def after_invoke(self, ctx):
        self._latest.forget()


class HoldRail(AgentRail):
    """No model call starts while the run is held: paused, stopped, or kept while the user speaks.

    A pause that cuts a call under way gives the model that call's reply as a note ("Stopped: the user paused the
    task ..."). Asked then, the model may answer with no tool call, and that answer ends the task while it is paused:
    Resume then has nothing to go on with (Windows, 2026-12-21). So the model is asked only once nothing holds the
    run (``Authorizer.admitted``). The wait is after each tool call as well as before each model call: openJiuwen
    reads the steering queue at the top of an iteration, before ``before_model_call``, so an instruction given
    during a pause reaches the first model call after it only if the wait ends before that read. A stop never lets
    go here: the session cancels the run.
    """

    priority = 1000  # before the other rails: nothing they do for a model call should happen while it waits

    def __init__(self, admitted):
        super().__init__()
        self._admitted = admitted  # () -> the run's wait until nothing holds it, or None where nothing can

    async def _wait(self) -> None:
        admitted = self._admitted()
        if admitted is not None:
            await admitted()

    async def after_tool_call(self, ctx):
        await self._wait()

    async def before_model_call(self, ctx):
        await self._wait()


class SteeringRail(AgentRail):
    """Gives ``Steering`` the invoke's steering queue while the invoke runs, and tells it of each model call."""

    priority = 100

    def __init__(self, steering):
        super().__init__()
        self._steering = steering

    async def before_invoke(self, ctx):
        self._steering.bind(ctx.steering_queue)

    async def before_model_call(self, ctx):
        self._steering.model_call()

    async def after_invoke(self, ctx):
        self._steering.unbind()


class LookAgainRail(AgentRail):
    """Before a model call, after the hold lets go: when the driver's worker was reset since the last model call (a
    pause, a stopped or cut call), the agent reads again the app the model last read (``RealAgent.look_again``).
    Before ``PlanningRail``, so the call is planned on that read; ``FirstLookRail`` gives it to the model."""

    priority = 500

    def __init__(self, look_again, admitted=lambda: None):
        super().__init__()
        self._look_again = look_again
        self._admitted = admitted  # () -> the run's wait until nothing holds it, or None (HoldRail's)

    async def before_model_call(self, ctx):
        if ctx.context is None:
            return
        await self._look_again()
        # The read takes time: a pause in it holds the model call as HoldRail does, or the model would be asked
        # while the task is paused and could end it there.
        admitted = self._admitted()
        if admitted is not None:
            await admitted()


class FirstLookRail(AgentRail):
    """Gives the model the bridge's first look (first_look.py) as its own computer_use call and that call's reply,
    after the request, before the turn's first model call: window text stays a tool observation, as any read's is.

    Runs after the other rails' first-call work (lower priority), so the look is the newest call, as a read the model
    had just made would be, and is compacted with the rest only at a later turn.
    """

    priority = 10

    def __init__(self, took):
        super().__init__()
        self._took = took

    async def before_model_call(self, ctx):
        if ctx.context is None:  # no request to give it with: it waits for the call that has one
            return
        look = self._took()
        if look is None:
            return
        from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage
        from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

        call, reply = look
        messages = list(ctx.context.get_messages())
        messages.append(AssistantMessage(content="", tool_calls=[ToolCall(type="function", **call)]))
        messages.append(ToolMessage(**reply))
        ctx.context.set_messages(messages)
