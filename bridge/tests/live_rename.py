"""Verify a rename and its reversal in a disposable Windows login."""

import os
import sys
from pathlib import Path

import pytest

from openskydive_bridge.computer_folders import download_revealer
from openskydive_bridge.computer_media import settled
from openskydive_bridge.selected_rename import for_platform
from openskydive_bridge.selected_zip import for_platform as zip_for
from tests.live_folders import _check_selection, _require_hosted, request_selection, selection_sample
from tests.test_local_answers import Told


def verify(item: Path, target: Path, original: os.stat_result) -> None:
    assert not item.exists() and target.is_file()
    assert os.path.samestat(target.stat(), original)
    assert target.read_bytes() == b"selection"


async def rename(item: Path, words: str) -> None:
    reveal = download_revealer(sys.platform)
    operation = for_platform(sys.platform)
    assert reveal and operation
    choose = Told()
    choose.session.use_downloads(reveal)
    await request_selection(choose, "show my latest download")
    assert settled(lambda: _check_selection(item))
    app = Told()
    app.session.use_rename(operation)
    await request_selection(app, words)


@pytest.mark.asyncio
async def test_selected_download() -> None:
    _require_hosted()
    assert sys.platform == "win32"
    with selection_sample(Path.home() / "Downloads", "Sample ", ".txt") as item:
        original = item.stat()
        target = item.with_stem("Trip " + item.stem)
        assert not target.exists()
        await rename(item, f'rename the selected file to "{target.stem}"')
        verify(item, target, original)
        await rename(target, f"把选中的文件重命名为“{item.stem}”")
        verify(target, item, original)
        print("Verified Explorer rename and reversal with the same file identity, extension and bytes")


async def verify_handoff(platform: str, words: str) -> None:
    app = Told()
    app.session.use_rename(for_platform(platform))
    app.session.use_zip(zip_for(platform))
    await app.says(words)
    assert len(app.planner.queries) == 1 and not app.desktop.calls
    assert app.planner.queries[0].endswith(words)


@pytest.mark.asyncio
async def test_file_handoff() -> None:
    _require_hosted()
    assert sys.platform in {"darwin", "linux"}
    for words in ("zip the selected file", "压缩选中的文件", "rename the selected file to Plans", "把选中的文件重命名为“计划”"):
        await verify_handoff(sys.platform, words)
        print("Verified one planner handoff for", words)
