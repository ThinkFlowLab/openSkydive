"""The release check's pages open with all of their window on the screen, whatever its size (qa/live/screen_fit.py)."""

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import release_path  # noqa: F401 - makes qa/live and qa/demo importable

import bridge_task
import demo_platform
import run_demo
import screen_fit
from screen_fit import Area

GITHUB_MAC = Area(0, 30, 1024, 676)
LARGE = Area(0, 30, 1920, 960)


def mac_page(scratch: Path) -> None:
    run_demo.open_chrome("http://127.0.0.1/", str(scratch), "t")


def other_page(scratch: Path) -> None:
    stand_in = SimpleNamespace(CHROME="browser", WINDOW=run_demo.WINDOW, WINDOW_AT=run_demo.WINDOW_AT)
    demo_platform.make_open_chrome(stand_in)("http://127.0.0.1/", str(scratch), "t")


def form(scratch: Path) -> None:
    _, page, _ = bridge_task.prepare("form", str(scratch))
    page.close()


@pytest.fixture
def opened(monkeypatch, tmp_path):
    """Open one page on a screen of this size; where its browser was told to put the window."""
    commands: list[list[str]] = []
    monkeypatch.setattr(run_demo.subprocess, "Popen", lambda command, **_: commands.append(command))
    monkeypatch.setattr(bridge_task.time, "sleep", lambda _: None)

    def on(screen: Area | None, open_page) -> Area:
        monkeypatch.setattr(screen_fit, "usable_screen", lambda: screen)
        open_page(tmp_path)
        flags = " ".join(commands[-1])
        place, size = (re.search(rf"--window-{name}=(\d+),(\d+)", flags) for name in ("position", "size"))
        assert place and size
        return Area(*map(int, (*place.groups(), *size.groups())))

    return on


@pytest.mark.parametrize("open_page", [mac_page, other_page, form])
def test_the_whole_window_is_on_a_small_screen(opened, open_page):
    window = opened(GITHUB_MAC, open_page)
    assert window.x >= 0 and window.x + window.width <= 1024
    assert window.y >= 30 and window.y + window.height <= 706


@pytest.mark.parametrize("screen", [LARGE, None])
def test_a_window_that_fits_stays_where_and_as_large_as_it_was_asked_for(opened, screen):
    assert opened(screen, mac_page) == opened(screen, other_page) == Area(80, 40, 1280, 900)


def test_a_window_is_moved_before_it_is_made_smaller():
    assert screen_fit.fitted(Area(80, 40, 900, 600), GITHUB_MAC) == Area(80, 40, 900, 600)
    assert screen_fit.fitted(Area(200, 200, 900, 600), GITHUB_MAC) == Area(124, 106, 900, 600)
    assert screen_fit.fitted(Area(0, 0, 900, 900), GITHUB_MAC) == Area(0, 30, 900, 676)


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="the screen is not read there")
def test_this_computers_screen_can_be_read():
    screen = screen_fit.usable_screen()
    assert screen is not None and screen.width >= 640 and screen.height >= 480


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="the screen is not read there")
def test_a_screen_that_cannot_be_read_stops_the_run(monkeypatch):
    monkeypatch.setattr(screen_fit, "MAC_SCREEN", "throw new Error('no screen')")
    monkeypatch.setattr(screen_fit, "WINDOWS_SCREEN", "exit 3")
    screen_fit.usable_screen.cache_clear()
    with pytest.raises(subprocess.CalledProcessError):
        screen_fit.usable_screen()
