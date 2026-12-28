import asyncio
import os
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from openskydive_bridge import computer_folders, local_agent
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests import live_folders
from tests.test_instant import _wait_for
from tests.test_local_answers import Told


@pytest.fixture
def downloads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    return folder


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_create_in_downloads_preserves_the_requested_name(downloads: Path, mode: str) -> None:
    app = Told(mode=mode)
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    await app.says('Please make a folder named "April Trip" in Downloads.', "请在下载文件夹里新建一个名为照片的文件夹", "Create a folder called MyPhotos in Downloads")
    assert not app.planner.queries and not app.desktop.calls
    for name, result in zip(["April Trip", "照片", "MyPhotos"], app.said, strict=True):
        assert name in result
        assert (downloads / name).is_dir() == (mode == "act")


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [
    "do not make a folder named Photos in Downloads", "create a folder named Photos in Downloads and open it",
    "在下载里新建名为照片的文件夹然后删除", "在下载里新建名为照片的文件夹并打开它的文件夹",
    "create a folder named Photos in Downloads?", "create a folder named Photos in Downloads\nopen Downloads",
    'make a folder named "a" and "b" in Downloads', "make a folder named x and delete everything in Downloads",
    "在下载里新建名为../照片的文件夹", "make a folder named .hidden in Downloads",
])
async def test_compound_and_ambiguous_names_reach_the_planner(downloads: Path, words: str) -> None:
    app = Told()
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    await app.says(words)
    assert app.planner.queries and not list(downloads.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_restricted_creation_uses_normal_planning(downloads: Path, settings: dict[str, object]) -> None:
    app = Told(**settings)
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    await app.says("make a folder named Pictures in Downloads")
    assert app.planner.queries and not list(downloads.iterdir())


@pytest.mark.parametrize("name", ["", ".", "..", ".env", "a/b", r"a\b", "D:tmp", "NUL", "con", "com1", "LPT9", "x.", "x ", "a\x00b", "a\u202eb", "a"*81])
def test_one_portable_component_only(downloads: Path, name: str) -> None:
    create = computer_folders.folder_creator("darwin")
    assert create and not create(name, lambda: True)
    assert not list(downloads.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("directory", [True, False])
async def test_never_replace_an_existing_name_or_claim_success(downloads: Path, directory: bool) -> None:
    existing = downloads / "Plans"
    if directory:
        existing.mkdir()
    else:
        existing.write_text("unchanged")
    app = Told()
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    await app.says("make a folder named Plans in Downloads")
    assert "failed" in app.kinds and not app.planner.queries
    assert existing.is_dir() if directory else existing.read_text() == "unchanged"


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_check_permission_at_the_write(downloads: Path, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(computer_folders.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(computer_folders.windows_folders, "downloads", lambda: downloads)
    monkeypatch.setattr(computer_folders, "_directory", lambda system, key: downloads)
    create = computer_folders.folder_creator(platform)
    checks = iter([True, False])
    assert create and not create("Forbidden", lambda: next(checks, False))
    assert not list(downloads.iterdir())
    assert create("Allowed", lambda: True)
    assert (downloads / "Allowed").is_dir()


def test_refuse_redirected_downloads(downloads: Path) -> None:
    real = downloads.rename(downloads.with_name("Other"))
    try:
        downloads.symlink_to(real, target_is_directory=True)
    except OSError as error:
        if os.name == "nt" and error.winerror == 1314:
            pytest.skip("symlink permission unavailable")
        raise
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Unwanted", lambda: True)
    assert not list(real.iterdir())


def test_unavailable_desktops_defer_to_the_planner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_folders.shutil, "which", lambda tool: None)
    for system in ("linux", "other"):
        assert computer_folders.folder_creator(system) is None


@pytest.mark.parametrize("where", ["home", "outside", "missing", "parent"])
def test_only_create_in_downloads_below_home(downloads: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    paths = {"home": downloads.parent, "outside": downloads.parent.parent, "missing": None, "parent": downloads / ".."}
    monkeypatch.setattr(computer_folders, "_recent_location", lambda system, key: paths[where])
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Unwanted", lambda: True)


def test_refuse_an_interrupted_write_before_looking_up_any_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_folders, "_recent_location", lambda system, key: pytest.fail("read folders"))
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Plans", lambda: False)


@pytest.mark.skipif(os.name == "nt", reason="Uses POSIX directory descriptors")
def test_a_replacement_link_cannot_redirect_a_pending_write(downloads: Path) -> None:
    other = downloads.with_name("Other")
    other.mkdir()
    checks = 0

    def allowed() -> bool:
        nonlocal checks
        checks += 1
        if checks == 2:
            downloads.rename(downloads.with_name("Original"))
            downloads.symlink_to(other, target_is_directory=True)
        return True

    create = computer_folders.folder_creator("darwin")
    assert create
    assert not create("Trip", allowed)
    assert not list(other.iterdir())


@pytest.mark.asyncio
async def test_manual_proof_requires_a_disposable_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    with pytest.raises(RuntimeError, match="manual GitHub"):
        await live_folders.test_create_download_folder()


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["pause", "private_mode", "stop"])
async def test_an_interruption_cancels_pending_creation(downloads: Path, monkeypatch: pytest.MonkeyPatch, interrupt: str) -> None:
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def location(platform: str, key: str) -> Path:
        started.set()
        assert release.wait(5)
        return downloads

    def create(name: str, allowed: Callable[[], bool]) -> bool:
        try:
            return creator(name, allowed)
        finally:
            finished.set()

    monkeypatch.setattr(computer_folders, "_recent_location", location)
    creator = computer_folders.folder_creator("darwin")
    assert creator
    app = Told()
    app.session.use_create_folder(create)
    try:
        await app.session.handle(Command("start", {"task": "t", "text": "make a folder named Plans in Downloads", "mode": "act"}))
        assert await asyncio.to_thread(started.wait, 2)
        commands = [Command(interrupt, {"task": "t"})]
        if interrupt == "private_mode":
            commands = [Command("private_mode", {"on": value}) for value in (True, False)]
        if interrupt == "pause":
            commands.append(Command("resume", {"task": "t"}))
        for command in commands:
            app.session.arrived(command)
            await app.session.handle(command)
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
        assert not list(downloads.iterdir()) and not app.planner.queries
    finally:
        release.set()
        await app.session.close()


def test_basic_mkdir_without_directory_descriptors(downloads: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "supports_dir_fd", set())
    create = computer_folders.folder_creator("darwin")
    assert create and create("Work", lambda: True)
    assert (downloads / "Work").is_dir()


def test_refuse_a_regular_file_at_the_downloads_path(downloads: Path) -> None:
    downloads.rmdir()
    downloads.write_text("unchanged")
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Trip", lambda: True)
    assert downloads.read_text() == "unchanged"


@pytest.mark.skipif(os.name == "nt", reason="Uses POSIX directory descriptors")
def test_recheck_after_opening_directory(downloads: Path) -> None:
    allowed = iter([True, True, False])
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Trip", lambda: next(allowed))
    assert not list(downloads.iterdir())


@pytest.mark.asyncio
async def test_desktop_permission_counter_survives_private_mode() -> None:
    app = Told()
    try:
        assert app.session._desktop_epoch() == 0
        await app.session.handle(Command("private_mode", {"on": True}))
        assert app.session._desktop_epoch() is None
        await app.session.handle(Command("private_mode", {"on": False}))
        assert app.session._desktop_epoch() == 1
    finally:
        await app.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["pause", "private_mode"])
@pytest.mark.parametrize("queued_first", [False, True])
async def test_an_interruption_before_the_worker_starts_cancels_creation(
    downloads: Path, monkeypatch: pytest.MonkeyPatch, interrupt: str, queued_first: bool
) -> None:
    queued, release = asyncio.Event(), asyncio.Event()
    run = local_agent._in_time

    async def delayed(send: Callable[[str], bool], name: str) -> bool:
        queued.set()
        await release.wait()
        return await run(send, name)

    monkeypatch.setattr(local_agent, "_in_time", delayed)
    app = Told()
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    try:
        await app.session.handle(Command("start", {"task": "t", "text": "make a folder named Plans in Downloads", "mode": "act"}))
        if queued_first:
            await asyncio.wait_for(queued.wait(), timeout=2)
        commands = [Command("pause", {"task": "t"}), Command("resume", {"task": "t"})]
        if interrupt == "private_mode":
            commands = [Command("private_mode", {"on": value}) for value in (True, False)]
        for command in commands:
            app.session.arrived(command)
            await app.session.handle(command)
        release.set()
        await _wait_for(app._events, "done", "failed")
        assert not list(downloads.iterdir()) and not app.planner.queries
    finally:
        release.set()
        await app.session.close()


def test_check_permission_after_the_last_directory_lookup(downloads: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "supports_dir_fd", set())
    allowed = iter([True, True, False])
    create = computer_folders.folder_creator("darwin")
    assert create and not create("Trip", lambda: next(allowed))
    assert not list(downloads.iterdir())


@pytest.mark.asyncio
async def test_new_request_after_leaving_private_mode(downloads: Path) -> None:
    app = Told()
    app.session.use_create_folder(computer_folders.folder_creator("darwin"))
    for value in (True, False):
        await app.session.handle(Command("private_mode", {"on": value}))
    await app.says("make a folder named Plans in Downloads")
    assert (downloads / "Plans").is_dir() and not app.planner.queries
