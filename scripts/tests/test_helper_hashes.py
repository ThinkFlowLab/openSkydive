"""After the agent's helper is signed again, the driver's two file lists name its new files (scripts/helper_hashes.py)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "helper_hashes.py"
HELPER = "os_adapter/macos/.build/Jiuwen CUA.app/Contents/MacOS/computer-use-driver"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class HelperHashes(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.helper = self.root / HELPER
        self.helper.parent.mkdir(parents=True)
        self.helper.write_bytes(b"as built")
        (self.root / "cursor.svg").write_text("<svg/>")
        backend = {"files": {HELPER: {"mode": 493, "sha256": sha256(self.helper)}}, "protocol": 7}
        self.write("backend.json", backend)
        self.write("manifest.json", {name: sha256(self.root / name) for name in ("backend.json", "cursor.svg", HELPER)})

    def write(self, name: str, value: object) -> None:
        (self.root / name).write_text(json.dumps(value, sort_keys=True, separators=(",", ":")), encoding="utf-8")

    def read(self, name: str) -> dict:
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def run_script(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), str(self.root)], capture_output=True, text=True)

    def test_a_signed_helper_gets_its_new_hash_in_both_lists(self) -> None:
        before = self.read("manifest.json")
        self.helper.write_bytes(b"signed again")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["backend.json", HELPER])
        backend, manifest = self.read("backend.json"), self.read("manifest.json")
        self.assertEqual(backend["files"][HELPER], {"mode": 493, "sha256": sha256(self.helper)})
        self.assertEqual(backend["protocol"], 7)
        self.assertEqual(manifest, {name: sha256(self.root / name) for name in before})

    def test_lists_that_are_right_are_left_alone(self) -> None:
        before = [(self.root / name).read_bytes() for name in ("backend.json", "manifest.json")]
        result = self.run_script()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual([(self.root / name).read_bytes() for name in ("backend.json", "manifest.json")], before)

    def test_a_listed_file_that_is_missing_stops_it(self) -> None:
        self.helper.unlink()
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FileNotFoundError", result.stderr)


if __name__ == "__main__":
    unittest.main()
