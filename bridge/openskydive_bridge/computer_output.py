"""Choose the default sound output when one connected device is certainly of the kind asked for."""

import json
import shutil
from collections.abc import Callable
from ctypes import CDLL, byref, c_uint, sizeof
from functools import partial

from .app_switch import Resolver, Switch
from .commands.sound import NoSound
from .computer_media import settled
from .computer_sound import _asked
from .native_output import _address

KINDS = ("headphones", "speakers")
_PORT_TYPES = {"headphones": {"Headphones", "Headset"}, "speakers": {"Speaker"}}
_FORM_FACTORS = {"headphones": {"headphone", "headset"}, "speakers": {"speaker"}}
# Core Audio's own codes, and the USB terminal types of IOAudioTypes.h that drivers report in the same place.
_TERMINALS = {"headphones": {int.from_bytes(b"hdph"), 0x0302, 0x0402}, "speakers": {int.from_bytes(b"spkr"), 0x0301, 0x0304}}
_SYSTEM = 1


def _sinks() -> list[dict]:
    return json.loads(_asked("pactl", "--format=json", "list", "sinks"))


def _matching(sink: dict, kind: str) -> list[tuple[str, str | None]]:
    """The places of this output that are of the kind, each with the port that plays there."""
    usable = [port for port in sink["ports"] if port["availability"] != "not available"]
    if sink["ports"] and not usable:
        return []
    # A socket that cannot tell whether something is plugged in is no certain headphone.
    certain = [port["name"] for port in usable if port["type"] in _PORT_TYPES[kind] and (kind == "speakers" or port["availability"] == "available")]
    if certain:
        return [(sink["name"], port) for port in certain]
    return [(sink["name"], None)] if sink["properties"].get("device.form_factor") in _FORM_FACTORS[kind] else []


def _plays_on(name: str, port: str | None) -> bool:
    if _asked("pactl", "get-default-sink").strip() != name:
        return False
    return port is None or any(sink["name"] == name and sink["active_port"] == port for sink in _sinks())


def _use_sink(name: str, port: str | None, allowed: Callable[[], bool]) -> bool:
    try:
        if port is not None:
            if not allowed():
                return False
            _asked("pactl", "set-sink-port", name, port)
        if not allowed():
            return False
        _asked("pactl", "set-default-sink", name)
        return settled(lambda: _plays_on(name, port))
    except NoSound:
        return False


def _linux(kind: str) -> Switch | None:
    try:
        found = [place for sink in _sinks() for place in _matching(sink, kind)]
    except (NoSound, ValueError, KeyError, TypeError):
        return None
    return partial(_use_sink, *found[0]) if len(found) == 1 else None


def _core_audio() -> CDLL:
    return CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")


def _numbers(api: CDLL, thing: int, selector: bytes, scope: bytes) -> list[int]:
    where, size = byref(_address(selector, scope)), c_uint()
    if api.AudioObjectGetPropertyDataSize(thing, where, 0, None, byref(size)):
        raise NoSound(f"Core Audio size {selector!r}")
    values = (c_uint * (size.value // sizeof(c_uint)))()
    if api.AudioObjectGetPropertyData(thing, where, 0, None, byref(size), byref(values)):
        raise NoSound(f"Core Audio read {selector!r}")
    return list(values)[:size.value // sizeof(c_uint)]


def _is_of(api: CDLL, device: int, kind: str) -> bool:
    streams = _numbers(api, device, b"stm#", b"outp")
    if not streams or _numbers(api, device, b"dflt", b"outp") != [1]:
        return False
    return all(_TERMINALS[kind].issuperset(_numbers(api, stream, b"term", b"glob")) for stream in streams)


def _use_device(api: CDLL, device: int, allowed: Callable[[], bool]) -> bool:
    chosen = c_uint(device)
    if not allowed() or api.AudioObjectSetPropertyData(_SYSTEM, byref(_address(b"dOut", b"glob")), 0, None, sizeof(chosen), byref(chosen)):
        return False
    try:
        return settled(lambda: _numbers(api, _SYSTEM, b"dOut", b"glob") == [device])
    except NoSound:
        return False


def _mac(kind: str) -> Switch | None:
    api = _core_audio()
    try:
        found = [device for device in _numbers(api, _SYSTEM, b"dev#", b"glob") if _is_of(api, device, kind)]
    except NoSound:
        return None
    return partial(_use_device, api, found[0]) if len(found) == 1 else None


def for_platform(platform: str) -> dict[str, Resolver]:
    if platform == "darwin":
        return dict.fromkeys(KINDS, _mac)
    return dict.fromkeys(KINDS, _linux) if platform == "linux" and shutil.which("pactl") else {}
