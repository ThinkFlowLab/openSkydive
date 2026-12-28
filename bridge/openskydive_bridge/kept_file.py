"""Small JSON files that the bridge keeps on this computer: read whole or not at all, and replaced in one step."""

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

MAX_BYTES = 65536


class Unreadable(Exception):
    """The file cannot be changed without risking what is in it."""


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise Unreadable("duplicate key")
    return record


def read(path: Path) -> dict[str, object] | None:
    """What the file says, or None when there is no file."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(raw) > MAX_BYTES:
        raise Unreadable("file exceeds size limit")
    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise Unreadable("not JSON") from None
    if not isinstance(record, dict):
        raise Unreadable("not an object")
    return record


def replace(path: Path, text: str, check: Callable[[], None]) -> None:
    """Only this user can read the new file. ``check`` raises when the change is not wanted any more."""
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.stem}-", delete=False)
    staged = Path(file.name)
    try:
        with file:
            file.write(text.encode())
            file.flush()
            os.fsync(file.fileno())
        check()
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
