import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401
import installed

CHROME = shutil.which("google-chrome") or installed.bridge_task.CHROME


@pytest.mark.skipif(not Path(CHROME).is_file(), reason="Needs Chrome")
@pytest.mark.parametrize(("script", "expected"), [
    ("document.querySelector('#name').click()", True),
    ("document.dispatchEvent(new KeyboardEvent('keydown', {key:'Tab'}))", True),
    ("document.querySelector('#password').dispatchEvent(new Event('input'))", True),
    ("document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape'}))", False),
])
def test_browser_reports_form_activity(tmp_path: Path, script: str, expected: bool) -> None:
    class Probe(installed.StopPage):
        def document(self) -> bytes:
            return super().document() + f"<script>{script}</script>".encode()

    page = Probe()
    page.start()
    try:
        with subprocess.Popen([CHROME, "--headless", "--no-first-run", f"--user-data-dir={tmp_path}", page.url],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
            try:
                deadline = time.monotonic() + 10
                while not page.heartbeat and time.monotonic() < deadline:
                    time.sleep(.05)
                assert page.heartbeat > 0
                assert bool(page.last_input) == expected
                assert not page.ops
            finally:
                browser.terminate()
                browser.wait(5)
    finally:
        page.close()
