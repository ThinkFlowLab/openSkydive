from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from tests import live_zip as trial
from tests.live_zip import verify


@pytest.mark.parametrize("kind", ["changed", "different", "extra", "name", "valid"])
def test_verify_both_the_original_and_the_archive(tmp_path: Path, kind: str) -> None:
    item = tmp_path / "Project File.txt"
    item.write_bytes(b"selection" if kind != "changed" else b"changed")
    with ZipFile(item.with_suffix(".zip"), "x") as archive:
        archive.writestr(item.name if kind != "name" else "other", b"selection" if kind != "different" else b"different")
        if kind == "extra":
            archive.writestr("extra", b"")
    if kind == "valid":
        verify(item)
    else:
        with pytest.raises(AssertionError):
            verify(item)


@pytest.mark.asyncio
async def test_an_unconfirmed_selection_never_starts_zip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(trial, "_require_hosted", lambda: None)
    monkeypatch.setattr(trial, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    monkeypatch.setattr(trial, "download_revealer", lambda platform: lambda folder, allowed: True)
    monkeypatch.setattr(trial, "_check_selection", lambda expected: False)
    monkeypatch.setattr(trial, "settled", lambda check: check())
    called = Mock(return_value=True)
    monkeypatch.setattr(trial, "for_platform", lambda platform: called)
    with pytest.raises(AssertionError):
        await trial.test_selected_download()
    called.assert_not_called()
