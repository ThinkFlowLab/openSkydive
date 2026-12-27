"""The sound of this computer's own output: through osascript on macOS, pactl on Linux and Core Audio on Windows."""

import ctypes
import os
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import POINTER, byref, c_float, c_int, c_ubyte, c_uint, c_ushort, c_void_p

from .commands.sound import Level, NoSound, Sound

ANSWERS_WITHIN_S = 2.0


def _asked(*command: str) -> str:
    try:
        # In English whatever the system's language: pactl translates "yes".
        return subprocess.run(command, capture_output=True, text=True, timeout=ANSWERS_WITHIN_S, check=True,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise NoSound(f"{command[0]}: {type(error).__name__}") from error


def _level(said: str, percent: str, muted: str) -> Level:
    """From what a tool says: ``percent`` finds the number of each side, and ``muted`` a yes or a no."""
    if not (sides := re.findall(percent, said)) or (quiet := re.search(muted, said)) is None:
        raise NoSound("the output has no volume of its own")
    return Level(max(map(int, sides)), quiet[1] in ("true", "yes"))


class MacSound:
    def level(self) -> Level:
        return _level(_asked("/usr/bin/osascript", "-e", "get volume settings"), r"output volume:(\d+)", r"output muted:(true|false)")

    def set_percent(self, wanted: int, now: int) -> None:
        _asked("/usr/bin/osascript", "-e", f"set volume output volume {wanted}")

    def set_muted(self, muted: bool) -> None:
        _asked("/usr/bin/osascript", "-e", f"set volume output muted {str(muted).lower()}")


class LinuxSound:
    """PulseAudio's own tool, which PipeWire answers too."""

    def level(self) -> Level:
        said = [_asked("pactl", question, "@DEFAULT_SINK@") for question in ("get-sink-volume", "get-sink-mute")]
        return _level("\n".join(said), r"(\d+)%", r"Mute: (yes|no)")

    def set_percent(self, wanted: int, now: int) -> None:
        _asked("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{wanted - now:+d}%")  # each side by as much: the balance stays

    def set_muted(self, muted: bool) -> None:
        _asked("pactl", "set-sink-mute", "@DEFAULT_SINK@", str(int(muted)))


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


def _method(thing: c_void_p, place: int, types: tuple, *values: object) -> int:
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[place])(thing, *values)


def _worked(result: int) -> None:
    if result < 0:
        raise NoSound(f"Core Audio: 0x{result & 0xFFFFFFFF:08x}")


@contextmanager
def _endpoint() -> Iterator[c_void_p]:
    """The volume of the output that is the default now."""
    ole32 = ctypes.windll.ole32
    started = ole32.CoInitializeEx(None, 0) >= 0
    enumerator, device, volume = opened = c_void_p(), c_void_p(), c_void_p()
    try:
        _worked(ole32.CoCreateInstance(byref(_Guid.of(_ENUMERATOR)), None, _IN_PROCESS, byref(_Guid.of(_I_ENUMERATOR)), byref(enumerator)))
        _worked(_method(enumerator, _DEFAULT_ENDPOINT, (c_int, c_int, POINTER(c_void_p)), _PLAYS, _MULTIMEDIA, byref(device)))
        _worked(_method(device, _ACTIVATE, (POINTER(_Guid), c_uint, c_void_p, POINTER(c_void_p)),
                        byref(_Guid.of(_I_ENDPOINT_VOLUME)), _IN_PROCESS, None, byref(volume)))
        yield volume
    finally:
        for thing in reversed(opened):
            if thing:
                _method(thing, _RELEASE, ())
        if started:
            ole32.CoUninitialize()


class WindowsSound:
    def level(self) -> Level:
        loud, muted = c_float(), c_int()
        with _endpoint() as volume:
            _worked(_method(volume, _GET_LEVEL, (POINTER(c_float),), byref(loud)))
            _worked(_method(volume, _GET_MUTE, (POINTER(c_int),), byref(muted)))
        return Level(round(loud.value * 100), bool(muted.value))

    def set_percent(self, wanted: int, now: int) -> None:
        with _endpoint() as volume:
            _worked(_method(volume, _SET_LEVEL, (c_float, c_void_p), wanted / 100, None))

    def set_muted(self, muted: bool) -> None:
        with _endpoint() as volume:
            _worked(_method(volume, _SET_MUTE, (c_int, c_void_p), int(muted), None))


def computer_sound(platform: str) -> Sound:
    match platform:
        case "darwin":
            return MacSound()
        case "win32":
            return WindowsSound()
        case _:
            return LinuxSound()
