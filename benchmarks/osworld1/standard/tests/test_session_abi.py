#!/usr/bin/env python3
"""Real-ABI regressions for PortableSession: `python3 -I standard/tests/test_session_abi.py`.

The owned port_client.Port drives a local stdio harness whose "step" runs the owned desktop_code programs.
No network, desktop, agent or credentials."""
import asyncio, hashlib, io, json, os, shlex, socket, sys, tarfile, tempfile, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "standard"), str(ROOT / "transport")]  # a vendored standard/ copy wins
import desktop_code as dc, port_client as pc, portable_session as ps  # noqa: E402

HARNESS = r'''import base64, json, os, subprocess, sys
folder, log = sys.argv[1], open(sys.argv[2], "a")
def note(obj):
    log.write(json.dumps(obj) + "\n"); log.flush()
def send(rid, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}) + "\n"); sys.stdout.flush()
def out(rid, value, error=False):
    send(rid, {"content": [{"type": "text", "text": json.dumps(value)}], "isError": error})
TEXTS = {"type": "array", "items": {"type": "string"}}
STEP = {"type": "object", "required": ["actions"], "properties": {"actions": TEXTS, "files": TEXTS,
        "end": {"type": "string", "enum": ["done", "fail"]}, "response": {"type": "string"}}}
TOOLS = [{"name": n, "inputSchema": STEP if n == "step" else {"type": "object"}}
         for n in ("info", "upload", "prepare", "step")]
note({"env": {k: os.environ.get(k) for k in ("NULLIUS_MCP_AT", "PATH", "OTHER")}})
steps, started = int((sys.argv[3:] or ["9"])[0]), False  # the real port closes its upload/prepare window at the first step
PREPARE_COST = int((sys.argv[4:] or ["0"])[0])  # a port breaking "prepare spends no step" (the real one spends none)
for line in sys.stdin:
    msg = json.loads(line)
    rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        send(rid, {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}})
    elif method == "tools/list":
        send(rid, {"tools": TOOLS})
    elif method == "tools/call":
        name, args = params["name"], params["arguments"]
        note({"tool": name, "args": {k: v for k, v in args.items() if k != "data"}})
        if name in ("upload", "prepare") and started:
            send(rid, {"content": [{"type": "text", "text": f"the task has been given: {name} is taken only before it"}],
                       "isError": True})
        elif name == "info":
            out(rid, {"folder": folder, "steps_left": steps})
        elif name == "upload" and "data" not in args:  # no SHA-cache hit, in the real port's words: pieces follow
            send(rid, {"content": [{"type": "text", "text": "the run holds no file of that sha256: send its data"}],
                       "isError": True})
        elif name == "upload":
            with open(args["path"], "ab" if args.get("append") else "wb") as f:
                f.write(base64.b64decode(args["data"]))
            out(rid, {"size": os.path.getsize(args["path"])})
        elif name == "step" and "end" in args:
            started = True
            out(rid, {"done": args["end"] == "done"})
        else:  # "prepare" runs setup programs without spending a step; a "step" spends one
            steps -= 1 if name == "step" else PREPARE_COST if name == "prepare" else 0
            started = started or name == "step"
            for code in args["actions"]:
                subprocess.run([sys.executable, "-I", "-c", code], env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                               stdout=subprocess.DEVNULL, timeout=90)
            out(rid, {"files": [{"path": p, "base64": base64.b64encode(open(p, "rb").read()).decode()}
                                for p in args.get("files", [])]})
'''

KEEPER = b'''import json, os, socket, sys
folder = sys.argv[sys.argv.index("--folder") + 1]
with open(os.path.join(folder, "keeper-env.json"), "w") as f:  # the test reads the start environment back
    json.dump({k: os.environ.get(k) for k in ("LD_LIBRARY_PATH", "GI_TYPELIB_PATH", "COMPUTER_USE_PYTHON",
                                              "PYTHONSAFEPATH", "PYTHONNOUSERSITE", "DISPLAY")}, f)
path = os.path.join(folder, "driver.sock")
server = socket.socket(socket.AF_UNIX)
server.bind(path)
os.chmod(path, 0o600)
server.listen(1)
server.settimeout(30)
with open(os.path.join(folder, "ready.tmp"), "w") as f:
    f.write('{"ok":true}')
os.replace(os.path.join(folder, "ready.tmp"), os.path.join(folder, "driver-ready.json"))
try:
    server.accept()
except OSError:
    pass
'''


def runtime_archive() -> bytes:
    """runtime/bin/python3 execs this interpreter, so the real start program launches the test keeper."""
    body = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n'.encode()
    item, buf = tarfile.TarInfo("runtime/bin/python3"), io.BytesIO()
    item.size, item.mode = len(body), 0o755
    link = tarfile.TarInfo("runtime/bin/python")  # real runtimes carry relative links; the data filter keeps them
    link.type, link.linkname = tarfile.SYMTYPE, "python3"
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.addfile(item, io.BytesIO(body))
        tar.addfile(link)
    return buf.getvalue()


class StepTime(unittest.TestCase):
    """The step limits sit inside OSWorld's own: execute_python_command waits at most 120 s (OSWorld 044bc339
    desktop_env/controllers/python.py:272-273)."""

    def test_the_call_ends_before_the_program_and_the_program_before_osworld(self):
        self.assertEqual((ps.CALL_SECONDS, ps.WAIT_SECONDS), (110, 115))
        self.assertGreater(ps.WAIT_SECONDS, ps.CALL_SECONDS)
        self.assertLess(ps.WAIT_SECONDS, 120)

    def test_the_stand_in_waits_the_program_wait_plus_its_margin(self):
        import std_standin
        sent = []

        class Port:
            def call(self, name, arguments, seconds):
                sent.append(seconds)
                raise RuntimeError("stop here")
        server = std_standin.Standin.__new__(std_standin.Standin)
        server.settings = {"folder": "/run/osd", "slots": ps.SLOTS, "wait_seconds": ps.WAIT_SECONDS}
        server.port, server.desktop = Port(), dc
        with self.assertRaises(Exception):
            server.step(1, "computer_use", {"code": "pass"})
        self.assertEqual(sent, [ps.WAIT_SECONDS + std_standin.STEP_MARGIN])


class SessionAbi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="osd-abi-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.guest, self.log = self.tmp / "guest", self.tmp / "harness.jsonl"
        self.guest.mkdir()
        (self.tmp / "harness.py").write_text(HARNESS)

    def session(self, name, *port_args):
        settings = {"profile": "raw", "agent": "classic", "pins": "/unused/pins.json", "home": str(self.tmp), "model": "m",
                    "key": "k", "base_url": "http://relay.invalid"}
        server = {"command": sys.executable, "args": ["-I", str(self.tmp / "harness.py"), str(self.guest),
                  str(self.log), *port_args], "env": {"NULLIUS_MCP_AT": "at-token", "OTHER": "dropped"}, "cwd": str(self.tmp)}
        (self.tmp / name).mkdir()
        return ps.PortableSession(settings, {}, {"port_client": pc, "desktop_code": dc}, self.tmp, server,
                                  self.tmp / name)

    def calls(self, tool):
        log = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [e["args"] for e in log if e.get("tool") == tool], log

    def records(self, session):
        """Terminal records without their timestamps; any payload or response text fails the key check."""
        rows = [json.loads(line) for line in (session.state / ps.TERMINAL_LOG).read_text().splitlines()]
        for row in rows:
            self.assertLessEqual(set(row), {"t", "type", "end", "acknowledged", "cause", "questions_asked", "questions_approved"})
        return [{k: v for k, v in row.items() if k != "t"} for row in rows]

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_open_stages_and_commits_through_the_actual_port(self):
        data, s = runtime_archive(), self.session("state")
        fake = types.ModuleType("std_common")  # pins/runtime glue is outside these files
        fake.pinned_bytes = lambda pins, *where: KEEPER
        fake.pack_archive = lambda pins: (data, "runtime.tar", hashlib.sha256(data).hexdigest())
        fake.unpack_runtime = lambda *_: sys.executable

        async def describe():  # the real --describe needs the pinned openSkydive runtime
            return ["-m", "computer_use_mcp"]

        async def scenario():
            s._describe = describe
            try:
                with mock.patch.dict(sys.modules, {"std_common": fake}):
                    await s.open()
                with socket.socket(socket.AF_UNIX) as client:  # release the resident test keeper
                    client.connect(str(self.guest / "driver.sock"))
                await s._commit("done", "SUMMARY-TEXT")
            finally:
                await s.close()

        asyncio.run(scenario())
        g, (steps, log), prepares = str(self.guest), self.calls("step"), self.calls("prepare")[0]
        self.assertEqual(log[0]["env"], {"NULLIUS_MCP_AT": "at-token", "PATH": "/usr/bin:/bin", "OTHER": None})
        self.assertEqual([a["path"] for a in self.calls("upload")[0]], [g + "/keeper.py"] * 2 + [g + "/runtime.tar"] * 2)
        self.assertEqual([a.get("files") for a in prepares], [[g + "/unpack-result.json"], [g + "/start-result.json"]])
        self.assertEqual(steps, [{"actions": [], "end": "done", "response": "SUMMARY-TEXT"}])  # setup spends no step
        self.assertTrue((self.guest / "bundle/runtime/bin/python").is_symlink())
        spec = json.loads((s.state / "port.json").read_text())
        self.assertEqual((sorted(spec), spec["env"]["NULLIUS_MCP_AT"]), (["args", "command", "cwd", "env"], "at-token"))
        self.assertEqual(json.loads((s.state / "settings.json").read_text()),
                         {"folder": g, "slots": 8, "wait_seconds": ps.WAIT_SECONDS})
        self.assertEqual(self.records(s), [{"type": "end_submitted", "end": "done", "questions_asked": 0, "questions_approved": 0},
                                           {"type": "end_step", "end": "done", "acknowledged": True, "cause": "acknowledged"}])
        self.assertEqual(s.response, "SUMMARY-TEXT")


    def opened(self, *port_args):
        data, s = runtime_archive(), self.session("state", *port_args)
        fake = types.ModuleType("std_common")
        fake.pinned_bytes = lambda pins, *where: KEEPER
        fake.pack_archive = lambda pins: (data, "runtime.tar", hashlib.sha256(data).hexdigest())
        fake.unpack_runtime = lambda *_: sys.executable

        async def describe():
            return ["-m", "computer_use_mcp"]

        async def scenario():
            s._describe = describe
            try:
                with mock.patch.dict(sys.modules, {"std_common": fake}):
                    await s.open()
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(str(self.guest / "driver.sock"))
                await s._commit("done", "SUMMARY-TEXT")
            finally:
                await s.close()
        asyncio.run(scenario())
        return s

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_two_step_budget_opens_and_keeps_the_end_step(self):
        s = self.opened("2")
        self.assertEqual(self.calls("step")[0], [{"actions": [], "end": "done", "response": "SUMMARY-TEXT"}])
        self.assertEqual(s.response, "SUMMARY-TEXT")

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_a_budget_spent_by_setup_is_refused_at_open(self):
        with self.assertRaises(ps.SessionError) as got:
            self.opened("2", "1")                  # two prepares spend both steps: none is left to act
        self.assertEqual(got.exception.failure, ps.Failure.BUDGET)
        self.assertEqual(self.calls("step")[0], [])

    def exhausted(self, outcome, steps="1"):
        """Open on a one-step budget, spend it on one acting step, then end with ``outcome``."""
        data, s = runtime_archive(), self.session("state", steps)
        fake = types.ModuleType("std_common")
        fake.pinned_bytes = lambda pins, *where: KEEPER
        fake.pack_archive = lambda pins: (data, "runtime.tar", hashlib.sha256(data).hexdigest())
        fake.unpack_runtime = lambda *_: sys.executable

        async def describe():
            return ["-m", "computer_use_mcp"]

        async def scenario():
            s._describe = describe
            try:
                with mock.patch.dict(sys.modules, {"std_common": fake}):
                    await s.open()
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(str(self.guest / "driver.sock"))
                await s._pcall("call", "step", {"actions": []}, 30)          # the agent's one acting step
                await s._commit(outcome, "SUMMARY-TEXT")
            finally:
                await s.close()
        asyncio.run(scenario())
        return s

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_done_after_the_last_step_ends_with_nothing_sent(self):
        s = self.exhausted("done")
        self.assertEqual(self.calls("step")[0], [{"actions": []}])           # no end step past the budget
        self.assertEqual(self.records(s), [{"type": "end_not_sent", "end": "done", "cause": "budget_exhausted",
                                            "questions_asked": 0, "questions_approved": 0}])
        self.assertEqual(s.response, "SUMMARY-TEXT")

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_infeasible_after_the_last_step_claims_no_fail(self):
        s = self.exhausted("infeasible")
        self.assertEqual(self.calls("step")[0], [{"actions": []}])
        self.assertEqual(self.records(s), [{"type": "end_not_sent", "end": "fail", "cause": "fail_not_sent",
                                            "questions_asked": 0, "questions_approved": 0}])

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_an_end_is_still_sent_while_a_step_is_left(self):
        s = self.exhausted("done", steps="2")
        self.assertEqual(self.calls("step")[0], [{"actions": []},
                                                 {"actions": [], "end": "done", "response": "SUMMARY-TEXT"}])
        self.assertEqual([r["type"] for r in self.records(s)], ["end_submitted", "end_step"])

    @unittest.skipIf(os.geteuid() == 0, "desktop_code programs refuse root")
    def test_support_archive_is_staged_and_linked_for_the_keeper(self):
        data, s = runtime_archive(), self.session("state")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            lib = tarfile.TarInfo("lib/libexample.so.1.0")
            lib.size = 4
            tar.addfile(lib, io.BytesIO(b"\x7fELF"))
            link = tarfile.TarInfo("lib/libexample.so.1")
            link.type, link.linkname = tarfile.SYMTYPE, "libexample.so.1.0"
            tar.addfile(link)
        support = buf.getvalue()
        (self.tmp / "placed" / "support").mkdir(parents=True)
        (self.tmp / "placed" / "support" / "support.tar").write_bytes(support)
        s.settings["pins"] = str(self.tmp / "placed" / "pins.json")  # support resolves beside pins.json
        s.pins = {"support": {"dir": "support", "sha256": hashlib.sha256(support).hexdigest()}}
        fake = types.ModuleType("std_common")
        fake.pinned_bytes = lambda pins, *where: KEEPER
        fake.pack_archive = lambda pins: (data, "runtime.tar", hashlib.sha256(data).hexdigest())
        fake.unpack_runtime = lambda *_: sys.executable

        async def describe():
            return ["-m", "computer_use_mcp"]

        async def scenario():
            s._describe = describe
            try:
                with mock.patch.dict(sys.modules, {"std_common": fake}):
                    await s.open()
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(str(self.guest / "driver.sock"))
            finally:
                await s.close()

        asyncio.run(scenario())
        g = str(self.guest)
        prepares = self.calls("prepare")[0]
        self.assertEqual([a.get("files") for a in prepares],
                         [[g + "/unpack-result.json"], [g + "/support-result.json"], [g + "/start-result.json"]])
        self.assertEqual(self.calls("step")[0], [])  # setup spends no step
        self.assertTrue((self.guest / "support/lib/libexample.so.1").is_symlink())
        env = json.loads((self.guest / "keeper-env.json").read_text())
        self.assertEqual(env, {"LD_LIBRARY_PATH": g + "/support/lib", "GI_TYPELIB_PATH": g + "/support/typelib",
                               "COMPUTER_USE_PYTHON": g + "/bundle/runtime/bin/python3", "PYTHONSAFEPATH": "1",
                               "PYTHONNOUSERSITE": "1", "DISPLAY": env["DISPLAY"] or ":0"})
        self.assertEqual(env["DISPLAY"], ":0")  # defaulted from the desktop environment when absent
        stages = [json.loads(l)["stage"] for l in (s.state / "session-stages.jsonl").read_text().splitlines()]
        self.assertEqual(stages[-3:], ["support_unpack", "keeper_start", "ready"])

    def test_setup_after_the_first_step_is_refused(self):
        s = self.session("state")
        s._port = pc.Port(**s._port_spec()).open()
        self.addCleanup(lambda: asyncio.run(s.close()))
        s._schema = s._port.schemas["step"]
        s._port.call("step", {"actions": []}, 30)  # the task has started
        out = str(self.guest / "late.json")
        with self.assertRaises(ps.SessionError) as caught:
            asyncio.run(s._act(lambda: dc.unpack_code({"archive": "0" * 64}, out, out + ".d", [], {}, out, 5), out, 5))
        self.assertIs(caught.exception.failure, ps.Failure.STAGE)
        self.assertFalse(os.path.exists(out + ".d"))  # the refused setup program never ran
        s._stage = "upload"
        with self.assertRaises(ps.SessionError):
            asyncio.run(s._pcall("upload", b"late", str(self.guest / "late.bin")))
        rows = [json.loads(l) for l in (s.state / "session-stages.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["failure"], "refused_window_closed")  # the class only, never the words or path
        self.assertNotIn("late.bin", (s.state / "session-stages.jsonl").read_text())

    def test_terminal_refusal_is_recorded_without_payload(self):
        s = self.session("state")
        s._port = pc.Port(**s._port_spec()).open()
        self.addCleanup(lambda: asyncio.run(s.close()))
        s._schema = schema = s._port.schemas["step"]
        self.assertTrue(ps.step_schema_ok(schema))
        props = {k: v for k, v in schema["properties"].items() if k != "files"}
        self.assertFalse(ps.step_schema_ok({**schema, "properties": props}))
        self.assertFalse(ps.step_schema_ok({**schema, "required": ["actions", "seq"]}))
        with self.assertRaises(ps.SessionError) as caught:
            asyncio.run(s._commit("infeasible", "INFEASIBLE-SUMMARY"))
        self.assertIs(caught.exception.failure, ps.Failure.TERMINAL)
        self.assertEqual(self.records(s), [{"type": "end_submitted", "end": "fail", "questions_asked": 0, "questions_approved": 0},
                                           {"type": "end_step", "end": "fail", "acknowledged": False, "cause": "refused"}])
        self.assertEqual(self.calls("step")[0], [{"actions": [], "end": "fail", "response": "INFEASIBLE-SUMMARY"}])
        self.assertIsNone(s.response)

if __name__ == "__main__":
    unittest.main()
