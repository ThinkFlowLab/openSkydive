import json
import os
import subprocess
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from openskydive_bridge import explorer_selection, selected_zip as archive
from tests.test_local_answers import Told


@pytest.fixture
def chosen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / "Downloads"
    folder.mkdir()
    item = folder / "Budget 照片.txt"
    item.write_bytes(b"example")
    return item


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["zip the selected file", "compress this file into a zip", "压缩选中的文件", "把选中的文件压缩成ZIP"])
async def test_archive_has_one_relative_name(chosen: Path, words: str) -> None:
    app = Told()
    app.session.use_zip(archive.archiver(chosen.parent, lambda: (45, chosen)))
    await app.says(words)
    assert app.kinds[-1] == "done" and not app.planner.queries
    with ZipFile(chosen.with_suffix(".zip")) as saved:
        assert saved.namelist() == [chosen.name]
        assert saved.read(chosen.name) == chosen.read_bytes() == b"example"


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["zip the selected file and share it", "don't zip the selected file", "zip", "压缩选中的文件并发送"])
async def test_noncommands_leave_selection_alone(words: str) -> None:
    app = Told()
    operation = Mock(side_effect=AssertionError("unexpected file access"))
    app.session.use_zip(operation)
    await app.says(words)
    assert len(app.planner.queries) == 1 and not operation.called


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_reads_no_selection(mode: str) -> None:
    app = Told(mode=mode)
    operation = Mock(side_effect=AssertionError("preview opened the selection"))
    app.session.use_zip(operation)
    await app.says("zip the selected file")
    assert app.kinds[-1] == "done" and not app.planner.queries and not operation.called


@pytest.mark.parametrize("kind", ["changed", "focus", "empty", "overwritten", "link", "folder", "outside", "large", "multiple-links", "hidden", "part", "already-zip"])
def test_refuse_an_unsafe_selection(chosen: Path, kind: str) -> None:
    entry = chosen
    match kind:
        case "link":
            entry = chosen.parent / "other.txt"
            entry.symlink_to(chosen)
        case "folder":
            entry = chosen.parent
        case "outside":
            entry = chosen.parent.parent / "other.txt"
            entry.write_text("outside")
        case "large":
            with entry.open("ab") as stream:
                stream.truncate(archive.MAX_BYTES + 1)
        case "multiple-links":
            (chosen.parent / "link.txt").hardlink_to(chosen)
        case "hidden" | "part" | "already-zip":
            entry = chosen.rename(chosen.parent / {"hidden": ".secret", "part": "test.part", "already-zip": "docs.ZIP"}[kind])

    calls = 0

    def select() -> tuple[int, Path] | None:
        nonlocal calls
        calls += 1
        if kind == "empty":
            return None
        if calls > 1:
            if kind == "changed":
                return 45, chosen.parent / "different.txt"
            if kind == "focus":
                return 46, chosen
            if kind == "overwritten":
                entry.write_bytes(b"replaced")
        return 45, entry

    assert not archive.archiver(chosen.parent, select)("", lambda: True)
    assert set(chosen.parent.glob("*.zip")) <= {entry}  # Windows ignores case: docs.ZIP itself matches there


def test_a_competing_archive_wins(chosen: Path) -> None:
    target = chosen.with_suffix(".zip")
    target.write_bytes(b"prior")
    with pytest.raises(FileExistsError):
        archive.archiver(chosen.parent, lambda: (45, chosen))("", lambda: True)
    assert target.read_bytes() == b"prior"
    assert set(chosen.parent.iterdir()) == {chosen, target}


def test_stop_after_compression_leaves_no_archive(chosen: Path) -> None:
    selection = Mock(return_value=(45, chosen))
    assert not archive.archiver(chosen.parent, selection)("", lambda: selection.call_count < 2)
    assert list(chosen.parent.iterdir()) == [chosen]


@pytest.mark.parametrize("kind", ["single", "changed", "multiple", "other", "tabs", "folder"])
def test_only_the_active_explorer_selection_is_eligible(chosen: Path, kind: str) -> None:
    view = Mock(HWND=14, FullName="explorer.exe" if kind != "other" else "unrelated.exe")
    view.Document.Folder.Self.Path = str(chosen.parent if kind != "folder" else chosen.parent.parent)
    selected = view.Document.SelectedItems.return_value
    selected.Count = 2 if kind == "multiple" else 1
    selected.Item.side_effect = lambda index: [Mock(Path=str(chosen))][index]
    app = Mock()
    app.Windows.return_value = [view, view] if kind == "tabs" else [view]
    active = Mock(side_effect=[14, 15 if kind == "changed" else 14])
    assert explorer_selection.chosen(app, active) == ((14, str(chosen)) if kind == "single" else None)


def test_windows_reads_the_selection_again_before_publishing(chosen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive.windows_folders, "downloads", lambda: chosen.parent)
    lookup = Mock(return_value=json.dumps([42, str(chosen)]).encode())
    monkeypatch.setattr(subprocess, "check_output", lookup)
    command = archive.for_platform("win32")
    assert command and command("downloads", lambda: True)
    assert lookup.call_count == 2 and lookup.call_args.args[0][-1] == "--selected"
    assert lookup.call_args.kwargs["timeout"] == 1
    assert archive.for_platform("linux") is None


@pytest.mark.asyncio
async def test_an_ambiguous_request_falls_back_without_reading_selection(chosen: Path) -> None:
    operation = Mock(side_effect=AssertionError("unexpected selection"))
    app = Told(confirm_all=True)
    app.session.use_zip(operation)
    await app.says("zip the selected file")
    assert not operation.called and len(app.planner.queries) == 1


def test_exact_limit_and_extensionless_file(chosen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "MAX_BYTES", chosen.stat().st_size)
    item = chosen.rename(chosen.with_suffix(""))
    assert archive.archiver(item.parent, lambda: (15, item))("", lambda: True)
    with ZipFile(item.with_suffix(".zip")) as zipped:
        assert zipped.read(item.name) == b"example"


@pytest.mark.parametrize("kind", ["home", "redirect", "outside"])
def test_a_redirected_or_misconfigured_downloads_directory_is_refused(chosen: Path, kind: str) -> None:
    folder = Path.home()
    if kind == "redirect":
        folder = folder / "elsewhere"
        folder.symlink_to(chosen.parent, target_is_directory=True)
    if kind == "outside":
        folder = folder.parent
    assert not archive.archiver(folder, lambda: (15, folder / chosen.name))("", lambda: True)


@pytest.mark.parametrize("change", ["process", "same-bytes", "time"])
def test_selection_or_content_changed_before_publish(chosen: Path, change: str, monkeypatch: pytest.MonkeyPatch) -> None:
    before = chosen.stat()
    reads = 0

    def select(*args, **kwargs) -> bytes:
        nonlocal reads
        reads += 1
        if reads > 1:
            if change == "same-bytes":
                original = chosen.rename(chosen.with_suffix(".bak"))
                chosen.write_bytes(original.read_bytes())
                os.utime(chosen, ns=(before.st_atime_ns, before.st_mtime_ns))
            elif change == "time":
                os.utime(chosen, ns=(before.st_atime_ns, before.st_mtime_ns - 1_000_000_000))
        window = 55 if change == "process" and reads > 1 else 42
        return json.dumps([window, str(chosen)]).encode()

    monkeypatch.setattr(subprocess, "check_output", select)
    monkeypatch.setattr(archive.windows_folders, "downloads", lambda: chosen.parent)
    command = archive.for_platform("win32")
    assert command and not command("downloads", lambda: True)
    assert not chosen.with_suffix(".zip").exists()


def test_a_second_link_created_during_compression_blocks_publication(chosen: Path) -> None:
    reads = 0

    def select() -> tuple[int, Path]:
        nonlocal reads
        reads += 1
        if reads > 1:
            (chosen.parent / "other.txt").hardlink_to(chosen)
        return 42, chosen

    assert not archive.archiver(chosen.parent, select)("", lambda: True)
    assert not chosen.with_suffix(".zip").exists()


def test_a_second_link_created_before_read_blocks_the_open_stream(chosen: Path) -> None:
    original = chosen.stat()
    (chosen.parent / "other.txt").hardlink_to(chosen)
    assert archive._read(chosen, original, lambda: True) is None


def test_a_withdrawn_grant_prevents_opening_the_file(chosen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = chosen.stat()
    opened = Mock(side_effect=AssertionError("file opened after cancellation"))
    monkeypatch.setattr(Path, "open", opened)
    assert archive._read(chosen, original, lambda: False) is None
    opened.assert_not_called()
