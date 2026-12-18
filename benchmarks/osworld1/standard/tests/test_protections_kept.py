"""What the standard path still enforces once the in-VM policing is off (README "What the standard runtime enforces,
and what it records"): each protection still refuses, next to a positive control that passes. No model, desktop or
network; the socket checks use loopback only, in a child interpreter (an audit hook cannot be removed)."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STANDARD, ROOT = HERE.parent, HERE.parents[1]
sys.path[:0] = [str(STANDARD), str(ROOT), str(ROOT / "host" / "tests"), str(ROOT / "host"), str(ROOT / "transport")]
import acp_agent as A  # noqa: E402
import model_routes  # noqa: E402
from std_common import Missing, relay_target  # noqa: E402

HAIKU, EMBER = model_routes.ROUTES["haiku-direct"], model_routes.ROUTES["ember-openrouter"]


def read(path):
    return json.loads(Path(path).read_text())


class Settings(unittest.TestCase):
    """acp_agent.load_settings (FIXED env), model_routes.check_identity and std_common.relay_target, unchanged."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        pins = Path(temporary.name, "pins.json")
        pins.write_text("{}")
        self.env = {"HOME": temporary.name, "OSD_PINS": str(pins), "OSD_BASE_URL": "http://relay:8080/u0001/v1",
                    "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_ROUTE": "ember-openrouter", "OSD_MODEL": EMBER.model,
                    "OSD_KEY": "nullius-relay", "OSD_API": "messages"}

    def load(self, **changes):
        return A.load_settings({**self.env, **changes}, relay_target, model_routes, read)

    def test_positive_control(self):
        self.assertEqual(self.load()[0]["model"], EMBER.model)
        self.assertEqual(self.load(OSD_BASE_URL="http://127.0.0.1:9/u0001r2/v1")[0]["key"], "nullius-relay")

    def test_a_foreign_relay_address_is_refused(self):
        for url in ("http://evil.example:8080/u0001/v1", "http://10.0.0.5:8080/u0001/v1", "http://relay:9090/u0001/v1",
                    "https://relay:8080/u0001/v1", "http://relay:8080/other/v1", "http://u:p@relay:8080/u0001/v1",
                    "https://api.anthropic.com/v1"):
            with self.assertRaises(Missing, msg=url):
                relay_target(url)
            with self.assertRaises(A.SetupError, msg=url):
                self.load(OSD_BASE_URL=url)

    def test_a_wrong_model_for_the_route_is_refused(self):
        for changes in ({"OSD_MODEL": HAIKU.model}, {"OSD_MODEL": "meta/other"},
                        {"OSD_ROUTE": "haiku-direct"}, {"OSD_ROUTE": "openrouter-anything"}):
            with self.assertRaises(ValueError, msg=changes):
                model_routes.check_identity({**self.env, **changes})
            with self.assertRaises(A.SetupError, msg=changes):
                self.load(**changes)

    def test_a_non_placeholder_key_is_refused(self):
        for key in ("sk-ant-REAL", "", "nullius-relay2"):
            with self.assertRaises(ValueError, msg=key):
                model_routes.check_identity({**self.env, "OSD_KEY": key})
            with self.assertRaises(A.SetupError, msg=key):
                self.load(OSD_KEY=key)
        with self.assertRaises(A.SetupError):
            self.load(OSD_API="chat")


FENCE = """
import socket, sys
sys.path.insert(0, {standard!r})
from std_common import only_connect
allowed, other = {allowed}, {other}
only_connect({target})
out = {{}}
def attempt(name, fn):
    try:
        fn()
        out[name] = "ok"
    except PermissionError:
        out[name] = "refused"
    except OSError as e:
        out[name] = "oserror"
def connect(port):
    s = socket.socket(); s.settimeout(2)
    try:
        s.connect(("127.0.0.1", port))
    finally:
        s.close()
attempt("allowed", lambda: connect(allowed))
attempt("other_port", lambda: connect(other))
attempt("resolve", lambda: socket.getaddrinfo("example.com", 443))
attempt("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", other)))
attempt("host_input", lambda: open("/dev/input/event0", "rb"))
attempt("host_display", lambda: open("/tmp/.X11-unix/X0", "rb"))
print(__import__("json").dumps(out))
"""


class Fences(unittest.TestCase):
    """std_common.only_connect, as std_bridge (the model's relay) and std_standin (nothing) install it."""

    def run_fence(self, target):
        listeners = [socket.socket() for _ in range(2)]
        try:
            for s in listeners:
                s.bind(("127.0.0.1", 0))
                s.listen(4)
            allowed, other = (s.getsockname()[1] for s in listeners)
            script = FENCE.format(standard=str(STANDARD), allowed=allowed, other=other,
                                  target=target(allowed) if target else None)
            done = subprocess.run([sys.executable, "-I", "-B", "-c", script], capture_output=True, text=True, timeout=60)
        finally:
            for s in listeners:
                s.close()
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        return json.loads(done.stdout)

    def test_the_participant_reaches_only_the_relay(self):
        got = self.run_fence(lambda port: f'("127.0.0.1", {port})')
        self.assertEqual(got, {"allowed": "ok", "other_port": "refused", "resolve": "refused", "udp": "refused",
                               "host_input": "refused", "host_display": "refused"})

    def test_the_standin_reaches_nothing(self):
        got = self.run_fence(None)
        self.assertEqual(set(got.values()), {"refused"}, got)


class PlacedFiles(unittest.TestCase):
    """dispatch.py runs only the placed bytes, guarded_calls.py and std_standin.py included."""

    def test_a_changed_placed_file_is_refused(self):
        from test_model_routes import REFUSED, dispatch, place_once
        with tempfile.TemporaryDirectory() as folder:
            entry, _ = place_once(Path(folder))
            env = {"PATH": "/usr/bin:/bin", "OSD_TRANSPORT": "standard", "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_API": "messages",
                   "OSD_KEY": "nullius-relay", "OSD_BASE_URL": "http://127.0.0.1:9/u/v1", "HOME": folder,
                   "OSD_ROUTE": "ember-openrouter", "OSD_MODEL": EMBER.model}
            passed = dispatch(entry, env)
            self.assertEqual((passed.returncode, REFUSED in passed.stderr), (0, False), passed.stderr[-500:])
            for name in ("standard/guarded_calls.py", "standard/std_standin.py", "standard/std_common.py"):
                placed = entry.parent / name
                original = placed.read_bytes()
                placed.chmod(0o600)
                placed.write_bytes(original + b"\n# changed\n")
                done = dispatch(entry, env)
                self.assertEqual((done.returncode, REFUSED in done.stderr), (2, True), name)
                placed.write_bytes(original)

    def test_the_standin_loads_only_pinned_glue(self):
        import importlib.util
        import hashlib
        spec = importlib.util.spec_from_file_location("std_standin_pins_test", STANDARD / "std_standin.py")
        standin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(standin)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "glue.py")
            path.write_text("VALUE = 1\n")
            entry = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            self.assertEqual(standin.load_module("glue_ok", entry).VALUE, 1)
            path.write_text("VALUE = 2\n")
            with self.assertRaises(ValueError):
                standin.load_module("glue_changed", entry)


CHILD = r"""
import json, sys
request = json.loads(sys.stdin.readline())                         # the keeper's tools/call
for ident, method in (("e1", "elicitation/create"), ("s1", "sampling/createMessage"), ("p1", "ping")):
    print(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": {"message": "Allow?"}}), flush=True)
answers = [json.loads(sys.stdin.readline()) for _ in range(3)]
print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"answers": answers}}), flush=True)
sys.stdin.readline()
"""


class Elicitation(unittest.TestCase):
    """transport/keeper.py: the SDK server's questions to the client are declined, never left unanswered."""

    def test_elicitation_is_declined_and_other_requests_denied(self):
        import keeper
        child = keeper.Child([sys.executable, "-I", "-c", CHILD])
        try:
            answers = child.request("tools/call", {}, 30)["answers"]
        finally:
            child.close()
        by_id = {a["id"]: a for a in answers}
        self.assertEqual(by_id["e1"]["result"], {"action": "decline"})
        self.assertEqual(by_id["s1"]["error"]["code"], -32601)
        self.assertEqual(by_id["p1"]["result"], {})


if __name__ == "__main__":
    unittest.main()
