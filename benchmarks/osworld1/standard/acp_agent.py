#!/usr/bin/env python3
"""openSkydive standard computer-mode ACP entry for Nullius: fixed shipping agent, one session, one task.

Owns JSON-RPC framing, signals/EOF, deadlines, note stripping and host identity; PortableSession owns staging,
the conversation and the port. stdout carries JSON-RPC lines only; stderr carries fixed messages only (never task
text, exception text or child output). SECONDS is an in-process deadline; the unit's cgroup/timeout cap is absolute.
The one request this agent sends is session/request_permission, for a product question (ask_permission).
"""
import asyncio
import importlib
import json
import os
import secrets
import signal
import stat
import sys
import tempfile
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXED = {"OSD_KEY": "nullius-relay", "OSD_API": "messages"}  # the model comes from the pinned OSD_ROUTE
PROFILES = ("raw", "assisted-v1", "assisted-v2")
AGENTS = ("jiuwen", "classic")  # the run option `agent`: the shipping agent the bridge runs
RUNTIME = ("std_common", "port_client", "desktop_code", "portable_session", "model_routes")
MAX_LINE = 1 << 20      # bytes per inbound JSON-RPC line
GRACE = 30              # seconds a committed terminal ACK may still take after a lost cancel
CLOSE_SECONDS = 60
OPEN_SECONDS = 170      # desktop setup inside session/new; Nullius waits 180 s for its answer (SESSION_SECONDS)
ASK_SECONDS = 60        # one session/request_permission; unanswered by then is a decline
IDENTITY = {"name": "openskydive-standard", "title": "openSkydive standard computer mode", "version": "1.0.0"}
CAPABILITIES = {"loadSession": False, "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False},
                "mcpCapabilities": {"http": False, "sse": False}}
ERR_PARSE, ERR_REQUEST = (-32700, "parse error"), (-32600, "invalid request")
ERR_METHOD, ERR_PARAMS = (-32601, "method not found"), (-32602, "invalid params")
ERR_STATE, ERR_BUSY = (-32000, "invalid session state"), (-32001, "session task already used")
ERR_REFUSED, ERR_FAILED = (-32002, "unsupported prompt"), (-32003, "task failed")
ERR_DEADLINE, ERR_TEARDOWN = (-32004, "task deadline exceeded"), (-32005, "session teardown failed")
CEILING = "iteration_ceiling"   # portable_session.CEILING: the one agent failure that is graded

SECONDS = 3600


def guest_instruction(prompt):
    """The task text as OSWorld gives it, its sudo-password note included: nothing is removed or refused."""
    return prompt


class SetupError(Exception):
    """Startup refusal; messages are fixed and name only the offending variable."""


def log(message):
    try:
        sys.stderr.write(f"acp_agent: {message}\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def private_dir(raw, label):
    try:
        if not raw or not os.path.isabs(raw):
            raise ValueError(label)
        info = os.stat(raw)
        # Group bits are not refused: the directory comes from the runner, made with its umask (0775 with Ubuntu's
        # default 0002, where each user has a group of their own). Write for others is refused: the unpacked runtime
        # is kept and reused under HOME without its digest being checked again (std_common.unpack_runtime), and the
        # session's state is opened by path, so a directory anyone can write would let them replace what the pins
        # checked. Where other users share the participant's group, start the runner with umask 077 (README).
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o002:
            raise ValueError(label)
        if not os.access(raw, os.W_OK | os.X_OK):
            raise ValueError(label)
    except (OSError, ValueError):
        raise SetupError(f"{label} must be an absolute directory owned by the participant, writable by it and not by others") from None
    return Path(raw)


def load_settings(env, relay_target, routes, read_pins):
    """Exact shipping configuration only: no alternate model, key, API or default profile."""
    for name, value in FIXED.items():
        if env.get(name) != value:
            raise SetupError(f"{name} is not the shipping value")
    if env.get("OSD_PROFILE") not in PROFILES:
        raise SetupError("OSD_PROFILE must be raw, assisted-v1 or assisted-v2")
    if env.get("OSD_AGENT") not in AGENTS:
        raise SetupError("OSD_AGENT must be jiuwen or classic")
    try:
        model = routes.check_identity(env).model  # routes: the placed model_routes, loaded by load_runtime
    except ValueError:
        raise SetupError("OSD_MODEL does not match the version's pinned OSD_ROUTE") from None
    base_url = env.get("OSD_BASE_URL") or ""
    try:
        relay_target(base_url)
    except Exception:
        raise SetupError("OSD_BASE_URL rejected by relay_target") from None
    home = private_dir(env.get("HOME"), "HOME")
    scratch = private_dir(env["OSD_HOME"], "OSD_HOME") if env.get("OSD_HOME") else home
    try:
        pins_path = Path(env.get("OSD_PINS") or "")
        if not pins_path.is_absolute() or not pins_path.is_file():
            raise ValueError("OSD_PINS")
        # std_common.read_pins resolves the placement's relative folders (common, stock, pack) beside pins.json.
        pins = read_pins(str(pins_path))
        if not isinstance(pins, dict):
            raise ValueError("OSD_PINS")
    except Exception:
        raise SetupError("OSD_PINS must name a complete pins file") from None
    settings = types.MappingProxyType({"model": model, "key": FIXED["OSD_KEY"], "base_url": base_url,
                                       "profile": env["OSD_PROFILE"], "agent": env["OSD_AGENT"], "pins": pins_path, "home": home})
    return settings, pins, scratch


def load_runtime():
    """Glue resolves from standard/ only, even under `python -I` (which does not prepend the script dir)."""
    if sys.path[:1] != [str(HERE)]:
        sys.path.insert(0, str(HERE))
    mods = {name: importlib.import_module(name) for name in RUNTIME}
    if any(Path(getattr(m, "__file__", None) or "/").resolve().parent != HERE for m in mods.values()):
        raise SetupError("runtime module resolved outside standard/")
    return mods


def parse_server(params):
    """Exactly the operator-supplied stdio server named "computer"; nothing is resolved or substituted."""
    cwd, servers = params.get("cwd"), params.get("mcpServers")
    if not (isinstance(cwd, str) and os.path.isabs(cwd)):
        raise ValueError("cwd")
    if not (isinstance(servers, list) and len(servers) == 1 and isinstance(servers[0], dict)):
        raise ValueError("mcpServers")
    spec = servers[0]
    command, args, env = spec.get("command"), spec.get("args", []), spec.get("env", [])
    if spec.get("name") != "computer" or spec.get("type", "stdio") != "stdio" or not isinstance(command, str) \
            or not command or not isinstance(args, list) or not isinstance(env, list):
        raise ValueError("server")
    pairs = {}
    for item in env:
        name, value = (item.get("name"), item.get("value")) if isinstance(item, dict) else (None, None)
        if not (isinstance(name, str) and name and "=" not in name and isinstance(value, str)) or name in pairs:
            raise ValueError("env")
        pairs[name] = value
    if not all(isinstance(text, str) and "\0" not in text for text in (cwd, command, *args, *pairs, *pairs.values())):
        raise ValueError("strings")
    return cwd, {"command": command, "args": list(args), "env": pairs, "cwd": cwd}


def prompt_text(blocks):
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("prompt")
    if not all(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in blocks):
        raise ValueError("prompt block")
    return "".join(block["text"] for block in blocks)


class Agent:
    """Protocol state machine; every method runs on the event-loop thread."""

    def __init__(self, settings, pins, glue, factory, write, scratch):
        self.settings, self.pins, self.glue, self.factory = settings, pins, glue, factory
        self.write, self.scratch = write, scratch
        self.ready = self.closing = self.used = self.won = self.timed_out = False
        self.session = self.sid = self.work = self.closer = self.opening = None
        self.staging = False  # true only while setup itself runs, so a halt never cuts the cleanup after it
        self.cut, self.tasks = asyncio.Event(), set()
        self.pending, self.requests = {}, 0   # own requests, "osd-<n>" -> future; the client's ids are its own

    def send(self, mid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": mid}
        msg.update({"error": {"code": error[0], "message": error[1]}} if error else {"result": result})
        try:
            self.write(msg)
        except (OSError, ValueError):
            log("client output closed")
            self.halt()

    def feed(self, kind, data):
        if self.closing:
            return                                   # no new work after shutdown begins
        if kind == "long":
            return self.send(None, error=ERR_REQUEST)
        if not data.strip():
            return
        try:
            msg = json.loads(data)
        except (ValueError, RecursionError):
            return self.send(None, error=ERR_PARSE)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return self.send(None, error=ERR_REQUEST)
        method, params = msg.get("method"), msg.get("params", {})
        if "id" not in msg:
            if method == "session/cancel" and isinstance(params, dict) and self.sid is not None \
                    and params.get("sessionId") == self.sid:
                self.cancel_work()
            return
        if "method" not in msg and ("result" in msg or "error" in msg):
            return self.answered(msg)
        mid = msg["id"]
        if isinstance(mid, bool) or not isinstance(mid, (int, str)) or not isinstance(method, str):
            return self.send(None, error=ERR_REQUEST)
        if not isinstance(params, dict):
            return self.send(mid, error=ERR_PARAMS)
        handler = {"initialize": self.initialize, "session/new": self.new, "session/prompt": self.prompt}.get(method)
        return handler(mid, params) if handler else self.send(mid, error=ERR_METHOD)

    def initialize(self, mid, params):
        if self.ready:
            return self.send(mid, error=ERR_STATE)
        if not isinstance(params.get("protocolVersion"), int):
            return self.send(mid, error=ERR_PARAMS)
        self.ready = True
        self.send(mid, {"protocolVersion": 1, "agentCapabilities": CAPABILITIES, "agentInfo": IDENTITY,
                        "authMethods": []})

    def new(self, mid, params):
        if not self.ready or self.session is not None:
            return self.send(mid, error=ERR_STATE)
        try:
            cwd, server = parse_server(params)
        except ValueError:
            return self.send(mid, error=ERR_PARAMS)
        try:
            state = Path(tempfile.mkdtemp(prefix="state-", dir=self.scratch))
            self.session = self.factory(self.settings, self.pins, self.glue, cwd, server, state)
            self.session.ask = self.ask_permission  # the session forwards each product question to the client
        except Exception:
            log("session construction failed")
            return self.send(mid, error=ERR_FAILED)
        # The port accepts uploads and setup programs only before the task starts, so the desktop is staged here,
        # before the session ID is returned and any prompt can be submitted.
        self.staging = True  # from the moment setup is scheduled, so an immediate halt cancels it
        self.opening = asyncio.ensure_future(self.stage(mid))
        self.tasks.add(self.opening)
        self.opening.add_done_callback(self.tasks.discard)

    async def stage(self, mid):
        try:
            if self.closing:
                raise asyncio.CancelledError()  # halted before setup began: nothing is opened
            await asyncio.wait_for(self.session.open(), OPEN_SECONDS)
        except (Exception, asyncio.CancelledError) as exc:
            self.staging = False
            log("session setup failed")
            if not self.closing:
                self.send(mid, error=ERR_FAILED)  # answered before teardown, inside Nullius's own wait
            await asyncio.shield(self.teardown())  # one shared, idempotent close; never cut by a later halt
            if isinstance(exc, asyncio.CancelledError):
                raise
            return
        self.staging = False
        if self.closing:
            await self.teardown()
            return
        self.sid = "osd-" + secrets.token_hex(8)
        self.send(mid, {"sessionId": self.sid})

    def prompt(self, mid, params):
        if self.sid is None or params.get("sessionId") != self.sid:
            return self.send(mid, error=ERR_STATE)
        if self.used:
            return self.send(mid, error=ERR_BUSY)
        try:
            instruction = guest_instruction(prompt_text(params.get("prompt")))
            if not instruction.strip():
                raise ValueError("empty instruction")
        except ValueError:
            return self.send(mid, error=ERR_REFUSED)
        self.used = True
        self.work = asyncio.ensure_future(self.attempt(instruction))   # bound now: a same-tick cancel sees it
        task = asyncio.ensure_future(self.finish(mid))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def attempt(self, instruction):
        return await self.session.run(instruction)  # staged in session/new; no setup once the task has started

    def answered(self, msg):
        """A response to one of this agent's requests; any other id (the client's, unknown, late) is ignored."""
        mid = msg.get("id")
        future = self.pending.get(mid) if isinstance(mid, str) else None
        if future is not None and not future.done():
            future.set_result(msg)

    def unanswered(self):
        """Every question still pending resolves as a decline (session/cancel, halt, client EOF)."""
        for future in list(self.pending.values()):
            if not future.done():
                future.set_result(None)

    async def ask_permission(self, question, label):
        """Forward one product question to the ACP client as session/request_permission. True only when the client
        selects "allow"; a cancelled outcome, "reject", an error, a malformed reply, ASK_SECONDS without an answer, a
        closed client, session/cancel or halt are all a decline. If the awaiting task is itself cancelled, the
        CancelledError propagates: the question is still never allowed."""
        if self.closing or self.won or self.sid is None:
            return False
        self.requests += 1
        rid = f"osd-{self.requests}"
        future = self.pending[rid] = asyncio.get_running_loop().create_future()
        params = {"sessionId": self.sid,
                  "toolCall": {"toolCallId": f"osd-q-{self.requests}", "title": question, "kind": "other",
                               "status": "pending"},
                  "options": [{"optionId": "allow", "name": label, "kind": "allow_once"},
                              {"optionId": "reject", "name": "Skip", "kind": "reject_once"}]}
        try:
            try:
                self.write({"jsonrpc": "2.0", "id": rid, "method": "session/request_permission", "params": params})
            except (OSError, ValueError, TypeError):
                log("client output closed")
                self.halt()
                return False
            try:
                reply = await asyncio.wait_for(future, ASK_SECONDS)
            except asyncio.TimeoutError:
                log("permission request unanswered")
                return False
        finally:
            self.pending.pop(rid, None)
        return granted(reply)

    def cancel_work(self):
        """Cancellation wins only if the session reports no terminal commit; otherwise the ACK finishes."""
        self.unanswered()
        if self.work is None or self.work.done() or self.won:
            return
        if self.session.cancel() is True:
            self.won = True
            self.cut.set()
            self.work.cancel()

    def halt(self):
        self.closing = True
        if self.staging and self.session is not None:  # stop a setup still in progress, never its cleanup
            self.session.cancel()
            self.opening.cancel()
        self.cancel_work()

    async def finish(self, mid):
        cut = asyncio.ensure_future(self.cut.wait())
        await asyncio.wait({self.work, cut}, timeout=SECONDS, return_when=asyncio.FIRST_COMPLETED)
        cut.cancel()
        if not self.work.done():
            if not self.won:
                self.timed_out = True
                log("task deadline reached")
                self.cancel_work()
            await asyncio.wait({self.work}, timeout=GRACE)
        outcome = self.verdict()
        if not await self.teardown():
            outcome = ERR_TEARDOWN                   # integrity failure outranks cancelled/end_turn
        if not self.work.done():
            self.work.cancel()
        if isinstance(outcome, tuple):
            log(outcome[1])
            return self.send(mid, error=outcome)
        self.send(mid, {"stopReason": outcome, **self.meta()})

    def meta(self):
        """The session's counts of questions asked and approved in this task, as ACP's extension field; only counts,
        never a question. A count the session does not keep as an int >= 0 is left out. A turn graded at the agent's
        iteration ceiling also carries "cause": "iteration_ceiling", a fixed word."""
        counts = {name: getattr(self.session, name, None) for name in ("questions_asked", "questions_approved")}
        counts = {name: n for name, n in counts.items() if type(n) is int and n >= 0}
        if self.verdict() == "end_turn" and self.outcome() == CEILING:
            counts["cause"] = CEILING                # a fixed word: the turn ended at the agent's iteration ceiling
        return {"_meta": {"openskydive": counts}} if counts else {}

    def verdict(self):
        work = self.work
        error = work.exception() if work.done() and not work.cancelled() else None   # retrieved: never logged
        if self.won:
            return ERR_DEADLINE if self.timed_out else "cancelled"
        if not work.done():
            return ERR_DEADLINE if self.timed_out else ERR_FAILED
        if work.cancelled() or error is not None:
            return ERR_FAILED
        # iteration_ceiling: the shipping agent used up its own call ceiling and the session sent no end step, so
        # the desktop is graded as it stands (portable_session._commit). Every other failure is an error.
        return "end_turn" if self.outcome() in ("done", "infeasible", CEILING) else ERR_FAILED

    def outcome(self):
        """The session's outcome word, or None while the task runs, or when it failed or was cancelled."""
        work = self.work
        if work is None or not work.done() or work.cancelled() or work.exception() is not None:
            return None
        result = getattr(work.result(), "value", work.result())
        return result if isinstance(result, str) else None

    async def teardown(self):
        if self.session is None:
            return True
        if self.closer is None:
            self.closer = asyncio.ensure_future(self.session.close())   # one close shared by all callers
        try:
            await asyncio.wait_for(asyncio.shield(self.closer), CLOSE_SECONDS)
            return True
        except Exception:
            log("session teardown failed")
            return False

    async def shutdown(self):
        self.halt()
        if self.work is not None and not self.work.done():
            await asyncio.wait({self.work}, timeout=GRACE)
        await self.teardown()
        if self.tasks:
            await asyncio.wait(set(self.tasks), timeout=CLOSE_SECONDS)


def granted(reply):
    """True only for {"result": {"outcome": {"outcome": "selected", "optionId": "allow"}}} (ACP v1 permission reply)."""
    if not isinstance(reply, dict) or "error" in reply:
        return False
    result = reply.get("result")
    outcome = result.get("outcome") if isinstance(result, dict) else None
    return isinstance(outcome, dict) and outcome.get("outcome") == "selected" and outcome.get("optionId") == "allow"


def writer(stream):
    def write(msg):
        stream.write(json.dumps(msg, separators=(",", ":")).encode("ascii") + b"\n")
        stream.flush()
    return write


def reader(stream, loop, lines):
    """Daemon thread: bounded framing; an oversized line is discarded whole and reported, never parsed."""
    def put(item):
        try:
            loop.call_soon_threadsafe(lines.put_nowait, item)
        except RuntimeError:
            pass                                     # loop already closed
    try:
        while line := stream.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE and not line.endswith(b"\n"):
                while (rest := stream.readline(MAX_LINE)) and not rest.endswith(b"\n"):
                    pass
                put(("long", None))
            else:
                put(("line", line))
    except (OSError, ValueError):
        log("client input failed")
    put(("eof", None))


async def serve(settings, pins, glue, scratch, factory, proto_in, proto_out):
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, _context: log("internal error"))   # context may hold private text
    lines = asyncio.Queue()
    agent = Agent(settings, pins, glue, factory, writer(proto_out), scratch)

    def on_signal(signum):
        agent.halt()                                 # synchronous cancel: no further model/desktop activity
        lines.put_nowait(("signal", signum))
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        loop.add_signal_handler(signum, on_signal, signum)
    threading.Thread(target=reader, args=(proto_in, loop, lines), daemon=True).start()
    while True:
        kind, data = await lines.get()
        if kind in ("eof", "signal"):
            break
        agent.feed(kind, data)
    await agent.shutdown()
    return 0 if kind == "eof" else 128 + data


def main():
    if len(sys.argv) > 1:
        log("no arguments accepted")
        return 2
    proto_in, proto_out = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")   # non-inheritable dups
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0), os.dup2(null, 1), os.close(null)   # stray prints/children never touch the protocol
    try:
        mods = load_runtime()
        settings, pins, scratch = load_settings(os.environ, mods["std_common"].relay_target, mods["model_routes"],
                                                mods["std_common"].read_pins)
    except SetupError as exc:
        log(str(exc))
        return 2
    except Exception:
        log("runtime setup failed")
        return 2
    glue = {"port_client": mods["port_client"], "desktop_code": mods["desktop_code"]}
    factory = mods["portable_session"].PortableSession
    return asyncio.run(serve(settings, pins, glue, scratch, factory, proto_in, proto_out))


if __name__ == "__main__":
    code = main()
    sys.stderr.flush()
    os._exit(code)   # the session is reaped; skip finalization racing the blocked daemon stdin reader
