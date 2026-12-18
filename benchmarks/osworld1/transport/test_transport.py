"""Small fixture regression tests for osworld1 transport glue (no desktop, no driver)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import socket
import struct
import sys
import tarfile
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import desktop_code as dc  # noqa: E402
import keeper  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture-bytes").decode()
GENUINE = {"content": [{"type": "image", "data": PNG, "mimeType": "image/png"},
                       {"type": "text", "text": "\u00e9" * 700_000}], "isError": False, "_meta": {"k": 1}}


class FakeResult:
    def __init__(self, paths: list[str]) -> None:
        self.is_error = False
        self.files = []
        for p in paths:
            with open(p, "rb") as f:
                self.files.append({"path": p, "base64": base64.b64encode(f.read()).decode()})

    def field(self, name: str) -> object:
        return self.files if name == "files" else None


def run_code(src: str) -> None:
    exec(compile(src, "<generated>", "exec"), {"__name__": "__main__"})


def fake_keeper(folder: str, reply: dict) -> threading.Thread:
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(os.path.join(folder, "driver.sock"))
    srv.listen(1)

    def once() -> None:
        conn, _ = srv.accept()
        with conn, srv:
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            keeper.parse_request(buf)
            conn.sendall(keeper.encode_frame(reply))
    thread = threading.Thread(target=once, daemon=True)
    thread.start()
    return thread


class TransportTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name

    def step(self, seq: int, reply: dict | None = None) -> FakeResult:
        thread = fake_keeper(self.folder, reply) if reply is not None else None
        run_code(dc.call_code(self.folder, seq, "computer_use", {"action": "screenshot"}, 5))
        if thread is not None:
            thread.join(5)
        return FakeResult(dc.reply_files(self.folder, seq))

    def test_round_trip_is_verbatim(self) -> None:
        self.assertEqual(dc.read_reply(self.step(1, GENUINE), self.folder, 1), GENUINE)

    def test_tampered_slot_rejected(self) -> None:
        result = self.step(2, GENUINE)
        result.files[1]["base64"] = base64.b64encode(b"x").decode()
        with self.assertRaisesRegex(dc.ReplyError, "slot"):
            dc.read_reply(result, self.folder, 2)

    def test_wrong_sequence_rejected(self) -> None:
        with self.assertRaisesRegex(dc.ReplyError, "file_set"):
            dc.read_reply(self.step(3, GENUINE), self.folder, 4)

    def test_missing_keeper_fails_closed(self) -> None:
        with self.assertRaisesRegex(dc.ReplyError, "transport"):
            dc.read_reply(self.step(5), self.folder, 5)

    def test_oversize_frame_is_fixed_failure(self) -> None:
        frame = keeper.encode_frame({"content": [{"type": "text", "text": "x" * keeper.MAX_BODY}]})
        self.assertEqual(struct.unpack(">I", frame[:4])[0], len(frame) - 4)
        self.assertEqual(json.loads(frame[4:]), keeper.TOO_LARGE)

    def test_request_validation(self) -> None:
        for bad in (b'{"name":"other","arguments":{}}\n', b'{"name":"computer_use"}\n',
                    b'{"name":"computer_use","arguments":{}}\n{}\n'):
            with self.assertRaises(ValueError):
                keeper.parse_request(bad)
        with self.assertRaises(dc.ReplyError):
            dc.call_code(self.folder, 1, "computer_use\nimport os", {}, 5)
        with self.assertRaises(dc.ReplyError):
            dc.start_code(self.folder, "/elsewhere", ["/usr/bin/python3"], {}, self.folder + "/r.json", 5)

    def unpack(self, member: str) -> dict:
        data = b"print('fixture')\n"
        archive = os.path.join(self.folder, "bundle.tar")
        with tarfile.open(archive, "w") as tar:
            info = tarfile.TarInfo(member)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        with open(archive, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        hashes = {"archive": digest}
        out = os.path.join(self.folder, "unpack.json")
        run_code(dc.unpack_code(hashes, archive, os.path.join(self.folder, "bundle"), ["tmp"], {}, out, 10))
        with open(out) as f:
            return json.load(f)

    @unittest.skipIf(os.geteuid() == 0, "unpack refuses root")
    def test_unpack_verified(self) -> None:
        self.assertEqual(self.unpack("driver.py"), {"ok": True})
        self.assertTrue(os.path.isdir(os.path.join(self.folder, "bundle", "tmp")))

    @unittest.skipIf(os.geteuid() == 0, "unpack refuses root")
    def test_unpack_rejects_wrong_digest_and_escaping_links(self) -> None:
        archive = os.path.join(self.folder, "bundle.tar")
        with tarfile.open(archive, "w") as tar:
            for name, target in (("runtime/bin/python", "python3"), ("runtime/escape", "../../outside")):
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, target
                tar.addfile(info)
        out = os.path.join(self.folder, "unpack.json")
        with open(archive, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        for wanted in ("0" * 64, digest):  # a wrong digest, then the escaping link, are both refused and cleaned
            run_code(dc.unpack_code({"archive": wanted}, archive, os.path.join(self.folder, "bundle"), [], {}, out, 10))
            with open(out) as f:
                self.assertEqual(json.load(f), {"ok": False})
            self.assertFalse(os.path.exists(os.path.join(self.folder, "bundle")))
        with self.assertRaises(dc.ReplyError):
            dc.unpack_code({"archive": digest, "files": {}}, archive, os.path.join(self.folder, "b"), [], {}, out, 10)

    @unittest.skipIf(os.geteuid() == 0, "unpack refuses root")
    def test_unpack_rejects_traversal(self) -> None:
        self.assertEqual(self.unpack("../evil.py"), {"ok": False})
        self.assertFalse(os.path.exists(os.path.join(self.folder, "evil.py")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "bundle")))


if __name__ == "__main__":
    unittest.main()
