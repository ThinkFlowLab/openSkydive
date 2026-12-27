"""scripts/make-dmg.sh when Apple's hdiutil fails for a moment, always, or never ends. Stand-in tools: no disk image."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "make-dmg.sh"
# Writes the image it was asked for, after failing or hanging as often as the file `trouble` says.
HDIUTIL = """#!/bin/sh
cd "$(dirname "$0")"
echo "$1" >>calls
how="$(head -n 1 trouble)"
sed 1d trouble >rest && mv rest trouble
case "$how" in
  fail) echo "hdiutil: $1 failed - Resource busy" >&2; exit 1 ;;
  hang) exec sleep 30 ;;
esac
for last; do :; done
echo image >"$last"
"""


@unittest.skipIf(os.name == "nt", "make-dmg.sh is the macOS build")
class MakeDmg(unittest.TestCase):
    def make(self, *trouble: str) -> tuple[subprocess.CompletedProcess[str], list[str], bool]:
        """What the script did, the hdiutil commands it ran, and whether there is an image."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for tool, text in {"hdiutil": HDIUTIL, "ditto": "#!/bin/sh\nexit 0\n"}.items():
                (folder / tool).write_text(text)
                (folder / tool).chmod(0o755)
            (folder / "trouble").write_text("".join(f"{one}\n" for one in trouble))
            environment = {**os.environ, "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
                           "HDIUTIL_LIMIT_S": "1", "HDIUTIL_PAUSE_S": "0"}
            image = folder / "out" / "app.dmg"
            done = subprocess.run(["bash", str(SCRIPT), str(folder / "openSkydive.app"), str(image)], env=environment,
                                  capture_output=True, text=True)
            return done, (folder / "calls").read_text(encoding="utf-8").split(), image.exists()

    def test_it_makes_the_image_in_two_steps(self) -> None:
        done, calls, made = self.make()
        self.assertEqual((done.returncode, calls, made), (0, ["create", "convert"], True), done.stderr)

    def test_a_step_that_fails_or_hangs_for_a_moment_is_tried_again(self) -> None:
        done, calls, made = self.make("fail", "hang", "ok", "fail")
        self.assertEqual((done.returncode, made), (0, True), done.stderr)
        self.assertEqual(calls, ["create"] * 3 + ["convert"] * 2)
        self.assertIn("Resource busy", done.stderr)

    def test_a_step_that_keeps_failing_stops_the_build_and_says_why(self) -> None:
        done, calls, made = self.make("fail", "fail", "fail")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual((calls, made), (["create"] * 3, False))
        self.assertIn("hdiutil create failed 3 times", done.stderr)


if __name__ == "__main__":
    unittest.main()
