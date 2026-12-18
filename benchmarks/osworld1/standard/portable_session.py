"""openSkydive standard computer-mode session, staged only through the operator port.

Failures surface only as SessionError(Failure); child stdout/stderr is never kept.
Owned glue: port_client.Port(command=, args=, env=, cwd=): open(), info() -> {folder, steps_left},
upload(data, path), call(tool, args, seconds) -> Result(.is_error, .value), close(), .proc, .tools,
.schemas (listed inputSchema by name); desktop_code.unpack_code/start_code each return one standalone
program, the only action of a "step" returning just its result file. Port methods may be sync (run
threaded) or coroutines. Bridge "path" is TRUSTED_PATH, never the cwd. Call cancel() on the loop thread
(loop.add_signal_handler) or another thread, never inside a raw signal handler.
"""
from __future__ import annotations

import asyncio, base64, enum, hashlib, inspect, json, os, posixpath, re, signal, stat, threading, time, uuid
from asyncio.subprocess import DEVNULL, PIPE
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE, STANDIN = HERE / "std_bridge.py", HERE / "std_standin.py"
PROFILES = ("raw", "assisted-v1", "assisted-v2")
#: The shipping agents a session can run, as the product names them (agent_choice: OPENSKYDIVE_AGENT).
AGENTS = ("jiuwen", "classic")
FAIL_EVENTS = ("failed", "stopped", "paused", "error", "cancel", "timeout")
# No step is held back for an end step. The port's own rule ends a turn that has used every step "as the desktop then
# is" (Nullius computer_port instructions), so an end is sent only while a step is left (_commit).
# Step time, derived from OSWorld's own limit: each port step runs one program in the VM through OSWorld's
# execute_python_command, which waits at most 120 s (OSWorld 044bc339 desktop_env/controllers/python.py:272-273,
# called by the Nullius osworld1 runner.py:55). The program waits WAIT_SECONDS for the keeper's reply
# (desktop_code.call_code), 5 s under that limit; the keeper gives one SDK call CALL_SECONDS (--call-seconds), 5 s
# under WAIT_SECONDS, so a slow call ends as the keeper's cut note (keeper.CUT, then a restarted driver) before the
# program's wait does. The
# stand-in waits WAIT_SECONDS + STEP_MARGIN for the port's answer (std_standin.py).
CALL_SECONDS, SLOTS, WAIT_SECONDS = 110, 8, 115
PORT_ENV = ("PATH", "HOME", "LANG", "NULLIUS_MCP_AT")
TRUSTED_PATH = "/usr/bin:/bin"                  # stand-in child PATH (via the bridge); never the session cwd
GUEST_ENV = {"LANG": "C.UTF-8", "PATH": TRUSTED_PATH}
STEP_TOOL, PREPARE_TOOL, STEP_SLACK, END_S = "step", "prepare", 60, 120  # fixed Port.call deadlines: program limit + slack; terminal
RESULT_OK = b'{"ok":true}'                      # desktop_code done(True), byte for byte
REFUSAL_CLASSES = ("window_closed", "cache_miss", "desktop_write", "path_outside", "data_form", "ended", "other")
TERMINAL_LOG = "terminal.jsonl"                 # typed records only: never the response or a payload
DESCRIBE_S, STOP_S, TERM_S, PORT_CLOSE_S, UNPACK_S, START_S = 30, 30, 3, 10, 120, 60
LINE_LIMIT = 1 << 20


class Failure(enum.Enum):
    CONFIG = "config"
    STAGE = "stage"
    BUDGET = "budget"
    BRIDGE = "bridge"
    PROTOCOL = "protocol"
    AGENT = "agent_failed"
    INTEGRITY = "integrity_error"
    TERMINAL = "terminal"
    CANCELLED = "cancelled"


class SessionError(Exception):
    def __init__(self, failure: Failure):
        super().__init__(failure.value)
        self.failure = failure


def _field(obj, key):
    """info() is a dict; call() is a Result with parsed .value (Result.field raises). Missing -> None."""
    value = obj if isinstance(obj, dict) else getattr(obj, "value", None)
    return value.get(key) if isinstance(value, dict) else None


def _is_error(result) -> bool:
    flag = result.get("is_error") if isinstance(result, dict) else getattr(result, "is_error", None)
    return flag is not False


def _killpg(pgid: int, sig: int) -> bool:
    try:
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _kill(proc) -> None:
    try:
        if proc is not None and proc.returncode is None:
            proc.kill()
    except (OSError, AttributeError):
        pass


AGENT_END, CEILING = "agent-end.json", "iteration_ceiling"   # std_bridge.AGENT_END, its one termination


def read_agent_end(state) -> dict | None:
    """The bridge's typed iteration-ceiling marker (std_bridge.write_agent_end), strictly: one regular file, not a
    link, exactly {"termination": "iteration_ceiling", "iterations_used": int >= 0, "max_iterations": int >= 1}.
    Absent or anything else is None, and the failure stays an ungraded agent failure."""
    try:
        fd = os.open(Path(state) / AGENT_END, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, 4097)
        data = json.loads(raw) if len(raw) <= 4096 else None
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)
    if not isinstance(data, dict) or set(data) != {"termination", "iterations_used", "max_iterations"} \
            or data["termination"] != CEILING:
        return None
    used, limit = data["iterations_used"], data["max_iterations"]
    if type(used) is not int or type(limit) is not int or used < 0 or limit < 1:
        return None
    return {"iterations_used": used, "max_iterations": limit}


def result_ok(result, result_path: str) -> bool:
    """True iff the step succeeded and returned exactly result_path holding desktop_code's {"ok":true}."""
    files = None if result is None or _is_error(result) else _field(result, "files")
    if isinstance(files, dict):  # harness contract: {path: base64} or [{"path", "base64"}]
        items = list(files.items())
    elif isinstance(files, list) and all(isinstance(e, dict) for e in files):
        items = [(e.get("path"), e.get("base64")) for e in files]
    else:
        return False
    if len(items) != 1 or items[0][0] != result_path or not isinstance(items[0][1], str) or len(items[0][1]) > 64:
        return False
    try:
        return base64.b64decode(items[0][1], validate=True) == RESULT_OK
    except ValueError:
        return False


def end_enum(schema) -> tuple:
    try:
        values = schema["properties"]["end"]["enum"]
    except (KeyError, TypeError, IndexError):
        return ()
    return tuple(v for v in values if isinstance(v, str)) if isinstance(values, list) else ()


def open_budget_ok(steps) -> bool:
    """A port budget a session can open with: one acting step for the agent. Staging runs through prepare and spends
    no step, so nothing else is needed before the task."""
    return type(steps) is int and steps >= 1


def step_schema_ok(schema) -> bool:
    """The listed "step" inputSchema takes setup {"actions": [program], "files": [path]} and the terminal
    {"actions": [], "end", "response"}, requires nothing beyond "actions", and offers done and fail."""
    try:
        props = schema["properties"]
        for key in ("actions", "files"):
            if props[key].get("type") != "array" or props[key].get("items", {}).get("type", "string") != "string":
                return False
        fits = "response" in props and set(schema.get("required", ())) <= {"actions"}
    except (KeyError, TypeError, AttributeError):
        return False
    return fits and {"done", "fail"} <= set(end_enum(schema))


class PortableSession:
    def __init__(self, settings, pins, glue, cwd, server, state):
        self.settings, self.pins, self.glue = dict(settings), pins, dict(glue)
        self.cwd, self.server, self.state = Path(cwd), dict(server), Path(state)
        self.response: str | None = None  # final answer: after the end step's ACK, or after end_not_sent (no ACK)
        self._lock = threading.Lock()
        self._cancelled = self._committed = self._shut = self._staged = self._ran = False
        self._port = self._proc = self._python = self._schema = self._task = None
        self._driver: list = []
        self._stage = "config"  # the setup stage reached, for the typed stage journal only
        # BENCHMARK DEPARTURE: questions are forwarded to the ACP client. ask(question, label) -> bool is the entry's
        # session/request_permission (acp_agent sets it); with none, every question is declined (the product's Skip).
        self.ask = None
        self.questions_asked = self.questions_approved = 0  # questions asked, and approved by the client, in this task

    async def open(self) -> None:
        try:
            await self._open()
        except Exception as exc:
            await self.close()
            failure = exc.failure if isinstance(exc, SessionError) else Failure.STAGE
            failure = Failure.CANCELLED if self._cancelled else failure
            self._note_stage(self._stage, failure.value)
            raise SessionError(failure) from None
        self._note_stage("ready")

    async def _open(self) -> None:
        self._live()
        s = self.settings
        if s.get("profile") not in PROFILES or s.get("agent") not in AGENTS or not s.get("pins") or not s.get("home") or not all(
                isinstance(s.get(k), str) and s[k] for k in ("model", "key", "base_url")):
            raise SessionError(Failure.CONFIG)
        spec = self._port_spec()
        try:
            try:
                from . import std_common as sc
            except ImportError:
                import std_common as sc
            pc, dc = self.glue["port_client"], self.glue["desktop_code"]
            self._mark("pins")
            keeper = sc.pinned_bytes(self.pins, "glue", "keeper.py")
            self._mark("pack")
            data, name, digest = sc.pack_archive(self.pins)
            hashes = {"archive": digest}
            self._mark("support")
            support = self._support()  # (bytes, sha256) of the pinned desktop support archive, or None
            self._mark("runtime")
            rt = Path(s["home"]) / "runtime"
            self._python = str(await asyncio.to_thread(sc.unpack_runtime, data, digest, rt))
        except Exception:
            raise SessionError(Failure.STAGE) from None
        if not isinstance(name, str) or name in ("", ".", "..") or posixpath.basename(name) != name:
            raise SessionError(Failure.STAGE)
        self._mark("describe")
        self._driver = await self._describe()
        self._mark("port_open")
        self._port = pc.Port(**spec)
        await self._pcall("open")
        self._mark("port_info")
        self._schema = self._port.schemas.get(STEP_TOOL) if STEP_TOOL in self._port.tools else None
        if PREPARE_TOOL not in self._port.tools or not step_schema_ok(self._schema):  # before any step is spent
            raise SessionError(Failure.STAGE)
        info = await self._pcall("info")  # info dictates only folder and steps_left
        folder, steps = _field(info, "folder"), _field(info, "steps_left")
        if not isinstance(folder, str) or not posixpath.isabs(folder) or posixpath.normpath(folder) != folder:
            raise SessionError(Failure.STAGE)
        if not open_budget_ok(steps):
            raise SessionError(Failure.BUDGET)
        kpath, apath = posixpath.join(folder, "keeper.py"), posixpath.join(folder, name)
        bundle = posixpath.join(folder, "bundle")
        runtime = posixpath.join(bundle, "runtime")
        gpy = posixpath.join(runtime, "bin", "python3")
        self._mark("upload")
        await self._pcall("upload", keeper, kpath)  # Port.upload(data, path)
        # The runtime archive (~200 MB) goes through the port client's verified staging path: this exact
        # destination, length and pack-manifest digest; every other upload keeps the ordinary cap.
        await self._pcall("upload", data, apath, {"path": apath, "bytes": len(data), "sha256": digest})
        self._mark("unpack")
        res = posixpath.join(folder, "unpack-result.json")
        await self._act(lambda: dc.unpack_code(hashes, apath, bundle, [], {}, res, UNPACK_S), res, UNPACK_S)
        env = {"COMPUTER_USE_PYTHON": gpy, "PYTHONSAFEPATH": "1", "PYTHONNOUSERSITE": "1",
               "PYTHONDONTWRITEBYTECODE": "1"}
        if support is not None:  # user-space libraries and typelibs only; nothing installed or activated
            sdata, sdigest = support
            self._mark("support_unpack")
            spath, sroot = posixpath.join(folder, "support.tar"), posixpath.join(folder, "support")
            await self._pcall("upload", sdata, spath)
            sres = posixpath.join(folder, "support-result.json")
            await self._act(lambda: dc.unpack_code({"archive": sdigest}, spath, sroot, [], {}, sres, UNPACK_S),
                            sres, UNPACK_S)
            env.update(LD_LIBRARY_PATH=posixpath.join(sroot, "lib"), GI_TYPELIB_PATH=posixpath.join(sroot, "typelib"))
        # The shipping MCP server, exactly as the shipping bridge describes it (_driver: -m computer_use_mcp ...).
        # -B and PYTHONDONTWRITEBYTECODE: no bytecode is written into the unpacked SDK trees.
        argv = [gpy, kpath, "--folder", folder, "--call-seconds", str(CALL_SECONDS),
                "--slots", str(SLOTS), "--", gpy, "-I", "-B", *self._driver]
        self._mark("keeper_start")
        res2 = posixpath.join(folder, "start-result.json")
        await self._act(lambda: dc.start_code(folder, runtime, argv, env, res2, START_S), res2, START_S)
        if not open_budget_ok(_field(await self._pcall("info"), "steps_left")):  # setup spent none of it: checked
            raise SessionError(Failure.BUDGET)
        self._write_json("port.json", spec)
        self._write_json("settings.json", {"folder": folder, "slots": SLOTS,
                                           "wait_seconds": WAIT_SECONDS})
        self._staged = True

    async def run(self, instruction: str) -> str:
        self._live()
        if self._ran or not self._staged or not isinstance(instruction, str):
            raise SessionError(Failure.PROTOCOL)
        self._ran = True
        try:
            outcome, summary = await self._drive(instruction)
            await self._stop_bridge()
            await self._commit(outcome, summary)
            return outcome
        except Exception as exc:
            failure = exc.failure if isinstance(exc, SessionError) else Failure.BRIDGE
            if self._cancelled and not self._committed:
                failure = Failure.CANCELLED
            raise SessionError(failure) from None
        finally:
            await self._reap()

    def cancel(self) -> bool:
        """Idempotent; True iff cancellation won (no terminal step committed)."""
        with self._lock:
            if self._committed:
                return False
            first, self._cancelled = not self._cancelled, True
        if first:
            proc = self._proc
            if proc is not None and proc.returncode is None:
                _killpg(proc.pid, signal.SIGKILL)
            _kill(getattr(self._port, "proc", None))
        return True

    async def close(self) -> None:
        """Idempotent; always reaps the bridge group and the owned port."""
        with self._lock:
            self._shut = True
        self._mark_closing()
        await self._reap()
        port, self._port = self._port, None
        if port is None:
            return
        try:
            fn = port.close
            await asyncio.wait_for(fn() if inspect.iscoroutinefunction(fn) else asyncio.to_thread(fn), PORT_CLOSE_S)
        except Exception:
            pass
        finally:
            _kill(getattr(port, "proc", None))

    async def _drive(self, instruction: str):
        info = await self._pcall("info", fail=Failure.BUDGET)
        steps = _field(info, "steps_left")
        if not open_budget_ok(steps):  # type-strict: a bool is no budget
            raise SessionError(Failure.BUDGET)
        s = self.settings
        try:
            self._proc = await asyncio.create_subprocess_exec(
                self._python, "-I", str(BRIDGE), stdin=PIPE, stdout=PIPE, stderr=DEVNULL,
                env=self._bridge_env(), cwd=self.state, start_new_session=True, limit=LINE_LIMIT)
        except OSError:
            raise SessionError(Failure.BRIDGE) from None
        await self._send({"base_url": s["base_url"], "model": s["model"], "profile": s["profile"],
                          "instruction": instruction, "state": str(self.state), "standin": str(STANDIN),
                          "pins": str(s["pins"]), "path": TRUSTED_PATH, "steps": steps})
        hello = await self._recv()
        text = hello.get("text")
        if hello.get("dir") != "hello" or not isinstance(text, str) or hello.get("infeasible") != "INFEASIBLE":
            raise SessionError(Failure.PROTOCOL)
        self._task = task = str(uuid.uuid4())
        await self._send({"dir": "command", "type": "start", "task": task, "mode": "act", "text": text})
        answered: set = set()
        while True:
            ev = await self._recv()
            kind = ev.get("type")
            if ev.get("dir") != "event" or ev.get("task") != task:
                raise SessionError(Failure.PROTOCOL)
            if kind in ("thinking", "step"):
                continue
            if kind == "confirm":
                cid, question, label = ev.get("id"), ev.get("question"), ev.get("allow")
                if not isinstance(cid, (str, int)) or isinstance(cid, bool) or cid in answered \
                        or not isinstance(question, str) or not isinstance(label, str):
                    raise SessionError(Failure.PROTOCOL)
                answered.add(cid)
                self.questions_asked = len(answered)
                # BENCHMARK DEPARTURE: the question is forwarded to the ACP client as session/request_permission and
                # its answer passed back; this session holds no approval policy. A Nullius run's client grants it and
                # records "granted permission: <question>" in the job; any other answer is the product's Skip.
                allow = await self._ask(question, label)
                self.questions_approved += 1 if allow else 0
                await self._send({"dir": "command", "type": "answer", "task": task, "id": cid, "allow": allow})
            elif kind == "keys":
                if ev.get("state") == "active" or ev.get("active") is True:
                    await self._send({"dir": "command", "type": "keys_ready", "task": task})
            elif kind == "done" and isinstance(ev.get("summary"), str):
                summary = ev["summary"]
                return ("infeasible" if summary == "INFEASIBLE" else "done"), summary
            elif kind == "failed" and read_agent_end(self.state) is not None:
                # The shipping agent used up its own iteration ceiling (the bridge's typed marker, written before
                # this event): graded as the desktop stands (_commit). Any other failure stays ungraded.
                return CEILING, None
            elif kind in FAIL_EVENTS:
                raise SessionError(Failure.AGENT)
            else:
                raise SessionError(Failure.PROTOCOL)

    async def _stop_bridge(self) -> None:
        self._mark_closing()
        proc = self._proc
        await self._send({"dir": "command", "type": "stop", "task": self._task})
        try:
            proc.stdin.close()
            await asyncio.wait_for(proc.communicate(), STOP_S)  # output discarded
        except Exception:
            raise SessionError(Failure.BRIDGE) from None
        self._live()
        leftover = _killpg(proc.pid, 0)
        if not leftover:
            self._proc = None
        if proc.returncode != 0:
            raise SessionError(Failure.BRIDGE)
        # Plumbing, kept: no process of the bridge's group may still drive the port when the end is sent. The
        # stand-in's lifecycle marker (.closed, .unclean or .active) is a record only and does not end the session.
        if leftover:
            raise SessionError(Failure.INTEGRITY)

    async def _commit(self, outcome: str, summary: str | None) -> None:
        ceiling = read_agent_end(self.state) if outcome == CEILING else None
        if outcome == CEILING and ceiling is None:  # read again once the bridge has exited: the same marker or none
            raise SessionError(Failure.AGENT)
        end = "done" if outcome == "done" else "fail"
        info = await self._pcall("info", fail=Failure.TERMINAL)
        steps = _field(info, "steps_left")
        if type(steps) is not int or steps < 0 or end not in end_enum(self._schema):
            raise SessionError(Failure.TERMINAL)
        if steps == 0 or ceiling is not None:
            # Every step is used: the port takes no further call and ends the task as the desktop is. Nothing is sent
            # and nothing is claimed: no done or fail reaches the benchmark, which grades the desktop as it stands.
            # The shipping agent stopped at its own iteration ceiling: nothing is sent either, steps left or not. The
            # port ends a turn with neither done nor fail as the desktop then is (Nullius computer_port).
            with self._lock:
                if self._cancelled or self._shut:
                    raise SessionError(Failure.CANCELLED)
                try:
                    if ceiling is not None:
                        self._record("end_not_sent", end=None, cause=CEILING, steps_left=steps, **ceiling,
                                     questions_asked=self.questions_asked, questions_approved=self.questions_approved)
                    else:
                        self._record("end_not_sent", end=end,
                                     cause="budget_exhausted" if end == "done" else "fail_not_sent",
                                     questions_asked=self.questions_asked, questions_approved=self.questions_approved)
                except OSError:
                    raise SessionError(Failure.TERMINAL) from None
                self._committed = True
            self.response = summary
            return
        with self._lock:
            if self._cancelled or self._shut:
                raise SessionError(Failure.CANCELLED)
            try:
                self._record("end_submitted", end=end, questions_asked=self.questions_asked,
                             questions_approved=self.questions_approved)  # durable before anything is sent
            except OSError:
                raise SessionError(Failure.TERMINAL) from None
            self._committed = True
        cause = "error"
        try:
            result = await self._pcall("call", STEP_TOOL, {"actions": [], "end": end, "response": summary},
                                       END_S, live=False, fail=Failure.TERMINAL)
            cause = "acknowledged" if not _is_error(result) and _field(result, "done") is True else "refused"
        except asyncio.CancelledError:
            cause = "cancelled"
            raise
        except SessionError:
            cause = "port_error"
            raise
        finally:
            self._note("end_step", end=end, acknowledged=cause == "acknowledged", cause=cause)
        if cause != "acknowledged":
            raise SessionError(Failure.TERMINAL)
        self.response = summary

    async def _describe(self) -> list:
        self._live()
        args = rc = None
        try:
            self._proc = proc = await asyncio.create_subprocess_exec(
                self._python, "-I", str(BRIDGE), "--describe", stdin=DEVNULL, stdout=PIPE,
                stderr=DEVNULL, env=self._bridge_env(), cwd=self.state, start_new_session=True)
            out, _ = await asyncio.wait_for(proc.communicate(), DESCRIBE_S)
            rc, doc = proc.returncode, json.loads(out)
            args = doc["args"] if isinstance(doc, dict) and list(doc) == ["args"] else None
        except Exception:
            pass
        finally:
            await self._reap()
        self._live()
        if rc != 0 or not isinstance(args, list) or args[:2] != ["-m", "computer_use_mcp"] \
                or not all(isinstance(a, str) and a for a in args):
            raise SessionError(Failure.STAGE)
        return args

    async def _reap(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if proc.returncode is None:
            _killpg(proc.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), TERM_S)
            except asyncio.TimeoutError:
                pass
        _killpg(proc.pid, signal.SIGKILL)
        try:
            await asyncio.wait_for(proc.wait(), TERM_S)
        except asyncio.TimeoutError:
            pass
        if self._proc is proc:
            self._proc = None

    async def _pcall(self, name, *args, live=True, fail=Failure.STAGE):
        if live:
            self._live()
        try:
            fn = getattr(self._port, name)
            out = await (fn(*args) if inspect.iscoroutinefunction(fn) else asyncio.to_thread(fn, *args))
        except Exception as exc:
            kind = getattr(exc, "category", None)
            if kind in REFUSAL_CLASSES:  # the port's refusal class only: never its words, a path or a value
                self._note_stage(self._stage, "refused_" + kind)
            raise SessionError(fail) from None
        if live:
            self._live()
        return out

    async def _act(self, build, res_path, seconds) -> None:
        self._live()
        try:
            program = build()
        except Exception:
            raise SessionError(Failure.STAGE) from None
        if not isinstance(program, str):
            raise SessionError(Failure.STAGE)
        args = {"actions": [program], "files": [res_path]}  # setup runs through the port's prepare tool
        if not result_ok(await self._pcall("call", PREPARE_TOOL, args, seconds + STEP_SLACK), res_path):
            raise SessionError(Failure.STAGE)

    async def _send(self, obj) -> None:
        self._live()
        try:
            self._proc.stdin.write(json.dumps(obj, separators=(",", ":")).encode() + b"\n")
            await self._proc.stdin.drain()
        except (OSError, RuntimeError, AttributeError):
            raise SessionError(Failure.BRIDGE) from None

    async def _recv(self) -> dict:
        self._live()
        try:
            line = await self._proc.stdout.readline()
        except (ValueError, OSError):
            raise SessionError(Failure.PROTOCOL) from None
        self._live()
        if not line:
            raise SessionError(Failure.BRIDGE)
        try:
            obj = json.loads(line)
        except ValueError:
            raise SessionError(Failure.PROTOCOL) from None
        if not isinstance(obj, dict):
            raise SessionError(Failure.PROTOCOL)
        return obj

    def _live(self) -> None:
        if self._cancelled or self._shut:
            raise SessionError(Failure.CANCELLED)

    def _bridge_env(self) -> dict:
        tmp = self.state / "tmp"
        tmp.mkdir(mode=0o700, exist_ok=True)
        return {"PATH": os.pathsep.join((str(Path(self._python).parent), "/usr/bin", "/bin")),
                "HOME": str(self.settings["home"]), "TMPDIR": str(tmp), "LANG": "C.UTF-8",
                "OPENSKYDIVE_PROVIDER": "anthropic", "OPENSKYDIVE_AGENT": self.settings["agent"],
                "OPENSKYDIVE_MODEL": self.settings["model"], "ANTHROPIC_API_KEY": self.settings["key"]}

    def _port_spec(self) -> dict:
        srv, env, args = self.server, self.server.get("env") or {}, self.server.get("args") or []
        if not isinstance(srv.get("command"), str) or not srv["command"] or not isinstance(args, list) \
                or not isinstance(env, dict):
            raise SessionError(Failure.CONFIG)
        port_env = {"PATH": "/usr/bin:/bin", "HOME": str(self.settings["home"]), "LANG": "C.UTF-8"}
        port_env.update({k: str(env[k]) for k in PORT_ENV if k in env})
        cwd = srv.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):  # port.json is exactly {command, args, env, cwd}
            raise SessionError(Failure.CONFIG)
        return {"command": srv["command"], "args": [str(a) for a in args], "env": port_env,
                "cwd": cwd}

    def _record(self, kind: str, **fields) -> None:
        """Append one whole, fsynced typed terminal record (engineering schema): never the response or a payload."""
        line = json.dumps({"t": round(time.time(), 3), "type": kind, **fields}).encode() + b"\n"
        fd = os.open(self.state / TERMINAL_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if os.write(fd, line) != len(line):
                raise OSError("short terminal record")
            os.fsync(fd)
        finally:
            os.close(fd)
        dfd = os.open(self.state, os.O_RDONLY | os.O_DIRECTORY)  # the journal's directory entry too
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    async def _ask(self, question: str, label: str) -> bool:
        """The client's answer to one question: True only if ask returns exactly True. No ask, or one that fails, is a
        decline. Cancellation propagates."""
        if self.ask is None:
            return False
        try:
            return await self.ask(question, label) is True
        except Exception:
            return False

    def _note(self, kind: str, **fields) -> None:
        try:
            self._record(kind, **fields)
        except OSError:
            pass  # the outcome already happened; a lost record reads as end_submitted only, i.e. unknown

    def _mark(self, stage: str) -> None:
        self._stage = stage
        self._note_stage(stage)

    def _note_stage(self, stage: str, failure: str | None = None) -> None:
        """Append one typed record to session-stages.jsonl: a fixed stage name, and the failure class on error."""
        row = {"t": round(time.time(), 3), "stage": stage, **({"failure": failure} if failure else {})}
        try:
            fd = os.open(self.state / "session-stages.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, json.dumps(row, separators=(",", ":")).encode() + b"\n")
            finally:
                os.close(fd)
        except OSError:
            pass  # diagnostics never change the outcome

    def _support(self):
        """The placement's pinned support archive (bytes, sha256), or None when the version has none."""
        entry = self.pins.get("support")
        if entry is None:
            return None
        digest = entry.get("sha256") if isinstance(entry, dict) else None
        folder = entry.get("dir") if isinstance(entry, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or not isinstance(folder, str):
            raise ValueError("support pin")
        base = Path(self.settings["pins"]).resolve().parent
        path = Path(folder) if os.path.isabs(folder) else base / folder
        data = (path / "support.tar").read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("support archive changed")
        return data, digest

    def _write_json(self, name: str, obj) -> None:
        try:
            fd = os.open(self.state / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(obj, fh)
        except (OSError, TypeError, ValueError):
            raise SessionError(Failure.STAGE) from None

    def _mark_closing(self) -> None:
        try:
            (self.state / "closing").touch(mode=0o600, exist_ok=True)
        except OSError:
            pass
