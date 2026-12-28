import io
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from openskydive_bridge import computer_folders, windows_folders

IMAGE = Path("Pictures/Screenshots/Screenshot $x' [文].png")


@pytest.mark.parametrize("reply,code,permission,sent,ok", [
    ("open\nselect\n", 0, [True, True, True], b"go\ngo\n", True),
    ("open\nselect\n", 1, [True, True, True], b"go\ngo\n", False),
    ("open\nselect\n", 0, [True, False], b"", False),
    ("open\nselect\n", 0, [True, True, False], b"go\n", False),
    ("select\n", 0, [True], b"", False),
    ("open\n", 0, [True, True], b"go\n", False),
])
def test_explorer_requires_both_permissions_and_verified_selection(monkeypatch, reply, code, permission, sent, ok) -> None:
    process = MagicMock()
    process.__enter__.return_value = process
    process.wait.return_value = code
    process.stdout = io.BytesIO(reply.encode())
    process.stdin = io.BytesIO()
    launch = Mock(return_value=process)
    monkeypatch.setattr("subprocess.Popen", launch)
    assert windows_folders.select_screenshot(IMAGE, Mock(side_effect=permission)) is ok
    assert process.stdin.getvalue() == sent
    assert launch.call_args.kwargs["env"]["OPENSKYDIVE_IMAGE"] == str(IMAGE)
    assert all(str(IMAGE) not in arg for arg in launch.call_args.args[0])


def test_cancel_before_screenshot_request_does_not_launch(monkeypatch) -> None:
    monkeypatch.setattr("subprocess.Popen", Mock(side_effect=AssertionError("unexpected launch")))
    assert not windows_folders.select_screenshot(IMAGE, lambda: False)


def test_only_screenshot_requests_use_the_explorer_view(monkeypatch) -> None:
    shot, download = Mock(return_value=False), Mock(return_value=True)
    monkeypatch.setattr(windows_folders, "select_screenshot", shot)
    monkeypatch.setattr(windows_folders, "select_item", download)
    assert not computer_folders._select_item("win32", IMAGE, lambda: True, "screenshots")
    assert computer_folders._select_item("win32", IMAGE, lambda: True, "downloads")
    assert shot.call_count == download.call_count == 1
