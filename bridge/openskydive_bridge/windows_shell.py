"""Windows' identifiers, and the folders it knows by one."""

import ctypes
from ctypes import byref, c_ubyte, c_uint, c_ushort, c_void_p
from pathlib import Path

from .commands.local import CannotDo

SCREENSHOTS = "B7BEDE81-DF94-4682-A7D8-57A52620B86F"
_MAKE_FOLDER = 0x8000


class Guid(ctypes.Structure):
    _fields_ = [("a", c_uint), ("b", c_ushort), ("c", c_ushort), ("d", c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "Guid":
        a, b, c, d, e = text.split("-")
        return cls(int(a, 16), int(b, 16), int(c, 16), (c_ubyte * 8)(*bytes.fromhex(d + e)))


def known_folder(which: str) -> Path:
    """The folder, wherever the person moved it."""
    found = c_void_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(byref(Guid.of(which)), _MAKE_FOLDER, None, byref(found)) != 0:
        raise CannotDo("Windows knows no such folder")
    try:
        return Path(ctypes.wstring_at(found.value))
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)
