"""BENCHMARK DEPARTURE, against the REAL ACP client of the Nullius checkout in OSD_NULLIUS_APP: openSkydive's
questions reach the client as session/request_permission, and its answer comes back.

The client is that checkout's own ``nullius.standard.protocols.acp.Client``, imported by absolute path with
bytecode writing off (nothing is written into the checkout). It starts ``acp_permission_harness.py``, which runs the
real acp_agent serve loop over real stdio with a stand-in session that raises two questions. Its trajectory is
rendered with the checkout's own ``job.trajectory_from_events``. Local processes and pipes only: no desktop, model or
network."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True                       # never a __pycache__ in the checkout, even without -B
#: A Nullius checkout's app/ folder (927fbb5b or later), read only; unset, these tests are skipped.
PIN = Path(os.environ["OSD_NULLIUS_APP"]) if os.environ.get("OSD_NULLIUS_APP") else None
HARNESS = Path(__file__).resolve().parent / "acp_permission_harness.py"
TITLES = ["Take over the mouse and keyboard to click", "Submit the form by pressing Enter"]
# Questions as a bridge could emit them: edge whitespace, quotes, escapes, markup, non-ASCII, a line separator, a NUL,
# a lone surrogate. Each must reach Nullius as the title exactly, code point for code point.
AWKWARD = [["  Submit \"Q3 report\" to ops?\n\tthen press Enter  ", "Submit"],
           ["Envoyer « résumé.pdf » — 支付 💳 \\ </script> {\"a\": [1]} \u2028\u0000 end", "Envoyer"],
           ["\ud83d alone, and   three spaces", " Skip? "]]

if PIN is not None and (PIN / "nullius" / "standard" / "protocols" / "acp.py").is_file():
    sys.path.insert(0, str(PIN))
    from nullius.standard.protocols import acp       # noqa: E402
    from nullius.standard.runner import job          # noqa: E402
else:                                                # pragma: no cover - no Nullius checkout given
    acp = job = None


def permissions(events):
    return [e["update"] for e in events if e["update"].get("sessionUpdate") == "permission"]


@unittest.skipIf(acp is None, "set OSD_NULLIUS_APP to a Nullius checkout's app/ folder (927fbb5b or later) to run")
class RealNulliusClient(unittest.TestCase):
    def setUp(self):
        self.assertTrue(Path(acp.__file__).resolve().is_relative_to(PIN.resolve()), acp.__file__)
        self.assertEqual(acp.PROTOCOL_VERSION, 1)
        tmp = tempfile.TemporaryDirectory(prefix="osd-acp-perm-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "scratch").mkdir(mode=0o700)
        self.result = self.tmp / "result.json"

    def client(self, cls=None, grant=True, questions=None):
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "OSD_TEST_RESULT": str(self.result),
               "OSD_TEST_SCRATCH": str(self.tmp / "scratch")}
        if questions is not None:
            (self.tmp / "questions.json").write_text(json.dumps(questions))
            env["OSD_TEST_QUESTIONS"] = str(self.tmp / "questions.json")
        c = (cls or acp.Client)([sys.executable, "-B", "-I", str(HARNESS)], env, str(self.tmp / "agent.log"),
                                cwd=str(self.tmp), grant=grant)
        self.addCleanup(c.close)
        c.start()
        sid = c.new_session(str(self.tmp), [{"name": "computer", "command": "/bin/true"}])
        return c, sid

    def record(self):
        return json.loads(self.result.read_text())

    def agent_log(self):
        return (self.tmp / "agent.log").read_text()

    def test_two_questions_in_one_task_a_run_client_grants_both_and_the_job_record_names_them(self):
        c, sid = self.client(grant=True)                 # what run.run builds for run and conform
        turn = c.prompt(sid, "Open it.", timeout=30)
        self.assertEqual(turn.stop, "end_turn")
        self.assertEqual(self.record()["answers"], [True, True])
        perms = permissions(turn.events)
        self.assertEqual([(p["granted"], p["toolCall"]) for p in perms], [
            (True, {"toolCallId": f"osd-q-{n}", "title": title, "kind": "other", "status": "pending"})
            for n, title in enumerate(TITLES, 1)])
        steps = job.trajectory_from_events(turn.events, [], {"name": "openskydive"}, "m", sid)["steps"]
        self.assertEqual([s["message"] for s in steps if s["source"] == "system"],
                         [f"granted permission: {title}" for title in TITLES])

    def test_a_client_that_does_not_grant_gets_skip_and_the_run_stays_healthy(self):
        c, sid = self.client(grant=False)
        turn = c.prompt(sid, "Open it.", timeout=30)
        self.assertEqual(turn.stop, "end_turn")                     # the turn ends normally, not as an error
        self.assertEqual(self.record()["answers"], [False, False])  # False is the product's Skip (portable_session)
        self.assertIsNone(c.p.poll())                               # the agent is still up and answering
        self.assertFalse(c.ended.is_set())
        self.assertEqual(self.agent_log(), "")                      # no failure, timeout or internal error logged
        self.assertEqual([p["granted"] for p in permissions(turn.events)], [False, False])
        steps = job.trajectory_from_events(turn.events, [], {"name": "openskydive"}, "m", sid)["steps"]
        self.assertEqual([s["message"] for s in steps if s["source"] == "system"],
                         [f"refused permission: {title}" for title in TITLES])

    def test_session_cancel_while_a_question_is_pending_ends_the_turn_and_declines_it(self):
        asked, release, late = threading.Event(), threading.Event(), threading.Event()

        class Holding(acp.Client):                       # the real client, holding its answer to the question
            def _serve(self, method, params):
                if method == "session/request_permission":
                    asked.set()
                    release.wait(30)                     # then answers allow, too late
                return super()._serve(method, params)

            def _answer(self, m):
                super()._answer(m)
                if m.get("method") == "session/request_permission":
                    late.set()
        c, sid = self.client(Holding, grant=True)

        def cancel():
            if asked.wait(30):
                c._send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
        threading.Thread(target=cancel, daemon=True).start()
        try:
            turn = c.prompt(sid, "Open it.", timeout=30)
        finally:
            release.set()
        self.assertTrue(late.wait(10))                   # the late allow reached the agent, which ignores it
        self.assertEqual(turn.stop, "cancelled")
        record = self.record()
        self.assertEqual(record["declined_on_cancel"], ["osd-1"])   # resolved as a decline by cancel_work
        self.assertEqual(record["answers"], ["cancelled"])          # never allowed; the second never asked
        self.assertEqual(permissions(turn.events), [])              # the held answer was not given in the turn

    def test_a_question_pending_when_the_client_times_the_turn_out_is_declined(self):
        asked, release = threading.Event(), threading.Event()

        class Silent(acp.Client):                        # the real client, never answering the question in time
            def _serve(self, method, params):
                if method == "session/request_permission":
                    asked.set()
                    release.wait(30)
                return super()._serve(method, params)

            def _answer(self, m):
                try:
                    super()._answer(m)
                except ValueError:                       # the client closed the agent's stdin at the timeout
                    pass
        c, sid = self.client(Silent, grant=True)
        try:
            with self.assertRaises(acp.Timeout):         # Nullius's own path: session/cancel, then close
                c.prompt(sid, "Open it.", timeout=2)
        finally:
            release.set()
        self.assertTrue(asked.is_set())
        record = self.record()
        self.assertEqual(record["declined_on_cancel"], ["osd-1"])
        self.assertEqual(record["answers"], ["cancelled"])

    def test_the_title_is_the_question_exactly(self):
        seen = []

        class Recording(acp.Client):
            def _serve(self, method, params):
                if method == "session/request_permission":
                    seen.append(params)
                return super()._serve(method, params)
        c, sid = self.client(Recording, grant=True, questions=AWKWARD)
        turn = c.prompt(sid, "Open it.", timeout=30)
        self.assertEqual(turn.stop, "end_turn")
        self.assertEqual(self.record()["answers"], [True] * len(AWKWARD))
        exact = lambda text: text.encode("utf-8", "surrogatepass")  # noqa: E731  code point for code point
        self.assertEqual([exact(p["toolCall"]["title"]) for p in seen], [exact(q) for q, _ in AWKWARD])
        self.assertEqual([exact(p["options"][0]["name"]) for p in seen], [exact(label) for _, label in AWKWARD])
        self.assertEqual([exact(p["toolCall"]["title"]) for p in permissions(turn.events)],
                         [exact(q) for q, _ in AWKWARD])                # as Nullius records it
        steps = job.trajectory_from_events(turn.events, [], {"name": "openskydive"}, "m", sid)["steps"]
        self.assertEqual([exact(s["message"]) for s in steps if s["source"] == "system"],
                         [exact("granted permission: " + q) for q, _ in AWKWARD])

    def test_a_response_with_another_id_is_ignored(self):
        allow = {"outcome": {"outcome": "selected", "optionId": "allow"}}

        class Noisy(acp.Client):                         # junk "allow" replies first, then the real answer
            seen = []

            def _serve(self, method, params):
                if method == "session/request_permission":
                    Noisy.seen.append(len(Noisy.seen))
                    for rid in ("osd-99", 1, ["osd-1"], None, {"id": "osd-1"}, "OSD-1", "osd-1 ", 1.0):
                        self._send({"jsonrpc": "2.0", "id": rid, "result": allow})
                    if len(Noisy.seen) == 1:
                        return {"outcome": {"outcome": "selected", "optionId": "reject"}}
                return super()._serve(method, params)
        c, sid = self.client(Noisy, grant=True)
        turn = c.prompt(sid, "Open it.", timeout=30)
        self.assertEqual(turn.stop, "end_turn")
        self.assertEqual(self.record()["answers"], [False, True])  # the first was rejected despite the junk allows


if __name__ == "__main__":
    unittest.main()
