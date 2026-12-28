import os
import sys
from pathlib import Path

import pytest

from openskydive_bridge import kept_file


@pytest.mark.parametrize("data", (b"null", b"[]", b"3", b"", b"{", b"\xff", b'{"a":1,"a":2}', b"[" * 5000, b'{"a":"' + b"x" * kept_file.MAX_BYTES + b'"}'))
def test_a_file_that_is_no_one_object_is_refused(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "a.json").write_bytes(data)
    with pytest.raises(kept_file.Unreadable):
        kept_file.read(tmp_path / "a.json")


@pytest.mark.parametrize("size, fits", ((kept_file.MAX_BYTES, True), (kept_file.MAX_BYTES + 1, False)))
def test_the_largest_file(tmp_path: Path, size: int, fits: bool) -> None:
    (tmp_path / "a.json").write_bytes(b"{" + b" " * (size - 2) + b"}")
    try:
        assert kept_file.read(tmp_path / "a.json") == {} and fits
    except kept_file.Unreadable:
        assert not fits


def test_no_file_is_no_record(tmp_path: Path) -> None:
    assert kept_file.read(tmp_path / "a.json") is None


def test_what_is_written_is_read_again_and_only_by_this_user(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    seen: list[set[str]] = []
    path.write_text("{}")
    os.chmod(path, 0o644)
    kept_file.replace(path, '{"名":"早晨"}', lambda: seen.append({name[:3] for name in os.listdir(tmp_path)}))
    assert kept_file.read(path) == {"名": "早晨"} and seen == [{"a.j", ".a-"}] and os.listdir(tmp_path) == ["a.json"]
    assert sys.platform == "win32" or path.stat().st_mode & 0o777 == 0o600


def test_a_change_that_is_not_wanted_any_more_leaves_the_file(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text("{}")

    def check() -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        kept_file.replace(path, '{"a":1}', check)
    assert path.read_text() == "{}" and os.listdir(tmp_path) == ["a.json"]
