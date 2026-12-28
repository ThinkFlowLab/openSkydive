"""One local frame from the Mac helper with simulated displays and permissions."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from PIL import Image
from tests.test_local_answers import Told
from tests.test_instant import _wait_for

from openskydive_bridge.protocol import Command

from openskydive_bridge import computer_capture as capture
from openskydive_bridge import screen_stream as screen


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "Desktop").mkdir()
    monkeypatch.setattr(screen, "list_displays", lambda: [
        {"main": False, "x": -40, "y": 2, "width": 40, "height": 80},
        {"main": True, "id": 42, "x": 0, "y": 0, "width": 30, "height": 20},
    ])
    helper = MagicMock()
    stream = helper.return_value.__enter__.return_value
    stream.display_id, stream.region = 42, (0, 0, 30, 20)
    frame = stream.wait_newer.return_value
    helper.return_value.__enter__.return_value.wait_newer.side_effect = lambda seq, timeout: frame if seq < 1 else None
    frame.image.side_effect = lambda: Image.new("RGB", (60, 40), "red")
    monkeypatch.setattr(screen, "ScreenStream", helper)
    monkeypatch.setattr(capture.ImageGrab, "grab", Mock(side_effect=AssertionError("unexpected screen read")))
    return helper


def test_save_one_main_display_frame_only_with_existing_access(desktop: MagicMock, tmp_path: Path) -> None:
    saved = capture.save_mac_screen(lambda: True)
    assert saved.parent == tmp_path / "Desktop" and saved.name.startswith("Screenshot ")
    assert saved.suffix == ".png"
    if os.name == "posix":
        assert saved.stat().st_mode & 0o777 == 0o600
    with Image.open(saved) as picture:
        assert picture.size == (60, 40) and picture.getpixel((0, 0)) == (255, 0, 0)
    assert desktop.call_args.kwargs["region"] == (0, 0, 30, 20)
    assert desktop.call_args.kwargs["extra_args"] == ["--require-access", "--display", "42"]
    desktop.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("reason", [screen.ScreenRecordingPermission, screen.ScreenStreamUnavailable])
def test_denial_never_writes_or_uses_another_capture_method(desktop: MagicMock, tmp_path: Path, reason: type[Exception]) -> None:
    desktop.return_value.__enter__.side_effect = reason("unavailable")
    with pytest.raises(reason):
        capture.save_mac_screen(lambda: True)
    assert not list((tmp_path / "Desktop").iterdir())


def test_no_frame_cannot_create_a_file(desktop: MagicMock, tmp_path: Path) -> None:
    desktop.return_value.__enter__.return_value.wait_newer.side_effect = lambda seq, timeout: None
    with pytest.raises(TimeoutError):
        capture.save_mac_screen(lambda: True)
    assert not list((tmp_path / "Desktop").iterdir())
    desktop.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("at", range(7))
def test_interrupted_capture_discards_the_picture(desktop: MagicMock, tmp_path: Path, at: int) -> None:
    with pytest.raises(PermissionError):
        capture.save_mac_screen(Mock(side_effect=[True] * at + [False]))
    assert not list((tmp_path / "Desktop").iterdir())
    if at < 2:
        desktop.assert_not_called()


def test_no_main_display_cannot_choose_a_secondary_monitor(desktop: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(screen, "list_displays", lambda: [{"main": False}])
    with pytest.raises(screen.ScreenStreamUnavailable):
        capture.save_mac_screen(lambda: True)
    desktop.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin" or screen.offered() is not None, reason="Needs the Mac helper")
def test_mac_helper_accepts_the_access_option_with_synthetic_pixels() -> None:
    with screen.ScreenStream(region=(0, 0, 60, 40), synthetic=(60, 40), extra_args=["--require-access"]) as stream:
        frame = stream.wait_newer(0, 2)
        assert frame and (frame.width, frame.height) == (60, 40)


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["take a screenshot", "截个屏"])
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_mac_request_uses_the_main_display(desktop: MagicMock, words: str, mode: str) -> None:
    told = Told(mode=mode)
    told.session.use_capture(capture.capture_for("darwin", {}))
    await told.says(words)
    assert not told.planner.queries and not told.desktop.calls
    if mode == "act":
        assert "Desktop" in told.said[0] and ".png" in told.said[0]
        desktop.assert_called_once()
    else:
        desktop.assert_not_called()
        assert ("main display" in told.said[0] or "主屏幕" in told.said[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [screen.ScreenRecordingPermission, screen.ScreenStreamUnavailable, screen.ScreenStreamError, TimeoutError, OSError])
async def test_only_missing_mac_access_hands_the_request_to_the_planner(desktop: MagicMock, reason: type[Exception], tmp_path: Path) -> None:
    desktop.return_value.__enter__.side_effect = reason("unavailable")
    told = Told()
    told.session.use_capture(capture.save_mac_screen)
    await told.says("take a screenshot")
    desktop.assert_called_once()
    assert not list((tmp_path / "Desktop").iterdir())
    if reason in (screen.ScreenRecordingPermission, screen.ScreenStreamUnavailable):
        assert len(told.planner.queries) == 1 and "Screen Recording" in told.said[0]
    else:
        assert not told.planner.queries and "failed" in told.kinds


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["privacy", "pause"])
async def test_queued_capture_expires_on_interruption(desktop: MagicMock, interrupt: str) -> None:
    told = Told()
    told.session.use_capture(capture.save_mac_screen)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "take a screenshot", "mode": "act"}))
        if interrupt == "privacy":
            for value in (True, False):
                change = Command("private_mode", {"on": value})
                told.session.arrived(change)
                await told.session.handle(change)
        else:
            for action in ("pause", "resume"):
                await told.session.handle(Command(action, {"task": "t"}))
        result = await _wait_for(told._events, "done", "failed")
        assert result.type == "done" and result.fields["summary"].code == "done.interrupted"
        assert not any(event.type == "acted" for event in told._events)
        desktop.assert_not_called()
        assert not told.planner.queries
    finally:
        await told.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["other", "bounds", "reassigned", "disconnected", "resized"])
async def test_display_changes_never_save_or_retry(desktop: MagicMock, change: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stream = desktop.return_value.__enter__.return_value
    before = screen.list_displays()
    main = before[-1]
    if change == "other":
        stream.display_id = 55
    elif change == "bounds":
        stream.region = (0, 0, 25, 20)
    else:
        after = [{"reassigned": dict(main, id=43), "resized": dict(main, width=40), "disconnected": dict(main, main=False)}[change]]
        monkeypatch.setattr(screen, "list_displays", Mock(side_effect=[before, after]))
    told = Told()
    told.session.use_capture(capture.save_mac_screen)
    await told.says("take a screenshot")
    assert not list((tmp_path / "Desktop").iterdir())
    assert not told.planner.queries and "failed" in told.kinds


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="Needs the Mac Swift compiler")
def test_native_startup_failure_distinguishes_denial(tmp_path: Path) -> None:
    package = Path(__file__).parents[1] / "native" / "screen-stream"
    logic = package / "Sources" / "openskydive-screen-stream" / "CaptureFailure.swift"
    checks = package / "Tests" / "ScreenTests" / "main.swift"
    binary = tmp_path / "capture-failure"
    subprocess.run(["swiftc", logic, checks, "-o", binary], check=True, timeout=60)
    subprocess.run([binary], check=True, timeout=5)
