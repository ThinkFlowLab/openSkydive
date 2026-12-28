import ctypes
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge.computer_folders import _completed, download_revealer


@pytest.fixture
def explorer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    folder = tmp_path / "My Downloads"
    folder.mkdir()
    (folder / "test, file.exe").touch()
    name = ctypes.create_unicode_buffer(str(folder))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    api = Mock()
    api.ole32.CoInitializeEx.return_value = 0

    def locate(ident, flags, token, result) -> int:
        assert ctypes.string_at(ident, 16).hex() == "90e24d373f126545916439c4925e467b"
        assert flags == 0 and token is None
        ctypes.cast(result, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(name)
        return 0

    def parse(path, context, result, flags, attributes) -> int:
        assert path in (str(folder), str(folder / "test, file.exe"))
        assert context is None and flags == 0 and attributes is None
        ctypes.cast(result, ctypes.POINTER(ctypes.c_void_p))[0] = 0x1000004D1 if path == str(folder) else 0x1000004D2
        return 0

    api.shell32.SHGetKnownFolderPath.side_effect = locate
    api.shell32.SHParseDisplayName.side_effect = parse
    api.shell32.ILFindLastID.return_value = 0x1000004D3
    api.shell32.SHOpenFolderAndSelectItems.return_value = 0
    monkeypatch.setattr(ctypes, "windll", api, raising=False)
    return api


@pytest.mark.parametrize("initialized", [0, 1])
def test_explorer_selects_the_exact_download(explorer: Mock, initialized: int) -> None:
    explorer.ole32.CoInitializeEx.return_value = initialized
    show = download_revealer("win32")
    assert show is not None and show("downloads", lambda: True)
    item, count, children, flags = explorer.shell32.SHOpenFolderAndSelectItems.call_args.args
    assert (item.value, count, flags) == (0x1000004D1, 1, 0)
    assert children[0] == 0x1000004D3
    assert explorer.shell32.ILFindLastID.call_args.args[0].value == 0x1000004D2
    assert explorer.shell32.ILFindLastID.restype is ctypes.c_void_p
    explorer.ole32.CoInitializeEx.assert_called_once_with(None, 2)
    explorer.ole32.CoUninitialize.assert_called_once_with()
    assert explorer.ole32.CoTaskMemFree.call_count == 3


def test_failed_initialization_never_selects(explorer: Mock) -> None:
    explorer.ole32.CoInitializeEx.return_value = -1
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: True)
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    explorer.ole32.CoUninitialize.assert_not_called()


@pytest.mark.parametrize("result", [0, -1])
def test_unresolved_or_rejected_paths_do_not_launch(explorer: Mock, result: int) -> None:
    explorer.shell32.SHParseDisplayName.side_effect = None
    explorer.shell32.SHParseDisplayName.return_value = result
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: True)
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    explorer.ole32.CoUninitialize.assert_called_once_with()


def test_explorer_refusal_is_not_success(explorer: Mock) -> None:
    explorer.shell32.SHOpenFolderAndSelectItems.return_value = -1
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: True)
    assert explorer.ole32.CoTaskMemFree.call_count == 3


def test_interrupted_while_resolving_an_item(explorer: Mock) -> None:
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: not explorer.shell32.SHParseDisplayName.called)
    explorer.shell32.SHParseDisplayName.assert_called_once()
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    assert explorer.ole32.CoTaskMemFree.call_count == 2


@pytest.mark.parametrize("attributes", [2, 4, 256, 288, 1024, 4096])
def test_files_with_excluded_attributes_are_skipped(attributes: int) -> None:
    entry = Mock(name="download")
    entry.name = "file.txt"
    entry.stat.return_value.st_mode = 0o100644
    entry.stat.return_value.st_file_attributes = attributes
    entry.stat.return_value.st_mtime_ns = 9999
    assert _completed(entry) is None


def test_redirected_downloads_outside_home(explorer: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "elsewhere")
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: True)
    explorer.shell32.SHParseDisplayName.assert_not_called()


def test_interrupted_while_initializing_explorer_never_parses_file(explorer: Mock) -> None:
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: not explorer.ole32.CoInitializeEx.called)
    explorer.shell32.SHParseDisplayName.assert_not_called()
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    explorer.ole32.CoUninitialize.assert_called_once_with()


def test_unresolved_child_does_not_select(explorer: Mock) -> None:
    explorer.shell32.ILFindLastID.return_value = None
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: True)
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    assert explorer.ole32.CoTaskMemFree.call_count == 3


def test_interrupted_while_resolving_the_parent_does_not_select(explorer: Mock) -> None:
    show = download_revealer("win32")
    assert show is not None and not show("downloads", lambda: explorer.shell32.SHParseDisplayName.call_count < 2)
    explorer.shell32.SHOpenFolderAndSelectItems.assert_not_called()
    assert explorer.ole32.CoTaskMemFree.call_count == 3
