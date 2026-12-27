"""One output device per volume request on macOS and Windows."""

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import POINTER, byref, c_float, c_int, c_ubyte, c_uint, c_ushort, c_void_p
from functools import cached_property

from .commands.sound import Level, NoSound


def _address(selector: bytes, scope: bytes) -> ctypes.Array[c_uint]:
    return (c_uint * 3)(int.from_bytes(selector, "big"), int.from_bytes(scope, "big"), 0)


class MacSound:
    @cached_property
    def _api(self) -> ctypes.CDLL:
        return ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

    def _read(self, device: int, selector: bytes, scope: bytes, value: c_float | c_uint) -> None:
        size = c_uint(ctypes.sizeof(value))
        result = self._api.AudioObjectGetPropertyData(device, byref(_address(selector, scope)), 0, None, byref(size), byref(value))
        if result or size.value != ctypes.sizeof(value):
            raise NoSound(f"Core Audio read {selector!r}: {result}")

    @cached_property
    def _device(self) -> int:
        device = c_uint()
        self._read(1, b"dOut", b"glob", device)
        if not device.value:
            raise NoSound("no default output")
        return device.value

    def _write(self, selector: bytes, value: c_float | c_uint) -> None:
        result = self._api.AudioObjectSetPropertyData(self._device, byref(_address(selector, b"outp")), 0, None, ctypes.sizeof(value), byref(value))
        if result:
            raise NoSound(f"Core Audio write {selector!r}: {result}")

    def level(self) -> Level:
        level, muted = c_float(), c_uint()
        self._read(self._device, b"vmvc", b"outp", level)
        self._read(self._device, b"mute", b"outp", muted)
        return Level(round(level.value * 100), bool(muted.value))

    def set_percent(self, wanted: int, now: int) -> None:
        self._write(b"vmvc", c_float(wanted / 100))

    def set_muted(self, muted: bool) -> None:
        self._write(b"mute", c_uint(muted))


class _Guid(ctypes.Structure):
    _fields_ = [("a", c_uint), ("b", c_ushort), ("c", c_ushort), ("d", c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "_Guid":
        a, b, c, d, e = text.split("-")
        return cls(int(a, 16), int(b, 16), int(c, 16), (c_ubyte * 8)(*bytes.fromhex(d + e)))


_ENUMERATOR, _I_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E", "A95664D2-9614-4F35-A746-DE8DB63617E6"
_I_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
# The places of the methods in the tables of IUnknown, IMMDeviceEnumerator, IMMDevice and IAudioEndpointVolume.
_RELEASE, _DEFAULT_ENDPOINT, _ACTIVATE, _SET_LEVEL, _GET_LEVEL, _SET_MUTE, _GET_MUTE = 2, 4, 3, 7, 9, 14, 15
_IN_PROCESS, _PLAYS, _MULTIMEDIA = 1, 0, 1
_RPC_E_CHANGED_MODE = -2147417850


def _method(thing: c_void_p, place: int, types: tuple, *values: object) -> int:
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[place])(thing, *values)


def _worked(result: int) -> None:
    if result < 0:
        raise NoSound(f"Core Audio: 0x{result & 0xFFFFFFFF:08x}")


@contextmanager
def _endpoint() -> Iterator[tuple[c_void_p, str]]:
    """The volume of the output that is the default now."""
    ole32 = ctypes.windll.ole32
    status = ole32.CoInitializeEx(None, 0)
    if status != _RPC_E_CHANGED_MODE:
        _worked(status)
    enumerator, device, volume = opened = c_void_p(), c_void_p(), c_void_p()
    try:
        _worked(ole32.CoCreateInstance(byref(_Guid.of(_ENUMERATOR)), None, _IN_PROCESS, byref(_Guid.of(_I_ENUMERATOR)), byref(enumerator)))
        _worked(_method(enumerator, _DEFAULT_ENDPOINT, (c_int, c_int, POINTER(c_void_p)), _PLAYS, _MULTIMEDIA, byref(device)))
        _worked(_method(device, _ACTIVATE, (POINTER(_Guid), c_uint, c_void_p, POINTER(c_void_p)),
                        byref(_Guid.of(_I_ENDPOINT_VOLUME)), _IN_PROCESS, None, byref(volume)))
        identifier = c_void_p()
        _worked(_method(device, 5, (POINTER(c_void_p),), byref(identifier)))  # IMMDevice.GetId
        try:
            if not identifier:
                raise NoSound("unknown output")
            yield volume, ctypes.wstring_at(identifier)
        finally:
            ole32.CoTaskMemFree(identifier)
    finally:
        for thing in reversed(opened):
            if thing:
                _method(thing, _RELEASE, ())
        if status >= 0:
            ole32.CoUninitialize()


class WindowsSound:
    _device: str | None = None

    @contextmanager
    def _bound(self) -> Iterator[c_void_p]:
        with _endpoint() as (volume, device):
            if self._device is not None and device != self._device:
                raise NoSound("the output changed")
            self._device = device
            yield volume

    def level(self) -> Level:
        loud, muted = c_float(), c_int()
        with self._bound() as volume:
            _worked(_method(volume, _GET_LEVEL, (POINTER(c_float),), byref(loud)))
            _worked(_method(volume, _GET_MUTE, (POINTER(c_int),), byref(muted)))
        return Level(round(loud.value * 100), bool(muted.value))

    def set_percent(self, wanted: int, now: int) -> None:
        with self._bound() as volume:
            _worked(_method(volume, _SET_LEVEL, (c_float, c_void_p), wanted / 100, None))

    def set_muted(self, muted: bool) -> None:
        with self._bound() as volume:
            _worked(_method(volume, _SET_MUTE, (c_int, c_void_p), int(muted), None))
