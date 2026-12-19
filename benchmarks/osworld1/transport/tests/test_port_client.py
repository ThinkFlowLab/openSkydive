"""Regression tests for port_client against a scripted stdio JSON-RPC fixture server."""
import hashlib
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import port_client  # noqa: E402
from port_client import Port, PortError, PortTimeout  # noqa: E402

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
ENV = {"PATH": os.environ.get("PATH", "")}
FIXTURE = r'''
import base64, hashlib, json, sys, time
mode, png, files, cache, pend = sys.argv[1], sys.argv[2], {}, {}, {}
def out(m): sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
def reply(i, r): out({"jsonrpc": "2.0", "id": i, "result": r})
def text(v, e=False): return {"content": [{"type": "text", "text": json.dumps(v, separators=(",", ":"))}], "isError": e}
for line in iter(sys.stdin.readline, ""):
    m = json.loads(line); i, meth, p = m.get("id"), m.get("method"), m.get("params", {})
    a = p.get("arguments", {})
    if i is None: continue
    if meth == "initialize":
        v = "1999-01-01" if mode == "badversion" else p["protocolVersion"]
        reply(i, {"protocolVersion": v, "capabilities": {"tools": {}}, "serverInfo": {"name": "fx", "version": "0"}})
    elif meth == "tools/list":
        page = {"tools": [{"name": "prepare"}, {"name": "step"}]} if p.get("cursor") == "page2" else None
        reply(i, page or {"tools": [{"name": "info"}, {"name": "upload"}], "nextCursor": "page2"})
    elif mode in ("hang", "exit"):
        time.sleep(60) if mode == "hang" else sys.exit(3)
    elif mode == "mismatch":
        reply(i + 100, text({}))
    elif mode == "rpcerror":
        out({"jsonrpc": "2.0", "id": i, "error": {"code": -32602, "message": "secret detail"}})
    elif p["name"] == "info":
        out({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "secret"}})
        answers = []
        for sid, ask in (("s1", "ping"), ("s2", "elicitation/create")):
            out({"jsonrpc": "2.0", "id": sid, "method": ask, "params": {"message": "secret"}})
            r = json.loads(sys.stdin.readline())
            answers.append([r["id"], "result" in r, r.get("error", {}).get("code")])
        reply(i - 1, text({"late": True}))
        reply(i, text({"folder": "/tmp/work", "steps_left": 5, "answers": answers}))
    elif p["name"] == "upload" and mode == "closed":  # the real port's words once the task is given
        reply(i, {"content": [{"type": "text", "text": "the task has been given: upload is taken only before it"}], "isError": True})
    elif p["name"] == "upload" and mode == "writefail" and "data" in a:
        reply(i, {"content": [{"type": "text", "text": "the desktop failed upload: DesktopError: upload to /tmp/agent/x: secret"}], "isError": True})
    elif p["name"] == "upload":
        if not a.get("append"): pend[a["path"]] = a.get("sha256") if "data" in a else None
        if "data" in a:
            chunk = base64.b64decode(a["data"])
            files[a["path"]] = files[a["path"]] + chunk if a.get("append") else chunk
            d = files[a["path"]]
            if pend.get(a["path"]) == hashlib.sha256(d).hexdigest(): cache[pend.pop(a["path"])] = d
        else:
            d = cache.get(a.get("sha256"))
            if d is not None: files[a["path"]] = d
        miss = {"content": [{"type": "text", "text": "the run holds no file of that sha256: send its data"}], "isError": True}
        reply(i, miss if d is None else text({"size": len(d)}))
    elif p["name"] == "prepare":
        reply(i, text({"refused": True}, True))
    else:
        reply(i, {"content": text({"ok": True})["content"] + [{"type": "image", "data": png, "mimeType": "image/png"}]})
'''


def make(mode, records=None):
    return Port(sys.executable, ["-I", "-c", FIXTURE, mode, PNG], ENV, log=None if records is None else records.append)


class PortClientTest(unittest.TestCase):
    def assertReaped(self, port):
        self.assertEqual((port.proc.returncode is not None, port.proc.stdout.closed), (True, True))

    def test_session_tools_upload_and_typed_logs(self):
        records, path, body = [], "/tmp/work/a.py", b"hello world!"
        port = make("ok", records).open()
        try:
            self.assertEqual((port.protocol, port.tools), ("2024-11-05", frozenset(port_client.REQUIRED)))
            info = port.info()
            self.assertEqual([info["folder"], info["steps_left"], info["answers"]],
                             ["/tmp/work", 5, [["s1", True, None], ["s2", False, -32601]]])
            want = {"path": path, "bytes": 12, "sha256": hashlib.sha256(body).hexdigest()}
            with mock.patch.object(port_client, "PIECE", 5):
                self.assertEqual(port.upload(body, path), want)
                self.assertEqual(port.upload(body, path), want)
            self.assertEqual(sum(r.get("tool") == "upload" for r in records), 5)  # miss+3 pieces, then SHA-cache hit
            self.assertTrue(port.call("prepare", {"actions": []}, 5).is_error)
            step = port.call("step", {}, 5)
            self.assertIs(step.field("ok", bool), True)
            self.assertEqual(step.content[1]["data"], PNG)
            self.assertRaises(PortError, step.field, "missing")
            self.assertRaises(PortError, port.call, "unlisted", {}, 5)
            self.assertRaises(PortError, port.call, "step", {}, float("nan"))
            self.assertIsNone(port.proc.returncode)
        finally:
            port.close()
        self.assertReaped(port)
        port.close()
        self.assertRaises(PortError, port.info)
        self.assertIn("late", [r["event"] for r in records])
        for record in records:
            self.assertTrue(all(v is None or type(v) in (str, int, bool) for v in record.values()))
            self.assertNotIn("secret", json.dumps(record))

    def test_ordinary_cap_holds_and_a_verified_archive_is_staged_in_port_sized_pieces(self):
        records, body = [], os.urandom(port_client.STAGING_PIECE * 4 + 12345)  # over the ordinary 16 MiB cap
        self.assertEqual((port_client.UPLOAD_LIMIT, port_client.PIECE), (16 << 20, 512 << 10))  # unchanged
        self.assertGreater(len(body), port_client.UPLOAD_LIMIT)
        path = "/tmp/work/openskydive-guest.tar.gz"
        staged = {"path": path, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        port = make("ok", records).open()
        try:
            self.assertRaises(PortError, port.upload, body, path)  # ordinary path: still refused, before any call
            for wrong in (dict(staged, sha256="0" * 64), dict(staged, bytes=len(body) - 1),
                          dict(staged, path=path + ".other"), {"bytes": len(body)}, "yes"):
                self.assertRaises(PortError, port.upload, body, path, wrong)
            self.assertEqual(sum(r.get("tool") == "upload" for r in records), 0)
            self.assertEqual(port.upload(body, path, staged), staged)
            self.assertEqual(sum(r.get("tool") == "upload" for r in records), 1 + 5)  # one probe, five 4 MiB pieces
        finally:
            port.close()
        self.assertEqual(port_client.STAGING_PIECE, 4 << 20)  # the port refuses more than 4 MiB of data a call

    def test_upload_refusals_are_classified_without_their_words(self):
        for mode, kind, calls in (("closed", "window_closed", 1), ("writefail", "desktop_write", 2)):
            records = []
            port = make(mode, records).open()
            try:
                with self.assertRaises(PortError) as caught:
                    port.upload(b"data", "/tmp/work/x.py")
                self.assertEqual(caught.exception.category, kind)
                self.assertNotIn("secret", str(caught.exception))
                # a closed window stops at the probe: no data is sent after anything but a cache miss
                self.assertEqual(sum(r.get("tool") == "upload" for r in records), calls)
            finally:
                port.close()
        self.assertEqual(port_client.refusal(port_client.Result(True, "unexpected words", None, [])), "other")

    def test_faults_fail_closed_and_reap(self):
        port = make("badversion")
        self.assertRaises(PortError, port.open)
        self.assertReaped(port)
        for mode, kind, reason in (("mismatch", PortError, "response id mismatch"),
                                   ("exit", PortError, "server exited"), ("hang", PortTimeout, "deadline exceeded")):
            with self.subTest(mode=mode):
                port, started = make(mode).open(), time.monotonic()
                with self.assertRaises(PortError) as caught:
                    port.call("step", {}, 0.5)
                self.assertEqual((type(caught.exception), str(caught.exception)), (kind, reason))
                self.assertLess(time.monotonic() - started, 5)
                self.assertReaped(port)
                self.assertRaises(PortError, port.call, "step", {}, 1)

    def test_rpc_error_is_typed_and_session_survives(self):
        port = make("rpcerror").open()
        with self.assertRaises(PortError) as caught:
            port.call("info", {}, 5)
        self.assertEqual((str(caught.exception), port.proc.returncode), ("rpc error -32602", None))
        port.close()
        self.assertReaped(port)

    def test_intercepted_malformed_result_fails_closed(self):
        port = make("ok").open()
        port._request = lambda method, params, seconds: {"content": "not a list"}
        self.assertRaises(PortError, port.call, "step", {}, 5)
        self.assertReaped(port)
