"""The standard path does not police the agent: SDK calls through the real CallJournal (guarded_calls) and the real
stand-in (std_standin, fake port and desktop) run as sent, and each one leaves a typed row in action-receipts.jsonl.

The replays are the last calls of the seven raw step 3 endings without a native grade (integration
STEP3-RAW-evidence-from-evaluation.md: the programs as the model wrote them, and SDK replies with the recorded typed
fields), the Haiku scroll program with a `for` loop, and the answers the removed guard used to stop on. No model,
desktop or network."""
import asyncio
import importlib.util
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STANDARD, ROOT = HERE.parent, HERE.parents[1]
sys.path[:0] = [str(STANDARD)]
import guarded_calls  # noqa: E402

_spec = importlib.util.spec_from_file_location("std_standin_journal_test", STANDARD / "std_standin.py")
standin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(standin)


def reply(is_error=False, receipts=(), failure=None, text="Observed."):
    meta = {"receipts": [dict(r) for r in receipts]}
    if failure is not None:
        meta["failure"] = dict(failure)
    return {"isError": is_error, "content": [{"type": "text", "text": text}], "_meta": {"computer-use": meta}}


def receipts(intent, n, status="dispatched"):
    return [{"intent": intent, "status": status}] * n


UNPROVEN = {"attempts": [{"dispatch": "dispatched", "actual": None}]}     # impact present, nothing proven unsent
OK = reply()
# (unit, program, SDK reply, journal actions as written). Each ending is followed by one more read, which also runs.
ENDINGS = [
    ("chrome", 'app = computer.app(13)\ntry:\n    print(app.element("Consent").click())\nexcept Exception as e:\n'
               '    print("element fail", e)\n    p=app.point((1020,778), window=0)\n    print(p.preview())',
     OK, ["click"]),
    ("chrome", 'app.element("Consent").click()',
     reply(True, failure={"code": "element_not_found", "target": "request", "effect": "none"}), ["click"]),
    ("gimp", 'app = computer.app("gimp"); el = app.element(1285); el.click()', reply(receipts=receipts("click", 1)),
     ["click"]),
    ("libreoffice_calc", 'app2.press_key("ctrl+Home", window=0); app2.press_key("shift+Right", window=0); '
                         'app2.press_key("shift+Right", window=0); app2.element(528).click()',
     reply(True, receipts("key", 3), {"code": "stale_target", "target": "Element", "effect": "none", "impact": UNPROVEN}),
     ["press_key", "press_key", "press_key", "click"]),
    ("libreoffice_impress", 'computer.app("soffice").element("Strikethrough").click()',
     reply(True, failure={"code": "ambiguous_target", "target": "Element", "effect": "none"}), ["click"]),
    ("libreoffice_writer", 'app = computer.app(13); app.element(415).focus(); app.press_key("ctrl+a", window=0); '
                           'font_field = app.element(1317); font_field.click(); '
                           'font_field.type_text("Times New Roman", replace=True); font_field.press_key("Return")',
     reply(True, failure={"code": "stale_target", "target": "Element", "effect": "none", "impact": UNPROVEN}),
     ["focus", "press_key", "click", "type_text", "press_key"]),
    ("multi_apps", 'w.press_key("Escape"); w.press_key("Escape"); w.element(3116).click()',
     reply(True, receipts("key", 2), {"code": "stale_target", "target": "Element", "effect": "none", "impact": UNPROVEN}),
     ["press_key", "press_key", "click"]),
    ("vlc", 'app.read(view="tree", window=0)',
     reply(True, failure={"code": "element_not_found", "target": "Element", "effect": "none"}), []),
]
SCROLL = ("app = computer.app(0)\np = app.point((960, 600))\nfor i in range(6):\n    app.scroll(at=p, dy=-3)\n"
          "print(app.read(view='image'))")
SIX = "app = computer.app(0)\n" + "".join(f"app.click(at=app.point(({x}, 622), window=0))\n" for x in range(6))
CLICK = {"intent": "click", "status": "verified"}
# The removed guard's stops (guest/guard.py Guard.execute), each now a result handed back as the SDK gave it.
FORMER_STOPS = {
    "unaccounted_input": reply(receipts=[CLICK] * 7),
    "unexpected_sdk_action": reply(receipts=[{"intent": "focus", "status": "verified"}] + [CLICK] * 5),
    "missing_action_evidence": reply(receipts=[{"intent": "click", "status": "SECRET-state"}] * 6),
    "no_receipts_no_error": reply(),
    "partial_prefix": reply(True, [CLICK] * 2, {"code": "execution_unknown", "effect": "possible"}),
    "progress_only": {"isError": True, "content": [], "_meta": {"computer-use": {"progress": {"completion": "unknown"}}}},
    "benchmark_material_seen": reply(text="evaluation_examples/examples/chrome/gold_answer.json"),
}


class Result:
    """The MCP client's CallToolResult as the toolkit hands it on."""

    def __init__(self, raw):
        self.raw, self.isError = raw, raw.get("isError", False)

    def model_dump(self, **_):
        return self.raw


class Port:
    is_error, proc = False, None
    open = close = (lambda self: None)

    def __init__(self, *_args, **_kwargs):
        self.calls = []

    def info(self):
        return {"folder": "/run/osd", "steps_left": 100 - len(self.calls)}

    def call(self, name, arguments, seconds):    # synchronous: the stand-in runs its own loop, in its own process
        self.calls.append((name, arguments))
        return self


class Desktop:
    SLOTS = 8

    def __init__(self):
        self.replies = []

    def reply_files(self, folder, seq, slots):
        return [f"{folder}/{seq}.manifest"] + [f"{folder}/{seq}.{i}" for i in range(slots)]

    def call_code(self, folder, seq, name, arguments, wait, slots):
        return json.dumps([name, arguments])                        # what the port is asked to run, for the test

    def read_reply(self, result, folder, seq, slots):
        return json.loads(json.dumps(self.replies.pop(0)))


class StandardPath(unittest.TestCase):
    """The participant's toolkit -> CallJournal -> stand-in -> port, as std_bridge wires it."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.desktop = Desktop()
        settings = {"folder": "/run/osd", "slots": 8, "wait_seconds": 5}
        self.server = standin.Standin(self.state, settings, {"command": "port", "args": [], "env": {}}, Port,
                                      self.desktop)
        self.addCleanup(self.server.shutdown)
        self.server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
        self.ident = 0

        async def to_standin(name, inputs):
            self.ident += 1
            answer = self.server.handle({"jsonrpc": "2.0", "id": self.ident, "method": "tools/call",
                                         "params": {"name": name, "arguments": inputs}})
            return Result(answer["result"])
        self.toolkit = types.SimpleNamespace(connection=types.SimpleNamespace(call=to_standin), tools=[
            types.SimpleNamespace(card=types.SimpleNamespace(name=n)) for n in ("computer_use", "computer_use_reset")])
        self.journal = open(self.state / "action-receipts.jsonl", "x", encoding="ascii")
        self.addCleanup(self.journal.close)
        guarded_calls.CallJournal(self.state, self.journal).attach(self.toolkit)

    def call(self, code, raw, name="computer_use"):
        self.desktop.replies.append(raw)
        inputs = {"title": "t", "code": code} if name == "computer_use" else {}
        return asyncio.run(self.toolkit.connection.call(name, inputs)).raw

    def rows(self):
        return [json.loads(line) for line in (self.state / "action-receipts.jsonl").read_text().splitlines()]

    def sent(self):
        return [json.loads(arguments["actions"][0]) for _name, arguments in self.server.port.calls]

    def test_the_seven_raw_endings_run_through_and_the_agent_goes_on(self):
        expected = []
        for unit, code, raw, actions in ENDINGS:
            with self.subTest(unit=unit, code=code[:40]):
                got = self.call(code, raw)
                self.assertEqual(got["isError"], raw["isError"])
                self.assertEqual(got["_meta"], raw["_meta"])                  # the SDK's receipts, unchanged
                self.assertEqual(got["content"][:-1], raw["content"])        # plus the stand-in's steps-left note
                self.assertEqual(self.call("print(computer.list_apps())", OK)["isError"], False)   # it goes on
                meta = raw["_meta"]["computer-use"]
                expected += [{"tool": "computer_use", "parsed": True, "actions": actions,
                              "intents": [r["intent"] for r in meta["receipts"]],
                              "statuses": [r["status"] for r in meta["receipts"]], "isError": raw["isError"]},
                             {"tool": "computer_use", "parsed": True, "actions": [], "intents": [], "statuses": [],
                              "isError": False}]
        got = self.call("", OK, name="computer_use_reset")                   # vlc's last call
        self.assertFalse(got["isError"])
        expected.append({"tool": "computer_use_reset", "parsed": False, "actions": [], "intents": [], "statuses": [],
                         "isError": False})
        rows = self.rows()
        self.assertEqual([r.pop("seq") for r in rows], list(range(1, len(expected) + 1)))
        self.assertEqual(rows, expected)
        self.assertEqual(len(self.server.port.calls), len(expected))         # every call was one port step
        self.assertEqual([s[1] for s in self.sent()][:2], [{"title": "t", "code": ENDINGS[0][1]},
                                                           {"title": "t", "code": "print(computer.list_apps())"}])
        self.assertFalse(self.server.broken)

    def test_a_scroll_loop_is_sent_as_written(self):
        got = self.call(SCROLL, reply(receipts=receipts("scroll", 6, "verified")))
        self.assertFalse(got["isError"])
        self.assertEqual(self.sent(), [["computer_use", {"title": "t", "code": SCROLL}]])
        (row,) = self.rows()
        self.assertEqual((row["actions"], row["intents"]), (["scroll"], ["scroll"] * 6))   # the loop body, written once

    def test_the_former_guard_stops_are_results(self):
        for name, raw in FORMER_STOPS.items():
            with self.subTest(answer=name):
                got = self.call(SIX, raw)
                self.assertEqual((got["isError"], got["_meta"]), (raw["isError"], raw["_meta"]))
        self.assertEqual(len(self.rows()), len(FORMER_STOPS))
        self.assertEqual(self.rows()[1]["intents"], ["focus"] + ["click"] * 5)
        self.assertEqual(self.rows()[2]["statuses"], ["other"] * 6)            # typed: an unknown status is "other"

    def test_no_screen_on_inputs_and_no_restart_screen(self):
        programs = ['import subprocess\nsubprocess.run(["systemctl", "reboot"])',
                    'open("/proc/sysrq-trigger", "w").write("b")',
                    'computer.type_text("https://github.com/xlang-ai/OSWorld/tree/main/evaluation_examples")']
        for code in programs:
            self.assertFalse(self.call(code, OK)["isError"], code)
        self.assertEqual([s[1]["code"] for s in self.sent()], programs)

    def test_no_action_ceiling(self):
        code = "".join(f"computer.click(at=({i}, 1))\n" for i in range(60))
        for _ in range(3):                                                     # 180 actions: past the old 100
            self.assertFalse(self.call(code, reply(receipts=receipts("click", 60)))["isError"])
        self.assertEqual([len(r["actions"]) for r in self.rows()], [60, 60, 60])

    def test_the_recorded_limit_sequence_and_the_formerly_refused_programs_run(self):
        # The Limit unit's first programs and its six-click batch, with SDK replies recorded on a local offline replay
        # of the kit's Limit fixture (fixtures/: the shipping SDK, pixels and log paths removed); then the same batch
        # on a stale image, and programs the removed admission refused (computed text, a conditional, a slice).
        read = json.loads((HERE / "fixtures" / "limit-call3-read-fresh.json").read_text())
        batch = json.loads((HERE / "fixtures" / "limit-call4-batch-fresh.json").read_text())
        stale = reply(True, failure={"code": "snapshot_expired", "target": "request", "effect": "none"})
        calls = [('print(computer.list_apps())\nobs = computer.read(view="both")\nprint(obs.text[:4000])', OK),
                 ('app = computer.app(0)\nobs = app.read(view="both")\nprint(obs.text)', read), (SIX, batch),
                 (SIX, stale), ('o = computer.read()\ncomputer.type_text(o.text[:5])', OK),
                 ('o = computer.read()\ncomputer.click(at=(1, 2)) if o.text else None', OK),
                 ('print("TERCES"[::-1])', OK)]
        for code, raw in calls:
            self.assertEqual(self.call(code, raw)["isError"], raw.get("isError", False), code)
        self.assertEqual([s[1]["code"] for s in self.sent()], [code for code, _ in calls])
        rows = self.rows()
        self.assertEqual([(r["actions"], r["intents"]) for r in rows[2:4]],
                         [(["click"] * 6, ["click"] * 6), (["click"] * 6, [])])
        self.assertEqual([r["actions"] for r in rows[4:]], [["type_text"], ["click"], []])

    def test_the_record_holds_no_code_text_or_values(self):
        self.call('computer.type_text("SECRET Paris 4242", replace=True)\ncomputer.click(at=(1222, 622))',
                  reply(receipts=[{"intent": "insert", "status": "verified", "detail": "SECRET"}, CLICK],
                        text="SECRET result 1222"))
        self.call("def (", reply(True, failure={"code": "invalid_request", "message": "SECRET"}))
        text = (self.state / "action-receipts.jsonl").read_text()
        for secret in ("SECRET", "Paris", "4242", "1222", "622", "def"):
            self.assertNotIn(secret, text)
        first, second = self.rows()
        self.assertEqual((first["actions"], first["intents"]), (["type_text", "click"], ["insert", "click"]))
        self.assertEqual((second["parsed"], second["actions"], second["isError"]), (False, [], True))


class Journal(unittest.TestCase):
    def journal(self, call, tools=("computer_use", "computer_use_reset")):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state = Path(temporary.name)
        handle = open(state / "action-receipts.jsonl", "x", encoding="ascii")
        self.addCleanup(handle.close)
        toolkit = types.SimpleNamespace(connection=types.SimpleNamespace(call=call),
                                        tools=[types.SimpleNamespace(card=types.SimpleNamespace(name=n)) for n in tools])
        journal = guarded_calls.CallJournal(state, handle)
        journal.attach(toolkit)
        return toolkit, journal, state, handle

    def test_no_tool_set_check_and_attach_is_idempotent(self):
        async def call(_name, _inputs):
            return Result(OK)
        toolkit, journal, state, _ = self.journal(call, tools=("computer_use", "computer_use_reset", "shell"))
        wrapped = toolkit.connection.call
        journal.attach(toolkit)
        self.assertIs(toolkit.connection.call, wrapped)
        self.assertEqual([t.card.name for t in toolkit.tools], ["computer_use", "computer_use_reset", "shell"])
        self.assertFalse(asyncio.run(toolkit.connection.call("shell", {"cmd": "x"})).isError)
        self.assertEqual(json.loads((state / "action-receipts.jsonl").read_text())["tool"], "other")

    def test_an_sdk_exception_passes_through_and_is_recorded(self):
        class Boom(Exception):
            pass

        async def call(_name, _inputs):
            raise Boom()
        toolkit, _, state, _ = self.journal(call)
        with self.assertRaises(Boom):
            asyncio.run(toolkit.connection.call("computer_use", {"code": "computer.click(at=(1, 2))"}))
        row = json.loads((state / "action-receipts.jsonl").read_text())
        self.assertEqual((row["actions"], row["isError"]), (["click"], None))

    def test_a_record_that_cannot_be_written_changes_nothing(self):
        same = Result(OK)

        async def call(_name, _inputs):
            return same
        toolkit, _, _, handle = self.journal(call)
        handle.close()
        self.assertIs(asyncio.run(toolkit.connection.call("computer_use", {"code": "pass"})), same)

    def test_the_same_record_without_the_diagnostics_module(self):
        saved = guarded_calls.sdk_typed_log
        rows = []
        for module in (saved, None):
            guarded_calls.sdk_typed_log = module
            try:
                async def call(_name, _inputs):
                    return Result(reply(receipts=[CLICK]))
                toolkit, _, state, _ = self.journal(call)
                asyncio.run(toolkit.connection.call("computer_use", {"code": "computer.click(at=(1, 2))"}))
                rows.append(((state / "action-receipts.jsonl").read_text(), (state / "sdk-results.jsonl").exists()))
            finally:
                guarded_calls.sdk_typed_log = saved
        self.assertEqual((rows[0][0], rows[0][1], rows[1][1]), (rows[1][0], True, False))


POLICING = ("guest.guard", "guest.admission", "guest.benchmark_integrity", "guest.bridge")


class NoPolicingImported(unittest.TestCase):
    def test_no_standard_module_imports_the_guard_or_admission(self):
        import ast
        for path in sorted(STANDARD.glob("*.py")):
            tree = ast.parse(path.read_text())
            names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
            self.assertFalse([m for m in names if m.startswith(POLICING) or m in ("guard", "admission")], path.name)

    def test_loading_the_standard_modules_loads_no_guard(self):
        # A fresh interpreter, as the participant runs: the standard modules, std_bridge's run-time guest import
        # (guest.request) and its placed native_settings; then none of the policing modules may be loaded.
        script = f"""
import sys
sys.path[:0] = [{str(STANDARD)!r}, {str(ROOT)!r}, {str(ROOT.parents[1] / "bridge")!r}]
import std_common, guarded_calls, sdk_typed_log, std_standin, portable_session, acp_agent, std_bridge
import guest.request, guest_profile
loaded = sorted(m for m in sys.modules if m.startswith({POLICING!r}))
print(",".join(loaded) or "none")
"""
        done = subprocess.run([sys.executable, "-I", "-B", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "none"), done.stderr[-800:])


class NativeSettings(unittest.TestCase):
    def test_only_the_shipping_client_is_re_addressed(self):
        sys.path[:0] = [str(ROOT), str(ROOT.parents[1] / "bridge")]
        import std_bridge
        from openskydive_bridge.model_config import ANTHROPIC_CLIENT
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class Settings:
            client_provider: str = ANTHROPIC_CLIENT
            model: str = "m"
            api_key_env: str = "ANTHROPIC_API_KEY"
            api_base: str = "https://api.anthropic.com"
        request = types.SimpleNamespace(model="m", relay_url="http://relay:8080/u0001/v1")
        self.assertEqual(std_bridge.native_settings(Settings(), request).api_base, "http://relay:8080/u0001")
        for bad in ({"client_provider": "openai"}, {"model": "other"}, {"api_key_env": "OPENAI_API_KEY"},
                    {"api_base": "https://example.com"}):
            with self.assertRaises(ValueError, msg=bad):
                std_bridge.native_settings(Settings(**bad), request)


if __name__ == "__main__":
    unittest.main()
