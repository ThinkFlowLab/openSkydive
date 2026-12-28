"""Verify an archive in a disposable Explorer session."""

import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from openskydive_bridge.computer_folders import download_revealer
from openskydive_bridge.computer_media import settled
from openskydive_bridge.selected_zip import for_platform
from tests.live_folders import _check_selection, _require_hosted, request_selection, selection_sample
from tests.test_local_answers import Told


def verify(item: Path) -> None:
    assert item.read_bytes() == b"selection"
    with ZipFile(item.with_suffix(".zip")) as archive:
        assert archive.namelist() == [item.name]
        assert archive.read(item.name) == b"selection"


@pytest.mark.asyncio
async def test_selected_download() -> None:
    _require_hosted()
    assert sys.platform == "win32"
    reveal = download_revealer(sys.platform)
    pack = for_platform(sys.platform)
    assert reveal and pack
    for words in ("zip the selected file", "压缩选中的文件"):
        with selection_sample(Path.home() / "Downloads", "Sample ", ".txt") as item:
            assert not item.with_suffix(".zip").exists()
            choose = Told()
            choose.session.use_downloads(reveal)
            await request_selection(choose, "show my latest download")
            assert settled(lambda: _check_selection(item))
            app = Told()
            app.session.use_zip(pack)
            await request_selection(app, words)
            verify(item)
            item.with_suffix(".zip").unlink()
            print("Verified the original file and one ZIP entry for", words)
