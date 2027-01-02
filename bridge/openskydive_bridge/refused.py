"""What the user said no to in this task, until they say something new.

``Authorizer.refused`` is the one record of it: a question that was answered No adds to it, and new words of the user empty it.
A question that new words took back, that nobody answered or that a stop ended is no No.
"""

import ntpath
import os
import re
from typing import Iterator, NamedTuple

# A whole path of a disk, a share or a home folder. The name may have spaces, so it ends where no name of a file can go on, or
# where the next disk starts.
_PATHS = re.compile(r"""(?<![A-Za-z])[A-Za-z]:[\\/](?:(?![A-Za-z]:[\\/])[^:*?"<>|\r\n'])*|(?<!\\)\\{2,}[^\s\\/:*?"<>|']+[\\/][^:*?"<>|\r\n']*"""
                    r"""|(?<![\w/:.<])~?/(?:[^\s/'"<>|]+/)+[^\s/'"<>|]*""")


def without_folders(text: str) -> str:
    """The text with only the last name of each whole path in it."""
    def last(path: re.Match[str]) -> str:
        names = [name for name in re.split(r"[\\/]+", path[0]) if name.strip()]
        if len(names) > 1 and names[-2].lower() in ("users", "home"):
            return "the home folder"  # its name is the user's
        return names[-1] if names else ""

    return _PATHS.sub(last, text)


class SaidNo(NamedTuple):
    """A step the user said no to: its title and the names of what it pressed, and nothing else of it."""

    title: str  # no title and no names for a step that may type a password: nothing of it is kept
    names: str = ""
    path: str = ""  # of an item not to delete: never sent, only compared
    over: str | None = None  # the file not to replace, "" when it is not known which: never sent either
    step: int | None = None  # the hash of its code: only compared, and the code cannot be read back from it


def _may_be_one_file(one: str, other: str) -> bool:
    """Whether these are one file, or not surely two. Of a folder only the name may be known, and a whole path may be written in
    several ways: by a mapped disk, a share or a short name."""
    if not one or not other or ntpath.normcase(one) == ntpath.normcase(other):
        return True
    called_same = ntpath.basename(one).casefold() == ntpath.basename(other).casefold()
    if not all(ntpath.splitdrive(path)[0] and ntpath.isabs(path) for path in (one, other)):
        return called_same
    try:
        return os.path.samefile(one, other)
    except OSError:
        return called_same


class Refused:
    """True while there is anything the user said no to."""

    def __init__(self) -> None:
        self._steps: list[SaidNo] = []

    def __bool__(self) -> bool:
        return bool(self._steps)

    def __iter__(self) -> Iterator[SaidNo]:
        return iter(self._steps)

    def add(self, title: str = "", names: str = "", path: str = "", over: str | None = None, step: int | None = None) -> None:
        self._steps.append(SaidNo(title, names, path, over, step))

    def clear(self) -> None:
        self._steps.clear()

    def item(self, path: str) -> bool:
        """Whether deleting this item would delete one that is among it: the item itself, or what is in it."""
        path = ntpath.normcase(path).rstrip("\\")
        return any(ntpath.normcase(one.path).rstrip("\\") == path or ntpath.normcase(one.path).startswith(path + "\\")
                   for one in self._steps if one.path)

    def file(self, over: str) -> bool:
        """Whether they said no to replacing this file, or that cannot be told of one. It may look at the disk."""
        return any(one.over is not None and _may_be_one_file(one.over, over) for one in self._steps)

    def step(self, code: str) -> bool:
        """Whether they said no to this very code, whatever it would act on by now."""
        return any(one.step == hash(code) for one in self._steps)

    def told(self) -> tuple[SaidNo, ...]:
        """What a later step can be compared with."""
        return tuple(one for one in self._steps if one.title or one.names)
