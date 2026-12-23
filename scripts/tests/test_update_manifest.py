"""latest.json, which an installed app reads to update itself (scripts/update_manifest.py)."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "update_manifest.py"
MAC, WINDOWS = "openSkydive-macOS.app.tar.gz", "openSkydive-Windows-setup.exe"


def key(name: bytes) -> str:
    """The public key file ``tauri signer generate`` writes, for the key with this 8-byte id."""
    line = base64.b64encode(b"Ed" + name + bytes(32)).decode()
    return base64.b64encode(f"untrusted comment: minisign public key\n{line}\n".encode()).decode()


def signature(file: str, version: str, name: bytes = b"ours....") -> str:
    """What ``tauri signer sign --app-version`` writes beside a file."""
    line = base64.b64encode(b"ED" + name + bytes(64)).decode()
    text = (f"untrusted comment: signature from tauri secret key\n{line}\n"
            f"trusted comment: timestamp:1798020633\tfile:{file}\tversion:{version}\nBBBB\n")
    return base64.b64encode(text.encode()).decode()


class UpdateManifest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.config = self.folder / "tauri.conf.json"
        self.config.write_text(json.dumps({"version": "0.4.0"}), encoding="utf-8")
        self.key = self.folder / "update-key.pub"
        self.key.write_text(key(b"ours....") + "\n", encoding="utf-8")
        for file in (MAC, WINDOWS):
            self.sign(file, "0.4.0")

    def sign(self, file: str, version: str) -> None:
        (self.folder / f"{file}.sig").write_text(signature(file, version), encoding="utf-8")

    def run_script(self, tag: str) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, str(SCRIPT), tag, str(self.folder), "--config", str(self.config),
                   "--key", str(self.key)]
        return subprocess.run(command, capture_output=True, text=True)

    def refused(self, tag: str, why: str) -> None:
        result = self.run_script(tag)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(why, result.stderr)
        self.assertFalse((self.folder / "latest.json").exists())

    def test_it_names_each_systems_file_in_this_release_with_its_signature(self) -> None:
        result = self.run_script("v0.4.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        release = "https://github.com/ThinkFlowLab/openSkydive/releases/download/v0.4.0"
        self.assertEqual(json.loads((self.folder / "latest.json").read_text(encoding="utf-8")), {
            "version": "0.4.0",
            "platforms": {
                "darwin-aarch64": {"url": f"{release}/{MAC}", "signature": signature(MAC, "0.4.0")},
                "windows-x86_64": {"url": f"{release}/{WINDOWS}", "signature": signature(WINDOWS, "0.4.0")},
            },
        })

    def test_a_tag_that_is_not_the_apps_version_is_refused(self) -> None:
        self.refused("v0.4.1", "the tag v0.4.1 is not the app's version, 0.4.0")

    def test_a_signature_for_another_version_or_file_is_refused(self) -> None:
        self.sign(MAC, "0.3.0")
        self.refused("v0.4.0", f"{MAC}.sig is not for version 0.4.0")
        self.sign(MAC, "0.4.0")
        (self.folder / f"{WINDOWS}.sig").write_text(signature(MAC, "0.4.0"), encoding="utf-8")
        self.refused("v0.4.0", f"{WINDOWS}.sig is not for {WINDOWS}")

    def test_a_signature_that_names_no_version_is_refused(self) -> None:
        line = base64.b64encode(b"EDours...." + bytes(64)).decode()
        text = f"untrusted comment: x\n{line}\ntrusted comment: timestamp:1\tfile:{MAC}\nBBBB\n"
        (self.folder / f"{MAC}.sig").write_text(base64.b64encode(text.encode()).decode(), encoding="utf-8")
        self.refused("v0.4.0", f"{MAC}.sig is not for version 0.4.0")

    def test_a_signature_the_app_would_refuse_for_its_key_is_refused(self) -> None:
        (self.folder / f"{MAC}.sig").write_text(signature(MAC, "0.4.0", b"another."), encoding="utf-8")
        self.refused("v0.4.0", f"{MAC}.sig is not made with the key in update-key.pub")

    def test_without_the_apps_key_nothing_is_released(self) -> None:
        self.key.write_text("", encoding="utf-8")
        self.refused("v0.4.0", "update-key.pub is empty")

    def test_a_missing_signature_is_refused(self) -> None:
        (self.folder / f"{WINDOWS}.sig").unlink()
        self.refused("v0.4.0", "FileNotFoundError")


if __name__ == "__main__":
    unittest.main()
