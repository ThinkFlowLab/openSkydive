"""A fresh shipping openSkydive bridge for one standard session, on the pinned runtime unpacked on the participant.

    python -I std_bridge.py --describe    the shipping driver server's arguments, JSON on stdout
    python -I std_bridge.py               a private config line on stdin, one hello line, then the shipping
                                          overlay protocol (openskydive_bridge.__main__.main)

The shipping agent the session selects (OPENSKYDIVE_AGENT, by the product's own agent_choice: the jiuwen agent or the
classic RealAgent) runs with its own rails and the shipping Authorizer. Two parts are placed: its model address is the supplied unit endpoint (client, headers, thinking
and stream retry unchanged), and its MCP server is the pinned stand-in, so each driver call is one port step. The
product's two call limits are set to the longest a call can take through the port (PORT_CALL_LIMIT). Its
invoke is observed, not changed: a result that is the agent library's own iteration ceiling leaves a typed marker
(AGENT_END) in the state folder. This process reaches no other socket and opens nothing of the host's desktop.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
from contextlib import ExitStack
from dataclasses import fields, replace
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from std_common import Missing, relay_target, only_connect  # noqa: E402

#: The only model settings this placement re-addresses (as the OSWorld bridge's native_settings).
SHIPPED_BASE = "https://api.anthropic.com"
KEY_VARIABLE = "ANTHROPIC_API_KEY"
CONFIG = {"base_url": str, "model": str, "profile": str, "instruction": str, "state": str, "standin": str,
          "pins": str, "path": str, "steps": int}
TRUSTED_PATH = "/usr/bin:/bin"  #: the stand-in's PATH; the participant cwd is never a search path


def native_settings(settings, request):
    """The shipping Anthropic client's settings, re-addressed to the relay: the former guest.bridge.native_settings,
    unchanged (the stock transport's guest bridge was removed)."""
    from openskydive_bridge.model_config import ANTHROPIC_CLIENT
    if (settings.client_provider != ANTHROPIC_CLIENT or settings.model != request.model
            or settings.api_key_env != "ANTHROPIC_API_KEY" or settings.api_base != "https://api.anthropic.com"):
        raise ValueError("unexpected provider configuration")
    return replace(settings, api_base=request.relay_url.removesuffix("/v1"))


def missing(words: str) -> Missing:
    """Said on stderr as it is raised: the shipping bridge may report the exception as a bare ``failed``."""
    sys.stderr.write(f"osd-standard: missing contract: {words}\n")
    sys.stderr.flush()
    return Missing(words)


def describe() -> dict:
    """The shipping driver server as ``python -m ...`` arguments holding no path of this machine."""
    from openskydive_bridge.real_agent import RealAgent, send_openjiuwen_logs_to_root

    send_openjiuwen_logs_to_root()
    mcp = RealAgent({})._config().mcp_config()
    command, args = os.path.basename(str(mcp.command)), list(mcp.args)
    if (not command.startswith("python") or not all(isinstance(a, str) for a in args) or "-m" not in args
            or any(a.startswith("/") or ".." in a for a in args)):
        raise missing(f"the shipping driver server is not a portable `python -m` command: {command} {args}")
    return {"args": args}


def port_agent(base: type, cfg: dict, anthropic: str, calls) -> type:
    """The shipping agent class with its model and MCP server placed for this session; nothing else changed."""

    class PortAgent(base):
        def _refresh_apps(self, toolkit, *args, **kwargs):
            from openskydive_bridge import restart
            _reviewed(restart, "restart.py", restart.Refresher.before_call)   # before anything is placed
            calls.attach(toolkit)                                        # a record only
            placed = super()._refresh_apps(toolkit, *args, **kwargs)
            if getattr(self, "_refresher", None) is not None:
                try:
                    no_pretask_listing(restart, self._refresher)
                except Missing:
                    self._agent = None                                   # never reused with the listing intact
                    raise
            return placed

        def _build(self):
            # The shipping agent as built, its invoke observed for the agent library's own iteration ceiling only:
            # what invoke returns reaches the product unchanged (observe_end).
            agent = super()._build()
            try:
                agent.invoke = observe_end(agent.invoke, cfg["state"])
            except (AttributeError, TypeError):
                raise missing("the shipping agent's invoke cannot be observed") from None
            return agent

        def _model(self, settings):
            if (settings.client_provider != anthropic or settings.model != cfg["model"]
                    or settings.api_key_env != KEY_VARIABLE or settings.api_base != SHIPPED_BASE):
                raise missing("the shipping model settings are not the native Anthropic Messages client")
            return super()._model(native_settings(settings, SimpleNamespace(model=cfg["model"], relay_url=cfg["base_url"])))

        def _config(self):
            config = super()._config()
            mcp = config.mcp_config()
            if "command" not in {f.name for f in fields(mcp)}:
                raise missing("the shipping MCP config has no command field to place the stand-in at")
            mcp = replace(mcp, command=sys.executable, cwd=cfg["state"],
                          args=("-I", cfg["standin"], "--pins", cfg["pins"], "--state", cfg["state"]),
                          env={"PATH": TRUSTED_PATH, "PYTHONSAFEPATH": "1", "PYTHONNOUSERSITE": "1"})
            names, changes = {f.name for f in fields(config)}, {"mcp": mcp}
            # max_iterations stays the shipping agent's own: an iteration is a model call, not a desk step. A call that
            # spends no step (a read answered after the budget, or a refused call) still takes one, so a
            # ceiling tied to the steps ended a turn as max_iterations before its answer. The desk budget is the
            # port's and the stand-in's; model calls are bounded by the run's own call and spending caps.
            if "check_desktop" in names:
                changes["check_desktop"] = False  # this machine's desktop is not the agent's
            return replace(config, **changes)

    return PortAgent


#: The typed marker the observer leaves in the state folder when the shipping agent stopped at its own iteration
#: ceiling (portable_session.read_agent_end). Ints and one fixed string only, never the agent's output.
AGENT_END = "agent-end.json"


def ceiling_marker(result) -> dict | None:
    """The marker for an invoke result that is the pinned openJiuwen's iteration ceiling, or None.

    openJiuwen 0.1.20.post3 ReActAgent._finish_max_iterations (react_agent.py:3418-3443), with the default
    on_max_iterations "error", returns {"output": ..., "result_type": "error", "termination_reason": "max_iterations",
    "truncated_by_max_iterations": True, "iterations_used": n, "max_iterations": m, ...}. Every field is checked; any
    other shape is no marker, so the failure stays ungraded."""
    if not isinstance(result, dict) or result.get("result_type") != "error" \
            or result.get("termination_reason") != "max_iterations" \
            or result.get("truncated_by_max_iterations") is not True:
        return None
    used, limit = result.get("iterations_used"), result.get("max_iterations")
    if type(used) is not int or type(limit) is not int or used < 0 or limit < 1:
        return None
    return {"termination": "iteration_ceiling", "iterations_used": used, "max_iterations": limit}


def write_agent_end(state: str, marker: dict) -> None:
    """The marker as one new file (never replaced, never through a link), synced before the result goes on."""
    data = json.dumps(marker, separators=(",", ":")).encode("ascii")
    fd = os.open(os.path.join(state, AGENT_END), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def observe_end(invoke, state: str):
    """``invoke`` with its result observed: the ceiling marker is written before the product's answer_text sees the
    result, which is returned unchanged, the same object. An exception from invoke propagates as it is. A marker that
    cannot be written is left out: the failure then stays ungraded."""
    async def observed(*args, **kwargs):
        result = await invoke(*args, **kwargs)
        try:
            marker = ceiling_marker(result)
            if marker is not None:
                write_agent_end(state, marker)
        except Exception:
            pass
        return result
    return observed


#: The shipping file this binding was reviewed against (bridge/openskydive_bridge at bffcc129; restart.py is the same
#: file as at bca79a7): restart.py (the pre-task listing). Another version is refused, not guessed at. The call limits
#: (port_call_limits) are checked by name, and by code_loop.limited reading them, not by a file digest. The gate and
#: the authorizer run unpatched: each question is forwarded to the ACP client instead (portable_session, acp_agent:
#: BENCHMARK DEPARTURE).
REVIEWED = {"restart.py": "c7a5da13bc28b63f4bcdda9a18f88befb29dd3c29fa6a7a9aae970e71bbeec41"}


def _reviewed(module, name, function):
    """``function`` is the shipping one, defined in ``module``'s own file, and that file has the reviewed digest."""
    path = os.path.abspath(getattr(module, "__file__", "") or "/")
    if os.path.basename(path) != name or getattr(getattr(function, "__code__", None), "co_filename", None) != path:
        raise missing(f"the shipping {name} is not the one the benchmark binding wraps")
    try:
        with open(path, "rb") as f:
            same = hashlib.sha256(f.read()).hexdigest() == REVIEWED[name]
    except OSError:
        same = False
    if not same:
        raise missing(f"the shipping {name} is not the version the benchmark binding was reviewed against")


def no_pretask_listing(restart, refresher):
    """The shipping Refresher without its listing before the FIRST task's first call; everything else as shipped.

    The shipping bridge keeps one driver connection for its life, so before each task it lists the apps once,
    unseen by the model, in case one restarted since that connection last met it (restart.py). A standard session
    starts its own driver (PortableSession._open), so before its first task's first call there is no earlier meeting
    to renew. Here that listing is one more SDK call, which is one port step spent outside the agent's program, and
    on a small budget it took the step the agent's own call needed. A later task on the same refresher, and the
    listing after a call that meets a restarted app with its note to the model, run as shipped."""
    _reviewed(restart, "restart.py", restart.Refresher.before_call)
    if type(refresher) is not restart.Refresher:
        raise missing("the shipping app-list refresher is not the reviewed Refresher")
    shipped_started, shipped_before = refresher.started, refresher.before_call
    tasks = [0]

    def started():
        tasks[0] += 1
        shipped_started()

    async def before_call():
        if tasks[0] <= 1:                         # the fresh driver's first task: nothing met yet, nothing to renew
            return None
        return await shipped_before()
    refresher.started, refresher.before_call = started, before_call


# BENCHMARK DEPARTURE: the product's two call limits (code_loop.INPUT_CALL_LIMIT, 15 s, and READ_CALL_LIMIT, 60 s, set
# from desktop timings so that a person who can pause is not left waiting) are set, in this process only, to the
# longest one call can take through the port, so that the product never cuts a call before the port answers it.
# Nobody is at the benchmark VM, and a call through the port is slower than on a desktop. The stand-in serves one
# request at a time and its port client (transport/port_client.py) is synchronous, so the bounds are the port
# client's own per-request deadlines (Standin.settle bounds only awaitables). One stand-in request waits at most:
# on the first request the port's opening (initialize 30, the initialized notice 30, one tools/list page 30), then
# info for steps_left (30), the step (WAIT_SECONDS 115 + STEP_MARGIN 30 = 145) and info after it (30); 295 s. A
# later request: 30 + 145 + 30 = 205 s. A bridge call can queue behind one other stand-in request (a listing
# abandoned at restart.LIST_TIMEOUT, or the product's reset after a cut), so the limit covers the first request
# and one more: 295 + 205 = 500 s, plus a 30 s margin for the stand-in's start, its pin check and the stdio hops.
# OSWorld's own 120 s limit for one step program still applies through the keeper's 110 s cap
# (portable_session.CALL_SECONDS). Pause and stop still cut a call at once: code_loop.limited waits on the run's
# held() beside the limit.
PORT_CALL_LIMIT = 530.0
CALL_LIMITS = ("INPUT_CALL_LIMIT", "READ_CALL_LIMIT")


# BENCHMARK DEPARTURE (jiuwen agent only): the bound the jiuwen agent puts on each driver call of a run_plan step and
# of its reads (jiuwen_agent.DRIVER_TIMEOUT, 120 s, around code_loop.limited for a step and alone for a read) is set
# just above PORT_CALL_LIMIT (PORT_DRIVER_TIMEOUT), for the reason above: a call through the port can take longer than 120 s before the port
# answers it (one stand-in request alone may take 205 s), and a call cut there keeps its port step running while the
# product's reset queues behind it. Pause and stop are unchanged: they still cut a step at once through
# code_loop.limited. Refused (Missing) if the constant is gone, is not a number, or is no longer named by both
# ToolkitDesktop.act and ToolkitDesktop.read (a check of the name; both read it when called).
DRIVER_BOUND = "DRIVER_TIMEOUT"
# 30 s above PORT_CALL_LIMIT: around a step, code_loop.limited's own cut at PORT_CALL_LIMIT (and the reset it waits for,
# code_loop.RESET_WAIT) comes first, so the model reads the product's own note for a cut step, as it would on a desktop.
PORT_DRIVER_TIMEOUT = PORT_CALL_LIMIT + 30.0


def port_driver_timeout(jiuwen_agent, stack: ExitStack) -> None:
    """Set the shipping jiuwen_agent.DRIVER_TIMEOUT to PORT_DRIVER_TIMEOUT for the life of ``stack``."""
    value = getattr(jiuwen_agent, DRIVER_BOUND, None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise missing(f"the shipping jiuwen_agent has no numeric {DRIVER_BOUND} to set for the port")
    desktop = getattr(jiuwen_agent, "ToolkitDesktop", None)
    for method in ("act", "read"):
        names = getattr(getattr(getattr(desktop, method, None), "__code__", None), "co_names", ())
        if DRIVER_BOUND not in names:
            raise missing(f"the shipping ToolkitDesktop.{method} does not read {DRIVER_BOUND} at call time")
    stack.enter_context(patch.object(jiuwen_agent, DRIVER_BOUND, PORT_DRIVER_TIMEOUT))


# BENCHMARK DEPARTURE (jiuwen agent only): run_plan's own reads and acts get the desktop's reply without the stand-in's
# step count, and the plan's result gets that count once, at its end. The stand-in appends one text block,
# "Desktop steps left: N" (std_standin.STEPS_LEFT), to every reply that reaches the desktop: a fact about the port for
# the model. run_plan reads the app's tree itself and compares trees for its checks (plan_runner._check: _changed,
# _shows_new); with the count inside every tree, a screen_change check always held (the count changes with each step)
# and a tree_text check for a number could hold on the count. So for the calls run_plan makes itself
# (jiuwen_agent.ToolkitDesktop: its acts and reads; jiuwen_agent.DeliveredFrames: its pictures) that one trailing
# block is taken off and its count kept, and the run_plan result the model reads ends with the last count those
# calls received, if any, in the stand-in's own words. The model's own computer_use calls are not touched. Refused (Missing) if the product's
# names are gone.
STEPS_LEFT_LINE = re.compile(r"Desktop steps left: (\d+)")   # std_standin.STEPS_LEFT, a whole text block or line
STEPS_LEFT_NOTE = "Desktop steps left: {left}"


class StepCount:
    """The last port count seen by run_plan's own calls in this session; None until one is seen."""

    def __init__(self):
        self.left = None


def without_count(result, counts: StepCount):
    """An MCP tool result without a trailing text block that is exactly the stand-in's count; the count kept."""
    content = getattr(result, "content", None)
    if not isinstance(content, list) or not content:
        return result
    last = content[-1]
    text = getattr(last, "text", None) if not isinstance(last, dict) else last.get("text")
    kind = getattr(last, "type", None) if not isinstance(last, dict) else last.get("type")
    match = STEPS_LEFT_LINE.fullmatch(text) if kind == "text" and isinstance(text, str) else None
    if match is None:
        return result
    counts.left = int(match.group(1))
    trimmed = copy.copy(result)
    trimmed.content = content[:-1]
    return trimmed


def counted_call(call, counts: StepCount):
    """``call(name, arguments)`` (the driver connection's), its results without the stand-in's count."""
    async def countless(name, arguments):
        return without_count(await call(name, arguments), counts)
    return countless


def text_without_count(text: str, counts: StepCount) -> str:
    """A reply's text (a run_plan act's, as the toolkit renders it) without a last line that is the stand-in's count."""
    head, sep, tail = text.rpartition("\n")
    match = STEPS_LEFT_LINE.fullmatch(tail.strip())
    if match is None:
        return text
    counts.left = int(match.group(1))
    return head if sep else ""


class _Connection:
    def __init__(self, toolkit, counts):
        self._toolkit, self._counts = toolkit, counts

    async def call(self, name, arguments):          # the toolkit's connection, looked up at each call, as shipped
        return without_count(await self._toolkit.connection.call(name, arguments), self._counts)

    def __getattr__(self, name):
        return getattr(self._toolkit.connection, name)


class _Toolkit:
    """The toolkit as run_plan's desktop reads through it: the same, its connection's results without the count."""

    def __init__(self, toolkit, counts):
        self._toolkit, self.connection = toolkit, _Connection(toolkit, counts)

    def __getattr__(self, name):
        return getattr(self._toolkit, name)


#: How JiuwenAgent._build reaches the three parts port_plan_parts places: the desktop and the frames as jiuwen_agent's
#: own module globals, RunPlanTool imported from jiuwen_tools inside it. Read from the build's instructions (dis), so a
#: build that imports a part another way (a local import, a helper) is told apart from one that only names it.
PLAN_PARTS_READ = {("LOAD_GLOBAL", "ToolkitDesktop"), ("LOAD_GLOBAL", "DeliveredFrames"),
                   ("IMPORT_FROM", "jiuwen_tools", "RunPlanTool")}


def builds_plan_parts(build) -> bool:
    """Whether ``build`` reads the three parts exactly as PLAN_PARTS_READ says, and binds none of them another way."""
    import dis
    try:
        instructions = list(dis.get_instructions(build))
    except TypeError:
        return False
    names = {"ToolkitDesktop", "DeliveredFrames", "RunPlanTool"}
    seen, module = set(), None
    for ins in instructions:
        if ins.opname == "IMPORT_NAME":
            module = str(ins.argval).rsplit(".", 1)[-1]
        elif ins.opname == "IMPORT_FROM" and ins.argval in names:
            seen.add(("IMPORT_FROM", module, ins.argval))
        elif ins.opname == "LOAD_GLOBAL" and ins.argval in names:
            seen.add(("LOAD_GLOBAL", ins.argval))
        elif ins.opname in ("STORE_GLOBAL", "STORE_DEREF") and ins.argval in names:
            seen.add((ins.opname, ins.argval))
    return seen == PLAN_PARTS_READ


def port_plan_parts(jiuwen_agent, jiuwen_tools, stack: ExitStack, counts: StepCount) -> None:
    """Place run_plan's desktop, frames and tool for the life of ``stack``, as described above."""
    desktop, frames = getattr(jiuwen_agent, "ToolkitDesktop", None), getattr(jiuwen_agent, "DeliveredFrames", None)
    tool = getattr(jiuwen_tools, "RunPlanTool", None)
    reads = getattr(getattr(getattr(desktop, "read", None), "__code__", None), "co_names", ())
    if not all(isinstance(c, type) for c in (desktop, frames, tool)) or "connection" not in reads \
            or not callable(getattr(desktop, "act", None)) or not callable(getattr(tool, "invoke", None)):
        raise missing("the shipping run_plan desktop, frames or tool is not the one the benchmark binding wraps")
    # The places replaced are the ones the build reads: JiuwenAgent._build names all three (the desktop and the
    # frames as jiuwen_agent's globals, RunPlanTool imported inside it), and the plan's reply is a dataclass.
    from dataclasses import is_dataclass
    from openskydive_bridge.plan_runner import Reply
    build = getattr(getattr(jiuwen_agent, "JiuwenAgent", None), "_build", None)
    if not builds_plan_parts(build) or hasattr(jiuwen_agent, "RunPlanTool") or not is_dataclass(Reply):
        raise missing("the shipping jiuwen agent no longer builds run_plan's parts where the benchmark binding places them")
    from dataclasses import replace as replaced

    class PortDesktop(desktop):
        def __init__(self, toolkit, *args, **kwargs):
            super().__init__(_Toolkit(toolkit, counts), *args, **kwargs)

        async def act(self, *args, **kwargs):
            reply = await super().act(*args, **kwargs)
            text = getattr(reply, "text", None)
            if isinstance(text, str) and hasattr(reply, "__dataclass_fields__"):
                return replaced(reply, text=text_without_count(text, counts))
            return reply

    class PortFrames(frames):
        def __init__(self, call, *args, **kwargs):
            super().__init__(counted_call(call, counts), *args, **kwargs)

    class PortRunPlanTool(tool):
        async def invoke(self, inputs, **kwargs):
            counts.left = None
            output = await super().invoke(inputs, **kwargs)
            if counts.left is not None:
                note = "\n\n" + STEPS_LEFT_NOTE.format(left=counts.left)
                data = getattr(output, "data", None)
                if isinstance(data, dict) and isinstance(data.get("content"), str):
                    data["content"] += note
                else:                                   # said, not guessed at: the count is then not appended
                    sys.stderr.write("osd-standard: the run_plan result is not in the shape the binding appends to\n")
                if isinstance(getattr(output, "error", None), str):
                    output.error += note
            return output

    for owner, name, placed in ((jiuwen_agent, "ToolkitDesktop", PortDesktop), (jiuwen_agent, "DeliveredFrames", PortFrames),
                                (jiuwen_tools, "RunPlanTool", PortRunPlanTool)):
        stack.enter_context(patch.object(owner, name, placed))


#: What the bridge process's environment gets when the jiuwen agent runs (jiuwen_env), each a setting the product
#: reads itself. OPENSKYDIVE_LOCATE=off: the local model's tools (locate, watch_and_click) are not offered. The kit has
#: no backend for that model, so the product would not offer them anyway (locate_model.choose); the setting makes that
#: independent of the kit's contents. BENCHMARK DEPARTURE only in that it is stated, not found. OPENSKYDIVE_RUN_LOGS:
#: the jiuwen agent's run log (timings and counts, no text: run_log.RunLog) goes to the session's state folder, where
#: it is kept with the session's records, not to the guest home's config folder. Not seen by the model.
LOCATE_SWITCH, RUN_LOGS, RUN_LOG_FOLDER = "OPENSKYDIVE_LOCATE", "OPENSKYDIVE_RUN_LOGS", "run-logs"


def jiuwen_env(state: str) -> dict:
    return {LOCATE_SWITCH: "off", RUN_LOGS: os.path.join(state, RUN_LOG_FOLDER)}


def chosen_agent(env) -> type:
    """The shipping agent class the session's OPENSKYDIVE_AGENT selects, by the product's own choice
    (agent_choice.chosen): JiuwenAgent, or RealAgent for ``classic``. A value the product refuses is Missing."""
    from openskydive_bridge.agent_choice import chosen
    try:
        jiuwen = chosen(env)
    except ValueError:
        raise missing("the session's agent choice is not one the product accepts") from None
    if jiuwen:
        from openskydive_bridge.jiuwen_agent import JiuwenAgent
        return JiuwenAgent
    from openskydive_bridge.real_agent import RealAgent
    return RealAgent


def port_call_limits(code_loop, stack: ExitStack) -> None:
    """Set the shipping code_loop's two call limits to PORT_CALL_LIMIT for the life of ``stack``. Refused (Missing)
    if either constant is gone or not a number, or if code_loop.limited no longer reads both at call time."""
    limited = getattr(code_loop, "limited", None)
    names = getattr(getattr(limited, "__code__", None), "co_names", ())
    for name in CALL_LIMITS:
        value = getattr(code_loop, name, None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise missing(f"the shipping code_loop has no numeric {name} to set for the port")
        if name not in names:
            raise missing(f"the shipping code_loop.limited does not read {name} at call time")
    for name in CALL_LIMITS:
        stack.enter_context(patch.object(code_loop, name, PORT_CALL_LIMIT))


# Step metadata for the agent, the same words for every task and profile: the port's own initial budget and its
# accounting (one step per computer_use call, reads included). A fact about the desktop, no advice.
STEP_BUDGET = ("The desktop allows {steps} steps in all for this task. Each computer_use or computer_use_reset call "
               "takes one step, whether it reads the screen or acts.")


# The jiuwen agent's run_plan reaches the desktop through the same port, one step for each of its own driver calls: each
# step it runs, and each read of the app (the tree before the plan, the on-screen listing, each check, each picture
# for a region_change). The same accounting, stated for the tool that agent has besides computer_use.
PLAN_BUDGET = (" A run_plan call takes one step for each of its steps that runs and one for each read of the app it "
               "makes, its checks included.")


def with_step_budget(text: str, steps: int, plan: bool = False) -> str:
    """The task text with the desktop's step budget after it; ``plan``: the agent has run_plan (the jiuwen agent)."""
    if type(steps) is not int or steps < 1:
        raise missing("the bridge's step budget is not a positive integer")
    return text + "\n\n" + STEP_BUDGET.format(steps=steps) + (PLAN_BUDGET if plan is True else "")


def config_line() -> dict:
    # Unbuffered, to the newline only: the shipping bridge then owns ordinary stdin.
    with os.fdopen(os.dup(0), "rb", buffering=0) as source:
        raw = source.readline(65537)
    cfg = json.loads(raw) if raw.endswith(b"\n") and len(raw) <= 65536 else None
    if (not isinstance(cfg, dict) or set(cfg) != set(CONFIG)
            or not all(type(cfg[k]) is t for k, t in CONFIG.items()) or cfg["steps"] < 1
            or cfg["path"] != TRUSTED_PATH):
        raise Missing("the bridge's config line is not the participant's")
    return cfg


def run(cfg: dict) -> int:
    only_connect(relay_target(cfg["base_url"]))
    from guest.request import INFEASIBLE
    from guest_profile import system_suffix, task_text

    from openskydive_bridge.agent_choice import chosen
    try:
        plan = chosen(os.environ)                           # the jiuwen agent, which has run_plan
    except ValueError:
        raise missing("the session's agent choice is not one the product accepts") from None
    hello = {"dir": "hello", "text": with_step_budget(task_text(cfg["profile"], cfg["instruction"]), cfg["steps"],
                                                      plan=plan),
             "infeasible": INFEASIBLE}
    sys.stdout.write(json.dumps(hello) + "\n")
    sys.stdout.flush()
    from openskydive_bridge import __main__ as shipping
    from openskydive_bridge import code_loop
    from openskydive_bridge.model_config import ANTHROPIC_CLIENT
    from openskydive_bridge.real_agent import RealAgent, send_openjiuwen_logs_to_root

    events = shipping.claim_stdout()
    send_openjiuwen_logs_to_root()
    from computer_use_agent.toolkit import ComputerUseToolkit

    from guarded_calls import CallJournal
    base = chosen_agent(os.environ)
    with open(os.path.join(cfg["state"], "action-receipts.jsonl"), "x", encoding="ascii") as journal:
        agent = port_agent(base, cfg, ANTHROPIC_CLIENT, CallJournal(cfg["state"], journal))
        suffix, prompt = system_suffix(cfg["profile"]), ComputerUseToolkit.system_prompt
        with ExitStack() as stack, patch.object(shipping, "claim_stdout", lambda: events), \
                patch.object(ComputerUseToolkit, "system_prompt", property(lambda kit: prompt.fget(kit) + "\n\n" + suffix)), \
                patch.object(shipping, "_agent", lambda args: agent(os.environ)):
            port_call_limits(code_loop, stack)
            if base is not RealAgent:                        # the jiuwen agent; the classic path is as it was
                from openskydive_bridge import jiuwen_agent, jiuwen_tools
                port_driver_timeout(jiuwen_agent, stack)
                port_plan_parts(jiuwen_agent, jiuwen_tools, stack, StepCount())
                stack.enter_context(patch.dict(os.environ, jiuwen_env(cfg["state"])))
            return shipping.main([])


def main(argv: list) -> int:
    try:
        if argv == ["--describe"]:
            only_connect(None)
            print(json.dumps(describe()))
            return 0
        if argv:
            raise Missing(f"unknown arguments {argv}")
        return run(config_line())
    except Missing as error:
        sys.stderr.write(f"osd-standard: missing contract: {error}\n")
        return 3
    except ImportError as error:
        sys.stderr.write(f"osd-standard: missing contract: the pinned runtime cannot import {error.name}\n")
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
