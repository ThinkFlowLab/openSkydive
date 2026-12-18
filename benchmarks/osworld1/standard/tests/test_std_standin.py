"""Small regression tests for std_standin using fakes only (no network, desktop or subprocess)."""
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("std_standin", Path(__file__).resolve().parents[1] / "std_standin.py")
standin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(standin)
PAYLOAD = {"content": [{"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgo" * 50000}],
           "isError": False, "_meta": {"driver": {"genuine": True}}}


class FakePort:
    is_error, proc = False, None  # the fake also serves as its own Result
    open = close = (lambda self: None)

    steps = 10

    def __init__(self, command, args, env, cwd=None, errlog=None, log=None):
        self.calls = []

    def info(self):
        return {"folder": "/run/osd session", "steps_left": self.steps - len(self.calls)}

    async def call(self, name, arguments, seconds):  # asynchronous, to exercise the bound
        self.calls.append((name, arguments))
        return self


def left(payload, n):
    """The desktop's reply as the stand-in hands it on: unchanged, plus the port's steps left after the call."""
    return {**payload, "content": payload["content"] + [{"type": "text", "text": f"Desktop steps left: {n}"}]}


class FakeDesktop:
    SLOTS, fail = 8, False

    def reply_files(self, folder, seq, slots):
        return [f"{folder}/{seq}.manifest"] + [f"{folder}/{seq}.{index}" for index in range(slots)]

    def call_code(self, folder, seq, name, arguments, wait, slots):
        return "# " + json.dumps([folder, seq, name, arguments, wait, slots])

    def read_reply(self, result, folder, seq, slots):
        return json.loads("{" if self.fail else json.dumps(PAYLOAD))  # "{" models a corrupt reply


class StandinTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state, self.desktop = Path(temporary.name), FakeDesktop()

    def make(self, initialize=True, steps=10):
        FakePort.steps = steps
        settings = {"folder": "/run/osd session", "slots": 8, "wait_seconds": 5}
        port = {"command": "bridge", "args": [], "env": {}}
        server = standin.Standin(self.state, settings, port, FakePort, self.desktop)
        self.addCleanup(server.shutdown)
        if initialize:
            server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
        return server

    def tool(self, server, name, arguments):
        params = {"name": name, "arguments": arguments}
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})["result"]

    def status(self, server, name, arguments):
        return self.tool(server, name, arguments)["structuredContent"]["standin"]

    def test_one_step_per_call_intact_payload_and_fresh_sequence(self):
        server = self.make()
        self.assertEqual(self.tool(server, "computer_use", {"code": "pass", "title": "t"}), left(PAYLOAD, 9))
        self.assertEqual(self.tool(server, "computer_use_reset", {}), left(PAYLOAD, 8))
        (first, arguments), (second, _) = server.port.calls
        self.assertEqual((first, second), ("step", "step"))
        bound = ["/run/osd session", 1, "computer_use", {"code": "pass", "title": "t"}, 5, 8]
        self.assertEqual((sorted(arguments), arguments["screenshot"]), (["actions", "files", "screenshot"], False))
        self.assertEqual(json.loads(arguments["actions"][0][2:]), bound)
        self.assertEqual(arguments["files"][0], "/run/osd session/1.manifest")
        self.assertEqual(self.make().seq, 2)  # a restarted stand-in continues the sequence

    def test_closing_answers_empty_reset_locally_and_refuses_the_rest(self):
        server = self.make()
        (self.state / "closing").touch()
        reset = self.tool(server, "computer_use_reset", {})
        self.assertEqual((reset["isError"], reset["structuredContent"]["standin"]), (False, "inactive"))
        (self.state / "closing").unlink()  # closing stays latched for the session
        self.assertEqual(self.status(server, "computer_use", {"code": "pass"}), "closed")
        self.assertEqual(self.status(server, "computer_use_reset", {"x": 1}), "closed")
        self.assertIsNone(server.port)

    def test_every_step_acts_and_none_is_sent_past_the_budget(self):
        server = self.make(steps=2)  # a read and an input use both steps; nothing is held back
        self.assertEqual(self.tool(server, "computer_use", {"code": "pass"}), left(PAYLOAD, 1))
        self.assertEqual(self.tool(server, "computer_use", {"code": "pass"}), left(PAYLOAD, 0))
        held = self.tool(server, "computer_use", {"code": "pass"})
        self.assertEqual((held["structuredContent"], held["isError"]), ({"standin": "reserve", "dispatched": False}, True))
        self.assertIn("steps are all used", held["content"][0]["text"])
        self.assertEqual(held["_meta"]["computer-use"]["receipts"], [])
        self.assertEqual(len(server.port.calls), 2)  # the third call never reached the port

    def test_the_steps_left_note_keeps_the_desktop_reply_and_its_receipts(self):
        server = self.make(steps=4)
        got = self.tool(server, "computer_use", {"code": "pass"})
        self.assertEqual(got["content"][:-1], PAYLOAD["content"])                # the desktop's own content, first
        self.assertEqual(got["content"][-1], {"type": "text", "text": "Desktop steps left: 3"})
        self.assertEqual({k: v for k, v in got.items() if k != "content"},
                         {k: v for k, v in PAYLOAD.items() if k != "content"})  # isError and _meta untouched
        held = self.tool(self.make(steps=0), "computer_use", {"code": "pass"})
        self.assertNotIn("Desktop steps left", json.dumps(held["content"]))     # a local answer gets no note

    def test_a_count_that_cannot_be_read_leaves_the_reply_as_it_came(self):
        server = self.make(steps=4)
        self.tool(server, "computer_use", {"code": "pass"})                    # port opened
        reads, shipped = [], server.port.info

        def info():                                    # the pre-dispatch read works; the one after the step fails
            reads.append(1)
            if len(reads) == 2:
                raise OSError("info")
            return shipped()
        server.port.info = info
        before = len(server.port.calls)
        self.assertEqual(self.tool(server, "computer_use", {"code": "pass"}), PAYLOAD)
        self.assertEqual(len(server.port.calls), before + 1)

    def test_any_program_is_sent_as_written(self):
        # No admission: loops, conditionals, try, imports, arithmetic, f-strings and unparsable text all reach the port
        # exactly as sent, one step each; the SDK in the desktop decides what they do.
        programs = ["app = computer.app(0)\np = app.point((960, 600))\nfor i in range(6):\n    p.scroll(dy=-5)",
                    "try:\n    computer.app(0).find(name='OK').click()\nexcept Exception as e:\n    print(e)",
                    "import os\nif 1 + 1 == 2:\n    computer.type_text(f'{40 + 2}')", "def (", "x" * standin.MAX_CODE]
        server = self.make()
        for seq, code in enumerate(programs, 1):
            self.assertEqual(self.tool(server, "computer_use", {"code": code, "title": "t"}), left(PAYLOAD, 10 - seq))
            self.assertEqual(json.loads(server.port.calls[-1][1]["actions"][0][2:])[3], {"code": code, "title": "t"})
        self.assertEqual(len(server.port.calls), len(programs))

    def test_lifecycle_marker_closed_only_after_clean_end(self):
        base = standin.mark(str(self.state))
        self.assertRegex(Path(base).name, r"^standin-lifecycle-[0-9a-f]{32}$")
        self.assertTrue(Path(base + ".active").is_file())
        with self.assertRaises(FileExistsError):
            standin.os.open(base + ".active", standin.os.O_WRONLY | standin.os.O_CREAT | standin.os.O_EXCL)
        standin.finish(base, True)
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), [Path(base).name + ".closed"])
        other = standin.mark(str(self.state))
        standin.finish(other, False)
        self.assertTrue(Path(other + ".unclean").is_file())

    def test_eof_and_unconfirmed_dispatch_are_tracked(self):
        server = self.make()
        self.assertEqual(server.serve(io.BytesIO(b""), io.BytesIO()), 0)
        self.assertTrue(server.clean_eof and server.reaped and not server.unconfirmed)
        broken, self.desktop.fail = self.make(), True
        self.tool(broken, "computer_use", {"code": "pass"})
        self.assertTrue(broken.unconfirmed)

    def test_only_the_wire_shape_and_size_are_refused(self):
        server = self.make()
        for arguments in ({"code": "pass", "confirm": True}, {"code": 1}, {}, {"code": "pass", "title": 2},
                          {"code": "x" * (standin.MAX_CODE + 1)}, {"code": "pass", "title": "t" * (standin.MAX_TITLE + 1)}):
            self.assertEqual(self.status(server, "computer_use", arguments), "rejected")
        unknown = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "shell"}})
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertIsNone(server.port)

    def test_integrity_failure_fails_closed(self):
        server, self.desktop.fail = self.make(), True
        failed = self.tool(server, "computer_use", {"code": "pass"})
        self.assertEqual(failed["structuredContent"], {"standin": "integrity_error", "dispatched": None})
        self.desktop.fail = False
        self.assertEqual(self.status(server, "computer_use", {"code": "pass"}), "unavailable")
        self.assertEqual(len(server.port.calls), 1)

    def test_protocol_tool_list_framing_and_bounds(self):
        early = self.make(initialize=False).handle({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
        self.assertEqual(early["error"]["code"], -32002)
        lines = [{"jsonrpc": "2.0", "id": 5, "method": "tools/list"},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 6, "method": "resources/list"}]
        stream, wfile = b"".join(json.dumps(item).encode() + b"\n" for item in lines) + b"{bad\n", io.BytesIO()
        self.assertEqual(self.make().serve(io.BytesIO(stream), wfile), 0)
        listed, missing, broken = map(json.loads, wfile.getvalue().splitlines())
        self.assertEqual([t["name"] for t in listed["result"]["tools"]], ["computer_use", "computer_use_reset"])
        self.assertEqual((missing["error"]["code"], broken["error"]["code"]), (-32601, -32700))
        self.assertEqual(self.make().serve(io.BytesIO(b" " * (standin.MAX_LINE + 2)), io.BytesIO()), 1)

    def test_pins_and_settings_fail_closed(self):
        path, source = self.state / "placed.py", b"VALUE = 7\n"
        path.write_bytes(source)
        self.addCleanup(sys.modules.pop, "placed_test", None)
        entry = {"path": str(path), "sha256": hashlib.sha256(source).hexdigest()}
        self.assertEqual(standin.load_module("placed_test", entry).VALUE, 7)
        with self.assertRaises(ValueError):
            standin.load_module("placed_test", dict(entry, sha256="0" * 64))
        (self.state / "settings.json").write_text('{"folder": "rel", "slots": 8, "wait_seconds": 5}')
        (self.state / "port.json").write_text('{"command": "bridge", "args": [], "env": {}}')
        with self.assertRaises(ValueError):
            standin.load_settings(self.state, 8)
