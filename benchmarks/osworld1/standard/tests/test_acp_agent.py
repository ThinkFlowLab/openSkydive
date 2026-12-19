"""Standalone entry tests: injected fake session, synthetic fixtures, no processes, network or desktop."""
import asyncio, json, sys, tempfile, unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.append(str(Path(__file__).resolve().parents[2]))  # model_routes, placed into standard/
import acp_agent as A  # noqa: E402
import model_routes  # noqa: E402

NOTE = " If you need a password for sudo,\r\nthe password of the computer is 'pw'."
SERVER = {"name": "computer", "command": "/opt/unit/port", "args": ["--unit"], "env": [{"name": "UNIT", "value": "7"}]}


class Fake:
    def __init__(self, outcome, *args):
        self.outcome, self.args, self.cancels, self.closes, self.text = outcome, args, 0, 0, None
        self.opened, self.events = False, []
    async def open(self):
        self.events.append("open")
        if self.outcome == "setup-fails": raise RuntimeError("private setup detail")
        if self.outcome == "hang-open": await asyncio.sleep(3600)
        self.opened = True
    async def run(self, text):
        assert self.opened, "the task started before the desktop was staged"
        self.events.append("run")
        self.text = text
        if self.outcome == "hang": await asyncio.sleep(3600)
        if self.outcome == "boom": raise RuntimeError("private task text")
        if self.outcome == "ask":
            self.answers = [await self.ask(q, label) for q, label in (("Q one", "Take over"), ("Q two", "Submit"))]
            return "done"
        return self.outcome
    def cancel(self):
        self.cancels += 1
        return True
    async def close(self): self.closes += 1


async def drive(outcome, cancel=False):
    out, made = [], []
    with tempfile.TemporaryDirectory() as scratch:
        agent = A.Agent({}, {}, {}, lambda *a: made.append(Fake(outcome, *a)) or made[-1], out.append, Path(scratch))
        def send(**msg): agent.feed("line", json.dumps({"jsonrpc": "2.0", **msg}).encode())
        send(id=1, method="initialize", params={"protocolVersion": 1})
        send(id=2, method="session/new", params={"cwd": "/tmp", "mcpServers": [SERVER]})
        await asyncio.gather(*agent.tasks)  # session/new answers only once the desktop is staged
        if "error" in out[-1]:
            await agent.shutdown()
            return out, made[0]
        sid = out[-1]["result"]["sessionId"]
        blocks = [{"type": "text", "text": "Open it."}, {"type": "text", "text": NOTE}]
        send(id=3, method="session/prompt", params={"sessionId": sid, "prompt": blocks})
        if cancel: send(method="session/cancel", params={"sessionId": sid})
        await asyncio.gather(*agent.tasks)
        await agent.shutdown()
    return out, made[0]


class EntryTests(unittest.TestCase):
    def test_done_passes_the_note_through_and_reaps(self):
        out, fake = asyncio.run(drive("done"))
        self.assertEqual(out[-1]["result"], {"stopReason": "end_turn"})
        self.assertEqual((fake.text, fake.closes), ("Open it." + NOTE, 1))  # the task text exactly as OSWorld gives it
        self.assertEqual(fake.args[4], {"command": "/opt/unit/port", "args": ["--unit"], "env": {"UNIT": "7"}, "cwd": "/tmp"})

    def test_the_question_counts_ride_in_meta_and_nothing_else(self):
        # BENCHMARK DEPARTURE: the session's counts of questions asked and approved by the client, and only those.
        with patch.object(Fake, "questions_asked", 4, create=True), patch.object(Fake, "questions_approved", 3, create=True):
            out, _ = asyncio.run(drive("done"))
            self.assertEqual(out[-1]["result"], {"stopReason": "end_turn",
                                                 "_meta": {"openskydive": {"questions_asked": 4, "questions_approved": 3}}})
            out, _ = asyncio.run(drive("hang", cancel=True))
            self.assertEqual(out[-1]["result"]["_meta"], {"openskydive": {"questions_asked": 4, "questions_approved": 3}})
        with patch.object(Fake, "questions_approved", 0, create=True):
            out, _ = asyncio.run(drive("done"))
            self.assertEqual(out[-1]["result"]["_meta"], {"openskydive": {"questions_approved": 0}})
        for bad in (True, -1, "3", None):
            with patch.object(Fake, "questions_asked", bad, create=True), patch.object(Fake, "questions_approved", bad, create=True):
                out, _ = asyncio.run(drive("done"))
                self.assertEqual(out[-1]["result"], {"stopReason": "end_turn"}, bad)

    def test_desktop_is_staged_before_the_session_id_and_never_after_the_prompt(self):
        out, fake = asyncio.run(drive("done"))
        self.assertEqual(fake.events, ["open", "run"])  # open exactly once, before session/new answered
        self.assertEqual([m.get("id") for m in out], [1, 2, 3])
        out, fake = asyncio.run(drive("setup-fails"))
        self.assertEqual((out[-1]["id"], out[-1]["error"]["code"], fake.closes, fake.events), (2, A.ERR_FAILED[0], 1, ["open"]))
        self.assertNotIn("private", json.dumps(out))

    def test_halt_during_or_before_setup_cancels_it_and_still_closes(self):
        async def scenario(when):
            out, made = [], []
            with tempfile.TemporaryDirectory() as scratch:
                agent = A.Agent({}, {}, {}, lambda *a: made.append(Fake("hang-open", *a)) or made[-1], out.append,
                                Path(scratch))
                def send(**msg): agent.feed("line", json.dumps({"jsonrpc": "2.0", **msg}).encode())
                send(id=1, method="initialize", params={"protocolVersion": 1})
                send(id=2, method="session/new", params={"cwd": "/tmp", "mcpServers": [SERVER]})
                if when == "during":
                    await asyncio.sleep(0.05)  # setup is running
                agent.halt()
                await asyncio.gather(*agent.tasks, return_exceptions=True)
                await agent.shutdown()
            return out, made[0]
        for when in ("before", "during"):
            out, fake = asyncio.run(scenario(when))
            self.assertEqual((fake.closes, any("sessionId" in json.dumps(m) for m in out)), (1, False), when)
            self.assertEqual(fake.events, [] if when == "before" else ["open"], when)

    def test_cancel_wins_and_failure_is_generic(self):
        out, fake = asyncio.run(drive("hang", cancel=True))
        self.assertEqual((out[-1]["result"], fake.cancels, fake.closes), ({"stopReason": "cancelled"}, 1, 1))
        out, _ = asyncio.run(drive("boom"))
        self.assertEqual(out[-1]["error"]["code"], A.ERR_FAILED[0])
        self.assertNotIn("private", json.dumps(out))

    def test_home_is_owned_writable_and_not_writable_by_others(self):
        with tempfile.TemporaryDirectory() as root:
            for mode in (0o700, 0o750, 0o755, 0o775, 0o770, 0o711):   # 0775: umask 0002
                d = Path(root, f"home-{mode:o}")
                d.mkdir()
                d.chmod(mode)
                with self.subTest(mode=oct(mode)):
                    self.assertEqual(A.private_dir(str(d), "HOME"), d)
            refused = Path(root, "ro")
            refused.mkdir()
            refused.chmod(0o500)
            f = Path(root, "file")
            f.write_text("")
            writable = []
            for mode in (0o777, 0o757, 0o702, 0o703):   # others may write: refused
                d = Path(root, f"open-{mode:o}")
                d.mkdir()
                d.chmod(mode)
                writable.append(str(d))
            for raw in (str(refused), str(f), "relative/home", "", None, str(Path(root, "absent")), *writable):
                with self.subTest(raw=raw), self.assertRaises(A.SetupError):
                    A.private_dir(raw, "HOME")
            refused.chmod(0o700)

    def test_note_and_settings_guards(self):
        for text in ("Do X. If you need a password for sudo, the password of the computer is 'p'. Then Y",
                     "Open it." + NOTE, "Change the password of user bob to 'hunter2'."):
            self.assertEqual(A.guest_instruction(text), text)  # passed through, never refused
        with tempfile.TemporaryDirectory() as home:
            pins = Path(home, "pins.json"); pins.write_text("{}")
            READ = lambda path: json.loads(Path(path).read_text())  # noqa: E731  stands in for std_common.read_pins
            env = {"HOME": home, "OSD_PINS": str(pins), "OSD_BASE_URL": "http://relay.unit", "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_MODEL": "claude-haiku-5-5", **A.FIXED}
            settings, _, scratch = A.load_settings(env, lambda url: url, model_routes, READ)
            ember = {**env, "OSD_ROUTE": "ember-openrouter", "OSD_MODEL": "meta/muse-ember-1.1"}
            self.assertEqual(A.load_settings(ember, lambda url: url, model_routes, READ)[0]["model"], "meta/muse-ember-1.1")
            for wrong in ({**ember, "OSD_MODEL": "claude-haiku-5-5"}, {**env, "OSD_MODEL": "meta/muse-ember-1.1"}):
                with self.assertRaises(A.SetupError):
                    A.load_settings(wrong, lambda url: url, model_routes, READ)
            self.assertEqual((settings["model"], scratch), ("claude-haiku-5-5", Path(home)))
            self.assertEqual(settings["agent"], "classic")
            self.assertEqual(A.load_settings({**env, "OSD_AGENT": "jiuwen"}, lambda url: url, model_routes, READ)[0]["agent"],
                             "jiuwen")
            for bad in ({"OSD_MODEL": "other"}, {"OSD_PROFILE": "assisted"}, {"OSD_KEY": ""}, {"OSD_AGENT": "default"},
                        {"OSD_AGENT": ""}, {"OSD_AGENT": None}):
                with self.assertRaises(A.SetupError): A.load_settings({**env, **bad}, lambda url: url, model_routes, READ)


ALLOW = {"outcome": {"outcome": "selected", "optionId": "allow"}}


async def asking(replies, *, before=None, after=None):
    """Drive one prompt with Fake("ask"), answering the agent's n-th session/request_permission with replies[n] (a
    full response minus jsonrpc/id; None leaves it unanswered). ``before(agent, send, request)`` runs first for each
    request; ``after(agent, send)`` once the first request is pending. Returns (out, fake, requests)."""
    out, made, requests = [], [], []
    with tempfile.TemporaryDirectory() as scratch:
        agent = A.Agent({}, {}, {}, lambda *a: made.append(Fake("ask", *a)) or made[-1], out.append, Path(scratch))
        def send(**msg): agent.feed("line", json.dumps({"jsonrpc": "2.0", **msg}).encode())
        send(id=1, method="initialize", params={"protocolVersion": 1})
        send(id=2, method="session/new", params={"cwd": "/tmp", "mcpServers": [SERVER]})
        await asyncio.gather(*agent.tasks)
        sid = out[-1]["result"]["sessionId"]
        send(id=3, method="session/prompt", params={"sessionId": sid, "prompt": [{"type": "text", "text": "Go."}]})
        replies = list(replies)
        while agent.tasks:
            await asyncio.sleep(0.01)
            for msg in [m for m in out if m.get("method") == "session/request_permission" and m not in requests]:
                requests.append(msg)
                if before: before(agent, send, msg)
                reply = replies.pop(0) if replies else None
                if after and len(requests) == 1: after(agent, send)
                if reply is not None: send(id=msg["id"], **reply)
        await agent.shutdown()
    return out, made[0], requests


class PermissionTests(unittest.TestCase):
    def test_the_request_is_acp_v1_and_only_selected_allow_is_true(self):
        out, fake, requests = asyncio.run(asking([{"result": ALLOW}, {"result": ALLOW}]))
        sid = requests[0]["params"]["sessionId"]
        self.assertEqual(requests[0], {"jsonrpc": "2.0", "id": "osd-1", "method": "session/request_permission", "params": {
            "sessionId": sid,
            "toolCall": {"toolCallId": "osd-q-1", "title": "Q one", "kind": "other", "status": "pending"},
            "options": [{"optionId": "allow", "name": "Take over", "kind": "allow_once"},
                        {"optionId": "reject", "name": "Skip", "kind": "reject_once"}]}})
        self.assertEqual((requests[1]["id"], requests[1]["params"]["toolCall"]["toolCallId"]), ("osd-2", "osd-q-2"))
        self.assertEqual((requests[1]["params"]["toolCall"]["title"], requests[1]["params"]["options"][0]["name"]),
                         ("Q two", "Submit"))
        self.assertEqual((fake.answers, out[-1]["result"]["stopReason"]), ([True, True], "end_turn"))

    def test_everything_else_is_a_decline(self):
        declines = [{"result": {"outcome": {"outcome": "cancelled"}}},
                    {"result": {"outcome": {"outcome": "selected", "optionId": "reject"}}},
                    {"error": {"code": -32603, "message": "no"}},
                    {"result": ALLOW, "error": {"code": 1, "message": "both"}},
                    {"result": None}, {"result": {}}, {"result": {"outcome": "selected"}},
                    {"result": {"outcome": {"outcome": "selected"}}},
                    {"result": {"outcome": {"outcome": "selected", "optionId": "Allow"}}},
                    {"result": {"outcome": {"outcome": "allowed", "optionId": "allow"}}},
                    {"result": {"outcome": {"outcome": "selected", "optionId": ["allow"]}}}, {"result": [ALLOW]}]
        for reply in declines:
            with self.subTest(reply):
                _, fake, _ = asyncio.run(asking([reply, {"result": ALLOW}]))
                self.assertEqual(fake.answers, [False, True])

    def test_unknown_and_non_standard_response_ids_are_ignored(self):
        def junk(agent, send, request):
            for rid in ("osd-99", 1, 3, None, ["osd-1"], {"id": "osd-1"}, "OSD-1", 1.5, True):
                send(id=rid, result=ALLOW)
            self.assertFalse(any(f.done() for f in agent.pending.values()))
        out, fake, _ = asyncio.run(asking([{"result": {"outcome": {"outcome": "cancelled"}}}, {"result": ALLOW}],
                                          before=junk))
        self.assertEqual((fake.answers, out[-1]["result"]["stopReason"]), ([False, True], "end_turn"))
        self.assertFalse(any("error" in m for m in out))                    # a response is never answered

    def test_no_answer_within_the_limit_is_a_decline_and_a_late_one_is_ignored(self):
        def late(agent, send, request):
            if request["id"] == "osd-2":
                send(id="osd-1", result=ALLOW)                               # the first, after its limit
        with patch.object(A, "ASK_SECONDS", 0.05):
            out, fake, _ = asyncio.run(asking([None, {"result": {"outcome": {"outcome": "cancelled"}}}], before=late))
        self.assertEqual(fake.answers, [False, False])
        self.assertFalse(any("error" in m for m in out))

    def test_session_cancel_while_a_question_is_pending_resolves_it_as_a_decline(self):
        seen = {}

        def cancel(agent, send):
            seen["future"] = next(iter(agent.pending.values()))
            send(method="session/cancel", params={"sessionId": agent.sid})
        out, fake, requests = asyncio.run(asking([None], after=cancel))
        self.assertIsNone(seen["future"].result())                           # resolved: a decline
        self.assertEqual((len(requests), out[-1]["result"]["stopReason"], fake.cancels), (1, "cancelled", 1))
        self.assertFalse(hasattr(fake, "answers"))                           # the run was cut, nothing was allowed

    def test_halt_and_closed_output_decline_a_question(self):
        async def scenario(break_output):
            out = []
            def write(msg):
                if break_output and msg.get("method"): raise OSError("closed")
                out.append(msg)
            with tempfile.TemporaryDirectory() as scratch:
                agent = A.Agent({}, {}, {}, lambda *a: Fake("hang", *a), write, Path(scratch))
                agent.sid = "osd-unit"
                question = asyncio.ensure_future(agent.ask_permission("Q", "Take over"))
                await asyncio.sleep(0.01)
                if not break_output:
                    self.assertEqual(len(agent.pending), 1)
                    agent.halt()
                answer = await question
                after = await agent.ask_permission("Q again", "Take over")   # nothing is asked once closing
                return answer, after, agent.closing, agent.pending, out
        for break_output in (False, True):
            answer, after, closing, pending, out = asyncio.run(scenario(break_output))
            self.assertEqual((answer, after, closing, pending), (False, False, True, {}), break_output)
            self.assertEqual(len(out), 0 if break_output else 1)


if __name__ == "__main__":
    unittest.main()
