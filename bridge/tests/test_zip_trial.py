from pathlib import Path
from zipfile import ZipFile

import pytest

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
