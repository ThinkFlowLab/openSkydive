"""BENCHMARK DEPARTURE: openSkydive's questions are forwarded to the ACP client (standard runtime, every profile).

(a) PortableSession against a fake bridge and a fake ask: the client's allow and decline each reach the product, the
    counts are right, a malformed confirm is still a protocol failure, and with no ask every question is declined.
    (b) The standard bridge leaves the shipping Gate.check and Authorizer.__call__ in place. (c) The shipping Authorizer
    with a REAL Linux global-click receipt and a yes answer (what a granting client gives): what then runs, and the aim
    rule that still refuses a bare global Return. No model, desktop or network. The real Nullius client is in
    test_acp_permission.py."""
import ast
import asyncio
import contextlib
import inspect
import importlib.util
import io
import os
import json
import re
import secrets
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
BENCH = HERE.parent
REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(HERE), str(BENCH), str(REPO / "bridge")]
import portable_session as ps  # noqa: E402
import std_bridge  # noqa: E402
from openskydive_bridge import authorizer as authorizer_module, gate  # noqa: E402
from openskydive_bridge.arbiter import Arbiter  # noqa: E402
from openskydive_bridge.confirmation import Confirmations  # noqa: E402
from openskydive_bridge.run import Run  # noqa: E402
from openskydive_bridge.scope import EveryApp  # noqa: E402

SHIPPED_CHECK, SHIPPED_CALL = gate.Gate.check, authorizer_module.Authorizer.__call__


# --- (a) the session forwards every question and passes the answer back ---------------------------------------------

class FakeBridge:
    """The bridge's side of the overlay protocol: a hello, then ``script`` (confirm events and the like, the task id
    filled in), each sent only once the previous confirm has its answer, then done."""

    def __init__(self, script):
        self.script, self.sent, self.task, self.returncode, self.pid = list(script), [], None, None, 0
        self.stdin, self.stdout = self, self
        self.hello, self.confirms = False, 0

    # stdin
    def write(self, data):
        for line in data.decode().splitlines():
            msg = json.loads(line)
            self.sent.append(msg)
            if msg.get("type") == "start":
                self.task = msg["task"]

    async def drain(self):
        pass

    # stdout
    async def readline(self):
        if not self.hello:
            self.hello = True
            return json.dumps({"dir": "hello", "text": "T", "infeasible": "INFEASIBLE"}).encode() + b"\n"
        answered = sum(1 for m in self.sent if m.get("type") == "answer")
        assert answered == self.confirms, "the session read on before answering a question"
        if not self.script:
            return json.dumps({"dir": "event", "task": self.task, "type": "done", "summary": "S"}).encode() + b"\n"
        event = self.script.pop(0)
        if isinstance(event, bytes):                       # a raw line as the bridge wrote it; TASK is the task id
            self.confirms += b'"confirm"' in event
            return event.replace(b"TASK", self.task.encode()) + b"\n"
        self.confirms += event.get("type") == "confirm"
        return json.dumps({"dir": "event", "task": self.task, **event}).encode() + b"\n"


def confirm(cid, question="Submit rabusele by pressing Enter", allow="Submit"):
    return {"type": "confirm", "id": cid, "question": question, "allow": allow}


class FakeAsk:
    """Stands in for the entry's session/request_permission: answers from ``answers`` in order, records each call."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def __call__(self, question, label):
        self.calls.append((question, label))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def drive(state, script, ask=None):
    """Run PortableSession._drive against FakeBridge; (outcome or SessionError, session, bridge)."""
    s = ps.PortableSession({"model": "m", "key": "k", "profile": "raw", "agent": "classic", "base_url": "http://127.0.0.1:9/",
                            "pins": "pins.json", "home": str(state)}, {},
                           {"port_client": None, "desktop_code": None}, state,
                           {"command": "true", "args": [], "env": {}, "cwd": "/"}, state)
    s._python = "/bin/false"
    if ask is not None:
        s.ask = ask
    bridge = FakeBridge(script)

    async def pcall(name, *args, **kw):
        return {"steps_left": 5}

    async def spawn(*args, **kw):
        return bridge

    async def go():
        with patch.object(s, "_pcall", pcall), patch.object(ps.asyncio, "create_subprocess_exec", spawn):
            try:
                return await s._drive("Do it.")
            except (ps.SessionError, asyncio.CancelledError) as error:
                return error
    return asyncio.run(go()), s, bridge


def answers(bridge):
    return [m for m in bridge.sent if m.get("type") == "answer"]


class SessionForwards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_answer_is_passed_back_and_counted(self):
        script = [confirm("c1", "Take over the mouse and keyboard to click", "Take over"),
                  {"type": "thinking"},
                  confirm(2, "Submit rabusele by pressing Enter", "Submit"),
                  {"type": "keys", "state": "active"},
                  confirm("c3", "Delete the draft", "Delete")]
        ask = FakeAsk(True, False, True)
        outcome, s, bridge = drive(self.state, script, ask)
        self.assertEqual(outcome, ("done", "S"))
        self.assertEqual(ask.calls, [("Take over the mouse and keyboard to click", "Take over"),
                                     ("Submit rabusele by pressing Enter", "Submit"), ("Delete the draft", "Delete")])
        self.assertEqual(answers(bridge), [{"dir": "command", "type": "answer", "task": bridge.task, "id": cid,
                                            "allow": allow} for cid, allow in (("c1", True), (2, False), ("c3", True))])
        self.assertEqual((s.questions_asked, s.questions_approved), (3, 2))
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["tmp"])   # no private journal any more

    def test_the_question_and_label_reach_ask_exactly_as_the_bridge_emitted_them(self):
        awkward = [("  Submit \"Q3 report\" to ops?\n\tthen press Enter  ", "Submit"),
                   ("Envoyer « résumé.pdf » — 支付 💳 \\ </script> {\"a\": [1]} \u2028\u0000 end", " Envoyer "),
                   ("\ud83d alone, and   three spaces", "Take over")]
        lines = []
        for n, (question, label) in enumerate(awkward):
            event = {"dir": "event", "task": "TASK", "type": "confirm", "id": f"q{n}", "question": question,
                     "allow": label}
            for ascii_only in (True, False):                # escaped and raw UTF-8, as JSON allows either
                try:
                    lines.append(json.dumps(event | {"id": f"q{n}{ascii_only}"}, ensure_ascii=ascii_only).encode())
                except UnicodeEncodeError:                  # a lone surrogate exists only escaped
                    pass
        expected = [(json.loads(line)["question"], json.loads(line)["allow"]) for line in lines]
        ask = FakeAsk(*[True] * len(lines))
        outcome, s, bridge = drive(self.state, lines, ask)
        self.assertEqual(outcome, ("done", "S"))
        exact = lambda pair: tuple(t.encode("utf-8", "surrogatepass") for t in pair)  # noqa: E731
        self.assertEqual([exact(c) for c in ask.calls], [exact(e) for e in expected])
        self.assertEqual(len(ask.calls), 5)
        self.assertEqual([exact(c) for c in ask.calls[::2]][:3], [exact(a) for a in awkward])

    def test_only_exactly_true_allows_and_a_failing_ask_declines(self):
        ask = FakeAsk(1, "yes", None, RuntimeError("client gone"), True)
        outcome, s, bridge = drive(self.state, [confirm(n) for n in "abcde"], ask)
        self.assertEqual(outcome, ("done", "S"))
        self.assertEqual([m["allow"] for m in answers(bridge)], [False, False, False, False, True])
        self.assertEqual((s.questions_asked, s.questions_approved), (5, 1))

    def test_with_no_ask_every_question_is_declined(self):
        outcome, s, bridge = drive(self.state, [confirm("a"), confirm("b")])
        self.assertIsNone(s.ask)
        self.assertEqual(outcome, ("done", "S"))
        self.assertEqual([m["allow"] for m in answers(bridge)], [False, False])
        self.assertEqual((s.questions_asked, s.questions_approved), (2, 0))

    def test_a_cancelled_ask_sends_no_answer(self):
        outcome, s, bridge = drive(self.state, [confirm("a")], FakeAsk(asyncio.CancelledError()))
        self.assertIsInstance(outcome, asyncio.CancelledError)            # propagated, never turned into an answer
        self.assertEqual((answers(bridge), s.questions_asked, s.questions_approved), ([], 1, 0))

    def test_the_counts_are_in_the_terminal_record_and_no_question_is(self):
        _, s, _ = drive(self.state, [confirm("a", "Submit the secret form"), confirm("b", "Send it")],
                        FakeAsk(True, False))
        s._schema = {"properties": {"end": {"enum": ["done", "fail"]}}}

        async def pcall(name, *args, **kw):
            return {"steps_left": 0}                       # every step used: end_not_sent, nothing sent
        with patch.object(s, "_pcall", pcall):
            asyncio.run(s._commit("done", "S"))
        text = (self.state / ps.TERMINAL_LOG).read_text()
        row = json.loads(text)
        self.assertEqual({k: v for k, v in row.items() if k != "t"},
                         {"type": "end_not_sent", "end": "done", "cause": "budget_exhausted", "questions_asked": 2,
                          "questions_approved": 1})
        self.assertNotIn("secret", text)

    def test_no_question_counts_zero_and_asks_nothing(self):
        ask = FakeAsk()
        outcome, s, _ = drive(self.state, [{"type": "step"}], ask)
        self.assertEqual((outcome, s.questions_asked, s.questions_approved, ask.calls), (("done", "S"), 0, 0, []))

    def test_malformed_confirms_still_fail_as_protocol(self):
        bad = {"duplicate id": [confirm("x"), confirm("x")],
               "bool id": [confirm(True)], "float id": [confirm(1.5)], "no id": [confirm(None)],
               "list id": [confirm(["x"])],
               "question not a string": [confirm("q", question=None)],
               "question a number": [confirm("q", question=5)],
               "label not a string": [confirm("l", allow=None)],
               "label a bool": [confirm("l", allow=True)],
               "no question": [{"type": "confirm", "id": "n", "allow": "Submit"}]}
        for name, script in bad.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                ask = FakeAsk(True, True)
                outcome, s, bridge = drive(Path(tmp), script, ask)
                self.assertIsInstance(outcome, ps.SessionError)
                self.assertIs(outcome.failure, ps.Failure.PROTOCOL)
                good = 1 if name == "duplicate id" else 0
                self.assertEqual((len(answers(bridge)), len(ask.calls)), (good, good))
                self.assertEqual((s.questions_asked, s.questions_approved), (good, good))

    def test_the_departure_is_marked_in_the_code_and_no_answer_is_fixed(self):
        source = inspect.getsource(ps.PortableSession._drive)
        self.assertIn("BENCHMARK DEPARTURE", source)
        self.assertIn("session/request_permission", source)
        self.assertNotIn('"allow": True', source)
        self.assertNotIn('"allow": False', source)
        self.assertFalse(hasattr(ps, "CONFIRM_LOG") or hasattr(ps.PortableSession, "_confirmed"))


# --- (b) the shipping gate and authorizer are not patched ----------------------------------------------------------

class ShippingGateUnpatched(unittest.TestCase):
    def test_the_input_exceptions_are_gone(self):
        for name in ("input_permission", "ordinary_input_check", "model_step", "_MODEL_STEP", "enter_submission",
                     "SUBMIT_WORD", "ENTER_KEYS", "PLAIN_WORDS", "KEY_PLACE", "_literal"):
            self.assertFalse(hasattr(std_bridge, name), name)
        self.assertEqual(set(std_bridge.REVIEWED), {"restart.py"})

    def test_the_shipping_tree_has_exactly_one_question_source(self):
        """Every openSkydive question is forwarded. A second say("confirm", ...) site in the shipping bridge must fail
        here first, to be reviewed, instead of being forwarded silently."""
        shipping = REPO / "bridge" / "openskydive_bridge"
        sites, texts = [], 0
        for path in sorted(shipping.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            texts += len(re.findall(r"""\bsay\(\s*["']confirm["']""", source))
            tree = ast.parse(source)
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for call in ast.walk(function):
                    if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "say" \
                            and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == "confirm":
                        sites.append((path.relative_to(shipping).as_posix(), function.name))
        self.assertEqual(texts, 1)                                    # as text, in any form the regex sees
        self.assertEqual(sites, [("authorizer.py", "_ask")])          # as a call: Authorizer._ask, nowhere else

    def test_run_patches_neither_the_gate_nor_the_authorizer(self):
        tree = ast.parse(inspect.getsource(std_bridge.run))
        targets = [ast.unparse(c.args[0]) for c in ast.walk(tree) if isinstance(c, ast.Call)
                   and ast.unparse(c.func) in ("patch.object", "patch")]
        self.assertEqual(sorted(targets), ["ComputerUseToolkit", "shipping", "shipping"])
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertFalse(names & {"gate", "authorizer", "Gate", "Authorizer", "check"})

    def test_inside_the_bridge_run_the_shipping_functions_are_in_place(self):
        """Enter std_bridge.run up to the shipping main, with its stdout, network rule and logs stood in for, for
        either agent."""
        for agent in ("classic", "jiuwen"):
            with self.subTest(agent=agent), patch.dict(os.environ, {"OPENSKYDIVE_AGENT": agent}):
                self.the_shipping_functions_are_in_place()

    def the_shipping_functions_are_in_place(self):
        from openskydive_bridge import __main__ as shipping, real_agent
        seen = {}

        def main(argv):
            seen.update(check=gate.Gate.check, call=authorizer_module.Authorizer.__call__, argv=argv)
            return 0
        with tempfile.TemporaryDirectory() as state:
            cfg = {"base_url": "http://127.0.0.1:9/", "model": "m", "profile": "raw", "instruction": "Do it.",
                   "state": state, "standin": "/x.py", "pins": "/p.json", "path": std_bridge.TRUSTED_PATH, "steps": 3}
            out = io.StringIO()
            toolkit = types.ModuleType("computer_use_agent.toolkit")   # the SDK agent is not installed here
            toolkit.ComputerUseToolkit = type("ComputerUseToolkit", (), {"system_prompt": property(lambda kit: "P")})
            stand_in = {} if "computer_use_agent.toolkit" in sys.modules else {
                "computer_use_agent": types.ModuleType("computer_use_agent"), "computer_use_agent.toolkit": toolkit}
            if importlib.util.find_spec("openjiuwen") is None:   # jiuwen_tools needs openJiuwen, not here
                tools = types.ModuleType("openskydive_bridge.jiuwen_tools")
                tools.RunPlanTool = type("RunPlanTool", (), {"invoke": lambda self, inputs, **kwargs: None})
                stand_in["openskydive_bridge.jiuwen_tools"] = tools
            with patch.dict(sys.modules, stand_in), \
                    patch.object(std_bridge, "only_connect", lambda target: None), \
                    patch.object(std_bridge, "relay_target", lambda url: None), \
                    patch.object(shipping, "claim_stdout", lambda: io.StringIO()), \
                    patch.object(shipping, "main", main), \
                    patch.object(real_agent, "send_openjiuwen_logs_to_root", lambda: None), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(std_bridge.run(cfg), 0)
        self.assertEqual(seen["argv"], [])
        self.assertIs(seen["check"], SHIPPED_CHECK)
        self.assertIs(seen["call"], SHIPPED_CALL)
        self.assertTrue(SHIPPED_CHECK.__code__.co_filename.endswith("openskydive_bridge/gate.py"))
        self.assertTrue(SHIPPED_CALL.__code__.co_filename.endswith("openskydive_bridge/authorizer.py"))
        self.assertEqual(json.loads(out.getvalue())["dir"], "hello")


# --- (c) the shipping Authorizer, answered yes, after a REAL Linux global click ---------------------------------------

# The REAL result of computer.click(target=computer.point((960, 540))) on the OSWorld Ubuntu desktop, recorded once
# (logPath and timing dropped): target Computer, route global_input, no transport.
_RECEIPT = {"detail": "XTEST sent the requested input to the current desktop.", "intent": "click",
            "status": "dispatched", "target": "Computer",
            "impact": {"attempts": [{"actual": None, "cleanup": "complete", "declared_global_input": "yes",
                                     "dispatch": "dispatched", "foreground_requested": False, "preparation": [],
                                     "preparation_only": False, "preparation_potential": None,
                                     "route": "global_input"}], "global_input_allowed": True}}
LINUX_GLOBAL_CLICK = {
    "_meta": {"computer-use": {"executionId": 2, "progress": {"completion": "finished", "executionId": 2, "receipts": [
        {"detail": _RECEIPT["detail"], "intent": "click", "number": 1, "status": "dispatched", "target": "Computer"}]},
        "receipts": [_RECEIPT]}},
    "content": [{"text": "Action [dispatched]: #1 Computer / click. XTEST sent the requested input to the current "
                         "desktop.", "type": "text"}],
    "isError": False}
CLICK = "computer.click(target=computer.point((960, 540)))"
APP = "app = computer.app(0)\n"


def yes_run(steps):
    """[(note, asked labels)] for (title, code) steps through one shipping Authorizer answered yes, each step ended
    with the REAL Linux global-click result."""
    confirmations, asked = Confirmations(), []
    holder = {}

    def emit(event):
        if event.type == "confirm":
            asked.append(event.fields["allow"])
            confirmations.answer(event.fields["id"], True)             # a granting client's answer
        elif event.type == "keys" and event.fields.get("active") is True:
            holder["run"].keys.ready()

    async def go():
        r = holder["run"] = Run("t1", emit)
        arbiter = Arbiter(lambda: confirmations.waiting)
        arbiter.begin(r.say)
        a = authorizer_module.Authorizer(r, gate.Gate("act", EveryApp()), confirmations, arbiter,
                                         on_refused=lambda title, code: None, pictures=False)
        out = []
        for title, code in steps:
            n = len(asked)
            note = await a(title, code)
            if note is None:
                a.step_ended("tool_result", {"result": LINUX_GLOBAL_CLICK})
            out.append((note, asked[n:]))
        return out, a
    return asyncio.run(go())


class ShippingAuthorizerAnsweredYes(unittest.TestCase):
    def test_the_receipt_is_not_global_input_to_the_shipping_gate(self):
        self.assertFalse(gate.used_global_input(LINUX_GLOBAL_CLICK))   # so the aim rule is never satisfied by it

    def test_submissions_run_after_a_question_and_a_bare_global_return_is_still_refused(self):
        word = "".join(secrets.choice("bdfgklmnprtvz") + secrets.choice("aeiou") for _ in range(4))   # a nonsense word
        out, a = yes_run([("Click the text field", CLICK),
                          (f"Submit {word} by pressing Enter", APP + 'app.press_key("Return", window=0)'),
                          ("Click the field and press Enter", CLICK + '\ncomputer.press_key("Return")'),
                          (f"Submit {word} by pressing Enter", 'computer.press_key("Return")')])
        (n1, q1), (n2, q2), (n3, q3), (n4, q4) = out
        self.assertFalse(gate.risky_words(word), word)
        self.assertEqual((n1, n2, n3), (None, None, None))
        self.assertEqual((q1, q2, q3), (["Take over"], ["Submit"], ["Take over"]))   # each asked, and approved
        self.assertIsNotNone(n4)
        self.assertIn("type into the app in front", n4)                    # the aim rule, before any question
        self.assertEqual(q4, [])
        self.assertFalse(a._aimed)


if __name__ == "__main__":
    unittest.main()
