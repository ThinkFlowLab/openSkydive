"""What the user said no to in this task, until they say something new.

``Authorizer.refused`` is the one record of it: a question that was answered No adds to it, and new words of the user empty it.
A question that new words took back, that nobody answered or that a stop ended is no No.
"""

import ntpath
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


class Refused:
    """True while there is anything the user said no to."""

    def __init__(self) -> None:
        self._steps: list[SaidNo] = []

    def __bool__(self) -> bool:
        return bool(self._steps)

    def __iter__(self) -> Iterator[SaidNo]:
        return iter(self._steps)

    def add(self, title: str = "", names: str = "", path: str = "") -> None:
        self._steps.append(SaidNo(title, names, path))

    def clear(self) -> None:
        self._steps.clear()

    def item(self, path: str) -> bool:
        """Whether deleting this item would delete one that is among it: the item itself, or what is in it."""
        path = ntpath.normcase(path).rstrip("\\")
        return any(ntpath.normcase(one.path).rstrip("\\") == path or ntpath.normcase(one.path).startswith(path + "\\")
                   for one in self._steps if one.path)

    def told(self) -> tuple[SaidNo, ...]:
        """What a later step can be compared with."""
        return tuple(one for one in self._steps if one.title or one.names)
