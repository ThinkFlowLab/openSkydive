"""The Linux runtime and .deb bundle what Cloud voice needs, and the build checks that it loads."""

import re
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
BUNDLE = (SCRIPTS / "bundle-runtime.sh").read_text(encoding="utf-8")
BUILD = (SCRIPTS / "build-linux.sh").read_text(encoding="utf-8")
CHECK = (SCRIPTS / "check_runtime.py").read_text(encoding="utf-8")


class LinuxRuntime(unittest.TestCase):
    def test_the_voice_extras_are_installed_on_linux(self) -> None:
        branch = re.search(r'elif \[ "\$\(uname\)" = "Linux" \]; then\n(.*?)\nfi', BUNDLE, re.S)
        self.assertIsNotNone(branch)
        self.assertIn("--extra live --extra local-words", branch.group(1))

    def test_websockets_is_kept_on_linux(self) -> None:
        self.assertIn("grep -vix 'websockets'", BUNDLE)

    def test_the_deb_depends_on_the_sound_libraries_cloud_voice_loads(self) -> None:
        packages = re.search(r"for package in (.*?); do", BUILD, re.S)
        self.assertIsNotNone(packages)
        self.assertIn("libpulse0", packages.group(1))
        self.assertIn("libspeexdsp1", packages.group(1))

    def test_the_build_checks_the_voice_modules_load_on_linux(self) -> None:
        self.assertIn('sys.platform in ("win32", "linux")', CHECK)


if __name__ == "__main__":
    unittest.main()
