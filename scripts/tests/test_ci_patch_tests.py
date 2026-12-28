"""scripts/ci_patch_tests.py: CI runs the driver tests that our patches add or change."""

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import ci_patch_tests  # noqa: E402

PATCH = """What: +++ b/tests/unit_tests/test_only_in_the_note.py

diff --git a/{path} b/{path}
--- a/{path}
+++ b/{path}
@@ -1 +1 @@
-old
+new
"""


class TestsOfThePatches(unittest.TestCase):
    def listed(self, *paths: str, platform: str = "linux") -> "list[str]":
        with tempfile.TemporaryDirectory() as folder:
            patches = []
            for number, path in enumerate(paths, 1):
                patch = Path(folder) / f"{number:04}-a.patch"
                patch.write_text(PATCH.format(path=path), encoding="utf-8")
                patches.append(patch)
            return ci_patch_tests.python_tests(patches, platform)

    def test_each_python_test_a_patch_changes_is_listed_once(self):
        self.assertEqual(self.listed("tests/unit_tests/test_b.py", "tests/regression/test_a.py", "tests/unit_tests/test_b.py"),
                         ["tests/regression/test_a.py", "tests/unit_tests/test_b.py"])

    def test_code_helpers_native_and_desktop_tests_are_left_out(self):
        self.assertEqual(self.listed("computer_use_engine/client/app.py", "tests/conftest.py", "tests/manual/test_by_hand.py",
                                     "tests/native/windows/IntentTests.cs"), [])

    def test_only_linux_runs_the_tests_of_the_linux_driver(self):
        paths = ("tests/regression/test_linux_cells.py", "tests/unit_tests/test_b.py")
        for platform in ("win32", "darwin"):
            self.assertEqual(self.listed(*paths, platform=platform), ["tests/unit_tests/test_b.py"])
        self.assertEqual(self.listed(*paths, platform="linux"), list(paths))

    def test_a_deleted_test_is_left_out(self):
        with tempfile.TemporaryDirectory() as folder:
            patch = Path(folder) / "0001-a.patch"
            patch.write_text("diff --git a/tests/test_x.py b/tests/test_x.py\n--- a/tests/test_x.py\n+++ /dev/null\n", encoding="utf-8")
            self.assertEqual(ci_patch_tests.python_tests([patch], "linux"), [])


if __name__ == "__main__":
    unittest.main()
