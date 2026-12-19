"""Checks for the support1 archive builder. The full rebuild runs only when the pinned packages are present."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support_capsule as capsule  # noqa: E402

SUPPORT1_SHA256 = "0f77ba7ffc3209a9f7200e16ae4909fab8b1fdc6f92c9e271800975064a3bb10"


class SupportCapsuleTest(unittest.TestCase):
    def test_tampered_package_is_refused_before_it_is_read(self):
        with tempfile.TemporaryDirectory() as folder:
            filename, _, _, _ = capsule.PACKAGES[0]
            Path(folder, filename).write_bytes(b"not the pinned package")
            with self.assertRaises(SystemExit):
                capsule.members(Path(folder, filename), capsule.PACKAGES[0][1])

    def test_existing_output_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder, "support.tar")
            out.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                capsule.write([("lib", {})], out)
            self.assertEqual(out.read_bytes(), b"keep")

    def test_pins_are_complete_and_unique(self):
        names = [row[0] for row in capsule.PACKAGES]
        self.assertEqual(len(names), len(set(names)))
        for _, digest, _, _ in capsule.PACKAGES:
            self.assertRegex(digest, "^[0-9a-f]{64}$")

    @unittest.skipUnless(os.environ.get("OSD_SUPPORT_DEBS"), "set OSD_SUPPORT_DEBS to the pinned package folder")
    def test_rebuild_matches_support1_twice(self):
        debs = Path(os.environ["OSD_SUPPORT_DEBS"])
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder, "a.tar"), Path(folder, "b.tar")
            self.assertEqual(capsule.write(capsule.entries(debs), first), SUPPORT1_SHA256)
            self.assertEqual(capsule.write(capsule.entries(debs), second), SUPPORT1_SHA256)
            self.assertEqual(hashlib.sha256(first.read_bytes()).hexdigest(), SUPPORT1_SHA256)


if __name__ == "__main__":
    unittest.main()
