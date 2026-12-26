"""The volume of the computer's own output: macOS through osascript, Linux through pactl, Windows through Core Audio."""

import ctypes
import re
import subprocess
from ctypes import POINTER, byref, c_float, c_int, c_ubyte, c_uint, c_ushort, c_void_p

from .commands.local import CannotDo, Sound

ANSWERS_WITHIN_S = 5.0


def _asked(*command: str) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=ANSWERS_WITHIN_S, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise CannotDo(f"{command[0]}: {type(error).__name__}") from error
    return done.stdout.strip()


class MacSound:
    def volume(self) -> int:
        said = _asked("/usr/bin/osascript", "-e", "output volume of (get volume settings)")
        if not said.isdecimal():  # "missing value": the output has its own volume
            raise CannotDo("the output has no volume of its own")
        return int(said)

    def set_volume(self, percent: int) -> None:
        _asked("/usr/bin/osascript", "-e", f"set volume output volume {percent:d}")

    def set_muted(self, muted: bool) -> None:
        _asked("/usr/bin/osascript", "-e", f"set volume output muted {'true' if muted else 'false'}")


class LinuxSound:
    """PulseAudio's own tool, which PipeWire answers too."""

    def volume(self) -> int:
        found = re.search(r"(\d+)%", _asked("pactl", "get-sink-volume", "@DEFAULT_SINK@"))
        if found is None:
            raise CannotDo("pactl gave no volume")
        return int(found[1])

    def set_volume(self, percent: int) -> None:
        _asked("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent:d}%")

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
_RELEASE, _DEFAULT_ENDPOINT, _ACTIVATE, _SET_LEVEL, _GET_LEVEL, _SET_MUTE = 2, 4, 3, 7, 9, 14  # places in the tables of methods
_IN_PROCESS, _PLAYS, _MULTIMEDIA = 1, 0, 1


class WindowsSound:
    """IAudioEndpointVolume of the default output. Each call opens it anew: the default can change in between."""

    def volume(self) -> int:
        level = c_float()
        self._with(_GET_LEVEL, (POINTER(c_float),), byref(level))
        return round(level.value * 100)

    def set_volume(self, percent: int) -> None:
        self._with(_SET_LEVEL, (c_float, c_void_p), c_float(percent / 100), None)

    def set_muted(self, muted: bool) -> None:
        self._with(_SET_MUTE, (c_int, c_void_p), int(muted), None)

    @staticmethod
    def _call(thing: c_void_p, place: int, types: tuple, *values) -> None:
        table = ctypes.cast(thing, POINTER(POINTER(c_void_p)))[0]
        result = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[place])(thing, *values)
        if result < 0 and place != _RELEASE:
            raise CannotDo(f"Core Audio: 0x{result & 0xFFFFFFFF:08x}")

    def _with(self, place: int, types: tuple, *values) -> None:
        ole32 = ctypes.windll.ole32
        started = ole32.CoInitializeEx(None, 0) >= 0
        opened: list[c_void_p] = []
        try:
            enumerator, device, volume = c_void_p(), c_void_p(), c_void_p()
            if ole32.CoCreateInstance(byref(_Guid.of(_ENUMERATOR)), None, _IN_PROCESS, byref(_Guid.of(_I_ENUMERATOR)), byref(enumerator)) < 0:
                raise CannotDo("no audio service")
            opened.append(enumerator)
            self._call(enumerator, _DEFAULT_ENDPOINT, (c_int, c_int, POINTER(c_void_p)), _PLAYS, _MULTIMEDIA, byref(device))
            opened.append(device)
            self._call(device, _ACTIVATE, (POINTER(_Guid), c_uint, c_void_p, POINTER(c_void_p)),
                       byref(_Guid.of(_I_ENDPOINT_VOLUME)), _IN_PROCESS, None, byref(volume))
            opened.append(volume)
            self._call(volume, place, types, *values)
        finally:
            for thing in reversed(opened):
                self._call(thing, _RELEASE, ())
            if started:
                ole32.CoUninitialize()


def computer_sound(platform: str) -> Sound:
    match platform:
        case "darwin":
            return MacSound()
        case "win32":
            return WindowsSound()
        case _:
            return LinuxSound()
