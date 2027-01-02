"""Finds the items of the folders open in File Explorer and deletes one or several of them, in a process of its own (delete_worker.py).

Each line on standard input is a request in JSON, and each gets one line back. While items are deleted a line may also be
"hold", "go" or "stop". Nothing here presses a key, needs a window in front or answers a window of Windows'.

What is deleted is the item that was found, not whatever has its path by then: each step compares the file's own number,
size and time again. A link is deleted itself, never what it points to."""

from __future__ import annotations

import difflib
import json
import ntpath
import os
import re
import stat
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from itertools import zip_longest

if sys.platform == "win32":
    import winreg

    import pythoncom
    import pywintypes
    import win32con
    import win32file
    import winerror
    from win32com.client import Dispatch
    from win32com.server.exception import COMException
    from win32com.server.policy import DesignatedWrapPolicy
    from win32com.shell import shell, shellcon

NOT_SHOWN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
NAME_SURROGATE = 0x20000000  # the bit of a reparse tag that says it stands for another place: a symlink, a junction
_OPEN_REPARSE_POINT = 0x00200000
_READ_ATTRIBUTES = 0x80
_SHARE_ALL = 7  # read, write and delete
_RECYCLE_ON_DELETE = 0x00080000  # FOFX_RECYCLEONDELETE, which pywin32 does not name
_BIN_SETTINGS = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\BitBucket\\Volume\\"
_DISPOSITION = 4  # FileDispositionInfo
GONE_S = 2.0  # how long a deleted item may still show
OWN = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos")
ABOVE_S = 1.0  # how long the folder that the user said may take to be read, when the item is further down in it
MOST = 20  # items told of one name
FEW = 5  # items of one name that the folder which the user says may tell apart
CLOSE = 5  # names told that are close to one that fits none

BIN, FOR_GOOD, NOT_DONE, UNSURE = "bin", "for_good", "none", "unsure"
CHANGED, IN_USE, DENIED, READ_ONLY, NO_BIN, STOPPED, FAILED = "changed", "in_use", "denied", "read_only", "no_bin", "stopped", "failed"
LEFT = "left"  # not begun: because of another of the items, or the task did not go on


class Blocked(Exception):
    """Why the item is not deleted, and the name of what stands in the way when that is something in it."""

    def __init__(self, why: str, name: str = "") -> None:
        super().__init__(why)
        self.why, self.name = why, name


# ---- names -------------------------------------------------------------------------------------------------------

def same(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip().casefold()


def loose(text: str) -> str:
    """The name without what gets lost when it is said or typed: capitals, spaces and quotation marks."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if not c.isspace() and c not in "\"'`" and unicodedata.category(c) not in ("Pi", "Pf") and c not in "「」『』")


def names_of(name: str, folder: bool) -> tuple[str, ...]:
    """What an item may be called: its whole name, and what File Explorer shows of it while it hides endings."""
    stem = ntpath.splitext(name)[0]
    return (name,) if folder or stem == name else (name, stem)


def called(items: Iterable[dict], wanted: str) -> list[dict]:
    """All items that this name fits. One that fits it to the letter does not go before the others: the user is asked."""
    return [item for item in items if (key := loose(wanted)) and key in map(loose, names_of(item["name"], item["dir"]))]


# Chinese, Japanese and Korean are written without spaces: a name may stand right beside another word.
_LETTER = r"[^\W\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
_LOST = "[ \\t\\u00a0\\u3000\"'`\u2018-\u201f\u00ab\u00bb\u2039\u203a\u300c-\u300f]*"  # what ``loose`` leaves out
_DESKTOP, _DISPATCH = 8, 1  # SWC_DESKTOP, SWFO_NEEDDISPATCH: the desktop, as a window of File Explorer
_ICON = re.compile(r"::\{[^\\]*\}")  # This PC or the Recycle Bin itself, as on the desktop: no file goes with it
_IN_BIN = re.compile(r"^.:\\\$recycle\.bin\\", re.IGNORECASE)


def plain(words: str) -> str:
    """The words as ``places`` counts in them."""
    return unicodedata.normalize("NFKC", words).casefold()


def places(name: str, words: str, ending: bool = False) -> set[tuple[int, int]]:
    """Where the words have this name as a whole: "port.txt" is not in "report.txt". ``ending``: with an ending it lacks."""
    key = loose(name)
    if not key or key not in loose(words):
        return set()
    text = _LOST.join(map(re.escape, key)) + (rf"(?:\.{_LETTER}+)?" if ending else "")
    return {found.span() for found in re.finditer(rf"(?<!{_LETTER})(?<![.-]){text}(?!{_LETTER}|-|\.{_LETTER})", plain(words))}


def said_names(items: Iterable[dict], words: str, missed: Iterable[str] = ()) -> dict[str, set[tuple[int, int]]]:
    """The items whose names the words have, by path, and where. "old report.txt" does not say "report.txt" when there is an
    item of the longer name, or when it was looked for and ``missed``."""
    at = {item["path"]: spans for item in items if (spans := {span for name in names_of(item["name"], item["dir"]) for span in places(name, words)})}
    every = {span for spans in at.values() for span in spans}
    every |= {span for name in missed for each in names_of(name, False) for span in places(each, words, ending=True)}
    whole = {span for span in every if not any(other != span and other[0] <= span[0] and span[1] <= other[1] for other in every)}
    return {path: spans & whole for path, spans in at.items() if spans & whole}


def close_to(items: Iterable[dict], wanted: list[str]) -> list[str]:
    """Names in the folders that the user may have meant by a name that fits none."""
    names = {loose(name): item["name"] for item in items for name in names_of(item["name"], item["dir"])}
    keys = [key for each in wanted if (key := loose(each))]
    inside = [name for own, name in names.items() if any(min(len(own), len(key)) > 1 and (own in key or key in own) for key in keys)]
    alike = [names[own] for key in keys for own in difflib.get_close_matches(key, names, CLOSE)]
    return list(dict.fromkeys((*alike, *inside)))[:CLOSE]


# ---- what is open ------------------------------------------------------------------------------------------------

def _views(app) -> Iterator[tuple[str, list[str]]]:
    """Each folder on disk that a window of File Explorer shows, with the paths selected in it."""
    for window in app.Windows():
        try:
            if ntpath.basename(window.FullName).casefold() != "explorer.exe":
                continue
            view = window.Document
            folder = view.Folder.Self.Path
            if not ntpath.isabs(folder) or not os.path.isdir(folder):
                continue  # This PC, a search, the inside of a zip
            selected = view.SelectedItems()
            count = selected.Count
            yield folder, [selected.Item(i).Path for i in range(min(count, 2))]
        except (pywintypes.com_error, AttributeError):  # it closed meanwhile, or is no folder's
            continue


def _listed(folder: str) -> list[dict]:
    with os.scandir(folder) as entries:
        return [{"name": entry.name, "path": entry.path, "folder": folder, "dir": entry.is_dir(follow_symlinks=False)}
                for entry in entries if entry.stat(follow_symlinks=False).st_file_attributes & NOT_SHOWN != NOT_SHOWN]


def _items(folder: str) -> list[dict]:
    try:
        return _listed(folder)
    except OSError:
        return []


def above(folder: str, path: str, words: str, missed: Iterable[str]) -> list[str] | None:
    """The items right in this folder that the words mean by the same name as the one at ``path``, which is further down.
    None when the folder cannot be read, or not in time."""
    read: list[list[dict]] = []

    def look() -> None:
        with suppress(OSError):
            read.append(_listed(folder))
    looking = threading.Thread(target=look, daemon=True)
    looking.start()
    looking.join(ABOVE_S)
    return same_named({"name": ntpath.basename(path), "path": path, "dir": os.path.isdir(path)}, read[0], words, missed) if read else None


def same_named(item: dict, others: list[dict], words: str, missed: Iterable[str] = ()) -> list[str]:
    return in_words([item, *others], [item], words, missed)["rivals"]


def find(app, name: str, words: str, missed: Iterable[str] = ()) -> dict:
    """The items open now that have this name or path. When it is one: whether the user's ``words`` have its name, the other
    items they mean by the same name, and if they do not have it, the other items that they name. ``each``: of a few that fit, what
    their folders are called."""
    views = list(_views(app))
    folders = {ntpath.normcase(folder): folder for folder, _ in views}
    items = [item for folder in folders.values() for item in _items(folder)]
    selected = [path for _, paths in views for path in paths]
    if ntpath.isabs(name):
        path = ntpath.normcase(ntpath.normpath(name))
        found = [item for item in items if ntpath.normcase(item["path"]) == path]
    else:  # it may come with the folder: "Invoices\\a.txt"
        *inside, last = [part for part in re.split(r"[\\/]+", name) if part.strip()] or [name]
        found = [item for item in called(items, last) if _ends_with(item["folder"], inside)]
    asked_for = in_words(items, found, words, missed)
    several = {item["path"] for item in found} | set(asked_for["rivals"])
    return {"folders": len(folders), "fit": [item["path"] for item in found][:MOST],
            "each": [[item["path"], item["dir"], _within(item["folder"])] for item in items if item["path"] in several] if 1 < len(several) <= FEW else [],
            "items": [told for item in found[:MOST] if (told := _told(item, selected))],
            "within": _within(found[0]["folder"]) if len(found) == 1 else [],
            "close": close_to(items, [ntpath.basename(name)]), **asked_for}


def _ends_with(folder: str, inside: list[str]) -> bool:
    """Whether the folder is the last of these, each right in the one before it."""
    if not inside:
        return True
    parts = [part for part in re.split(r"[\\/]+", folder) if part][::-1]
    names = [[part, *more] for part, more in zip_longest(parts, _within(folder)[:len(parts)], fillvalue=[])]
    return len(inside) <= len(names) and all(loose(said) in map(loose, own) for said, own in zip(reversed(inside), names, strict=False))


def _within(folder: str) -> list[list[str]]:
    """What else this folder and then each that it is in are called: a name that Windows shows in its own language, a drive's label, and
    the English name of the user's own folders, wherever they were moved to."""
    levels, own = [], {}
    for name in OWN:
        try:
            own[ntpath.normcase(shell.SHGetKnownFolderPath(getattr(shell, f"FOLDERID_{name}")))] = name
        except (pywintypes.com_error, AttributeError):  # there is none
            continue
    while True:
        names = [own.get(ntpath.normcase(folder), "")]
        try:
            names.append(re.sub(r"\s*\([A-Z]:\)$", "", shell.SHGetFileInfo(folder, 0, shellcon.SHGFI_DISPLAYNAME)[1][3]))
        except pywintypes.error:
            pass
        levels.append([name for name in names if name])
        if (above := ntpath.dirname(folder)) == folder:
            return levels
        folder = above


def in_words(items: list[dict], found: list[dict], words: str, missed: Iterable[str] = ()) -> dict:
    if len(found) != 1:
        return {"named": False, "rivals": [], "others": []}
    said = said_names(items, words, missed)
    own = said.pop(found[0]["path"], set())
    return {"named": bool(own), "rivals": [path for path, spans in said.items() if spans & own][:MOST],
            "others": [] if own else [ntpath.basename(path) for path in said][:MOST]}


def _told(item: dict, selected: list[str]) -> dict | None:
    try:
        with _opened(item["path"], _READ_ATTRIBUTES, _SHARE_ALL) as handle:
            identity, link = _identity(handle), _is_link(item["path"])
    except Blocked:
        return None
    return {**item, "id": identity, "link": link, "selected": selected == [item["path"]]}


def selected_most(app) -> int:
    """How many items the window with the largest selection has, up to two."""
    return max((len(paths) for _, paths in _views(app)), default=0)


def keys_bin(app, moves: bool) -> bool | None:
    """Whether the Recycle Bin takes all that a delete key may delete in File Explorer or on the desktop: what is selected, in
    whichever window gets the key. A folder with nothing selected counts by its drive: the key may delete a folder of the
    tree beside it, which cannot be read. ``moves``: the step does more than press it, so it may select other items first, and
    each folder counts so too. None: not told."""
    items, folders, told = [], [], True
    windows = app.Windows()
    for window in (*windows, None):
        try:
            window = window or windows.FindWindowSW(0, 0, _DESKTOP, 0, _DISPATCH)
            if ntpath.basename(window.FullName).casefold() != "explorer.exe":
                continue
            view = window.Document
            selected = view.SelectedItems()
            items += [path for i in range(selected.Count) if not _ICON.fullmatch(path := selected.Item(i).Path)]
            if moves or not selected.Count:
                folders.append(view.Folder.Self.Path)
        except (pywintypes.com_error, AttributeError):  # it closed meanwhile, or shows no folder
            told = None
    takes = {_takes(path, probe=n == 0) for n, path in enumerate(items)}
    takes |= {bool(_room(folder)) if ntpath.isabs(folder) else None for folder in folders}
    return False if False in takes else None if None in takes else told


def _takes(path: str, probe: bool) -> bool | None:
    """``has_bin`` of a selected item. ``probe``: Windows is asked as well, which takes longer."""
    if not ntpath.isabs(path):
        return None  # on a phone, for one
    if _IN_BIN.search(path):
        return False  # it is in the Recycle Bin already
    try:
        if not probe:
            return _bin_takes(path)
        with _opened(path, _READ_ATTRIBUTES, _SHARE_ALL) as handle:
            identity = _identity(handle)
        return has_bin(path, identity)
    except (Blocked, OSError):
        return None


# ---- one item on disk --------------------------------------------------------------------------------------------

def _long(path: str) -> str:
    if path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path


@contextmanager
def _opened(path: str, access: int, share: int):
    try:
        handle = win32file.CreateFile(_long(path), access, share, None, win32con.OPEN_EXISTING,
                                      win32con.FILE_FLAG_BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
    except pywintypes.error as error:
        raise _blocked(error, path) from error
    try:
        yield handle
    finally:
        handle.Close()


def _blocked(error: pywintypes.error, path: str) -> Blocked:
    why = {winerror.ERROR_FILE_NOT_FOUND: CHANGED, winerror.ERROR_PATH_NOT_FOUND: CHANGED, winerror.ERROR_SHARING_VIOLATION: IN_USE,
           winerror.ERROR_LOCK_VIOLATION: IN_USE, winerror.ERROR_USER_MAPPED_FILE: IN_USE, winerror.ERROR_ACCESS_DENIED: DENIED,
           winerror.ERROR_WRITE_PROTECT: DENIED, winerror.ERROR_PRIVILEGE_NOT_HELD: DENIED}.get(error.winerror, FAILED)
    return Blocked(why, ntpath.basename(path))


def _identity(handle) -> list[int]:
    attributes, _, _, written, volume, high, low, _, index_high, index_low = win32file.GetFileInformationByHandle(handle)
    number = [volume, index_high << 32 | index_low]
    # What is in a folder may change without it being another folder.
    return number if attributes & stat.FILE_ATTRIBUTE_DIRECTORY else [*number, high << 32 | low, int(written.timestamp() * 1000)]


def _is_link(path: str) -> bool:
    try:
        return bool(os.lstat(_long(path)).st_reparse_tag & NAME_SURROGATE)
    except OSError as error:
        raise Blocked(CHANGED, ntpath.basename(path)) from error


def _is_there(path: str, identity: list[int]) -> bool:
    try:
        with _opened(path, _READ_ATTRIBUTES, _SHARE_ALL) as handle:
            return _identity(handle)[:2] == identity[:2]
    except Blocked as blocked:
        return blocked.why != CHANGED  # one that cannot be looked at is not known to be gone


def _gone(path: str, identity: list[int]) -> bool:
    deadline = time.monotonic() + GONE_S
    while _is_there(path, identity):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _children(path: str) -> list[str]:
    try:
        with os.scandir(_long(path)) as entries:
            return [ntpath.join(path, entry.name) for entry in entries]
    except OSError as error:
        raise Blocked(DENIED if isinstance(error, PermissionError) else FAILED, ntpath.basename(path)) from error


# ---- for good ----------------------------------------------------------------------------------------------------

def _may_go(path: str, ready: Callable[[], None], share: int = _SHARE_ALL) -> None:
    """Raises what stands in the way of deleting this and all in it, before any of it is touched."""
    ready()
    with _opened(path, win32con.DELETE | _READ_ATTRIBUTES, share) as handle:
        attributes = win32file.GetFileInformationByHandle(handle)[0]
    if attributes & stat.FILE_ATTRIBUTE_READONLY:  # a folder too: it would be left when all in it is gone
        raise Blocked(READ_ONLY, ntpath.basename(path))
    if attributes & stat.FILE_ATTRIBUTE_DIRECTORY and not _is_link(path):
        for child in _children(path):
            _may_go(child, ready)


def _remove(path: str, ready: Callable[[], None], removed: list[str], identity: list[int] | None = None) -> None:
    ready()
    # Nobody else may rename or replace it while it is held: what is in a folder is then reached through that folder.
    with _opened(path, win32con.DELETE | _READ_ATTRIBUTES, win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE) as handle:
        if identity is not None and _identity(handle) != identity:
            raise Blocked(CHANGED)
        attributes = win32file.GetFileInformationByHandle(handle)[0]
        if attributes & stat.FILE_ATTRIBUTE_DIRECTORY and not _is_link(path):
            for child in _children(path):
                _remove(child, ready, removed)
        try:
            win32file.SetFileInformationByHandle(handle, _DISPOSITION, True)
        except pywintypes.error as error:
            raise _blocked(error, path) from error
    removed.append(path)


def _for_good(path: str, identity: list[int], ready: Callable[[], None]) -> dict:
    removed: list[str] = []
    try:
        _may_go(path, ready)
        _remove(path, ready, removed, identity)
    except Blocked as blocked:
        return {"done": NOT_DONE, "why": blocked.why, "at": blocked.name, "part": len(removed)}
    return {"done": FOR_GOOD if _gone(path, identity) else UNSURE}


# ---- the Recycle Bin ---------------------------------------------------------------------------------------------

class _Sink(DesignatedWrapPolicy if sys.platform == "win32" else object):
    """Told by Windows right before it deletes whether the item would go to the Recycle Bin, and where it went."""

    _public_methods_ = [
        "StartOperations", "FinishOperations", "PreRenameItem", "PostRenameItem", "PreMoveItem", "PostMoveItem", "PreCopyItem",
        "PostCopyItem", "PreDeleteItem", "PostDeleteItem", "PreNewItem", "PostNewItem", "UpdateProgress", "ResetTimer", "PauseTimer",
        "ResumeTimer"]
    _com_interfaces_ = [shell.IID_IFileOperationProgressSink] if sys.platform == "win32" else []

    def __init__(self, check: Callable[[], None], probe: bool) -> None:
        self._wrap_(self)
        self._check, self._probe = check, probe
        self.to_bin: bool | None = None
        self.why = ""
        self.now_at: str | None = None

    def PreDeleteItem(self, flags, item):  # noqa: N802 - Windows' name
        self.to_bin = bool(flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE)
        try:
            if not self.to_bin:
                raise Blocked(NO_BIN)
            self._check()
            if self._probe:
                raise Blocked("")
        except Blocked as blocked:
            self.why = blocked.why
            raise COMException(scode=winerror.E_ABORT) from blocked  # a returned E_ABORT does not end it

    def PostDeleteItem(self, flags, item, result, created):  # noqa: N802
        if created is not None:
            try:
                self.now_at = created.GetDisplayName(shellcon.SIGDN_FILESYSPATH)
            except pywintypes.com_error:
                self.now_at = None

    def _nothing(self, *told):
        return None

    StartOperations = FinishOperations = PreRenameItem = PostRenameItem = PreMoveItem = PostMoveItem = PreCopyItem = _nothing
    PostCopyItem = PreNewItem = PostNewItem = UpdateProgress = ResetTimer = PauseTimer = ResumeTimer = _nothing


def _recycle(path: str, check: Callable[[], None], probe: bool) -> _Sink:
    """No window of Windows' comes up, also none that asks for an administrator. An item that would not go to the
    Recycle Bin is left as it is."""
    sink = _Sink(check, probe)
    operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation)
    operation.SetOperationFlags(
        shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_NOERRORUI | shellcon.FOF_SILENT
        | shellcon.FOF_NO_CONNECTED_ELEMENTS | shellcon.FOFX_EARLYFAILURE | _RECYCLE_ON_DELETE)
    try:
        operation.DeleteItem(shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem),
                             pythoncom.WrapObject(sink, shell.IID_IFileOperationProgressSink))
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted():
            sink.why = sink.why or FAILED
    except pywintypes.com_error:
        sink.why = sink.why or FAILED
    return sink


def _bin_takes(path: str) -> bool:
    """Whether the drive's Recycle Bin is on and has room for this. Windows deletes what is larger for good, and with its
    own question turned off it would do so without a word. Settings that cannot be read are no yes: what Windows says right
    before does not count the size."""
    room = _room(path)
    return room is not None and _size(path, room) <= room


def _room(path: str) -> int | None:
    """The bytes that the Recycle Bin of this path's drive holds; None where it is off, or not known to be on."""
    try:
        volume = win32file.GetVolumeNameForVolumeMountPoint(win32file.GetVolumePathName(path))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _BIN_SETTINGS + volume[volume.index("{"):volume.index("}") + 1]) as key:
            if winreg.QueryValueEx(key, "NukeOnDelete")[0]:
                return None
            return winreg.QueryValueEx(key, "MaxCapacity")[0] << 20
    except (OSError, ValueError, pywintypes.error):
        return None


def _size(path: str, enough: int) -> int:
    """The bytes in it, counted no further than past ``enough``."""
    size, left = 0, [path]
    while left and size <= enough:
        at = left.pop()
        found = os.lstat(_long(at))
        size += found.st_size
        if stat.S_ISDIR(found.st_mode) and not found.st_reparse_tag & NAME_SURROGATE:
            left += _children(at)
    return size


def has_bin(path: str, identity: list[int]) -> bool | None:
    """Whether Windows would put this item in the Recycle Bin: it is asked to delete it and stopped right before. None: not told."""
    if not _bin_takes(path):
        return False
    return _recycle(path, lambda: _unchanged(path, identity), probe=True).to_bin


def all_have_bin(items: list[dict]) -> bool | None:
    """``has_bin`` of each item, and room for them together."""
    if (stopped := _in_the_way(items, False, lambda: None)) is not None:
        return False if stopped[1].why == NO_BIN else None
    takes = {has_bin(item["path"], item["id"]) for item in items}
    return False if False in takes else None if None in takes else True


def _unchanged(path: str, identity: list[int]) -> None:
    with _opened(path, _READ_ATTRIBUTES, _SHARE_ALL) as handle:
        if _identity(handle) != identity:
            raise Blocked(CHANGED)


def _to_bin(path: str, identity: list[int], ready: Callable[[], None]) -> dict:
    def check() -> None:
        ready()
        _unchanged(path, identity)

    try:
        check()
        with _opened(path, win32con.DELETE | _READ_ATTRIBUTES, _SHARE_ALL):
            pass  # in use, or not the user's to delete: said before Windows tries
        if not _bin_takes(path):
            raise Blocked(NO_BIN)
        sink = _recycle(path, check, probe=False)
        if sink.why:
            if _is_there(path, identity):
                return {"done": NOT_DONE, "why": sink.why if sink.why != FAILED else _why(path), "at": ntpath.basename(path)}
            return {"done": UNSURE}
    except Blocked as blocked:
        return {"done": NOT_DONE, "why": blocked.why, "at": blocked.name}
    except OSError:  # its size could not be read
        return {"done": NOT_DONE, "why": FAILED, "at": ""}
    if sink.now_at is None or not _is_there(sink.now_at, identity) or not _gone(path, identity):
        return {"done": UNSURE}
    return {"done": BIN}


def delete(item: dict, for_good: bool, ready: Callable[[], None]) -> dict:
    """Deletes this one, and tells what came of it. The bridge asks for each of several by itself (``delete_worker.each_deleted``)."""
    return (_for_good if for_good else _to_bin)(item["path"], item["id"], ready)


def not_begun() -> dict:
    return {"done": NOT_DONE, "why": LEFT, "at": ""}


def goes_on(result: dict) -> bool:
    """Whether the next of several items is begun after this: one that Windows does not let go stays, and the others go."""
    return result["done"] in (BIN, FOR_GOOD) or result.get("why") in (IN_USE, DENIED, READ_ONLY, FAILED)


def kept(items: list[dict], for_good: bool, ready: Callable[[], None]) -> list[dict] | None:
    """What came of each when one of them keeps all from being deleted (``_in_the_way``); None when they can go."""
    if (stopped := _in_the_way(items, for_good, ready)) is None:
        return None
    n, blocked = stopped
    return [{"done": NOT_DONE, "why": blocked.why, "at": blocked.name} if at == n else not_begun() for at in range(len(items))]


def _in_the_way(items: list[dict], for_good: bool, ready: Callable[[], None]) -> tuple[int, Blocked] | None:
    """Which of several items keeps all of them from being deleted, and why: it is not the one that was found any more, it cannot be
    read, or the Recycle Bin has no room for it after those before it. Without that room the last would push out the first. One
    item alone is checked as it is deleted."""
    size = 0
    for n, item in enumerate(items if len(items) > 1 else ()):
        try:
            ready()
            _unchanged(item["path"], item["id"])
            if for_good:
                continue
            if (room := _room(item["path"])) is None:
                raise Blocked(NO_BIN)
            size += _size(item["path"], room - size)
            if size > room:
                raise Blocked(NO_BIN)
        except Blocked as blocked:
            return n, blocked
        except OSError:  # its size could not be read
            return n, Blocked(FAILED)
    return None


def _why(path: str) -> str:
    """What kept Windows from moving it: for a folder most often a file in it that an app has open."""
    try:
        _may_go(path, lambda: None)
    except Blocked as blocked:
        return FAILED if blocked.why == READ_ONLY else blocked.why
    return FAILED


# ---- requests ----------------------------------------------------------------------------------------------------

class Word:
    """What the bridge last said while an item is deleted: go on, wait, or stop. Its end is a stop."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._word = "go"

    def said(self, word: str) -> None:
        with self._changed:
            if self._word != "stop":
                self._word = word
            self._changed.notify_all()

    def ready(self) -> None:
        with self._changed:
            self._changed.wait_for(lambda: self._word != "hold")
            if self._word == "stop":
                raise Blocked(STOPPED)


def answer(app, request: dict, ready: Callable[[], None]) -> dict:
    match request:
        case {"do": "find", "name": str(name), "words": str(words), "missed": list(missed)}:
            return find(app, name, words, missed)
        case {"do": "above", "folder": str(folder), "path": str(path), "words": str(words), "missed": list(missed)}:
            return {"rivals": above(folder, path, words, missed)}
        case {"do": "selected"}:
            return {"selected": selected_most(app)}
        case {"do": "keys_bin", "moves": bool(moves)}:
            return {"bin": keys_bin(app, moves)}
        case {"do": "has_bin", "items": [{"path": str(), "id": list()}, *_] as items}:
            try:
                return {"bin": all_have_bin(items)}
            except (Blocked, OSError):
                return {"bin": None}
        case {"do": "kept", "items": [{"path": str(), "id": list()}, *_] as items, "for_good": bool(for_good)}:
            return {"each": kept(items, for_good, ready)}
        case {"do": "delete", "item": {"path": str(), "id": list()} as item, "for_good": bool(for_good)}:
            return delete(item, for_good, ready)
    raise ValueError("unknown request")


def main() -> None:
    word = Word()
    requests: list[str] = []
    came = threading.Condition()

    def listen() -> None:
        for line in sys.stdin:
            if (text := line.strip()) in ("go", "hold", "stop"):
                word.said(text)
                continue
            with came:
                requests.append(text)
                came.notify()
        word.said("stop")
        with came:
            requests.append("")
            came.notify()

    threading.Thread(target=listen, daemon=True).start()
    app = Dispatch("Shell.Application")
    while True:
        with came:
            came.wait_for(lambda: requests)
            text = requests.pop(0)
        if not text:
            return
        print(json.dumps(answer(app, json.loads(text), word.ready)), flush=True)


if __name__ == "__main__":
    main()
