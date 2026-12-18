import asyncio, base64, json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portable_session as ps  # noqa: E402


class FakeProc:
    def __init__(self):
        self.returncode, self.killed = None, 0

    def kill(self):
        self.killed, self.returncode = self.killed + 1, -9


class FakePort:
    def __init__(self):
        self.proc, self.closed = FakeProc(), 0

    def close(self):
        self.closed += 1


def make(state):
    s = {"model": "claude-haiku-5-5", "key": "nullius-relay", "profile": "raw", "agent": "classic",
         "base_url": "http://127.0.0.1:9/", "pins": "pins.json", "home": state}
    return ps.PortableSession(s, {}, {"port_client": None, "desktop_code": None}, state,
                              {"command": "true", "args": [], "env": {}, "cwd": None}, state)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


class PortableSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_open_budget_floor_is_one_step(self):
        self.assertFalse(hasattr(ps, "RESERVE"))   # no step held back: an end is sent only while one is left
        for steps in (1, 2, 3, 8, 100):
            self.assertTrue(ps.open_budget_ok(steps), steps)
        for steps in (None, True, 1.0, "8", 0, -3):
            self.assertFalse(ps.open_budget_ok(steps), steps)

    def test_an_exhausted_end_loses_to_an_earlier_cancel_and_records_nothing(self):
        s = make(self.state)
        s._schema = {"properties": {"end": {"enum": ["done", "fail"]}}}

        async def info(*_args, **_kw):
            return {"steps_left": 0}
        s._pcall = info
        s._cancelled = True
        with self.assertRaises(ps.SessionError) as got:
            asyncio.run(s._commit("done", "SUMMARY"))
        self.assertEqual(got.exception.failure, ps.Failure.CANCELLED)
        self.assertFalse((self.state / ps.TERMINAL_LOG).exists())
        self.assertIsNone(s.response)
        self.assertTrue(s.cancel())               # nothing was committed: the cancel still wins

    def test_a_bool_is_no_drive_budget(self):
        s = make(self.state)
        s._staged = True

        async def info(*_args, **_kw):
            return {"steps_left": True}
        s._pcall = info
        with self.assertRaises(ps.SessionError) as got:
            asyncio.run(s._drive("task"))
        self.assertEqual(got.exception.failure, ps.Failure.BUDGET)

    def test_no_guard_reader_is_left(self):
        # Nothing on the standard path writes guard-stop.json since in-VM policing went off; its reader is gone too.
        self.assertFalse(hasattr(ps, "read_guard") or hasattr(ps, "GUARD_REASONS"))
        self.assertNotIn("ACTION_LIMIT", ps.Failure.__members__)

    def test_the_standin_marker_is_a_record_and_a_leftover_process_still_fails(self):
        # The stand-in's lifecycle marker no longer turns a finished task into an integrity error; a process of the
        # bridge's group still alive when the end would be sent does (plumbing).
        class Stdin:
            def close(self):
                pass

        class Bridge:
            pid, returncode, stdin = 4242, 0, Stdin()

            async def communicate(self):
                return b"", b""

        async def send(_message):
            return None
        for marker, leftover, want in ((None, False, None), (".unclean", False, None), (".active", False, None),
                                       (None, True, ps.Failure.INTEGRITY)):
            with self.subTest(marker=marker, leftover=leftover):
                state = self.state / f"case-{marker}-{leftover}"
                state.mkdir()
                if marker:
                    (state / f"standin-lifecycle-{'a' * 32}{marker}").touch()
                s = make(state)
                s._proc, s._send = Bridge(), send
                saved = ps._killpg
                ps._killpg = lambda _pgid, _sig: leftover
                try:
                    if want is None:
                        self.assertIsNone(asyncio.run(s._stop_bridge()))
                    else:
                        with self.assertRaises(ps.SessionError) as got:
                            asyncio.run(s._stop_bridge())
                        self.assertIs(got.exception.failure, want)
                finally:
                    ps._killpg = saved

    def test_result_and_end_enum(self):
        ok = {"is_error": False, "files": {"/r": b64(b'{"ok":true}')}}  # desktop_code.done(True), byte for byte
        self.assertTrue(ps.result_ok(ok, "/r"))
        self.assertFalse(ps.result_ok({**ok, "is_error": True}, "/r"))
        self.assertFalse(ps.result_ok({"is_error": False, "files": {"/r": b64(b'{"ok": 1}')}}, "/r"))
        self.assertFalse(ps.result_ok({"is_error": False, "files": {"/r": b64(b'{"ok": true}')}}, "/r"))
        self.assertEqual(ps.end_enum({"properties": {"end": {"enum": ["done", "fail"]}}}), ("done", "fail"))

    def test_cancel_wins_then_close_is_idempotent(self):
        sess, port = make(self.state), FakePort()
        sess._port = port
        self.assertTrue(sess.cancel())
        self.assertTrue(sess.cancel())
        self.assertEqual(port.proc.killed, 1)
        with self.assertRaises(ps.SessionError) as cm:
            asyncio.run(sess.run("x"))
        self.assertIs(cm.exception.failure, ps.Failure.CANCELLED)
        asyncio.run(sess.close())
        asyncio.run(sess.close())
        self.assertEqual(port.closed, 1)
        self.assertTrue((self.state / "closing").exists())

    def test_cancel_loses_after_commit(self):
        sess = make(self.state)
        sess._committed = True
        self.assertFalse(sess.cancel())
