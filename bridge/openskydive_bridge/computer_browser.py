"""Opens a page in the default browser, and says whether something took it."""

import shutil
import subprocess
import webbrowser
from collections.abc import Callable

FAILS_WITHIN_S = 1.5  # xdg-open ends at once when nothing opens links; where it starts the browser itself, it stays


def _open_on_linux(address: str) -> bool:
    """xdg-open, watched: ``webbrowser`` says yes before it has failed."""
    return launch(["xdg-open", address])


def launch(command: list[str]) -> bool:
    opening = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return opening.wait(FAILS_WITHIN_S) == 0
    except subprocess.TimeoutExpired:
        return True


def page_opener(platform: str) -> Callable[[str], bool]:
    return _open_on_linux if platform.startswith("linux") and shutil.which("xdg-open") else webbrowser.open
