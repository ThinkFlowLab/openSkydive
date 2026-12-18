"""The keeper after a call that outruns its time, or a driver that ends during a call (keeper.RESET, CUT, ENDED,
FINAL, LATE; BENCHMARK DEPARTURE).

A cut call is first reset by the same driver (computer_use_reset); only if that is not confirmed, or the driver ended,
are the driver and its code worker ended, never their process group, and a new driver started. The apps the SDK
opened (in that group: 8f79c0b starts the worker and what it opens without a session of their own) survive both.
Nothing is sent twice; after MAX_RESTARTS, or a restart that fails, the keeper stops as before. A fake stdio MCP server
stands in for the driver; no desktop."""
import json
import os
import re
import socket
import struct
import sys
import tempfile
import textwrap
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import keeper  # noqa: E402

# The code worker, as the SDK starts it: a child of the server whose command holds driver_exec (session.py). It
# starts an "app" as Gio's launch does: its own child, no session of its own (or, with GROUP, as patch 0003 has it:
# the worker leads its own group, the app is opened from a helper that leads its own session, and the code leaves a
# process in the worker's group). It records the pids and waits.
WORKER = textwrap.dedent(r'''
    import json, os, subprocess, sys, time
    LOG, GROUP = sys.argv[1], sys.argv[2] == "1"
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=GROUP)
    left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"]) if GROUP else None
    with open(LOG, "a") as f:
        f.write(json.dumps({"event": "worker", "pid": os.getpid(), "app": app.pid,
                            "left": left.pid if left else None}) + "\n")
    time.sleep(600)
''')

# One fake driver per start. It logs each start and each tools/call it receives, with its pid. Calls run in threads,
# so that a computer_use_reset is answered while a cut call is still running, as the SDK server does. The code worker
# is started at the first computer_use call (as the SDK starts it). code "sleep" waits until a reset (then answers
# late, under its own id) or 600 s; "die" exits mid-call; "deaf" stops reading input; anything else answers at once.
# RESET: "ok" (the worker is killed by pid, as the SDK's reset does, and the call ends), "error" (isError), "hang".
# FAIL_AFTER: starts after that many exit before the handshake. DELAY: later starts wait so long before answering.
FAKE = textwrap.dedent(r'''
    import json, os, subprocess, sys, threading, time
    LOG, FAIL_AFTER, RESET, WORKER, GROUP, DELAY = (sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4],
                                                     sys.argv[5], float(sys.argv[6]))
    lock = threading.Lock()
    def note(**kw):
        with lock, open(LOG, "a") as f:
            f.write(json.dumps({"pid": os.getpid(), **kw}) + "\n")
    def send(rid, result):
        with lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}) + "\n")
            sys.stdout.flush()
    starts = sum(1 for line in open(LOG) if '"start"' in line) if os.path.exists(LOG) else 0
    note(event="start")
    if FAIL_AFTER and starts >= FAIL_AFTER:
        sys.exit(1)
    if starts and DELAY:
        time.sleep(DELAY)
    worker, reset = None, threading.Event()
    def call(rid, code):
        global worker
        if worker is None:
            # driver_exec.py: a plain child (8f79c0b), or the leader of its own session (patch 0003)
            worker = subprocess.Popen([sys.executable, WORKER, LOG, GROUP], start_new_session=GROUP == "1")
        if code == "sleep":
            if reset.wait(600):
                send(rid, {"content": [{"type": "text", "text": "interrupted"}], "isError": True})  # late, own id
            return
        if code == "die":
            os._exit(1)
        send(rid, {"content": [{"type": "text", "text": "ok %s %d" % (code[:20], os.getpid())}], "isError": False})
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            send(msg["id"], {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "f", "version": "1"}})
        elif method == "tools/list":
            send(msg["id"], {"tools": [{"name": "computer_use"}, {"name": "computer_use_reset"}]})
        elif params.get("name") == "computer_use_reset":
            note(event="reset", mode=RESET)
            if RESET == "ok":
                if worker is not None:
                    worker.kill()   # 8f79c0b's reset: the worker's pid only
                    worker.wait()
                    worker = None
                reset.set()
                send(msg["id"], {"content": [{"type": "text", "text": "Execution session cleared."}]})
                reset = threading.Event()
            elif RESET == "error":
                send(msg["id"], {"content": [{"type": "text", "text": "Native cleanup: pending."}], "isError": True})
        else:
            code = (params.get("arguments") or {}).get("code")
            note(event="call", code=code[:20])
            threading.Thread(target=call, args=(msg["id"], code), daemon=True).start()
            if code == "deaf":
                time.sleep(600)   # answers this call, then stops reading its input
''')


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is not alive
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(") ", 1)[1][0] != "Z"
    except OSError:
        return False
    return True


class KeeperRestart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.log = os.path.join(self.dir, "driver.log")
        self.script = os.path.join(self.dir, "fake.py")
        self.worker = os.path.join(self.dir, "driver_exec.py")
        for path, text in ((self.script, FAKE), (self.worker, WORKER)):
            with open(path, "w") as f:
                f.write(text)
        self.addCleanup(self.reap)

    def reap(self):
        for row in self.rows():
            for key in ("pid", "app", "left"):
                pid = row.get(key)
                if pid and alive(pid):
                    try:
                        os.kill(pid, 9)
                    except OSError:
                        pass

    def argv(self, fail_after=0, reset="ok", group=False, delay=0.0):
        return [sys.executable, "-I", self.script, self.log, str(fail_after), reset, self.worker,
                "1" if group else "0", str(delay)]

    def rows(self, event=None):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            rows = [json.loads(line) for line in f if line.strip()]
        return [r for r in rows if event is None or r["event"] == event]

    def start(self, seconds=2.0, reset_seconds=0.5, restart_seconds=0.8, restarts=True, **fake):
        argv = self.argv(**fake)
        child = keeper.Child(argv)
        self.assertTrue(keeper.handshake(child, 5))
        srv = keeper.bind(self.dir)
        out = {"holder": [child]}
        thread = threading.Thread(target=lambda: out.setdefault("child", keeper.serve(
            srv, child, seconds, argv if restarts else None, reset_seconds, restart_seconds, out["holder"])),
            daemon=True)
        thread.start()
        self.addCleanup(srv.close)
        return thread, out

    def connect(self, code):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(os.path.join(self.dir, "driver.sock"))
        s.sendall(json.dumps({"name": "computer_use", "arguments": {"code": code}}).encode() + b"\n")
        return s

    def answer(self, s, wait=15.0):
        s.settimeout(wait)
        head = b""
        while len(head) < 4:
            head += s.recv(4 - len(head))
        size, body = struct.unpack(">I", head)[0], b""
        while len(body) < size:
            body += s.recv(size - len(body))
        s.close()
        return json.loads(body)

    def call(self, code, wait=15.0):
        return self.answer(self.connect(code), wait)

    def text(self, result):
        return result["content"][0]["text"]

    def note(self, result, template, **fields):
        """The note ``template`` with its seconds, whatever they were (a call queued behind a restart gets less)."""
        text = self.text(result)
        pattern = re.escape(template.format(seconds=12345.5, **fields)).replace("12345\\.5", r"([0-9.]+)")
        found = re.fullmatch(pattern, text)
        self.assertIsNotNone(found, text)
        return float(found.group(1))

    def worker_rows(self):
        deadline = time.monotonic() + 5
        while not self.rows("worker") and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.rows("worker")

    def gone(self, pid, seconds=3.0):
        deadline = time.monotonic() + seconds
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        return not alive(pid)

    # --- the reset path: the same driver, the apps untouched ---

    def test_a_cut_call_is_reset_by_the_same_driver_and_nothing_else_is_ended(self):
        thread, out = self.start(seconds=2.0, reset_seconds=0.5)
        self.assertEqual(self.text(self.call("a")).split()[:2], ["ok", "a"])
        worker = self.worker_rows()[0]
        began = time.monotonic()
        cut = self.call("sleep")
        took = time.monotonic() - began
        self.assertTrue(cut["isError"])
        self.assertEqual(self.text(cut), keeper.RESET.format(seconds=1.5))   # the code's own time: 2.0 - 0.5
        self.assertIn(keeper.RESET_SAID, self.text(cut))
        self.assertLess(took, 2.0 + 0.3)                                      # the note comes within --call-seconds
        after = self.call("b")
        server = self.rows("start")
        self.assertEqual(len(server), 1)                                      # no restart
        self.assertEqual(self.text(after), "ok b %d" % server[0]["pid"])      # the late "interrupted" was dropped
        self.assertTrue(self.gone(worker["pid"]))                             # the cut call's worker: reset
        self.assertTrue(alive(worker["app"]))                                 # the app it opened: still running
        self.assertEqual([r["code"] for r in self.rows("call")], ["a", "sleep", "b"])   # nothing sent twice
        self.assertEqual(len(self.rows("reset")), 1)
        self.assertTrue(thread.is_alive())

    def test_resets_are_not_restarts(self):
        thread, _ = self.start(seconds=1.0, reset_seconds=0.3)
        for _ in range(keeper.MAX_RESTARTS + 2):
            self.assertEqual(self.text(self.call("sleep")), keeper.RESET.format(seconds=0.7))
        self.assertEqual(self.text(self.call("c")).split()[:2], ["ok", "c"])
        self.assertEqual(len(self.rows("start")), 1)

    # --- the restart path: the server and its worker only ---

    def check_restart_kept_the_app(self, note):
        worker = self.worker_rows()[0]
        old = self.rows("start")[0]["pid"]
        after = self.call("b")
        starts = self.rows("start")
        self.assertEqual(len(starts), 2)
        self.assertEqual(self.text(after), "ok b %d" % starts[1]["pid"])
        self.assertTrue(self.gone(old))                                       # the old server
        self.assertTrue(self.gone(worker["pid"]))                             # its code worker
        self.assertTrue(alive(worker["app"]))                                 # not the app it opened
        self.assertEqual([r["code"] for r in self.rows("call")], ["a", note, "b"])

    def test_a_reset_not_confirmed_restarts_the_driver_and_keeps_the_apps(self):
        self.start(seconds=2.0, reset_seconds=0.5, reset="error")
        self.call("a")
        cut = self.call("sleep")
        self.assertEqual(self.text(cut), keeper.CUT.format(seconds=1.5))
        self.check_restart_kept_the_app("sleep")

    def test_a_reset_that_does_not_answer_restarts_the_driver_in_time(self):
        self.start(seconds=2.0, reset_seconds=0.5, reset="hang")
        self.call("a")
        began = time.monotonic()
        cut = self.call("sleep")
        self.assertLess(time.monotonic() - began, 2.0 + 0.3)
        self.assertEqual(self.text(cut), keeper.CUT.format(seconds=1.5))
        self.check_restart_kept_the_app("sleep")

    def test_a_driver_that_ends_during_a_call_is_restarted_and_its_orphaned_worker_ended(self):
        self.start(seconds=5.0)
        self.call("a")
        time.sleep(1.2)                                                       # the keeper has seen the worker
        self.assertEqual(self.text(self.call("die")), keeper.ENDED)
        self.check_restart_kept_the_app("die")

    def test_a_driver_that_ends_in_the_call_that_started_its_worker_has_that_worker_ended(self):
        # The worker is started by this very call and the server ends at once: found by the server's session.
        self.start(seconds=5.0)
        self.assertEqual(self.text(self.call("die")), keeper.ENDED)
        worker = self.worker_rows()[0]
        self.assertTrue(self.gone(worker["pid"]))
        self.assertTrue(alive(worker["app"]))
        self.assertEqual(self.text(self.call("b")).split()[:2], ["ok", "b"])

    def test_with_patch_0003_the_workers_own_group_is_ended_and_the_app_kept(self):
        self.start(seconds=2.0, reset_seconds=0.5, reset="error", group=True)
        self.call("a")
        worker = self.worker_rows()[0]
        self.assertEqual(os.getpgid(worker["pid"]), worker["pid"])
        self.assertEqual(self.text(self.call("sleep")), keeper.CUT.format(seconds=1.5))
        self.check_restart_kept_the_app("sleep")
        self.assertTrue(self.gone(worker["left"]))                           # what the code left in its group

    def test_after_max_restarts_the_next_cut_is_final_and_the_keeper_stops(self):
        thread, out = self.start(seconds=1.0, reset_seconds=0.3, reset="error")
        self.call("a")
        app = self.worker_rows()[0]["app"]
        for _ in range(keeper.MAX_RESTARTS):
            self.assertLessEqual(self.note(self.call("sleep"), keeper.CUT), 0.7)
        self.assertLessEqual(self.note(self.call("sleep"), keeper.FINAL, restarts=keeper.MAX_RESTARTS), 0.7)
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.rows("start")), 1 + keeper.MAX_RESTARTS)
        for row in self.rows("start") + self.rows("worker"):
            self.assertTrue(self.gone(row["pid"]))                            # every server and worker
        self.assertTrue(alive(app))

    def test_a_restart_that_fails_stops_the_keeper(self):
        thread, out = self.start(seconds=1.0, reset_seconds=0.3, reset="error", fail_after=1)
        self.call("a")
        app = self.worker_rows()[0]["app"]
        self.assertEqual(self.text(self.call("sleep")), keeper.CUT.format(seconds=0.7))
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(out["child"])
        self.assertIsNone(out["holder"][0])
        for row in self.rows("start"):
            self.assertTrue(self.gone(row["pid"]))
        self.assertTrue(alive(app))

    def test_a_restart_gets_its_seconds_in_all(self):
        # Each later start waits 5 s before it answers initialize: the restart ends at restart_seconds, not later.
        thread, _ = self.start(seconds=2.0, reset_seconds=0.5, restart_seconds=0.8, reset="error", delay=5.0)
        self.call("sleep")
        began = time.monotonic()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - began, 0.8 + 1.0)

    def test_without_restarts_a_cut_stops_as_before(self):
        thread, _ = self.start(seconds=0.5, restarts=False)
        self.assertEqual(self.call("sleep"), keeper.FAILURE)
        thread.join(10)
        self.assertFalse(thread.is_alive())

    # --- r6 S2: a call that waited for a restart ---

    def test_a_call_whose_program_gave_up_during_a_restart_is_not_run(self):
        self.start(seconds=2.0, reset_seconds=0.5, restart_seconds=1.5, reset="error", delay=0.8)
        self.call("a")
        cut = self.connect("sleep")
        time.sleep(1.8)                                                       # the cut's note is sent at ~2 s
        waiting = self.connect("late")                                        # queued during the restart
        self.assertEqual(self.text(self.answer(cut)), keeper.CUT.format(seconds=1.5))
        waiting.close()                                                       # its program gives up
        self.assertEqual(self.text(self.call("c")).split()[:2], ["ok", "c"])
        self.assertEqual([r["code"] for r in self.rows("call")], ["a", "sleep", "c"])   # "late" never ran

    def test_a_call_queued_during_a_restart_gets_what_is_left_of_its_time(self):
        self.start(seconds=2.0, reset_seconds=0.5, restart_seconds=1.0, reset="error", delay=0.6)
        self.call("a")
        cut = self.connect("sleep")
        self.assertEqual(self.text(self.answer(cut)), keeper.CUT.format(seconds=1.5))
        noted = time.monotonic()
        queued = self.connect("sleep")                                        # during the restart (~0.6 s)
        text = self.text(self.answer(queued))
        answered = time.monotonic() - noted
        self.assertLess(answered, 2.0 + 0.3)              # within --call-seconds of the note it followed
        seconds = float(text.split("Stopped after ", 1)[1].split(" s:", 1)[0])
        self.assertLess(seconds, 1.5 - 0.3)                # less than a full call's time: the restart took some
        self.assertGreater(seconds, 0)

    # --- r6 N4: a server that stops reading its input ---

    def test_a_driver_that_stops_reading_cannot_hold_the_keeper(self):
        self.start(seconds=1.5, reset_seconds=0.3, reset="ok")
        self.assertEqual(self.text(self.call("deaf")).split()[:2], ["ok", "deaf"])   # then it stops reading
        began = time.monotonic()
        big = self.call("x" * (512 << 10))                                   # larger than a pipe's buffer: blocks
        self.assertLess(time.monotonic() - began, 1.5 + 0.5)                 # answered in time all the same
        self.assertEqual(self.text(big), keeper.CUT.format(seconds=1.2))     # its reset could not be sent either
        self.assertEqual(self.text(self.call("c")).split()[:2], ["ok", "c"])  # on the new driver

    def test_the_notes(self):
        self.assertIn("Stopped after 105 s:", keeper.CUT.format(seconds=105))
        for text in (keeper.RESET.format(seconds=105), keeper.CUT.format(seconds=105), keeper.ENDED,
                     keeper.FINAL.format(seconds=105, restarts=3)):
            self.assertTrue(text.startswith("Stopped"))
            self.assertNotIn("transport failure", text)
        self.assertNotIn("restart", keeper.RESET)
        self.assertTrue(keeper.LATE.startswith("Not run"))
        # The timing a run uses leaves a call queued behind a restart time to run (main refuses settings that do not).
        self.assertGreater(110 - keeper.RESTART_SECONDS - keeper.RESET_SECONDS, 0)
        self.assertEqual(keeper.RESET_SECONDS, 5.0)   # the product's own wait for a reset (code_loop.RESET_WAIT)


if __name__ == "__main__":
    unittest.main()
