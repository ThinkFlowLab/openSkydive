"""Stdio JSON-RPC client for the one trusted benchmark harness MCP server.

Specifications cited (not copied): JSON-RPC 2.0; MCP 2024-11-05 stdio transport, lifecycle and tools.
Fail closed: fixed-text errors; faults, deadlines and close() kill and reap the exact child and its
session group; server requests other than ping (sampling, roots, elicitation) are denied."""
import base64
import contextlib
import hashlib
import json
import math
import os
import select
import signal
import subprocess
import time
import types

PROTOCOL = "2024-11-05"
SUPPORTED = ("2024-11-05", "2025-03-26", "2025-06-18")
REQUIRED = ("info", "upload", "prepare", "step")
MAX_LINE = 32 << 20  # inbound frame: base64 PNG blocks plus bounded slot files
MAX_OUT = 8 << 20  # outbound frame
UPLOAD_LIMIT = 16 << 20  # ordinary whole-file ceiling (unchanged)
PIECE = 512 << 10  # raw bytes per ordinary upload call (unchanged)
STAGING_LIMIT = 1 << 30  # a verified setup archive only: exact length and sha256 given; unpack's own ceiling
STAGING_PIECE = 4 << 20  # the computer port's own per-call maximum (4 MiB), for a verified setup archive only
MAX_SECONDS = 3600.0
GRACE = 2.0


class PortError(Exception):
    """Fixed-text failure; never carries server-supplied text. `category` is a fixed refusal class or None."""

    def __init__(self, message, category=None):
        super().__init__(message)
        self.category = category


# The computer port's own refusal wording, mapped to fixed classes: only the class is ever kept or logged.
REFUSALS = (("the task has been given", "window_closed"), ("holds no file of that sha256", "cache_miss"),
            ("the desktop failed", "desktop_write"), ("is a path inside", "path_outside"),
            ("data is", "data_form"), ("the task has ended", "ended"))


def refusal(result):
    """The fixed class of a refused call's words: one of the REFUSALS classes, or "other"."""
    text = result.text if isinstance(getattr(result, "text", None), str) else ""
    return next((kind for words, kind in REFUSALS if words in text), "other")


class PortTimeout(PortError):
    """A per-request deadline expired; the server was killed and reaped."""


class Result:
    """One tools/call outcome; `content` keeps blocks verbatim (base64 PNG data untouched)."""
    __slots__ = ("is_error", "text", "value", "content")

    def __init__(self, is_error, text, value, content):
        self.is_error, self.text, self.value, self.content = is_error, text, value, content

    def field(self, key, kind=object):
        item = self.value.get(key, KeyError) if isinstance(self.value, dict) else KeyError
        if item is KeyError or not isinstance(item, kind) or (isinstance(item, bool) and kind in (int, float)):
            raise PortError("result field")
        return item


def _no_constant(_):
    raise ValueError("non-finite number")


def _parse_result(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("content"), list) or type(raw.get("isError", False)) is not bool:
        raise ValueError("result shape")
    texts = []
    for block in raw["content"]:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif not isinstance(kind, str) or kind == "text" or (kind == "image" and not (
                isinstance(block.get("data"), str) and isinstance(block.get("mimeType"), str))):
            raise ValueError("content block")
    text = "".join(texts)
    try:
        value = json.loads(text, parse_constant=_no_constant) if texts else None
    except (ValueError, RecursionError):
        value = None
    return Result(raw.get("isError", False), text, value, raw["content"])


class Port:
    """One stdio MCP session, one request in flight; `log` is a callable taking typed dicts."""

    def __init__(self, command, args, env, cwd=None, errlog=None, log=None):
        self.command, self.args, self.env, self.cwd = command, list(args), dict(env), cwd
        self.errlog, self.log, self.proc, self.protocol = errlog, log, None, None
        self.tools, self._state, self._next = frozenset(), "new", 0
        self.schemas = types.MappingProxyType({})  # name -> listed inputSchema; None when a name repeats
        self._buf, self._scan, self._rpoll, self._wpoll = bytearray(), 0, None, None

    def open(self):
        if self._state != "new":
            raise PortError("port already opened")
        self._state = "open"
        try:
            self.proc = subprocess.Popen(
                [self.command, *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if self.errlog is None else self.errlog,
                env=dict(self.env), cwd=self.cwd, close_fds=True, start_new_session=True)
        except (OSError, TypeError, ValueError):
            self._state = "closed"
            raise PortError("server spawn failed") from None
        try:
            for stream in (self.proc.stdin, self.proc.stdout):
                os.set_blocking(stream.fileno(), False)
            self._rpoll, self._wpoll = select.poll(), select.poll()
            self._rpoll.register(self.proc.stdout.fileno(), select.POLLIN)
            self._wpoll.register(self.proc.stdin.fileno(), select.POLLOUT)
            self._handshake()
        except BaseException:
            self._shutdown(0)
            raise
        self._log("open", pid=self.proc.pid, tools=len(self.tools))
        return self

    def _handshake(self):
        hello = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "openskydive-port", "version": "1"}}
        init = self._request("initialize", hello, 30)
        version, caps = init.get("protocolVersion"), init.get("capabilities")
        if version not in SUPPORTED or not isinstance(caps, dict) or not isinstance(caps.get("tools"), dict):
            raise PortError("unsupported server protocol")
        self.protocol = version
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, self._deadline(30))
        names, params, schemas = set(), {}, {}
        for _ in range(16):
            page = self._request("tools/list", params, 30)
            tools, cursor = page.get("tools"), page.get("nextCursor")
            if not isinstance(tools, list) or not all(isinstance(t, dict) and isinstance(t.get("name"), str) for t in tools):
                raise PortError("tools/list shape")
            for t in tools:
                schemas[t["name"]] = None if t["name"] in names else t.get("inputSchema")
                names.add(t["name"])
            if cursor is None:
                break
            if not isinstance(cursor, str) or len(cursor) > 4096:
                raise PortError("tools/list cursor")
            params = {"cursor": cursor}
        else:
            raise PortError("tools/list pagination")
        if not set(REQUIRED) <= names:
            raise PortError("required tool missing")
        self.tools = frozenset(names)
        self.schemas = types.MappingProxyType(schemas)

    def info(self):
        result = self.call("info", {}, 30)
        if result.is_error or not isinstance(result.value, dict):
            raise PortError("info refused")
        return result.value

    def upload(self, data, path, staged=None):
        """Full-SHA probe, then base64 pieces: sha256 on the first piece, append on later ones.

        Ordinary files: at most UPLOAD_LIMIT, in PIECE pieces. A setup archive above that is taken only through
        `staged` = {"path", "bytes", "sha256"} naming this exact destination, length and digest, up to
        STAGING_LIMIT, in STAGING_PIECE pieces; any mismatch is refused before a call."""
        if (not isinstance(data, bytes) or not isinstance(path, str)
                or not path.startswith("/") or len(path) > 4096 or any(c in path for c in "\0\r\n")):
            raise PortError("invalid upload")
        want = {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if staged is None:
            limit, step = UPLOAD_LIMIT, PIECE
        elif isinstance(staged, dict) and staged == want and len(data) <= STAGING_LIMIT:
            limit, step = STAGING_LIMIT, STAGING_PIECE
        else:
            raise PortError("invalid staged upload")
        if len(data) > limit:
            raise PortError("invalid upload")
        probe = self.call("upload", {"path": path, "sha256": want["sha256"]}, 60)
        if not probe.is_error:  # SHA-cache hit: the port materialised its own verified copy, acks {"size": n}
            if probe.field("size", int) != len(data):
                raise PortError("upload size mismatch")
            return dict(want)
        if refusal(probe) in ("window_closed", "ended"):  # no data can be taken now: stop at the probe
            raise PortError("upload refused", refusal(probe))
        for start in range(0, max(len(data), 1), step):
            piece = data[start:start + step]
            args = {"path": path, "data": base64.b64encode(piece).decode("ascii")}
            args.update({"sha256": want["sha256"]} if start == 0 else {"append": True})
            last = self.call("upload", args, 60)
            if last.is_error:
                raise PortError("upload refused", refusal(last))
            if last.field("size", int) != start + len(piece):  # port acks data with {"size": bytes stored}
                raise PortError("upload size mismatch")
        return dict(want)

    def call(self, name, arguments, seconds):
        if not isinstance(name, str) or name not in self.tools or not isinstance(arguments, dict):
            raise PortError("tool not offered")
        raw = self._request("tools/call", {"name": name, "arguments": arguments}, seconds)
        try:
            result = _parse_result(raw)
        except ValueError:
            raise self._fail("tool result shape") from None
        self._log("call", tool=name, ok=not result.is_error, blocks=len(result.content))
        return result

    def close(self):
        self._shutdown(GRACE)

    def _request(self, method, params, seconds):
        deadline = self._deadline(seconds)
        if self._state != "open":
            raise PortError("port closed")
        self._next += 1
        rid, started = self._next, time.monotonic()
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, deadline)
            while True:
                msg = self._receive(deadline)
                mid = msg.get("id")
                if "method" in msg:
                    self._answer(msg, deadline)
                elif type(mid) is int and 0 < mid < rid:
                    self._log("late", id=mid)  # duplicate reply to an already answered request
                elif type(mid) is not int or mid != rid or ("result" in msg) == ("error" in msg):
                    raise self._fail("response id mismatch")
                else:
                    break
        except BaseException as exc:
            if not isinstance(exc, PortError):
                self._shutdown(0)  # interrupted mid-exchange: the stream is no longer trustworthy
            raise
        ms = int((time.monotonic() - started) * 1000)
        if "error" in msg:
            err = msg["error"]
            code = err["code"] if isinstance(err, dict) and type(err.get("code")) is int else 0
            self._log("rpc", method=method, id=rid, ok=False, code=code, ms=ms)
            raise PortError(f"rpc error {code}")
        if not isinstance(msg["result"], dict):
            raise self._fail("response shape")
        self._log("rpc", method=method, id=rid, ok=True, ms=ms)
        return msg["result"]

    def _answer(self, msg, deadline):
        if "id" not in msg:
            return self._log("notice")
        sid = msg["id"]
        if isinstance(sid, bool) or not isinstance(sid, (int, str)) or len(str(sid)) > 256:
            raise self._fail("server request id")
        if msg.get("method") == "ping":
            return self._send({"jsonrpc": "2.0", "id": sid, "result": {}}, deadline)
        self._log("denied")  # never grant sampling, roots or elicitation/confirmation
        self._send({"jsonrpc": "2.0", "id": sid, "error": {"code": -32601, "message": "not supported"}}, deadline)

    def _receive(self, deadline):
        line = b""
        while not line:
            line = self._line(deadline).strip()
        try:
            msg = json.loads(line.decode("utf-8"), parse_constant=_no_constant)
        except (ValueError, RecursionError):
            raise self._fail("malformed frame") from None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            raise self._fail("malformed frame")
        return msg

    def _line(self, deadline):
        while True:
            end = self._buf.find(b"\n", self._scan)
            if end > MAX_LINE or (end < 0 and len(self._buf) > MAX_LINE):
                raise self._fail("oversize frame")
            if end >= 0:
                line = bytes(self._buf[:end])
                del self._buf[:end + 1]
                self._scan = 0
                return line
            self._scan = len(self._buf)
            self._wait(self._rpoll, deadline)
            try:
                chunk = os.read(self.proc.stdout.fileno(), 1 << 20)
            except BlockingIOError:
                continue
            except OSError:
                chunk = b""
            if not chunk:
                raise self._fail("server exited")
            self._buf += chunk

    def _wait(self, poller, deadline):
        left = deadline - time.monotonic()
        if left <= 0 or not poller.poll(math.ceil(left * 1000)):
            raise self._fail("deadline exceeded", PortTimeout)

    def _send(self, msg, deadline):
        if self._state != "open":
            raise PortError("port closed")
        try:
            data = json.dumps(msg, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode() + b"\n"
        except (TypeError, ValueError, RecursionError):
            raise PortError("unencodable request") from None
        if len(data) > MAX_OUT:
            raise PortError("request too large")
        view, fd = memoryview(data), self.proc.stdin.fileno()
        while view:
            try:
                view = view[os.write(fd, view):]
            except BlockingIOError:
                self._wait(self._wpoll, deadline)
            except OSError:
                raise self._fail("server pipe closed") from None

    @staticmethod
    def _deadline(seconds):
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= MAX_SECONDS:
            raise PortError("invalid deadline")
        return time.monotonic() + seconds

    def _fail(self, reason, kind=PortError):
        self._log("fail", reason=reason)
        self._shutdown(0)
        return kind(reason)

    def _shutdown(self, grace):
        prior, proc, self._state = self._state, self.proc, "closed"
        if prior == "closed" or proc is None:
            return
        with contextlib.suppress(OSError):
            proc.stdin.close()  # stdio transport: closing input asks the server to exit
        if proc.returncode is None:  # still unreaped, so proc.pid names exactly our child
            end, alive = time.monotonic() + grace, True
            while alive:
                try:
                    if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) or time.monotonic() >= end:
                        break
                    time.sleep(0.02)
                except ChildProcessError:
                    alive = False
            if alive:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)  # the child plus anything left in its session group
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._log("unreaped", pid=proc.pid)
        proc.stdout.close()
        self._log("closed", code=proc.returncode)

    def _log(self, event, **fields):
        if self.log is not None:
            with contextlib.suppress(Exception):
                self.log({"event": event, **fields})
