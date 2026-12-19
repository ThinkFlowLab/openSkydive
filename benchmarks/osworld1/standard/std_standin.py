"""Benchmark-only stand-in for the standard computer-use MCP server, served over stdio.

Usage: python -I std_standin.py --pins FILE --state FOLDER
Specifications (cited only as specifications): JSON-RPC 2.0 and the MCP stdio transport
(initialize, tools/list, tools/call, ping); public contracts of the placed port_client.Port
and desktop_code (SLOTS, reply_files, call_code, read_reply). Each SDK tool call is exactly
one port "step". Before each dispatched call the port's own steps_left is read; once no step is
left, a call gets a typed no-dispatch answer instead of being sent. Every program is sent as written:
only the wire shape and size are checked (tool name, argument names and types, MAX_CODE, MAX_TITLE);
nothing is refused for what the code does.
Lifecycle, a record only: a fresh private standin-lifecycle-<32hex>.active is created before any port
I/O and renamed .closed after clean stdin EOF, no unconfirmed dispatch and the exact port child reaped;
otherwise .unclean (or left .active if that cannot be known). The session does not stop on it.
"""
import argparse
import asyncio
import hashlib
import hmac
import inspect
import json
import os
import secrets
import signal
import sys
import time
import types
from contextlib import suppress
from pathlib import Path

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE, MAX_JSON, MAX_SOURCE, MAX_CODE, MAX_TITLE = 1 << 20, 1 << 16, 1 << 20, 1 << 17, 512
OPEN_SECONDS, CLOSE_SECONDS, STEP_MARGIN = 60.0, 10.0, 30.0
TOOLS = (
    {"name": "computer_use",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["code"],
                     "properties": {"code": {"type": "string"}, "title": {"type": "string"}}}},
    {"name": "computer_use_reset",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}}},
)
EXHAUSTED = "Not run: the desktop's steps are all used, so no more actions can run. Finish now with your answer."
STEPS_LEFT = "Desktop steps left: {left}"  # the port's own count after this call; the same words for every task
PRIVATE = ("OSD_", "ANTHROPIC_", "OPENAI_", "OPENSKYDIVE_")  # never handed on to the port's command
HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)
OUTCOMES = frozenset({"", "ok", "tool_error", "inactive", "closed", "reserve", "rejected",
                      "unavailable", "port_error", "integrity_error"})


class PortFailure(Exception):
    """The one step produced no verified reply; its desktop effect is unknown."""


def log(event, tool="", outcome="", seq=0, ms=0):
    # Typed record: fixed vocabularies and integers only, never payloads or messages.
    record = {"event": event, "tool": tool if tool in TOOL_NAMES else "",
              "outcome": outcome if outcome in OUTCOMES else "", "seq": int(seq), "ms": int(ms)}
    with suppress(Exception):
        sys.stderr.write(json.dumps(record, separators=(",", ":")) + "\n")
        sys.stderr.flush()


# A call this stand-in answered itself, having sent nothing to the port, in the SDK's own evidence terms
# (computer_use.errors.confirmed_no_requested_input): no receipt, and one attempt that provably invoked no input.
# Kept as the answer's typed evidence for the record (action-receipts.jsonl, sdk-results.jsonl); nothing reads it to
# decide anything on the standard path.
NOT_DISPATCHED = {"receipts": [], "failure": {"impact": {"attempts": [
    {"dispatch": "notDispatched",
     "actual": {"coverage": "complete", "omitted_effects": 0, "effects": [{"stage": "input", "state": "notInvoked"}]}}]}}}


PROVEN = frozenset({"reserve", "rejected", "closed", "inactive"})   # answered by policy alone: nothing was sent


def local(status, is_error, dispatched=False):
    # Locally known outcome: carries no SDK receipt and claims no desktop effect. Only an answer given by policy alone
    # (PROVEN) says so in the SDK's evidence terms; "unavailable" (a port fault, or a session already broken) and
    # unknown outcomes (dispatched None) carry no such evidence.
    body = {"standin": status, "dispatched": dispatched}
    text = json.dumps(body, separators=(",", ":"))
    result = {"content": [{"type": "text", "text": text}], "structuredContent": body, "isError": is_error}
    if dispatched is False and status in PROVEN:
        result["_meta"] = {"computer-use": json.loads(json.dumps(NOT_DISPATCHED))}
    return result


def rpc(ident, result=None, code=0, message=""):
    body = {"error": {"code": code, "message": message}} if code else {"result": result}
    return {"jsonrpc": "2.0", "id": ident, **body}


def read_json(path):
    with open(path, "rb") as handle:
        data = handle.read(MAX_JSON + 1)
    value = json.loads(data.decode("utf-8")) if len(data) <= MAX_JSON else None
    if not isinstance(value, dict):
        raise ValueError("expected a bounded JSON object")
    return value


def load_module(name, entry):
    """Execute a placed module only if its exact bytes match the verified pin."""
    entry = entry if isinstance(entry, dict) else {}
    path, digest = entry.get("path"), entry.get("sha256")
    if not isinstance(path, str) or not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("malformed pin")
    with open(path, "rb") as handle:
        source = handle.read(MAX_SOURCE + 1)
    if len(source) > MAX_SOURCE or not hmac.compare_digest(hashlib.sha256(source).hexdigest(), digest):
        raise ValueError("pin mismatch")
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(source, path, "exec"), module.__dict__)
    return module


def load_settings(state, slots):
    settings, port = read_json(state / "settings.json"), read_json(state / "port.json")
    folder, wait, args, env = settings.get("folder"), settings.get("wait_seconds"), port.get("args"), port.get("env")
    checks = (
        set(settings) == {"folder", "slots", "wait_seconds"},
        isinstance(folder, str) and folder.startswith("/") and "\x00" not in folder
        and len((folder + "/driver.sock").encode("utf-8")) < 108,
        type(settings.get("slots")) is int and settings["slots"] == slots == 8,
        type(wait) in (int, float) and 1 <= wait <= 3600,
        {"command", "args", "env"} <= set(port) <= {"command", "args", "env", "cwd"},
        isinstance(port.get("command"), str) and port["command"] != "",
        isinstance(args, list) and all(isinstance(item, str) for item in args),
        isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()),
        port.get("cwd") is None or isinstance(port["cwd"], str),
    )
    if not all(checks):
        raise ValueError("invalid session settings")
    return settings, port


class Standin:
    def __init__(self, state, settings, port_spec, port_factory, desktop, errlog=None):
        self.state, self.settings, self.port_spec = Path(state), settings, port_spec
        self.port_factory, self.desktop, self.errlog = port_factory, desktop, errlog
        self.port = self.loop = None
        self.initialized = self.closing = self.broken = False
        self.clean_eof = self.unconfirmed = False
        self.reaped = True
        try:
            self.seq = read_json(self.state / "seq.json").get("seq")
        except FileNotFoundError:
            self.seq = 0
        if type(self.seq) is not int or self.seq < 0:
            raise ValueError("invalid sequence state")

    def next_seq(self):
        # Persisted before dispatch, so a restarted stand-in never reuses a sequence.
        value, part = self.seq + 1, self.state / "seq.part"
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
            handle.write(json.dumps({"seq": value}) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, self.state / "seq.json")
        self.seq = value
        return value

    def settle(self, value, seconds):
        """Bound asynchronous port work; a synchronous port bounds itself by `seconds`."""
        if not inspect.isawaitable(value):
            return value
        self.loop = self.loop or asyncio.new_event_loop()
        return self.loop.run_until_complete(asyncio.wait_for(value, seconds))

    def wire_ok(self, name, arguments):
        """The call fits the listed tool schemas and the size bounds. Plumbing only: the code itself is not read."""
        if name == "computer_use_reset":
            return arguments == {}
        code, title = arguments.get("code"), arguments.get("title", "")
        return not (name != "computer_use" or set(arguments) - {"code", "title"} or not isinstance(code, str)
                    or not isinstance(title, str) or len(code) > MAX_CODE or len(title) > MAX_TITLE)

    def ensure_port(self):
        if self.port is None:
            spec = self.port_spec
            self.port = self.port_factory(spec["command"], spec["args"], spec["env"],
                                          cwd=spec.get("cwd"), errlog=self.errlog, log=None)
            self.settle(self.port.open(), OPEN_SECONDS)

    def steps_left(self):
        value = self.settle(self.port.info(), OPEN_SECONDS)
        steps = value.get("steps_left") if isinstance(value, dict) else None
        if type(steps) is not int or steps < 0:
            raise ValueError("port info without steps_left")
        return steps

    def decide(self, name, arguments):
        self.closing = self.closing or (self.state / "closing").is_file()
        if self.closing:  # teardown: an empty reset is answered locally; all else is refused
            if name == "computer_use_reset" and arguments == {}:
                return local("inactive", False), "inactive", 0
            return local("closed", True), "closed", 0
        if self.broken:
            return local("unavailable", True), "unavailable", 0
        if not self.wire_ok(name, arguments):
            return local("rejected", True), "rejected", 0
        try:
            self.ensure_port()
            steps = self.steps_left()
        except Exception:
            self.broken = True  # nothing was dispatched, but the port is not usable
            return local("unavailable", True), "unavailable", 0
        if steps == 0:  # the port's steps are used up: answered here, as before; the outcome word stays "reserve"
            held = local("reserve", True)
            held["content"] = [{"type": "text", "text": EXHAUSTED}]
            return held, "reserve", 0
        try:
            seq = self.next_seq()
        except OSError:
            self.broken = True
            return local("unavailable", True), "unavailable", 0
        self.unconfirmed = True  # stays set if the step's outcome never becomes known
        try:
            reply = self.step(seq, name, arguments)
        except Exception as error:
            # Plumbing: a step with no verified reply leaves the port connection unusable (port_client shuts its stream
            # after an interrupted or malformed exchange) and its effect unknown, so no second connection is opened;
            # later calls are answered "unavailable" to the agent, which goes on. The session does not stop on it.
            self.broken = True
            status = "port_error" if isinstance(error, PortFailure) else "integrity_error"
            return local(status, True, None), status, seq
        self.unconfirmed = False
        return self.with_steps_left(reply), ("tool_error" if reply.get("isError") else "ok"), seq

    def with_steps_left(self, reply):
        """The reply with one more text block: the port's own steps_left after this call (info takes no step). The
        desktop's content, isError and _meta (receipts) are carried unchanged; if the count cannot be read, none."""
        try:
            left = self.steps_left()
            content = list(reply["content"])
        except Exception:
            return reply                                      # the desktop's answer as it came, never lost
        return {**reply, "content": content + [{"type": "text", "text": STEPS_LEFT.format(left=left)}]}

    def step(self, seq, name, arguments):
        folder, slots, wait = (self.settings[key] for key in ("folder", "slots", "wait_seconds"))
        files = self.desktop.reply_files(folder, seq, slots)
        source = self.desktop.call_code(folder, seq, name, arguments, wait, slots)
        if not isinstance(source, str) or not isinstance(files, list) or len(files) != slots + 1:
            raise ValueError("unexpected desktop code")
        try:
            call = self.port.call("step", {"actions": [source], "files": files, "screenshot": False}, wait + STEP_MARGIN)
            result = self.settle(call, wait + 2 * STEP_MARGIN)
        except Exception as error:
            raise PortFailure() from error
        if getattr(result, "is_error", True) is not False:
            raise PortFailure()
        reply = self.desktop.read_reply(result, folder, seq, slots)
        if not (isinstance(reply, dict) and isinstance(reply.get("content"), list)
                and isinstance(reply.get("isError", False), bool)):
            raise ValueError("reply is not a CallToolResult")
        return reply  # genuine content/isError/_meta, carried verbatim

    def handle(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return rpc(None, code=-32600, message="invalid request")
        method, ident, params = message.get("method"), message.get("id"), message.get("params", {})
        if not isinstance(method, str) or "id" not in message:
            return None  # notifications and client responses get no answer
        if isinstance(ident, bool) or not isinstance(ident, (int, str)) or not isinstance(params, dict):
            return rpc(None, code=-32600, message="invalid request")
        if method == "ping":
            return rpc(ident, {})
        if method == "initialize":
            self.initialized, asked = True, params.get("protocolVersion")
            return rpc(ident, {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                               "capabilities": {"tools": {"listChanged": False}},
                               "serverInfo": {"name": "std-standin", "version": "1.0.0"}})
        if not self.initialized:
            return rpc(ident, code=-32002, message="server not initialized")
        if method == "tools/list":
            return rpc(ident, {"tools": list(TOOLS)})
        if method != "tools/call":
            return rpc(ident, code=-32601, message="method not found")
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOL_NAMES or not isinstance(arguments, dict):
            return rpc(ident, code=-32602, message="unknown tool or invalid arguments")
        started = time.monotonic()
        result, outcome, seq = self.decide(name, arguments)
        log("call", name, outcome, seq, (time.monotonic() - started) * 1000)
        return rpc(ident, result)

    def write(self, wfile, message):
        # allow_nan=False: a non-JSON reply raises here and the session fails closed.
        wfile.write(json.dumps(message, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n")
        wfile.flush()

    def serve(self, rfile, wfile):
        log("start")
        try:
            while True:
                line = rfile.readline(MAX_LINE + 1)
                if not line:
                    self.clean_eof = True
                    return 0
                if len(line) > MAX_LINE:  # fail closed rather than resynchronise mid-message
                    self.write(wfile, rpc(None, code=-32700, message="request exceeds bound"))
                    return 1
                if not line.strip():
                    continue
                try:
                    message = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError):
                    self.write(wfile, rpc(None, code=-32700, message="parse error"))
                    continue
                response = self.handle(message)
                if response is not None:
                    self.write(wfile, response)
        finally:
            self.reaped = self.shutdown()

    def shutdown(self):
        """Close the port and report whether its exact child is known to be reaped (True if never opened)."""
        port, self.port, reaped = self.port, None, True
        if port is not None:
            with suppress(Exception):
                self.settle(port.close(), CLOSE_SECONDS)
            proc = getattr(port, "proc", None)
            with suppress(Exception):  # never leave the bridge process behind
                if proc is not None and proc.returncode is None:
                    proc.kill()
                    proc.wait(CLOSE_SECONDS)
            reaped = proc is None or getattr(proc, "returncode", None) is not None
        if self.loop is not None and not self.loop.is_closed():
            for task in (pending := asyncio.all_tasks(self.loop)):
                task.cancel()
            if pending:
                self.loop.run_until_complete(asyncio.wait(pending, timeout=CLOSE_SECONDS))
            self.loop.close()
        log("stop")
        return reaped


def mark(state):
    """This instance's fresh private marker, made before any port I/O; an error if it cannot be new."""
    base = os.path.join(state, f"standin-lifecycle-{secrets.token_hex(16)}")
    os.close(os.open(base + ".active", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    return base


def finish(base, closed_cleanly, known=True):
    if known:
        os.rename(base + ".active", base + (".closed" if closed_cleanly else ".unclean"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="std_standin")
    parser.add_argument("--pins", required=True)
    parser.add_argument("--state", required=True)
    options = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    marker = mark(options.state)  # before any port I/O; a stand-in that cannot mark itself never serves
    for name in [n for n in os.environ if n.startswith(PRIVATE)]:
        del os.environ[name]
    errlog, stage, standin, code = open(os.devnull, "w"), 2, None, 2  # the bridge's stderr may carry raw text
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from std_common import load_pinned, only_connect, read_pins
        only_connect(None)  # this process never connects anywhere; the port's bridge connects itself
        glue = load_pinned(read_pins(options.pins), "glue", ("port_client", "desktop_code"))
        state = Path(options.state)
        settings, port_spec = load_settings(state, glue["desktop_code"].SLOTS)
        standin = Standin(state, settings, port_spec, glue["port_client"].Port, glue["desktop_code"], errlog)
        stage = 1
        code = standin.serve(sys.stdin.buffer, sys.stdout.buffer)
        return code
    except Exception:
        log("stop", outcome="unavailable")
        code = stage
        return code
    finally:
        errlog.close()
        reaped = True if standin is None else standin.reaped
        clean = code == 0 and standin is not None and standin.clean_eof and not standin.unconfirmed and reaped
        finish(marker, clean)


if __name__ == "__main__":
    sys.exit(main())
