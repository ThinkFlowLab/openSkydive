"""The Windows runtime bundles what Cloud voice and the Qwen brain import, and the build checks that they load."""

import re
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
PS1 = (SCRIPTS / "bundle-runtime.ps1").read_text(encoding="utf-8")
CHECK = (SCRIPTS / "check_runtime.py").read_text(encoding="utf-8")


def listed(name: str) -> set[str]:
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    return {line.partition("#")[0].strip().lower() for line in text.splitlines() if line.partition("#")[0].strip()}


class WindowsRuntime(unittest.TestCase):
    def test_the_voice_and_brain_extras_are_installed(self) -> None:
        install = re.search(r"uv pip install -q --python \"\$Runtime\\python\.exe\".*?\n.*?\n", PS1, re.S)
        self.assertIsNotNone(install)
        for extra in ("mcp", "live", "local-words"):
            self.assertIn(f"--extra {extra}", install.group())

    def test_websockets_is_not_uninstalled_on_windows(self) -> None:
        # left-out-unless-mlx.txt lists websockets for the Linux and Intel Mac runtimes, which bundle no Cloud voice.
        self.assertIn("websockets", listed("left-out-unless-mlx.txt"))
        self.assertRegex(PS1, r"Bundled\s*=\s*@\(\s*\"websockets\"")

    def test_the_build_checks_that_they_load_where_they_are_bundled(self) -> None:
        self.assertRegex(CHECK, r"VOICE_MODULES\s*=\s*\(\"websockets\", \"python_socks\", \"sherpa_onnx\", \"numpy\", \"certifi\", \"opencc\"\)")
        self.assertIn('sys.platform == "win32"', CHECK)


if __name__ == "__main__":
    unittest.main()
