"""Two releases signed with one certificate are the same app to macOS, so it keeps the permissions a person gave.

A certificate made for the test, in a keychain of its own, and a stand-in app: no real key, no permission asked for.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
RESOURCES = "Contents/Resources/bridge/runtime/lib/python3.12/site-packages/computer_use/_resources"
HELPER = "os_adapter/macos/.build/Jiuwen CUA.app"
STREAM = "Contents/Helpers/OpenSkydiveScreenStream.app"
IDENTIFIERS = {
    "": "dev.thinkflowlab.openskydive",
    f"{RESOURCES}/{HELPER}": "com.openjiuwen.cua",
    STREAM: "dev.thinkflowlab.openskydive.capture",
}


def run(*command: str | Path, **environment: str) -> str:
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True, env={**os.environ, **environment})
    if done.returncode:
        raise AssertionError(f"{command[0]} failed: {done.stdout}{done.stderr}")
    return done.stdout


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundle(path: Path, identifier: str, executable: str) -> Path:
    """An app whose program is a copy of ``executable``, unsigned lists included later."""
    program = path / "Contents" / "MacOS" / "program"
    program.parent.mkdir(parents=True)
    shutil.copy(executable, program)
    info = {"CFBundleIdentifier": identifier, "CFBundleExecutable": "program", "CFBundlePackageType": "APPL"}
    (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    return program


@unittest.skipUnless(sys.platform == "darwin", "codesign is macOS only")
class OneCertificate(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def app(self, name: str, executable: str) -> Path:
        """A stand-in for openSkydive.app; ``executable`` stands for what changes from one release to the next."""
        app = self.folder / name / "openSkydive.app"
        bundle(app, IDENTIFIERS[""], executable)
        resources = app / RESOURCES
        program = bundle(resources / HELPER, "com.openjiuwen.cua", executable)
        bundle(app / STREAM, IDENTIFIERS[STREAM], executable)
        listed = str(program.relative_to(resources))
        (resources / "backend.json").write_text(json.dumps({"files": {listed: {"mode": 493, "sha256": "as built"}}}))
        (resources / "manifest.json").write_text(json.dumps({"backend.json": "as built", listed: "as built"}))
        return app

    def identity(self, name: str) -> dict[str, str]:
        run("bash", SCRIPTS / "throwaway-mac-certificate.sh", self.folder / f"{name}.p12", MAC_CERT_PASSWORD="test")
        keychain = self.folder / f"{name}.keychain-db"
        self.addCleanup(subprocess.run, ["security", "delete-keychain", str(keychain)], capture_output=True)
        printed = run("bash", SCRIPTS / "import-mac-certificate.sh", self.folder / f"{name}.p12", keychain,
                      MAC_CERT_PASSWORD="test")
        return {"MAC_SIGN_IDENTITY": printed.strip(), "MAC_SIGN_KEYCHAIN": str(keychain), "HOME": str(self.home(keychain))}

    def home(self, keychain: Path) -> Path:
        """A home folder whose keychain search list has only ``keychain``.

        macOS 26's codesign finds an identity only in a keychain on that list, whatever --keychain says. The list of the
        person who runs the test is not changed.
        """
        home = self.folder / f"{keychain.name}-home"
        listed = {"DbName": str(keychain), "GUID": "{87191ca3-0fc9-11d4-849a-000502b52122}",  # Apple's file keychains
                  "SubserviceId": 0, "SubserviceType": 6}
        preferences = home / "Library" / "Preferences" / "com.apple.security.plist"
        preferences.parent.mkdir(parents=True)
        preferences.write_bytes(plistlib.dumps({"DLDBSearchList": [listed]}))
        return home

    def requirements(self, app: Path) -> dict[str, str]:
        """What macOS keeps with a permission, for each signed part."""
        return {part: run("codesign", "-d", "-r-", app / part).strip() for part in IDENTIFIERS}

    def test_the_next_release_meets_what_macos_kept_for_the_last(self) -> None:
        identity = self.identity("one")
        old, new = self.app("old", "/bin/ls"), self.app("new", "/bin/cat")
        for app in (old, new):
            run("bash", SCRIPTS / "sign-mac.sh", app, **identity)
        kept = self.requirements(old)
        self.assertEqual(kept, self.requirements(new))
        for part, identifier in IDENTIFIERS.items():
            self.assertIn(f'identifier "{identifier}" and certificate leaf = H"', kept[part])
            run("codesign", "--verify", "--strict", new / part)

    def test_the_drivers_lists_name_the_signed_helper(self) -> None:
        app = self.app("app", "/bin/ls")
        run("bash", SCRIPTS / "sign-mac.sh", app, **self.identity("one"))
        resources = app / RESOURCES
        manifest = json.loads((resources / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest, {name: sha256(resources / name) for name in manifest})

    def test_another_certificate_is_another_app(self) -> None:
        first, second = self.app("first", "/bin/ls"), self.app("second", "/bin/ls")
        run("bash", SCRIPTS / "sign-mac.sh", first, **self.identity("one"))
        run("bash", SCRIPTS / "sign-mac.sh", second, **self.identity("two"))
        self.assertNotEqual(self.requirements(first), self.requirements(second))

    def test_a_release_with_another_certificate_than_the_last_stops_before_it_signs(self) -> None:
        certificate = self.folder / "new.p12"
        sha1 = run("bash", SCRIPTS / "throwaway-mac-certificate.sh", certificate, MAC_CERT_PASSWORD="test").strip()
        release = {**os.environ, "MAC_CERT_PASSWORD": "test",
                   "MAC_CERT_P12": base64.b64encode(certificate.read_bytes()).decode()}
        command = ["bash", str(SCRIPTS / "sign-mac-release.sh"), str(self.folder / "no.dmg"), str(self.folder)]
        other = subprocess.run(command, capture_output=True, text=True, env={**release, "MAC_CERT_SHA1": "0" * 40})
        self.assertNotEqual(other.returncode, 0)
        self.assertIn(f"another certificate ({sha1})", other.stderr)
        unnamed = subprocess.run(command, capture_output=True, text=True, env={**release, "MAC_CERT_SHA1": ""})
        self.assertIn("MAC_CERT_SHA1", unnamed.stderr)
        same = subprocess.run(command, capture_output=True, text=True, env={**release, "MAC_CERT_SHA1": sha1})
        self.assertNotIn("another certificate", same.stderr)

    def test_it_stops_without_an_identity(self) -> None:
        app = self.app("app", "/bin/ls")
        done = subprocess.run(["bash", str(SCRIPTS / "sign-mac.sh"), str(app)], capture_output=True, text=True,
                              env={**os.environ, "MAC_SIGN_IDENTITY": "", "MAC_SIGN_KEYCHAIN": ""})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("MAC_SIGN_IDENTITY", done.stderr)


if __name__ == "__main__":
    unittest.main()
