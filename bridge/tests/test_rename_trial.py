from pathlib import Path

import pytest

from tests import live_rename


@pytest.mark.parametrize("case", ["missing", "copy", "changed", "original", "ok"])
def test_verify_the_same_download_moved(tmp_path: Path, case: str) -> None:
    item = tmp_path / "Original.txt"
    item.write_bytes(b"selection")
    original = item.stat()
    target = tmp_path / "Final.txt"
    match case:
        case "copy":
            item.rename(tmp_path / "Second.txt")
            target.write_bytes(b"selection")
        case "changed":
            item.rename(target)
            target.write_bytes(b"other")
        case "original":
            target.hardlink_to(item)
        case "ok":
            item.rename(target)
            live_rename.verify(item, target, original)
            return
    with pytest.raises(AssertionError):
        live_rename.verify(item, target, original)


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("words", ["zip the selected file", "压缩选中的文件", "rename the selected file to Plans", "把选中的文件重命名为“计划”"])
async def test_selected_file_handoff(platform: str, words: str) -> None:
    await live_rename.verify_handoff(platform, words)
