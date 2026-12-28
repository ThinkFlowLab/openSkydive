import io
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from openskydive_bridge import computer_folders, explorer_selection, windows_folders

IMAGE = Path("Pictures/Screenshots/Screenshot $x' [文].png")


@pytest.mark.parametrize("reply,code,permission,sent,ok", [
    ("open\nrefresh\nselect\n", 0, [True, True, True, True], b"go\ngo\ngo\n", True),
    ("open\nrefresh\nselect\n", 1, [True, True, True, True], b"go\ngo\ngo\n", False),
    ("open\nrefresh\nselect\n", 0, [True, False], b"", False),
    ("open\nrefresh\nselect\n", 0, [True, True, False], b"go\n", False),
    ("open\nrefresh\nselect\n", 0, [True, True, True, False], b"go\ngo\n", False),
    ("open\nselect\n", 0, [True, True], b"go\n", False),
    ("select\n", 0, [True], b"", False),
    ("open\n", 0, [True, True], b"go\n", False),
])
def test_explorer_requires_all_permissions_and_verified_selection(monkeypatch, reply, code, permission, sent, ok) -> None:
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
    assert launch.call_args.kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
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


@pytest.mark.parametrize("stream", ["stdin", "stdout"])
def test_missing_pipe_cannot_authorize_an_explorer_action(monkeypatch, stream: str) -> None:
    process = MagicMock()
    process.__enter__.return_value = process
    setattr(process, stream, None)
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=process))
    with pytest.raises(AssertionError):
        windows_folders.select_screenshot(IMAGE, lambda: True)


def view_for(image: Path) -> MagicMock:
    view = MagicMock()
    view.Folder.Self.Path = str(image.parent)
    view.Folder.ParseName.return_value.Path = str(image)
    view.SelectedItems.return_value.Count = 1
    view.SelectedItems.return_value.Item.return_value.Path = str(image)
    return view


@pytest.mark.parametrize("case", ["ok", "missing", "ambiguous", "wrong", "gone", "denied", "empty", "extra", "another"])
def test_verify_the_exact_item_in_a_unique_folder_view(case: str, monkeypatch) -> None:
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(side_effect=[0, 0, 0, 2])))
    view = view_for(IMAGE)
    explorer = MagicMock(FullName=str(Path("System") / "explorer.exe"), Document=view, Busy=False)
    app = MagicMock()
    app.Windows.return_value = [explorer] * (2 if case == "ambiguous" else 1)
    if case == "missing":
        view.Folder.ParseName.return_value = None
    if case == "wrong":
        view.Folder.ParseName.return_value.Path = "other"
    if case in ("empty", "extra"):
        view.SelectedItems.return_value.Count = 0 if case == "empty" else 2
    if case == "another":
        view.SelectedItems.return_value.Item.return_value.Path = "other"

    def permit(stage: str) -> bool:
        if stage == "select" and case == "gone":
            view.Folder.Self.Path = "another"
        return case != "denied" or stage != "select"

    assert explorer_selection.show(app, IMAGE, permit) == (case == "ok")
    assert view.SelectItem.call_count == int(case in ("ok", "empty", "extra", "another"))
    if case == "ok":
        view.SelectedItems.return_value.Item.assert_called_once_with(0)


def test_unknown_window_and_timeout_never_select(monkeypatch) -> None:
    app = MagicMock()
    app.Windows.return_value = [MagicMock(FullName="other.exe", Document=view_for(IMAGE))]
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(side_effect=[0, 0.1, 2])))
    assert not explorer_selection.show(app, IMAGE, lambda _: True)
    assert app.Windows.call_count == 2


def test_permission_required_before_opening_the_folder() -> None:
    app = MagicMock()
    assert not explorer_selection.show(app, IMAGE, lambda _: False)
    app.Open.assert_not_called()


@pytest.mark.parametrize("reply,yes", [("go\n", True), ("stop\n", False), ("", False)])
def test_child_flushes_each_permission_request_before_waiting(monkeypatch, reply: str, yes: bool) -> None:
    output = MagicMock()
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setattr(sys, "stdin", io.StringIO(reply))
    assert explorer_selection._permit("select") is yes
    output.flush.assert_called_once()
    assert "".join(c.args[0] for c in output.write.call_args_list) == "select\n"


def test_wait_for_explorer_to_replace_the_previous_selection(monkeypatch) -> None:
    view = view_for(IMAGE)
    app = MagicMock()
    app.Windows.return_value = [MagicMock(FullName="explorer.exe", Document=view, Busy=False)]
    stale = view_for(Path("Screenshot previous.png")).SelectedItems()
    current = view.SelectedItems()
    view.SelectedItems.side_effect = [stale, current]
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(side_effect=[0, 0, 0, 0.1, 0.2])))
    assert explorer_selection.show(app, IMAGE, lambda _: True)
    view.SelectItem.assert_called_once()


def test_navigation_during_selection_cannot_confirm_the_previous_view() -> None:
    view = view_for(IMAGE)
    app = MagicMock()
    app.Windows.return_value = [MagicMock(FullName="explorer.exe", Document=view, Busy=False)]
    view.SelectItem.side_effect = lambda item, flags: setattr(view.Folder.Self, "Path", "another")
    assert not explorer_selection.show(app, IMAGE, lambda _: True)
    view.SelectedItems.assert_not_called()


def test_removed_selection_during_a_folder_update(monkeypatch: pytest.MonkeyPatch) -> None:
    view = view_for(IMAGE)
    vanished = MagicMock(Count=1)
    vanished.Item.return_value = None
    view.SelectedItems.side_effect = [vanished, view.SelectedItems.return_value]
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(return_value=1)))
    assert explorer_selection._confirmed(view, IMAGE, 2)
    assert view.SelectedItems.call_count == 2


@pytest.mark.parametrize("stage", ["open", "select"])
def test_reused_explorer_view_has_to_refresh_before_selection(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    view = view_for(IMAGE)
    explorer = MagicMock(FullName="explorer.exe", Document=view, Busy=False)
    app = MagicMock()
    app.Windows.return_value = [explorer]
    calls: list[str] = []
    explorer.Refresh.side_effect = lambda: calls.append("refresh")
    view.SelectItem.side_effect = lambda *_: calls.append("select")
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(return_value=1)))
    allowed = stage == "select"
    assert explorer_selection.show(app, IMAGE, lambda step: step != "select" or allowed) == allowed
    assert calls == (["refresh", "select"] if allowed else ["refresh"])


def test_busy_explorer_at_the_deadline_cannot_receive_a_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    view = view_for(IMAGE)
    explorer = MagicMock(FullName="explorer.exe", Document=view, Busy=True)
    app = MagicMock()
    app.Windows.return_value = [explorer]
    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=Mock(side_effect=[0, 0, 1, 2])))
    assert not explorer_selection.show(app, IMAGE, lambda _: True)
    view.SelectItem.assert_not_called()


@pytest.mark.parametrize("change", ["revoked", "navigated"])
def test_refresh_requires_both_permission_and_the_requested_folder(change: str) -> None:
    view = view_for(IMAGE)
    explorer = MagicMock(FullName="explorer.exe", Document=view, Busy=False)
    app = MagicMock()
    app.Windows.return_value = [explorer]

    def grant(stage: str) -> bool:
        if stage == "refresh":
            if change == "revoked":
                return False
            view.Folder.Self.Path = "other"
        return True

    assert not explorer_selection.show(app, IMAGE, grant)
    explorer.Refresh.assert_not_called()
    view.SelectItem.assert_not_called()


@pytest.mark.parametrize("expire", ["refresh", "select", "busy"])
def test_elapsed_time_while_waiting_for_permission_or_a_view(expire: str, monkeypatch: pytest.MonkeyPatch) -> None:
    view = view_for(IMAGE)
    explorer = MagicMock(FullName="explorer.exe", Document=view, Busy=False)
    app = MagicMock()
    app.Windows.return_value = [explorer]
    clock = [0.0]

    def grant(stage: str) -> bool:
        if stage == expire:
            clock[0] = 2
        if stage == "refresh" and expire == "busy":
            explorer.Busy = True
            clock[0] = 1.99
        return True

    def finish(seconds: float) -> None:
        clock[0] += seconds
        explorer.Busy = False

    monkeypatch.setattr(explorer_selection, "time", Mock(monotonic=lambda: clock[0], sleep=finish))
    assert not explorer_selection.show(app, IMAGE, grant)
    assert explorer.Refresh.call_count == int(expire != "refresh")
    view.SelectItem.assert_not_called()
