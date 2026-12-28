import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import computer_folders
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_show_download_is_local_and_previews_never_scan(mode: str) -> None:
    app = Told(mode=mode)
    disclose = Mock(return_value=True)
    app.session.use_downloads(disclose)
    app.session.use_browser(lambda _: pytest.fail("opened a URL"))
    await app.says("Show my latest download", "显示我最近下载的文件")
    assert disclose.call_count == (2 if mode == "act" else 0)
    assert not app.planner.queries and not app.desktop.calls
    assert "download" in app.said[0].lower() and "下载" in app.said[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_restricted_session_does_not_scan(settings: dict[str, object]) -> None:
    app = Told(**settings)
    app.session.use_downloads(Mock(side_effect=AssertionError("scanned")))
    await app.says("show the latest download")
    assert app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [
    "show my latest download and open it", "open my latest download", "show Downloads", "where is my latest download?",
    "显示我最近下载的文件然后删除", "不要显示最新下载的文件", "show my latest download\nsend it",
])
async def test_reveal_requires_a_whole_request(words: str) -> None:
    app = Told()
    app.session.use_downloads(Mock(side_effect=AssertionError("scanned")))
    await app.says(words)
    assert app.planner.queries


def test_reveal_selects_only_completed_visible_regular_files(tmp_path: Path) -> None:
    item = tmp_path / "report final.exe"
    item.touch()
    os.utime(item, (1, 1))
    for name in (".partial", "draft.CRDOWNLOAD", "move.part", "other.download", "temp.tmp"):
        (tmp_path / name).touch()
    (tmp_path / "folder").mkdir()
    (tmp_path / "link").symlink_to(item)
    assert computer_folders.latest_file(tmp_path, lambda: True, "downloads") == item


def test_reveal_rejects_ties_and_honors_cancellation(tmp_path: Path) -> None:
    assert computer_folders.latest_file(tmp_path, lambda: True, "downloads") is None
    for name in ("one", "two"):
        path = tmp_path / name
        path.touch()
        os.utime(path, (2, 2))
    assert computer_folders.latest_file(tmp_path, lambda: True, "downloads") is None
    latest = tmp_path / "new"
    latest.touch()
    assert computer_folders.latest_file(tmp_path, lambda: True, "downloads") == latest
    assert computer_folders.latest_file(tmp_path, lambda: False, "downloads") is None


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_show_download_requests_selection_without_opening_the_item(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(computer_folders.shutil, "which", lambda name: name)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    item = folder / "x' ; $y #1.sh"
    item.touch()
    monkeypatch.setattr(computer_folders.subprocess, "check_output", lambda *args, **kwargs: str(folder).encode())
    run = Mock()
    monkeypatch.setattr(computer_folders.subprocess, "run", run)
    show = computer_folders.download_revealer(platform)
    assert show is not None
    assert show("downloads", lambda: True)
    args = run.call_args.args[0]
    if platform == "darwin":
        assert args == ["/usr/bin/open", "-R", str(item)]
    else:
        assert args[0] == "gdbus" and "org.freedesktop.FileManager1.ShowItems" in args
        assert args[-2:] == [f"['{item.as_uri()}']", ""]
    assert run.call_args.kwargs["check"] is True


@pytest.mark.asyncio
async def test_a_failed_selection_never_replays_through_the_model() -> None:
    app = Told()
    app.session.use_downloads(Mock(return_value=False))
    await app.says("show my most recent download")
    assert not app.planner.queries and "failed" in app.kinds


def test_show_download_is_unavailable_without_platform_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    for missing in ("gdbus", "xdg-user-dir"):
        monkeypatch.setattr(computer_folders.shutil, "which", lambda tool: None if tool == missing else tool)
        assert computer_folders.download_revealer("linux") is None
    assert computer_folders.download_revealer("other") is None


def test_reveal_checks_folder_and_permission_again_before_selecting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "never").touch()
    folder.symlink_to(outside, target_is_directory=True)
    run = Mock(side_effect=AssertionError("selected"))
    monkeypatch.setattr(computer_folders.subprocess, "run", run)
    show = computer_folders.download_revealer("darwin")
    assert show is not None
    assert not show("downloads", lambda: True)
    folder.unlink()
    folder.mkdir()
    assert not show("downloads", lambda: True)
    (folder / "test").touch()
    assert not show("documents", lambda: True)
    assert not show("downloads", lambda: False)
    assert not show("downloads", Mock(side_effect=[True, True, False]))


def test_reveal_reports_a_failed_file_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "example").touch()
    failed = computer_folders.subprocess.CalledProcessError(1, ["open"])
    monkeypatch.setattr(computer_folders.subprocess, "run", Mock(side_effect=failed))
    show = computer_folders.download_revealer("darwin")
    assert show is not None
    with pytest.raises(OSError):
        show("downloads", lambda: True)


def test_permission_lost_during_lookup_blocks_the_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    allowed = True

    def lookup(platform: str, key: str) -> Path:
        nonlocal allowed
        allowed = False
        return folder

    show = computer_folders.download_revealer("darwin")
    assert show is not None
    with monkeypatch.context() as patches:
        patches.setattr(computer_folders, "_directory", lookup)
        patches.setattr(os, "scandir", Mock(side_effect=AssertionError("read directory without permission")))
        assert not show("downloads", lambda: allowed)


def test_stopping_a_scan_prevents_fetching_another_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    allowed = True

    def entries():
        def skipped(prefix: str) -> bool:
            nonlocal allowed
            allowed = False
            return True

        entry = Mock()
        entry.name.startswith.side_effect = skipped
        yield entry
        pytest.fail("read another name")

    listing = Mock()
    listing.__enter__ = Mock(return_value=entries())
    listing.__exit__ = Mock(return_value=False)
    with monkeypatch.context() as patches:
        patches.setattr(os, "scandir", Mock(return_value=listing))
        assert computer_folders.latest_file(tmp_path, lambda: allowed, "downloads") is None
