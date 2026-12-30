"""Only an explicit request can save a screen image to the screenshots folder."""

import ctypes
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image, features
from tests.test_local_answers import Told

from openskydive_bridge import computer_capture
from openskydive_bridge.computer_capture import capture_for, save_screen
from openskydive_bridge.instant import wants_screenshot
from openskydive_bridge.scope import OneApp


@pytest.mark.parametrize("words", ["take a screenshot", "screen shot", "截图", "截个屏", "take a screenshot of my whole screen"])
def test_save_the_screen(words: str) -> None:
    assert wants_screenshot(words)


@pytest.mark.parametrize("words", [
    "take a screenshot of Slack", "screenshot this tab", "take a screenshot and send it to Lee", "don't screenshot",
    "save just this window", "给截图打码", "截个屏然后发给他", "截图这个窗口",
])
def test_a_partial_or_compound_request_cannot_capture_the_whole_screen(words: str) -> None:
    assert not wants_screenshot(words)


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"mode": "dry"}, {"mode": "guide"}, {"instant": False}])
async def test_restricted_requests_never_read_the_screen(options: dict[str, object]) -> None:
    told = Told(**options)
    told.session.use_capture(lambda allowed: pytest.fail("read the screen"))
    await told.says("take a screenshot")
    assert not told.desktop.calls


@pytest.mark.asyncio
async def test_a_local_capture_reports_the_filename_only() -> None:
    told = Told()
    told.session.use_capture(lambda allowed: Path("/private/alex/Screenshots/image.png"))
    await told.says("take a screenshot")
    assert not told.planner.queries and not told.desktop.calls
    assert "image.png" in told.said[0] and "Screenshots" in told.said[0] and "alex" not in told.said[0]


def test_two_captures_in_one_second_cannot_overwrite_each_other(tmp_path: Path, monkeypatch) -> None:
    picture = Image.new("RGB", (4, 3))
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: picture.copy())
    folder = tmp_path / "Pictures" / "Screenshots"
    now = datetime(2026, 12, 26, 22, 59, 12)
    saved = save_screen(folder, now, lambda: True, None)
    assert saved.parent == folder and saved.suffix == ".png"
    with Image.open(saved) as result:
        assert result.size == (4, 3)
    with pytest.raises(FileExistsError):
        save_screen(folder, now, lambda: True, None)
    assert len(list(folder.iterdir())) == 1


def test_a_withdrawn_permission_cannot_write_the_picture(tmp_path: Path, monkeypatch) -> None:
    read = Mock(return_value=Image.new("RGB", (4, 3)))
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", read)
    with pytest.raises(PermissionError):
        save_screen(tmp_path, datetime(2026, 12, 26), lambda: not read.called, None)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("env", [{}, {"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0"}, {"DISPLAY": ":1", "XDG_SESSION_TYPE": "wayland"}])
def test_linux_requires_x11(env: dict[str, str], monkeypatch) -> None:
    monkeypatch.setattr(features, "check_feature", lambda name: name == "xcb")
    assert capture_for("linux", env) is None


def test_mac_uses_the_screen_stream() -> None:
    assert capture_for("darwin", {}) is computer_capture.save_mac_screen


def test_windows_resolves_the_users_screenshots_folder(tmp_path: Path, monkeypatch) -> None:
    name = ctypes.create_unicode_buffer(str(tmp_path))
    free = Mock()

    def locate(ident, flags, token, result) -> int:
        assert ctypes.string_at(ident, 16).hex() == "81debeb794df8246a7d857a52620b86f"
        assert flags == 0x8000 and token is None
        ctypes.cast(result, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(name)
        return 0

    shell = SimpleNamespace(SHGetKnownFolderPath=locate)
    win = SimpleNamespace(shell32=shell, ole32=SimpleNamespace(CoTaskMemFree=free))
    monkeypatch.setattr(ctypes, "windll", win, raising=False)
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: Image.new("RGB", (4, 3)))
    capture = capture_for("win32", {})
    assert capture is not None
    assert capture(lambda: True).parent == tmp_path
    free.assert_called_once()
    def failed(ident, flags, token, result) -> int:
        locate(ident, flags, token, result)
        return 1

    shell.SHGetKnownFolderPath = failed
    with pytest.raises(OSError, match="Screenshots folder unavailable"):
        capture(lambda: True)
    assert free.call_count == 2
    shell.SHGetKnownFolderPath = Mock(return_value=0)
    with pytest.raises(OSError, match="Screenshots folder unavailable"):
        capture(lambda: True)
    shell.SHGetKnownFolderPath = Mock(return_value=1)
    with pytest.raises(OSError):
        capture(lambda: True)


ENDS_IN_A_SPACE = pytest.mark.skipif(sys.platform == "win32", reason="Windows drops the space at the end of a folder's name")


@pytest.mark.parametrize("name", [
    "Bilder", pytest.param("Pictures ", marks=ENDS_IN_A_SPACE), pytest.param(" Images ", marks=ENDS_IN_A_SPACE)])
def test_x11_uses_the_configured_pictures_directory(tmp_path: Path, monkeypatch, name: str) -> None:
    pictures = tmp_path / name
    read = Mock(return_value=Image.new("RGB", (4, 3)))
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", read)
    resolve = Mock(return_value=SimpleNamespace(stdout=f"{pictures}\n"))
    monkeypatch.setattr(computer_capture.subprocess, "run", resolve)
    monkeypatch.setattr(features, "check_feature", lambda name: name == "xcb")
    capture = capture_for("linux", {"DISPLAY": ":1"})
    assert capture is not None
    with pytest.raises(PermissionError):
        capture(lambda: False)
    read.assert_not_called()
    assert capture(lambda: True).parent == pictures / "Screenshots"
    read.assert_called_once_with(all_screens=True, xdisplay=":1")
    resolve.assert_called_once_with(["xdg-user-dir", "PICTURES"], check=True, capture_output=True, text=True, timeout=2)


def test_a_relative_directory_cannot_become_absolute_by_trimming_spaces(tmp_path: Path, monkeypatch) -> None:
    result = SimpleNamespace(stdout=f"  {tmp_path}/Bilder\n")
    monkeypatch.setattr(computer_capture.subprocess, "run", Mock(return_value=result))
    with pytest.raises(OSError, match="Pictures folder unavailable"):
        computer_capture._linux_folder()


def test_a_failed_encoding_leaves_no_image(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: Image.new("RGB", (4, 3)))
    monkeypatch.setattr(Image.Image, "save", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        save_screen(tmp_path, datetime(2026, 12, 26), lambda: True, None)
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_an_explicit_chinese_request_reports_a_local_picture() -> None:
    told = Told()
    told.session.use_capture(lambda allowed: Path("Pictures/Screenshots/image.png"))
    await told.says("截个屏")
    assert told.said == ["已将 image.png 保存到 Screenshots。"]
    assert not told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["timeout", "private", "permission", "pause"])
async def test_no_retry_after_capture_was_interrupted(reason: str) -> None:
    told = Told()
    callbacks: list[Callable[[], bool]] = []

    def interrupted(allowed: Callable[[], bool]) -> Path:
        callbacks.append(allowed)
        assert allowed()
        if reason == "timeout":
            raise TimeoutError("no response")
        if reason == "private":
            told.session._scope = OneApp("Notes")
        if reason == "pause":
            told.session._arbiter.epoch += 1
        if reason != "permission":
            assert not allowed()
        raise PermissionError("capture interrupted")

    told.session.use_capture(interrupted)
    await told.says("take a screenshot")
    assert len(callbacks) == 1 and not callbacks[0]()
    assert "failed" in told.kinds and not told.planner.queries


@pytest.mark.asyncio
async def test_a_request_about_one_window_goes_to_the_planner() -> None:
    told = Told()
    told.session.use_capture(lambda allowed: pytest.fail("captured the whole screen"))
    await told.says("take a screenshot of this window", "take a screenshot")
    assert len(told.planner.queries) == 2


def test_a_withdrawn_permission_during_encoding_keeps_the_folder_empty(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: Image.new("RGB", (4, 3)))
    allowed = iter([True, True, True, False])
    with pytest.raises(PermissionError):
        save_screen(tmp_path, datetime(2026, 12, 26), lambda: next(allowed), None)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("missing", [True, False])
def test_local_pictures_fallback_is_only_for_a_missing_xdg_tool(tmp_path: Path, monkeypatch, missing: bool) -> None:
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: Image.new("RGB", (4, 3)))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    resolve = Mock(side_effect=FileNotFoundError()) if missing else Mock(return_value=SimpleNamespace(stdout="relative"))
    monkeypatch.setattr(computer_capture.subprocess, "run", resolve)
    monkeypatch.setattr(features, "check_feature", lambda name: name == "xcb")
    capture = capture_for("linux", {"DISPLAY": ":1"})
    assert capture is not None
    if missing:
        assert capture(lambda: True).parent == tmp_path / "Pictures" / "Screenshots"
    else:
        with pytest.raises(OSError):
            capture(lambda: True)


def test_interruption_when_opening_the_staging_file_prevents_encoding(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda all_screens, xdisplay: Image.new("RGB", (4, 3)))
    opener = Mock(wraps=computer_capture._private)
    encode = Mock()
    monkeypatch.setattr(computer_capture, "_private", opener)
    monkeypatch.setattr(Image.Image, "save", encode)
    with pytest.raises(PermissionError):
        save_screen(tmp_path, datetime(2026, 12, 26), lambda: not opener.called, None)
    encode.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_x11_without_xcb_falls_back_to_the_planner(monkeypatch) -> None:
    monkeypatch.setattr(features, "check_feature", lambda name: False)
    monkeypatch.setattr(computer_capture.ImageGrab, "grab", lambda **kwargs: pytest.fail("tried an unavailable capture"))
    told = Told()
    told.session.use_capture(capture_for("linux", {"DISPLAY": ":1"}))
    await told.says("take a screenshot")
    assert told.planner.queries
