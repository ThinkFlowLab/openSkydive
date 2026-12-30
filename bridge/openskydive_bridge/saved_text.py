"""Observe one approved new Desktop text file. Never enumerate, create or change files."""

import asyncio
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from . import selected_zip, windows_folders
from .computer_folders import portable_name
from .messages import Message

_DESKTOP = UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le
_MAX_REQUEST = 4096
_NAME = r'([\w-]{1,80}\.txt)'
_EN = re.compile(r'(?:please )?(?:use |open )?notepad(?: to| and|,)? create (?:a (?:new )?(?:text )?file (?:named |called )?)?'
                 r'(?:desktop[/\\]' + _NAME + r'|' + _NAME + r' on (?:the )?desktop)'
                 r'(?:(?: containing| with (?:the )?text|,? (?:and )?write) (.+?))?(?: and save)?[.]?', re.I)
_ZH = re.compile(r'请?(?:用|使用|打开)?记事本[，, ]*在桌面上?(?:新建|创建)(?:一个)?(?:名为)? *' + _NAME
                 + r'(?: *的文件)?(?:[，, ]*(?:写入|内容为) *(.+?))?(?:并保存)?。?', re.I)
_CONTENT = re.compile(r'"([^"\n]*)"|“([^”\n]*)”|`([^`\n]*)`|([\w-]+(?: [\w-]+)*)')
_UNVERIFIED = "failed.unverifiedFile"


def requested(words: str) -> "Check | None":
    if len(words) > _MAX_REQUEST or "\n" in words:
        return None
    if match := _EN.fullmatch(words):
        name, body = match[1] or match[2], match[3]
    elif match := _ZH.fullmatch(words):
        name, body = match.groups()
    else:
        return None
    if not portable_name(name[:-4]):
        return None
    if body is not None:
        if not (literal := _CONTENT.fullmatch(body)):
            return None
        body = next(text for text in literal.groups() if text is not None)
    return Check(name, body)


def _open(path: str, flags: int) -> int:
    if os.name != "nt":
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    import msvcrt
    import pywintypes
    import win32con
    import win32file

    try:
        handle = win32file.CreateFile(path, win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None,
                                      win32con.OPEN_EXISTING, 0x00200000, None)  # FILE_FLAG_OPEN_REPARSE_POINT
    except pywintypes.error as error:
        raise OSError("Cannot check the saved file") from error
    fd = msvcrt.open_osfhandle(int(handle), flags)
    handle.Detach()
    return fd


@dataclass
class Check:
    name: str
    expected: str | None = field(repr=False)
    parent: os.stat_result | None = None

    def question(self) -> Message:
        return Message("step.verifyFile" if self.expected is None else "step.verifyText", name=self.name)

    def _observe(self, before: bool, allowed: Callable[[], bool]) -> str:
        if not allowed():
            return _UNVERIFIED
        desktop = windows_folders.known_folder(_DESKTOP, 0, "Desktop")
        # Do not follow redirected Desktops, junctions, aliases or a changed parent.
        if desktop != Path.home() / "Desktop":
            return _UNVERIFIED
        info = desktop.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return _UNVERIFIED
        if not selected_zip._inside_home(desktop):
            return _UNVERIFIED
        if before:
            self.parent = info
        elif self.parent is None or not os.path.samestat(self.parent, info):
            return _UNVERIFIED
        path = desktop / self.name
        try:
            found = path.lstat()
        except FileNotFoundError:
            return "absent" if before and os.path.samestat(info, desktop.lstat()) else _UNVERIFIED
        if before:
            return "failed.fileExists"
        if not selected_zip._safe_file(found) or not allowed():
            return _UNVERIFIED
        if self.expected is None:
            if not os.path.samestat(info, desktop.lstat()) or not selected_zip._same(found, path.lstat()):
                return _UNVERIFIED
            return "done.verifiedFile"
        with open(path, "rb", opener=_open) as stream:
            if not selected_zip._same(found, os.fstat(stream.fileno())) or not allowed():
                return _UNVERIFIED
            if not os.path.samestat(info, desktop.lstat()):
                return _UNVERIFIED
            # At most four UTF-8 bytes per requested character, an optional BOM and one excess byte.
            data = stream.read(4 * len(self.expected) + 4)
            if not selected_zip._same(found, path.lstat()) or not os.path.samestat(info, desktop.lstat()):
                return _UNVERIFIED
        text = data.decode("utf-8-sig")
        return "done.verifiedText" if text == self.expected else "failed.textMismatch"

    async def observe(self, before: bool, allowed: Callable[[], bool]) -> str:
        for attempt in range(2):
            if not allowed():
                return _UNVERIFIED
            try:
                result = await asyncio.to_thread(self._observe, before, allowed)
            except (OSError, UnicodeError, RuntimeError):  # Path.resolve can raise on a link loop
                result = _UNVERIFIED
            if not allowed():
                return _UNVERIFIED
            if before or result.startswith("done."):
                break
            if not attempt:
                await asyncio.sleep(.25)
        return result
