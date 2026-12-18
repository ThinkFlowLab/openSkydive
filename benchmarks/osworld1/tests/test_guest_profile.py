import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import guest_profile


class GuestProfileTest(unittest.TestCase):
    def test_raw_preserves_whitespace_and_never_opens_profile(self):
        original = "  Read the window.\r\n"
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            self.assertEqual(guest_profile.task_text("raw", original), original)

    def test_assisted_adds_only_reviewed_text(self):
        original = "Read the window."
        for version, (name, _) in guest_profile.PROFILES.items():
            with self.subTest(version=version):
                expected = original.encode() + b"\n\n" + (guest_profile.PROFILE_DIR / name).read_bytes()
                self.assertEqual(guest_profile.task_text(version, original).encode(), expected)
                self.assertEqual(guest_profile.system_suffix(version), guest_profile.system_suffix("raw"))

    def test_corrupt_content_aborts_assisted_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile.txt"
            profile.write_bytes(b"Unreviewed text")
            with patch.object(guest_profile, "PROFILE_DIR", Path(tmp)), self.assertRaises(ValueError):
                guest_profile.task_text("assisted-v1", "Read the window.")

    def test_unknown_profile_rejected_before_io(self):
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            for callback, args in [(guest_profile.system_suffix, ()), (guest_profile.task_text, ("task",))]:
                with self.assertRaises(ValueError):
                    callback("../other", *args)
