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
