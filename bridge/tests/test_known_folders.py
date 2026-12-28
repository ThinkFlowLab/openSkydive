import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from openskydive_bridge import computer_folders
from openskydive_bridge.open_first import known_folder
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests.test_instant import _wait_for
from tests.test_local_answers import Told


@pytest.mark.parametrize("english,chinese,key", [
    ("Downloads", "下载", "downloads"), ("Documents", "文档", "documents"), ("Desktop", "桌面", "desktop-folder"),
    ("Music", "音乐", "music"), ("Pictures", "图片", "pictures"), ("Videos", "视频", "videos"), ("home", "个人", "home-folder"),
])
def test_both_names_identify_one_folder(english: str, chinese: str, key: str) -> None:
    assert known_folder(f"Please open the {english} folder.") == key
    assert known_folder(f"请打开{chinese}文件夹") == key


@pytest.mark.parametrize("words", [
    "open Music", "打开音乐", "open Settings", "open the Recycle Bin", "open this PC", "open ~/Downloads",
    "open a folder", "open Documents folder and delete notes", "打开下载文件夹里的报告", "open my pictures folder in Chrome",
    "open downloads folder\nopen music", "open Downloads/../Documents folder", "open Downloads folder?",
    "open file:///tmp", "don't open Downloads", "how do I open Downloads", "open Downloads and zip it",
])
def test_paths_questions_and_other_commands_are_for_the_planner(words: str) -> None:
    assert known_folder(words) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_folder_commands_skip_the_planner_and_browser(mode: str) -> None:
    opened: list[str] = []
    app = Told(mode=mode)
    app.session.use_folders(lambda name, allowed: opened.append(name) is None)
    app.session.use_browser(lambda url: pytest.fail("sent a folder to the browser"))
    await app.says("Open Downloads", "打开文档文件夹")
    assert not app.planner.queries and not app.desktop.calls
    assert "Downloads" in app.said[0] and "文档" in app.said[1]
    assert opened == (["downloads", "documents"] if mode == "act" else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_restricted_folder_never_opens(settings: dict[str, object]) -> None:
    app = Told(**settings)
    app.session.use_folders(lambda key, allowed: pytest.fail("opened a folder"))
    await app.says("open the Downloads folder")
    assert app.planner.queries


@pytest.mark.asyncio
async def test_an_unsuccessful_launch_stops_the_command() -> None:
    app = Told()
    app.session.use_folders(lambda key, allowed: False)
    await app.says("open the Downloads folder")
    assert not app.planner.queries and "failed" in app.kinds


def test_platforms_without_a_folder_opener_leave_existing_routes_intact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_folders.shutil, "which", lambda name: None)
    for platform in ("win32", "linux", "other"):
        assert computer_folders.folder_opener(platform) is None


def test_mac_opens_only_a_directory_inside_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "Person"
    home.mkdir()
    folder = home / "Movies"
    monkeypatch.setattr(Path, "home", lambda: home)
    calls: list[list[str]] = []
    monkeypatch.setattr(computer_folders, "launch", lambda command: calls.append(command) is None)
    opener = computer_folders.folder_opener("darwin")
    assert opener
    assert not opener("videos", lambda: True)
    folder.write_text("not a folder")
    assert not opener("videos", lambda: True)
    folder.unlink()
    folder.mkdir()
    assert opener("videos", lambda: True)
    assert calls == [["/usr/bin/open", "-a", "Finder", str(folder) + "/"]]


def test_linux_opens_the_configured_directory_after_rechecking_permission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(computer_folders.shutil, "which", lambda name: "/usr/bin/" + name)
    folder = tmp_path / "Mes images"
    folder.mkdir()
    calls: list[list[str]] = []
    queries: list[list[str]] = []

    def xdg(command: list[str], **kwargs: object) -> bytes:
        assert kwargs == {"stdin": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 1}
        queries.append(command)
        return (str(folder) + "\n").encode()

    monkeypatch.setattr(computer_folders.subprocess, "check_output", xdg)
    monkeypatch.setattr(computer_folders, "launch", lambda command: calls.append(command) is None)
    opener = computer_folders.folder_opener("linux")
    assert opener
    assert not opener("pictures", lambda: False)
    assert not calls
    assert opener("pictures", lambda: True)
    assert queries == [["xdg-user-dir", "PICTURES"]] * 2
    assert calls == [["xdg-open", str(folder) + "/"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("restricted", ["early", "background", "private"])
async def test_a_restricted_task_does_not_open_a_folder(restricted: str) -> None:
    app = Told()
    app.session.use_folders(lambda name, allowed: pytest.fail("opened a folder"))
    if restricted == "private":
        await app.session.handle(Command("private_mode", {"on": True}))
    await app.session.handle(Command("start", {"task": "t", "text": "open Downloads", "mode": "act", restricted: True}))
    await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert all(event.type != "acted" for event in app._events)


@pytest.mark.asyncio
async def test_a_reply_after_a_model_turn_does_not_open_a_folder() -> None:
    app = Told()
    app.session.use_folders(lambda name, allowed: pytest.fail("opened a folder"))
    await app.says("what is on my screen?", "open Downloads")
    assert len(app.planner.queries) == 2


@pytest.mark.asyncio
async def test_a_finished_task_cannot_authorize_a_later_launch() -> None:
    app = Told()
    permissions: list[Callable[[], bool]] = []

    def observe(name: str, allowed: Callable[[], bool]) -> bool:
        assert all(not earlier() for earlier in permissions)
        permissions.append(allowed)
        return allowed()

    app.session.use_folders(observe)
    await app.says("open Downloads", "打开图片文件夹")
    assert len(permissions) == 2 and "failed" not in app.kinds
    assert not permissions[-1]()


@pytest.mark.parametrize("returned", [b"", b"/", b"/home/person", b"../Downloads", b"/home/person/../another", b"\xff", b"/home/person/a\x00b"])
def test_linux_rejects_bad_folder_locations(returned: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/home/person"))
    monkeypatch.setattr(computer_folders.subprocess, "check_output", lambda *args, **kwargs: returned)
    assert computer_folders._directory("linux", "downloads") is None


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("xdg-user-dir", 1), subprocess.CalledProcessError(1, "xdg-user-dir")])
def test_unavailable_directory_cannot_be_opened(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(*args: object, **kwargs: object) -> bytes:
        raise error

    monkeypatch.setattr(computer_folders.subprocess, "check_output", fail)
    assert computer_folders._directory("linux", "downloads") is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks")
def test_link_inside_a_configured_folder_cannot_escape_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other = tmp_path / "home", tmp_path / "other"
    home.mkdir()
    (other / "Pictures").mkdir(parents=True)
    (home / "linked").symlink_to(other, target_is_directory=True)
    folder = home / "linked" / "Pictures"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(computer_folders.subprocess, "check_output", lambda *args, **kwargs: str(folder).encode())
    monkeypatch.setattr(computer_folders, "launch", lambda command: pytest.fail("escaped home"))
    assert not computer_folders._open("linux", "pictures", lambda: True)


@pytest.mark.asyncio
async def test_permission_ends_before_the_next_request() -> None:
    app = Told()
    permissions: list[Callable[[], bool]] = []
    app.session.use_folders(lambda name, allowed: permissions.append(allowed) is None)
    await app.session.handle(Command("start", {"task": "t", "text": "open Downloads", "mode": "act"}))
    await _wait_for(app._events, "done")
    try:
        assert not permissions[0]()
    finally:
        await app.session.close()


@pytest.mark.parametrize("installed", ["xdg-open", "xdg-user-dir"])
def test_linux_needs_both_folder_tools(installed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_folders.shutil, "which", lambda name: name if name == installed else None)
    assert computer_folders.folder_opener("linux") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_ui_can_translate_a_folder_independently_of_the_spoken_language(mode: str) -> None:
    app = Told(mode=mode)
    app.session.use_folders(lambda name, allowed: True)
    await app.says("打开个人文件夹")
    reply = app.said[0]
    assert "个人文件夹" in reply
    shown = reply.say["values"]["title"] if mode == "dry" else reply.say
    assert shown["values"]["folder"] == {"code": "folder.home-folder", "values": {}}
