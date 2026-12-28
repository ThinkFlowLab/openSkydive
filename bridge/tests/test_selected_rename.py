import ctypes
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge import selected_rename as rename
from tests.test_local_answers import Told


@pytest.fixture
def item(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    original = folder / "Notes.txt"
    original.write_bytes(b"keep")
    return original


@pytest.mark.asyncio
@pytest.mark.parametrize("request_text,name", [
    ('rename the selected file to "Trip Notes"', "Trip Notes"),
    ("Rename the selected file to Budget", "Budget"),
    ("把选中的文件重命名为“旅行”", "旅行"),
])
async def test_rename_and_reverse(item: Path, request_text: str, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    target = item.with_stem(name)
    moves = iter((item, item, target, target))
    monkeypatch.setattr(rename, "move", lambda src, dst, info, allowed: allowed() and bool(src.rename(dst)))
    app = Told()
    app.session.use_rename(rename.renamer(item.parent, lambda: (5, next(moves))))
    await app.says(request_text)
    assert app.kinds[-1] == "done" and not item.exists() and target.read_bytes() == b"keep"
    await app.says("rename the selected file to Notes")
    assert app.kinds[-1] == "done" and item.read_bytes() == b"keep" and not target.exists()
    assert not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [
    'rename the selected file to "../secret"', 'rename the selected file to NUL',
    "rename the selected file to sample.exe", "rename the selected file to Example and send it",
    "don't rename the selected file to Example", "把选中的文件重命名为“工作”然后发送",
])
async def test_invalid_requests_use_planner(words: str) -> None:
    app = Told()
    command = Mock(side_effect=AssertionError("unexpected selection read"))
    app.session.use_rename(command)
    await app.says(words)
    assert not command.called and len(app.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_reads_no_selection(mode: str) -> None:
    app = Told(mode=mode)
    command = Mock(side_effect=AssertionError("preview opened the selection"))
    app.session.use_rename(command)
    await app.says("rename the selected file to Budget")
    assert app.kinds[-1] == "done" and not command.called and not app.planner.queries


@pytest.mark.parametrize("case", ["missing", "focus", "selection", "changed", "stop", "outside", "link", "same", "taken", "unsafe", "unfinished", "redirected"])
def test_invalid_or_changed_selection(item: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    destination = "Notes" if case == "same" else "Plans"
    other = item.with_stem(destination)
    if case == "unfinished":
        item = item.rename(item.with_suffix(".part"))
    if case == "redirected":
        monkeypatch.setattr(Path, "home", lambda: item.parent.parent / "other")
    if case == "taken":
        other.write_bytes(b"prior")
    if case == "link":
        item.with_stem("Other").hardlink_to(item)
    if case == "unsafe":
        destination = "../out"
    folder = item.parent.parent if case == "outside" else item.parent
    calls = 0

    def select() -> tuple[int, Path] | None:
        nonlocal calls
        calls += 1
        if case == "missing":
            return None
        if calls > 1:
            if case == "changed":
                item.write_bytes(b"new")
            if case == "focus":
                return 8, item
            if case == "selection":
                return 4, other
        return 4, item

    command = Mock(side_effect=AssertionError("unexpected rename"))
    monkeypatch.setattr(rename, "move", command)
    assert not rename.renamer(folder, select)(destination, lambda: case != "stop" or calls < 2)
    assert not command.called and item.exists()
    if case == "taken":
        assert other.read_bytes() == b"prior"


@pytest.mark.skipif(sys.platform != "win32", reason="Uses Windows file handles")
def test_competing_name_and_replaced_source(item: Path) -> None:
    original = item.stat()
    target = item.with_stem("Plan")
    target.write_bytes(b"prior")
    with pytest.raises(OSError):
        rename.move(item, target, original, lambda: True)
    assert item.read_bytes() == b"keep" and target.read_bytes() == b"prior"
    assert not rename.move(item, item.with_stem("Other"), original, lambda: False)
    item.rename(item.with_stem("Saved"))
    item.write_bytes(b"changed")
    assert not rename.move(item, item.with_stem("Other"), original, lambda: True)
    assert item.read_bytes() == b"changed"


def test_windows_rename_layout(item: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kernel = Mock()
    load = Mock(return_value=kernel)
    monkeypatch.setattr(ctypes, "WinDLL", load, raising=False)
    target = item.with_stem("计划")
    rename._rename(245, target)
    handle, kind, packet, size = kernel.SetFileInformationByHandle.call_args.args
    assert (handle.value, kind) == (245, 3)
    load.assert_called_once_with("kernel32", use_last_error=True)
    info = rename._Name.from_buffer(packet)
    assert info.replace == 0 and info.root is None
    data = str(target).encode("utf-16-le")
    assert info.length == len(data) and size == ctypes.sizeof(rename._Name) + len(data)
    start = rename._Name.first.offset
    assert bytes(packet)[start:start + info.length] == data
    kernel.SetFileInformationByHandle.return_value = 0
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "WinError", OSError, raising=False)
    with pytest.raises(OSError):
        rename._rename(245, target)


@pytest.mark.parametrize("case", ["ok", "replacement", "stop", "outside"])
def test_open_handle_must_still_match(item: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    original = item.stat()
    if case == "replacement":
        item.rename(item.with_stem("Previous"))
        item.write_bytes(b"other")
    if case == "outside":
        monkeypatch.setattr(Path, "home", lambda: item.parent)
    monkeypatch.setattr(rename, "msvcrt", SimpleNamespace(get_osfhandle=lambda _: 451), raising=False)
    monkeypatch.setattr(rename, "_opener", os.open)
    send = Mock()
    monkeypatch.setattr(rename, "_rename", send)
    target = item.with_stem("New")
    assert rename.move(item, target, original, lambda: case != "stop") == (case == "ok")
    if case == "ok":
        send.assert_called_once_with(451, target)
    else:
        send.assert_not_called()


def test_windows_opener_transfers_the_handle_only_after_success(item: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handle = Mock()
    handle.__int__ = Mock(return_value=96)
    api = Mock()
    api.CreateFile.return_value = handle
    runtime = Mock()
    runtime.open_osfhandle.return_value = 4
    monkeypatch.setattr(rename, "msvcrt", runtime, raising=False)
    monkeypatch.setattr(rename, "win32file", api, raising=False)
    monkeypatch.setattr(rename, "pywintypes", SimpleNamespace(error=RuntimeError), raising=False)
    monkeypatch.setattr(rename, "win32con", SimpleNamespace(GENERIC_READ=0x80000000, DELETE=65536, FILE_SHARE_READ=1, OPEN_EXISTING=3), raising=False)
    assert rename._opener(str(item), 0) == 4
    api.CreateFile.assert_called_once_with(str(item), 0x80010000, 1, None, 3, 0x00200000, None)
    runtime.open_osfhandle.assert_called_once_with(96, 0)
    handle.Detach.assert_called_once()
    api.CreateFile.side_effect = RuntimeError("open refused")
    with pytest.raises(OSError, match="Unable to open"):
        rename._opener(str(item), 0)


def test_platform_registration(item: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rename.windows_folders, "downloads", lambda: item.parent)
    monkeypatch.setattr(rename.selected_zip, "_explorer", lambda: (5, item))
    command = rename.for_platform("win32")
    assert command and rename.for_platform("darwin") is None and rename.for_platform("linux") is None
    sent = Mock(return_value=True)
    monkeypatch.setattr(rename, "move", sent)
    assert command("Trip", lambda: True)
    assert sent.call_args.args[:2] == (item, item.with_stem("Trip"))
    monkeypatch.setattr(rename.windows_folders, "downloads", lambda: None)
    assert not command("Trip", lambda: True)


@pytest.mark.asyncio
async def test_confirm_all_routes_the_request_before_reading_explorer() -> None:
    app = Told(confirm_all=True)
    command = Mock(side_effect=AssertionError("unexpected selection read"))
    app.session.use_rename(command)
    await app.says("rename the selected file to Trip")
    assert not command.called and len(app.planner.queries) == 1
