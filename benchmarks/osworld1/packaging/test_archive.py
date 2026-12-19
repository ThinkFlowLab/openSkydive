import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive


class PackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_hashes_order_and_reproducibility(self):
        source = self.root / "archive"
        source.write_bytes(b"0123456789")
        args = ("a" * 40, "b" * 40, "c" * 64, "d" * 64)
        with patch.object(archive, "CHUNK_BYTES", 4):
            for name in ("p", "q"):
                archive.publish(source, self.root / name, *args)
        first = self.root / "p"
        self.assertEqual((first / "manifest.json").read_bytes(), (self.root / "q/manifest.json").read_bytes())
        manifest = json.loads((first / "manifest.json").read_bytes())
        self.assertEqual([x["bytes"] for x in manifest["chunks"]], [4, 4, 2])
        joined = bytearray()
        for item in manifest["chunks"]:
            part = (first / item["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(part).hexdigest(), item["sha256"])
            joined.extend(part)
        self.assertEqual(bytes(joined), source.read_bytes())
        self.assertEqual(hashlib.sha256(joined).hexdigest(), manifest["archive"]["sha256"])
        with self.assertRaises(FileExistsError):
            archive.publish(source, first, *args)

    def test_rejects_bad_identity_and_empty_archive(self):
        source = self.root / "archive"
        source.touch()
        with self.assertRaises(ValueError):
            archive.publish(source, self.root / "p", "a" * 40, "b" * 40, "c" * 64, "d" * 64)
        source.write_bytes(b"a")
        with self.assertRaises(ValueError):
            archive.publish(source, self.root / "p", "main", "b" * 40, "c" * 64, "d" * 64)
        self.assertFalse((self.root / "p").exists())

    def test_rejects_escaping_or_absolute_links(self):
        payload = self.root / "runtime"
        payload.mkdir()
        (self.root / "outside").touch()
        (payload / "entry").touch()
        link = payload / "link"
        link.symlink_to("entry")
        archive.validate_tree(payload)
        link.unlink()
        for target in ("../outside", self.root / "outside"):
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                archive.validate_tree(payload)
            link.unlink()

    def test_tampered_kit_is_rejected_before_install(self):
        kit = self.root / "kit"
        kit.mkdir()
        (kit / "file").write_bytes(b"clean")
        checks = f"{hashlib.sha256(b'clean').hexdigest()}  ./file\n"
        (kit / "kit.sha256").write_text(checks, encoding="utf-8")
        digest = hashlib.sha256(checks.encode()).hexdigest()
        script = Path(__file__).with_name("assemble.sh")
        output = self.root / "out"
        output.mkdir()
        app = self.root / "app"
        app.touch()
        for tamper in ("content", "extra"):
            (kit / "file").write_text("dirty" if tamper == "content" else "clean")
            if tamper == "extra":
                (kit / "extra").touch()
            result = subprocess.run(["bash", script, kit, digest, app, "a" * 40, output],
                                    capture_output=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
