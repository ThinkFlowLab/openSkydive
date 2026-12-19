"""Resident keeper for the osworld1 transport (original, locally owned glue).

Specifications consulted, as specifications only: MCP stdio transport over JSON-RPC 2.0
(initialize, notifications/initialized, tools/list, tools/call, elicitation/create, ping) and the
openSkydive wire brief: one newline-terminated JSON request per connection on a private AF_UNIX
socket; reply = unsigned big-endian uint32 size + compact UTF-8 CallToolResult (<= 8 MiB).
Single-flight, typed logs only. A driver call that runs past its time is answered with a fixed note after the same
driver has reset its code worker (computer_use_reset); if that reset is not confirmed, or the driver ended during the
call, the driver and its code worker (never their process group, which holds the apps the SDK opened) are ended and a
new driver is started (at most MAX_RESTARTS times). Any other fault stops the keeper (fail closed).
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

TOOLS = ("computer_use", "computer_use_reset")
MAX_BODY = 8 * 1024 * 1024
MAX_REQUEST = 1024 * 1024
PROTOCOL = "2025-06-18"
FAILURE = {"content": [{"type": "text", "text": "transport failure"}], "isError": True}
TOO_LARGE = {"content": [{"type": "text", "text": "result too large"}], "isError": True}
# BENCHMARK DEPARTURE: a call cut at the keeper's limit, or one during which the driver ended, is answered with this
# note and the driver (the shipping MCP server and the code worker it runs) is restarted, so that the port stays usable
# for the rest of the task. OSWorld runs each step's program under its own 120 s limit for one command
# (desktop_env/controllers/python.py), which a desktop agent acting through OSWorld's own actions never meets; the
# keeper's limit (--call-seconds, 110 s) sits under it so that the step's reply still arrives. Before this, the keeper
# answered "transport failure" and stopped, and every later call of the task was lost. The note says what happened
# and what to do, in the product's own words for a cut call (code_loop.limit_note); nothing is resent.
# The product's own words for a confirmed reset (bridge/openskydive_bridge/code_loop.RESET_SAID).
RESET_SAID = ("The code's worker was reset: its Python variables are gone, and some of its input may have been sent; "
              "read the window before acting again.")
#: A cut call whose worker the same driver reset: the driver and the apps it opened stay as they were.
RESET = ("Stopped after {seconds:g} s: one computer_use call may not run longer on this desktop. " + RESET_SAID +
         " Split long work into shorter calls.")
#: A cut call whose reset the driver did not confirm: the driver and its code worker are ended and a new driver is
#: started. The apps it opened are not ended (they are not in what is ended).
CUT = ("Stopped after {seconds:g} s: one computer_use call may not run longer on this desktop. The desktop's "
       "computer-use session did not confirm a reset and is being restarted, so the code's Python variables are gone, "
       "and some of its input may have been sent before it stopped: read the window before acting again. Split long "
       "work into shorter calls.")
ENDED = ("Stopped: the desktop's computer-use session ended during this call and is being restarted, so the code's "
         "Python variables are gone, and some of its input may have been sent before it ended: read the window before "
         "acting again.")
#: A call that waited for a restart (its program had started meanwhile) and has no time left to run: not sent.
LATE = ("Not run: the desktop's computer-use session was being restarted and this call had no time left to run. "
        "Nothing was sent: send it again.")
FINAL = ("Stopped: this call did not end within {seconds:g} s, or the desktop's computer-use session ended during it. "
         "The session has been restarted {restarts} times in this task and is not restarted again: no further call "
         "can run. Finish now with your answer.")
#: Restarts per task. Each costs the cut call's step and up to --call-seconds plus --restart-seconds of the task's time;
#: past three the session is taken as unable to hold (the call keeps outrunning the limit, or the driver keeps
#: ending), and the keeper stops as before, after answering FINAL, so that the rest of the step budget is not spent on
#: further cuts. A fourth cut is answered FINAL, and every later call then finds no keeper (the stand-in answers
#: "unavailable"), as a cut did before.
MAX_RESTARTS = 3
# Timing (BENCHMARK DEPARTURE, the same reason). --call-seconds (C, 110 s in a run) bounds the whole exchange of one
# call: the step's program waits for the reply 5 s longer (portable_session.WAIT_SECONDS). So the code runs at most
# C - RESET_SECONDS, and a cut call's reset is waited for at most RESET_SECONDS (the product's own wait for a reset,
# code_loop.RESET_WAIT; the SDK's reset itself waits at most 5 s for its cleanup), so that its note is sent by C.
# A restart (start, initialize, tool listing) gets RESTART_SECONDS in all. The next step's program may have started
# during a restart (its connection waits in the socket's backlog), and its 5 s margin does not cover that time: so a
# connection already waiting when a restart ends gets C less the time since the note it follows was sent (its program
# started after that note), at least C - RESTART_SECONDS, which leaves its code C - RESTART_SECONDS - RESET_SECONDS
# (75 s in a run; main refuses settings that leave none). A connection whose program gave up meanwhile (it hung up)
# is not run.
RESET_SECONDS = 5.0
RESTART_SECONDS = 30.0


def noted(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}
_C = (",", ":")


class Fatal(Exception):
    """Driver state unknown (timeout, EOF, overlong line); the keeper must stop."""


def log(event: str, **fields: object) -> None:
    """Typed log line: event plus int/bool fields and known tool names; never payload text."""
    safe = {k: v for k, v in fields.items()
            if isinstance(v, (bool, int)) or (isinstance(v, str) and v in TOOLS)}
    sys.stderr.write(json.dumps({"event": event, **safe}, separators=_C) + "\n")
    sys.stderr.flush()


def encode_frame(result: object) -> bytes:
    """Frame a genuine CallToolResult verbatim; oversize/unencodable -> small fixed failure."""
    try:
        body = json.dumps(result, separators=_C, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        body = json.dumps(FAILURE, separators=_C).encode()
    if len(body) > MAX_BODY:
        body = json.dumps(TOO_LARGE, separators=_C).encode()
    return struct.pack(">I", len(body)) + body


def parse_request(buf: bytes) -> dict:
    if len(buf) > MAX_REQUEST or not buf.endswith(b"\n") or buf.count(b"\n") != 1:
        raise ValueError("framing")
    msg = json.loads(buf.decode("utf-8"))
    if not isinstance(msg, dict) or set(msg) != {"name", "arguments"}:
        raise ValueError("shape")
    if not isinstance(msg["name"], str) or msg["name"] not in TOOLS or not isinstance(msg["arguments"], dict):
        raise ValueError("tool")
    return {"name": msg["name"], "arguments": msg["arguments"]}


def read_request(conn: socket.socket, deadline: float) -> dict:
    buf = bytearray()
    while b"\n" not in buf and len(buf) <= MAX_REQUEST:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ValueError("deadline")
        conn.settimeout(left)
        chunk = conn.recv(65536)
        if not chunk:
            break
        buf += chunk
    return parse_request(bytes(buf))


WORKER_MARK = b"driver_exec"  # the SDK's code worker: python .../computer_use/native/driver_exec.py ... (session.py)


def _stat(pid: int) -> "tuple[int, int, int, str, int] | None":
    """(ppid, pgid, start time, state, session) of a process from /proc, or None if it is gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            fields = f.read().rsplit(b")", 1)[1].split()
    except (OSError, IndexError):
        return None
    return int(fields[1]), int(fields[2]), int(fields[19]), fields[0].decode(), int(fields[3])


def _cmdline(pid: int) -> list[bytes]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().split(b"\0")
    except OSError:
        return []


def workers_of(server: int, session: bool = False) -> "list[tuple[int, int]]":
    """The server's direct children that are the SDK's code worker, as (pid, start time), from /proc; with
    ``session``, the code workers in the server's session instead (the server leads it), which finds a worker whose
    server has ended, even one started during the call that ended it (8f79c0b: the worker has no session of its own)."""
    found = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        info = _stat(int(name))
        if info is not None and (info[4] if session else info[0]) == server and int(name) != server \
                and any(WORKER_MARK in part for part in _cmdline(int(name))):
            found.append((int(name), info[2]))
    return found


def end_worker(pid: int, started: int) -> None:
    """End one code worker found earlier, only if it is still that process (its start time and command). With the
    SDK's patch 0003 the worker leads a process group of its own, which holds only what its code started (the native
    helper, and the apps it opens, lead their own sessions there): that group is ended, as the SDK's own reset does.
    Without it the worker shares its group with the server and everything the SDK started, the apps included: then
    only the worker's pid is ended, as the SDK's own reset (8f79c0b) does."""
    info = _stat(pid)
    if info is None or info[2] != started or not any(WORKER_MARK in part for part in _cmdline(pid)):
        return
    try:
        if info[1] == pid:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:   # not this process's child: its parent or init reaps it
        now = _stat(pid)
        if now is None or now[2] != started or now[3] in ("Z", "X"):
            return
        time.sleep(0.02)


class Child:
    """One stdio MCP driver child; server->client requests are denied (elicitation declined)."""

    def __init__(self, argv: list[str]) -> None:
        # Its own session, apart from the keeper's. It is never ended as a group: the SDK starts its code worker, and
        # the worker or its native helper the apps it opens, without a session of their own (8f79c0b), so the group
        # holds the task's apps too. Only the server and its code worker are ended (end()).
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        self.inbox: queue.Queue = queue.Queue()
        self.outbox: queue.Queue = queue.Queue()
        self.ids = 0
        self.workers: list[tuple[int, int]] = []  # the code workers last seen, kept for a server that has ended
        self.writer_ended = False
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._write, daemon=True).start()

    def _write(self) -> None:
        """Writes requests in order, by os.write on the pipe (never its buffered writer, so close() cannot wait for a
        write that blocks): a server that stops reading cannot hold up the keeper past a request's deadline."""
        fd = self.proc.stdin.fileno()
        try:
            self._write_all(fd)
        finally:
            self.writer_ended = True

    def _write_all(self, fd: int) -> None:
        while True:
            item = self.outbox.get()
            if item is None:
                return
            data, done, box = item
            try:
                while data:
                    data = data[os.write(fd, data):]
                box["ok"] = True
            except OSError:
                box["ok"] = False
            done.set()
            if not box["ok"]:
                return

    def _send(self, msg: dict, seconds: float | None = None) -> None:
        """Queue one message; with ``seconds``, wait until it is written (Fatal "timeout" if not in time, OSError if
        the pipe is closed)."""
        done, box = threading.Event(), {"ok": False}
        self.outbox.put((json.dumps(msg, separators=_C).encode() + b"\n", done, box))
        if seconds is None:
            return
        deadline = time.monotonic() + seconds
        while not done.wait(0.25):
            if self.writer_ended or self.proc.poll() is not None:
                raise OSError("send")     # the pipe is closed: the server has ended
            if time.monotonic() >= deadline:
                raise Fatal("timeout")    # the server does not read its input
        if not box["ok"]:
            raise OSError("send")

    def _pump(self) -> None:
        try:
            while True:
                line = self.proc.stdout.readline(MAX_BODY + MAX_REQUEST)
                if not line.endswith(b"\n"):
                    break  # EOF or overlong line: fail closed
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and "method" in msg and "id" in msg:
                    method = msg["method"]
                    reply = ({"result": {}} if method == "ping" else
                             {"result": {"action": "decline"}} if method == "elicitation/create" else
                             {"error": {"code": -32601, "message": "denied"}})
                    self._send({"jsonrpc": "2.0", "id": msg["id"], **reply})
                elif isinstance(msg, dict) and "id" in msg:
                    self.inbox.put(msg)
        except (OSError, ValueError):
            pass
        self.inbox.put(None)

    def request(self, method: str, params: dict, seconds: float) -> dict:
        """One request and its reply (other ids are dropped: a cut call's late reply after a reset among them)."""
        self.ids += 1
        rid = self.ids
        deadline = time.monotonic() + seconds
        watch = method == "tools/call"
        if watch:   # before the call goes out: a server that ends at once has already given its worker to init
            self.workers = workers_of(self.proc.pid) or self.workers
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, seconds)
        except OSError:
            raise Fatal("send") from None
        seen = time.monotonic()
        while True:
            if watch and time.monotonic() - seen >= 1.0:   # the code worker, for a server that ends during the call
                seen = time.monotonic()
                self.workers = workers_of(self.proc.pid) or self.workers
            left = deadline - time.monotonic()
            try:
                # In short waits: a server that ended is met at once, even if a process it started keeps its output
                # pipe open (its code worker), and is not taken for a slow call.
                msg = self.inbox.get(timeout=max(0.0, min(left, 0.25)))
            except queue.Empty:
                if self.proc.poll() is not None:
                    raise Fatal("eof") from None
                if left <= 0.25:
                    raise Fatal("timeout") from None
                continue
            if msg is None:
                self.inbox.put(None)
                raise Fatal("eof")
            if msg.get("id") == rid:
                if not isinstance(msg.get("result"), dict):
                    raise ValueError("rpc_error")
                return msg["result"]

    def reset(self, seconds: float) -> bool:
        """The same server's own computer_use_reset (a new request), confirmed within ``seconds``: True if it answered
        without isError. The cut call's reply, if it comes, has its own id and is dropped."""
        try:
            result = self.request("tools/call", {"name": "computer_use_reset", "arguments": {}}, seconds)
        except (Fatal, ValueError, OSError):
            return False
        return result.get("isError") is not True

    def close(self) -> None:
        """Stdin closed; the server alone is killed if it does not exit (never its group: the apps stay)."""
        self.outbox.put(None)
        try:
            self.proc.stdin.close()
            self.proc.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            self.kill()

    def kill(self) -> None:
        """Stop the server process only, and reap it."""
        try:
            self.proc.kill()
        except (ProcessLookupError, OSError):
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            pass

    def end(self) -> None:
        """Stop the server and its code worker, never their group: the code worker (found from /proc, or as last seen
        if the server has ended) first, then the server."""
        found = workers_of(self.proc.pid) if self.proc.poll() is None else []
        for pid, started in dict(found + self.workers + workers_of(self.proc.pid, session=True)).items():
            end_worker(pid, started)
        self.outbox.put(None)
        self.kill()


def handshake(child: Child, seconds: float) -> bool:
    """initialize, initialized and the tool listing, all within ``seconds``."""
    deadline = time.monotonic() + seconds
    left = lambda: max(0.0, deadline - time.monotonic())  # noqa: E731
    child.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "osworld1-keeper", "version": "1"}}, left())
    child._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    names: set[str] = set()
    cursor = None
    for _ in range(16):
        page = child.request("tools/list", {"cursor": cursor} if cursor else {}, left())
        tools = page.get("tools")
        if not isinstance(tools, list):
            return False
        names.update(t["name"] for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str))
        cursor = page.get("nextCursor")
        if not isinstance(cursor, str) or not cursor:
            break
    return set(TOOLS) <= names


def publish(folder: str, ok: bool) -> None:
    tmp = os.path.join(folder, ".driver-ready.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write('{"ok":true}' if ok else '{"ok":false}')
    os.replace(tmp, os.path.join(folder, "driver-ready.json"))


def bind(folder: str) -> socket.socket:
    path = os.path.join(folder, "driver.sock")
    if os.path.lexists(path):
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            raise PermissionError("sock")
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    srv.listen(1)
    srv.settimeout(1.0)
    return srv


def restarted(argv: list[str], seconds: float) -> "Child | None":
    """A new driver, handshaken within ``seconds``, or None if it cannot start."""
    child = None
    try:
        child = Child(argv)
        if handshake(child, seconds):
            return child
    except (OSError, ValueError, Fatal):
        pass
    if child is not None:
        child.end()
    return None


def hung_up(conn: socket.socket) -> bool:
    """Whether the step program at the other end has closed its socket (it gave up waiting)."""
    try:
        poller = select.poll()
        poller.register(conn, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
        return bool(poller.poll(0))
    except (OSError, ValueError, AttributeError):
        return False


def serve(srv: socket.socket, child: Child, seconds: float, argv: list[str] | None = None,
          reset_seconds: float | None = None, restart_seconds: float | None = None,
          holder: list | None = None) -> "Child | None":
    """Sequential accept loop = single flight; one request and one frame per connection.

    A call that runs past its time: the same driver is asked to reset its code worker; once that is confirmed the call
    is answered RESET and the driver goes on. Otherwise (no confirmation, or the driver ended during the call) the
    note is sent first, then the driver and its code worker are ended and a new driver is started before the next
    connection is taken (BENCHMARK DEPARTURE, CUT). Without argv (no restart) the keeper stops on the first cut, as
    before. ``holder[0]`` is kept as the driver in use. Returns the driver it ends with."""
    reset_s = RESET_SECONDS if reset_seconds is None else reset_seconds
    restart_s = RESTART_SECONDS if restart_seconds is None else restart_seconds
    holder = holder if holder is not None else [child]
    holder[0] = child
    restarts = 0
    queued_after = None    # when a restart ends with a connection waiting: the time the note it follows was sent
    while argv is not None or child.proc.poll() is None:  # with restarts, a driver that ended is met by the next call
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            log("socket_closed")
            return child
        start = time.monotonic()
        limit = seconds if queued_after is None else seconds - max(0.0, start - queued_after)
        queued_after = None
        fatal, recover = False, None
        with conn:
            uid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            if uid != os.getuid():
                log("peer_rejected")
                continue
            try:
                req = read_request(conn, start + max(limit, 1.0))
            except (OSError, ValueError):
                result = FAILURE
                log("request_rejected")
            else:
                budget = limit - (reset_s if argv is not None else 0.0)   # the code's own time; the rest the reset's
                if hung_up(conn):                 # its program gave up (during a restart): not run, nothing sent
                    log("abandoned", name=req["name"])
                    continue
                if budget <= 0:
                    result = noted(LATE)
                    log("call", name=req["name"], transport_ok=True, is_error=True, cut=False, late=True, ms=0)
                else:
                    cut = None
                    try:
                        result = child.request("tools/call", req, budget)
                    except ValueError:
                        result = FAILURE
                    except Fatal as error:
                        cut = "timeout" if str(error) == "timeout" else "ended"
                        began = time.monotonic()
                        confirmed = cut == "timeout" and argv is not None and child.reset(reset_s)
                        if cut == "timeout" and argv is not None:
                            log("reset", ok=confirmed, ms=int((time.monotonic() - began) * 1000))
                        if confirmed:
                            result = noted(RESET.format(seconds=budget))
                        elif argv is None:
                            result, fatal = FAILURE, True
                        elif restarts >= MAX_RESTARTS:
                            result, fatal = noted(FINAL.format(seconds=budget, restarts=restarts)), True
                        else:
                            result, recover = noted(CUT.format(seconds=budget) if cut == "timeout" else ENDED), cut
                    log("call", name=req["name"], transport_ok=result is not FAILURE,
                        is_error=result.get("isError") is True, cut=cut is not None,
                        ms=int((time.monotonic() - start) * 1000))
            frame = encode_frame(result)
            try:
                conn.settimeout(max(1.0, limit - (time.monotonic() - start)))
                conn.sendall(frame)
            except OSError:
                log("send_failed", bytes=len(frame))
            sent = time.monotonic()
        if fatal:
            if argv is not None:
                child.end()                       # the cut call's worker and the server; the apps stay
            log("fatal_driver", restarts=restarts)
            return child
        if recover is not None:                   # the note has been sent; now a new driver for the next call
            child.end()
            began = time.monotonic()
            child = restarted(argv, restart_s)
            holder[0] = child
            restarts += 1
            log("restart", ok=child is not None, restarts=restarts, ms=int((time.monotonic() - began) * 1000))
            if child is None:
                return None
            try:
                if select.select([srv], [], [], 0)[0]:
                    queued_after = sent           # its program started after the note: its wait began then
            except (OSError, ValueError):
                pass
    return child


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--" not in args:
        return 2
    cut = args.index("--")
    parser = argparse.ArgumentParser(prog="keeper")
    parser.add_argument("--folder", required=True)
    parser.add_argument("--call-seconds", type=float, required=True)
    parser.add_argument("--slots", type=int, required=True)
    parser.add_argument("--reset-seconds", type=float, default=RESET_SECONDS)
    parser.add_argument("--restart-seconds", type=float, default=RESTART_SECONDS)
    ns = parser.parse_args(args[:cut])
    command, folder = args[cut + 1:], ns.folder
    try:
        st = os.lstat(folder) if os.path.isabs(folder) else None
    except OSError:
        st = None
    if (st is None or os.geteuid() == 0 or not command or ns.slots != 8 or not 0 < ns.call_seconds <= 3600
            or not 0 < ns.reset_seconds or not 0 < ns.restart_seconds
            or ns.call_seconds - ns.restart_seconds - ns.reset_seconds <= 0  # no time left after a restart
            or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()):
        log("config_rejected")
        return 2
    os.chmod(folder, 0o700)
    holder: list = [None]  # the driver in use, kept current by serve across restarts
    ok = False
    try:
        holder[0] = Child(command)
        if handshake(holder[0], ns.call_seconds):
            srv = bind(folder)
            publish(folder, True)
            ok = True
            log("ready")
            serve(srv, holder[0], ns.call_seconds, command, ns.reset_seconds, ns.restart_seconds, holder)
        else:
            log("tools_missing")
    except (OSError, ValueError, Fatal):
        log("fatal")
    finally:
        child = holder[0]
        try:
            publish(folder, False)
            sock = os.path.join(folder, "driver.sock")
            if os.path.lexists(sock):
                os.unlink(sock)
        except OSError:
            pass
        if child is not None:
            child.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
