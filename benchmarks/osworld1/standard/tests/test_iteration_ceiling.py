"""G2': a task that ends at the shipping agent's own iteration ceiling is graded as the desktop stands.

(a) The observer in std_bridge.PortAgent, on the real shipping RealAgent: the pinned openJiuwen ceiling result leaves the
    typed marker, and the product receives the same result (answer_text still raises AgentFailed, same message). Any
    other shape leaves none. (b) PortableSession: a bridge ``failed`` with a valid marker ends through ``end_not_sent``
    with cause ``iteration_ceiling`` and no end step; with no marker, or an invalid one, or any other failure event,
    it stays Failure.AGENT. (c) acp_agent: that outcome is a normal ``end_turn`` with the cause in ``_meta``.
    (d) The field names, read from the pinned openJiuwen source when OSD_OPENJIUWEN names its package folder.
No model, desktop, port or network."""
import ast
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(HERE), str(HERE / "tests"), str(REPO / "bridge")]
import acp_agent as A  # noqa: E402
import portable_session as ps  # noqa: E402
import std_bridge  # noqa: E402
from openskydive_bridge.openjiuwen_shapes import AgentFailed  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402
from test_acp_agent import Fake, drive as acp_drive  # noqa: E402

#: The pinned openJiuwen 0.1.20.post3 result at the ceiling (react_agent.py:3418-3443, strategy "error"), as returned.
PINNED = {"output": "Max iterations reached without completion", "result_type": "error",
          "termination_reason": "max_iterations", "iterations_used": 40, "truncated_by_max_iterations": True,
          "max_iterations": 40, "finalization_attempted": False, "finalization_succeeded": False}
MARKER = {"termination": "iteration_ceiling", "iterations_used": 40, "max_iterations": 40}


def without(key, **changes):
    return {k: v for k, v in PINNED.items() if k != key} | changes


#: Results that are not the ceiling, or not in the pinned shape: no marker, so the failure stays ungraded.
NOT_CEILING = {
    "no truncated_by_max_iterations": without("truncated_by_max_iterations"),
    "truncated_by_max_iterations 1": PINNED | {"truncated_by_max_iterations": 1},
    "truncated_by_max_iterations 'True'": PINNED | {"truncated_by_max_iterations": "True"},
    "truncated_by_max_iterations False": PINNED | {"truncated_by_max_iterations": False},
    "another termination_reason": PINNED | {"termination_reason": "error"},
    "no termination_reason": without("termination_reason"),
    "an answer, not an error": PINNED | {"result_type": "answer"},
    "iterations_used a bool": PINNED | {"iterations_used": True},
    "max_iterations None": PINNED | {"max_iterations": None},
    "max_iterations a float": PINNED | {"max_iterations": 40.0},
    "a plain error": {"output": "boom", "result_type": "error"},
    "a string": "Max iterations reached without completion",
    "None": None,
}


# --- (a) the observer on the real shipping RealAgent ---------------------------------------------------------------

class FakeBuilt:
    """The built agent: invoke returns ``result``, the very object, and counts its calls."""

    def __init__(self, result):
        self.result, self.calls = result, 0

    async def invoke(self, inputs):
        self.calls += 1
        return self.result


class Journal:
    def attach(self, toolkit):
        pass


def shipped(result):
    """The shipping RealAgent whose _build returns FakeBuilt(result): the class the product would run."""
    class Base(RealAgent):
        def _build(self):
            return FakeBuilt(result)
    return Base


def placed(result, state):
    cfg = {"state": str(state), "model": "m", "base_url": "http://127.0.0.1:9/"}
    return std_bridge.port_agent(shipped(result), cfg, "anthropic", Journal())


def run_agent(cls):
    """(the answer, or the exception, of RealAgent.run) on a fresh instance of cls."""
    async def go():
        agent = cls({})
        try:
            return await agent.run("Do it.", "c1", lambda kind, data: None, None)
        except Exception as error:
            return error
        finally:
            agent._agent = None
    return asyncio.run(go())


class Observer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def marker(self):
        path = self.state / std_bridge.AGENT_END
        return json.loads(path.read_bytes()) if path.exists() else None

    def test_the_pinned_ceiling_leaves_the_typed_marker(self):
        run_agent(placed(dict(PINNED), self.state))
        self.assertEqual(self.marker(), MARKER)
        self.assertEqual(oct((self.state / std_bridge.AGENT_END).stat().st_mode & 0o777), "0o600")
        self.assertNotIn("Max iterations", (self.state / std_bridge.AGENT_END).read_text())  # never the output

    def test_the_product_receives_the_same_result_and_fails_the_same_way(self):
        for name, result in {"ceiling": dict(PINNED), **NOT_CEILING}.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                as_shipped = run_agent(shipped(result))
                as_placed = run_agent(placed(result, Path(tmp)))
                self.assertIs(type(as_placed), type(as_shipped))
                self.assertEqual(str(as_placed), str(as_shipped))
        failed = run_agent(placed(dict(PINNED), self.state))
        self.assertIsInstance(failed, AgentFailed)
        self.assertEqual(str(failed), "Max iterations reached without completion")

    def test_invoke_returns_the_very_object_and_its_exception_propagates(self):
        built = FakeBuilt(PINNED)
        observed = std_bridge.observe_end(built.invoke, str(self.state))
        self.assertIs(asyncio.run(observed({"query": "q"})), PINNED)
        self.assertEqual((built.calls, PINNED["output"]), (1, "Max iterations reached without completion"))

        async def boom(inputs):
            raise RuntimeError("from the agent")
        with self.assertRaisesRegex(RuntimeError, "from the agent"):
            asyncio.run(std_bridge.observe_end(boom, str(self.state))({}))

    def test_any_other_shape_leaves_no_marker(self):
        for name, result in NOT_CEILING.items():
            with self.subTest(name):
                self.assertIsNone(std_bridge.ceiling_marker(result))
                run_agent(placed(result, self.state))
                self.assertIsNone(self.marker())

    def test_a_marker_that_cannot_be_written_changes_nothing_the_product_sees(self):
        (self.state / std_bridge.AGENT_END).symlink_to(self.state / "elsewhere")
        failed = run_agent(placed(dict(PINNED), self.state))
        self.assertEqual((type(failed), str(failed)), (AgentFailed, "Max iterations reached without completion"))
        self.assertFalse((self.state / "elsewhere").exists())          # never written through a link
        missing_state = placed(dict(PINNED), self.state / "gone")
        self.assertIsInstance(run_agent(missing_state), AgentFailed)

    def test_an_agent_whose_invoke_cannot_be_replaced_is_refused(self):
        class Frozen:
            __slots__ = ()

            async def invoke(self, inputs):
                return PINNED

        class Base(RealAgent):
            def _build(self):
                return Frozen()
        cls = std_bridge.port_agent(Base, {"state": str(self.state)}, "anthropic", Journal())
        with patch.object(std_bridge.sys, "stderr"):
            with self.assertRaises(std_bridge.Missing):
                cls({})._build()


# --- (b) the session -------------------------------------------------------------------------------------------------

class FakeBridge:
    """The bridge's stdout: a hello, then each event of ``script`` with the task filled in."""

    def __init__(self, script):
        self.script, self.sent, self.task, self.returncode, self.pid = list(script), [], None, 0, -1
        self.stdin = self.stdout = self
        self.hello = False

    def write(self, data):
        for line in data.decode().splitlines():
            msg = json.loads(line)
            self.sent.append(msg)
            self.task = msg.get("task", self.task) if msg.get("type") == "start" else self.task

    async def drain(self):
        pass

    async def readline(self):
        if not self.hello:
            self.hello = True
            return json.dumps({"dir": "hello", "text": "T", "infeasible": "INFEASIBLE"}).encode() + b"\n"
        return json.dumps({"dir": "event", "task": self.task, **self.script.pop(0)}).encode() + b"\n"


def session(state):
    s = ps.PortableSession({"model": "m", "key": "k", "profile": "raw", "agent": "classic", "base_url": "http://127.0.0.1:9/",
                            "pins": "pins.json", "home": str(state)}, {},
                           {"port_client": None, "desktop_code": None}, state,
                           {"command": "true", "args": [], "env": {}, "cwd": "/"}, state)
    s._python, s._staged = "/bin/false", True
    s._schema = {"properties": {"end": {"enum": ["done", "fail"]}}}
    return s


def run_session(state, events, steps_left=5, between=None):
    """PortableSession.run against FakeBridge, with the bridge's stop and reap stubbed and the port answering info
    with 5 steps at the start and ``steps_left`` at the commit; (outcome or SessionError, port calls, session).
    ``between`` runs after the bridge stops."""
    s, bridge, calls = session(state), FakeBridge(events), []

    async def pcall(name, *args, **kw):
        calls.append((name, args))
        return {"steps_left": 5 if len(calls) == 1 else steps_left}

    async def spawn(*args, **kw):
        return bridge

    async def stop():
        if between is not None:
            between(s)

    async def nothing():
        pass

    async def go():
        with patch.object(s, "_pcall", pcall), patch.object(ps.asyncio, "create_subprocess_exec", spawn), \
                patch.object(s, "_stop_bridge", stop), patch.object(s, "_reap", nothing), \
                patch.object(ps, "_killpg", lambda *a: False):
            try:
                return await s.run("Do it.")
            except ps.SessionError as error:
                return error
    return asyncio.run(go()), calls, s


def records(state):
    path = state / ps.TERMINAL_LOG
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [{k: v for k, v in row.items() if k != "t"} for row in rows]


def end_steps(calls):
    return [c for c in calls if c[0] == "call"]


class Session(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def observe(self, result):
        """What the observer leaves for ``result``, written by the bridge's own code."""
        asyncio.run(std_bridge.observe_end(FakeBuilt(result).invoke, str(self.state))({}))

    def test_the_pinned_ceiling_is_graded_through_end_not_sent_with_no_fail_step(self):
        self.observe(dict(PINNED))
        outcome, calls, s = run_session(self.state, [{"type": "step"}, {"type": "failed",
                                                                        "reason": PINNED["output"]}])
        self.assertEqual(outcome, "iteration_ceiling")
        self.assertEqual(end_steps(calls), [])                          # no fail (and no done) end step is sent
        self.assertEqual([c[0] for c in calls], ["info", "info"])       # the drive's budget, then the commit's
        self.assertEqual(records(self.state), [{"type": "end_not_sent", "end": None, "cause": "iteration_ceiling",
                                                "steps_left": 5, "iterations_used": 40, "max_iterations": 40,
                                                "questions_asked": 0, "questions_approved": 0}])
        self.assertTrue(s._committed)
        self.assertIsNone(s.response)                                   # the agent gave no final answer

    def test_with_every_step_used_the_cause_is_still_the_ceiling(self):
        self.observe(dict(PINNED))
        outcome, calls, _ = run_session(self.state, [{"type": "failed"}], steps_left=0)
        self.assertEqual((outcome, end_steps(calls)), ("iteration_ceiling", []))
        self.assertEqual(records(self.state)[0]["cause"], "iteration_ceiling")

    def test_a_result_not_in_the_pinned_shape_stays_ungraded(self):
        for name, result in NOT_CEILING.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.state = Path(tmp)
                self.observe(result)
                outcome, calls, _ = run_session(self.state, [{"type": "failed", "reason": "x"}])
                self.assertIsInstance(outcome, ps.SessionError)
                self.assertIs(outcome.failure, ps.Failure.AGENT)
                self.assertEqual((end_steps(calls), records(self.state)), ([], []))

    def test_a_plain_failed_stays_ungraded(self):
        outcome, calls, s = run_session(self.state, [{"type": "failed",
                                                      "reason": "Max iterations reached without completion"}])
        self.assertIsInstance(outcome, ps.SessionError)
        self.assertIs(outcome.failure, ps.Failure.AGENT)                # the reason text alone is never read
        self.assertEqual((end_steps(calls), records(self.state), s._committed), ([], [], False))

    def test_only_failed_is_graded_with_the_marker(self):
        for kind in [k for k in ps.FAIL_EVENTS if k != "failed"]:
            with self.subTest(kind), tempfile.TemporaryDirectory() as tmp:
                self.state = Path(tmp)
                self.observe(dict(PINNED))
                outcome, calls, _ = run_session(self.state, [{"type": kind}])
                self.assertIs(outcome.failure, ps.Failure.AGENT)
                self.assertEqual((end_steps(calls), records(self.state)), ([], []))

    def test_an_invalid_marker_stays_ungraded(self):
        good = json.dumps(MARKER).encode()
        bad = {"extra key": json.dumps(MARKER | {"output": "x"}).encode(),
               "missing key": json.dumps({"termination": "iteration_ceiling", "iterations_used": 40}).encode(),
               "other termination": json.dumps(MARKER | {"termination": "max_iterations"}).encode(),
               "bool count": json.dumps(MARKER | {"iterations_used": True}).encode(),
               "negative count": json.dumps(MARKER | {"iterations_used": -1}).encode(),
               "zero ceiling": json.dumps(MARKER | {"max_iterations": 0}).encode(),
               "string count": json.dumps(MARKER | {"max_iterations": "40"}).encode(),
               "a list": json.dumps([MARKER]).encode(), "not JSON": b"{", "empty": b"",
               "too long": good + b" " * 5000}
        for name, data in {**bad, "a symlink": None, "a folder": None}.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.state = Path(tmp)
                path = self.state / ps.AGENT_END
                if name == "a symlink":
                    (self.state / "real.json").write_bytes(good)
                    path.symlink_to(self.state / "real.json")
                elif name == "a folder":
                    path.mkdir()
                else:
                    path.write_bytes(data)
                self.assertIsNone(ps.read_agent_end(self.state))
                outcome, calls, _ = run_session(self.state, [{"type": "failed"}])
                self.assertIs(outcome.failure, ps.Failure.AGENT)
                self.assertEqual((end_steps(calls), records(self.state)), ([], []))

    def test_a_marker_gone_by_the_commit_stays_ungraded(self):
        self.observe(dict(PINNED))
        outcome, calls, _ = run_session(self.state, [{"type": "failed"}],
                                        between=lambda s: (self.state / ps.AGENT_END).unlink())
        self.assertIs(outcome.failure, ps.Failure.AGENT)
        self.assertEqual((end_steps(calls), records(self.state)), ([], []))

    def test_a_cancel_still_wins(self):
        self.observe(dict(PINNED))
        outcome, calls, _ = run_session(self.state, [{"type": "failed"}], between=lambda s: s.cancel())
        self.assertIs(outcome.failure, ps.Failure.CANCELLED)
        self.assertEqual((end_steps(calls), records(self.state)), ([], []))

    def test_the_two_marker_names_and_words_agree(self):
        self.assertEqual((ps.AGENT_END, ps.CEILING, A.CEILING), (std_bridge.AGENT_END, MARKER["termination"],
                                                                 "iteration_ceiling"))
        self.observe(dict(PINNED))
        self.assertEqual(ps.read_agent_end(self.state), {"iterations_used": 40, "max_iterations": 40})


# --- (c) the ACP result ----------------------------------------------------------------------------------------------

class AcpResult(unittest.TestCase):
    def test_the_ceiling_is_a_normal_end_turn_with_its_cause(self):
        out, fake = asyncio.run(acp_drive("iteration_ceiling"))
        self.assertEqual(out[-1]["result"], {"stopReason": "end_turn",
                                             "_meta": {"openskydive": {"cause": "iteration_ceiling"}}})
        self.assertEqual(fake.closes, 1)
        with patch.object(Fake, "questions_asked", 2, create=True), \
                patch.object(Fake, "questions_approved", 2, create=True):
            out, _ = asyncio.run(acp_drive("iteration_ceiling"))
        self.assertEqual(out[-1]["result"]["_meta"], {"openskydive": {"questions_asked": 2, "questions_approved": 2,
                                                                      "cause": "iteration_ceiling"}})

    def test_other_outcomes_are_unchanged(self):
        out, _ = asyncio.run(acp_drive("done"))
        self.assertEqual(out[-1]["result"], {"stopReason": "end_turn"})
        for outcome in ("boom", "max_iterations", "failed", "agent_failed"):
            with self.subTest(outcome):
                out, _ = asyncio.run(acp_drive(outcome))
                self.assertEqual(out[-1]["error"]["code"], A.ERR_FAILED[0])
                self.assertNotIn("_meta", json.dumps(out[-1]))

    def test_an_agent_failure_from_the_session_stays_an_error(self):
        class Failing(Fake):
            async def run(self, text):
                raise ps.SessionError(ps.Failure.AGENT)
        with patch.object(sys.modules["test_acp_agent"], "Fake", Failing):
            out, _ = asyncio.run(acp_drive("done"))
        self.assertEqual(out[-1]["error"]["code"], A.ERR_FAILED[0])


# --- (d) the pinned openJiuwen shape ---------------------------------------------------------------------------------

PINNED_VERSION = "openjiuwen-0.1.20.post3.dist-info"


class PinnedShape(unittest.TestCase):
    """Read (never imported or run) from the pinned openJiuwen package folder named by OSD_OPENJIUWEN."""

    def setUp(self):
        folder = os.environ.get("OSD_OPENJIUWEN")
        if not folder:
            self.skipTest("OSD_OPENJIUWEN (the pinned openjiuwen package folder) is not set")
        self.package = Path(folder)
        if not (self.package.parent / PINNED_VERSION).is_dir():
            raise AssertionError(f"OSD_OPENJIUWEN is not openJiuwen 0.1.20.post3: {self.package}")
        self.tree = ast.parse((self.package / "core/single_agent/agents/react_agent.py").read_bytes())

    def function(self, name):
        found = [n for n in ast.walk(self.tree) if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef)
                 and n.name == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def test_finish_max_iterations_returns_the_fields_the_observer_reads(self):
        body = self.function("_finish_max_iterations")
        result = next(n.value for n in ast.walk(body) if isinstance(n, ast.Assign)
                      and [getattr(t, "id", None) for t in n.targets] == ["result"] and isinstance(n.value, ast.Dict))
        fields = {k.value: v for k, v in zip(result.keys, result.values)}
        constant = lambda key: fields[key].value if isinstance(fields[key], ast.Constant) else ...  # noqa: E731
        self.assertEqual((constant("result_type"), constant("termination_reason"),
                          constant("truncated_by_max_iterations")), ("error", "max_iterations", True))
        self.assertIs(constant("truncated_by_max_iterations"), True)
        self.assertLessEqual({"iterations_used", "max_iterations", "output"}, set(fields))
        self.assertEqual(constant("output"), PINNED["output"])
        returns = [n for n in ast.walk(body) if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)
                   and n.value.id == "result"]
        self.assertTrue(returns, "the result dict is returned as built under the error strategy")

    def test_the_default_strategy_is_error(self):
        config = next(n for n in ast.walk(self.tree) if isinstance(n, ast.ClassDef) and n.name == "ReActAgentConfig")
        field = next(n for n in config.body if isinstance(n, ast.AnnAssign)
                     and getattr(n.target, "id", None) == "on_max_iterations")
        default = next(k.value for k in field.value.keywords if k.arg == "default")
        self.assertEqual(default.value, "error")


if __name__ == "__main__":
    unittest.main()
