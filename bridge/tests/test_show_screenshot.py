import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import computer_capture, computer_folders
from tests.test_local_answers import Told


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_show_screenshot_is_local_and_previews_never_scan(mode: str) -> None:
    app = Told(mode=mode)
    reveal = Mock(return_value=True)
    app.session.use_downloads(reveal)
    app.session.use_capture(Mock(side_effect=AssertionError("unexpected capture")))
    await app.says("Show my latest screenshot", "显示我最近的截图")
    assert [c.args[0] for c in reveal.call_args_list] == (["screenshots"] * 2 if mode == "act" else [])
    assert not app.planner.queries and not app.desktop.calls
    assert "screenshot" in app.said[0].lower() and "截图" in app.said[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [
    "show my latest screenshot and send it", "open my latest screenshot", "show the screenshot",
    "不要显示最新的截图", "显示我最近的截图并删除", "show my latest screenshot\nsend it",
])
async def test_only_whole_selection_commands_scan(words: str) -> None:
    app = Told()
    app.session.use_downloads(Mock(side_effect=AssertionError("scanned")))
    await app.says(words)
    assert app.planner.queries


@pytest.mark.parametrize("platform,leaf,name", [
    ("win32", "Pictures/Screenshots", "Screenshot (52).png"),
    ("win32", "Pictures/Screenshots", "Screenshot (53).JpEg"),
    ("darwin", "Desktop", "Screenshot 2026-12-27 at 10.02.33 AM.png"),
    ("darwin", "Desktop", "截屏2026-12-27 10.02.33.png"),
    ("linux", "Pictures/Screenshots", "Screenshot 2026-12-27 100233.png"),
])
def test_select_only_screen_images(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, leaf: str, name: str) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(computer_folders.shutil, "which", lambda name: name)
    folder = tmp_path / leaf
    folder.mkdir(parents=True)
    item = folder / name
    select = Mock(return_value=True)
    monkeypatch.setattr(computer_folders, "_select_item", select)
    monkeypatch.setattr(computer_folders.subprocess, "check_output", lambda *args, **kwargs: str(folder.parent).encode())
    known = Mock(return_value=folder)
    monkeypatch.setattr(computer_capture, "known_folder", known)
    show = computer_folders.download_revealer(platform)
    assert show is not None
    item.touch()
    os.utime(item, (1, 1))
    for other in ("Screenshot 2026.png.exe", "Screenshot 1.pdf", "other.png", ".Screenshot 2.png", "Screenshot 3.png.part"):
        (folder / other).touch()
    (folder / "Screenshot 9.png").symlink_to(item)
    assert show("screenshots", lambda: True)
    assert select.call_args.args[1] == item
    if platform == "win32":
        assert known.call_args.args[1] == 0
    twin = folder / "Screenshot 4.png"
    twin.touch()
    os.utime(twin, (1, 1))
    assert not show("screenshots", lambda: True)
    assert not show("screenshots", lambda: False)
    assert select.call_count == 1


@pytest.mark.asyncio
async def test_private_mode_keeps_screenshot_names_private() -> None:
    app = Told()
    app.session.use_downloads(Mock(side_effect=AssertionError("scanned")))
    app.session._private = True
    await app.says("show my most recent screenshot")
    assert len(app.planner.queries) == 1 and not app.desktop.calls


@pytest.mark.parametrize("where", ["home", "outside", "parent", "link"])
def test_screenshot_redirects_do_not_expand_the_scan(tmp_path: Path, where: str, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    folder = home / "shots"
    folder.mkdir()
    link = home / "link"
    link.symlink_to(folder, target_is_directory=True)
    location = {"home": home, "outside": tmp_path, "parent": folder / ".." / "shots", "link": link}[where]
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(computer_capture, "known_folder", Mock(return_value=location))
    monkeypatch.setattr(computer_folders, "latest_file", Mock(side_effect=AssertionError("unexpected scan")))
    show = computer_folders.download_revealer("win32")
    assert show is not None and not show("screenshots", lambda: True)
