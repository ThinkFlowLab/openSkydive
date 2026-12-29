"""Turn Wi-Fi and Bluetooth on and off, where this person may do so without a password."""

import json
import os
import re
import shutil
from collections.abc import Callable
from concurrent.futures import Future
from functools import partial
from threading import Event, Lock, Thread

from .app_switch import Resolver, Switch
from .computer_media import WAIT_ANSWER, MediaError, asked, confirmed, powershell, settled, windows_reply, windows_says
from .messages import Message
from .openjiuwen_shapes import NothingSent

Read = Callable[[], bool | None]  # None: there is not exactly one that this person may switch
Turn = Callable[[bool], None]
_KEYS = {f"{radio}_{state}": (radio, state == "on") for radio in ("wifi", "bluetooth") for state in ("on", "off")}
_MAC_ADMINISTRATORS = 80  # the number of the group "admin"
ACCESS_WITHIN_S = 1.5  # of the three seconds that a local change may take
_STATES = {"On": True, "Off": False}


def _nmcli(*words: str) -> list[str]:
    return asked("env", "LC_ALL=C", "nmcli", "-t", *words).splitlines()


def _linux_wifi() -> bool | None:
    may = "org.freedesktop.NetworkManager.enable-disable-wifi:yes" in _nmcli("-f", "PERMISSION,VALUE", "general", "permissions")
    if not may or "wifi" not in _nmcli("-f", "TYPE", "device"):
        return None
    return {"enabled:enabled": True, "enabled:disabled": False}.get("".join(_nmcli("-f", "WIFI-HW,WIFI", "radio")))


def _turn_linux_wifi(on: bool) -> None:
    _nmcli("radio", "wifi", "on" if on else "off")


def _adapters() -> dict[str, bool]:
    said = asked("busctl", "--system", "--json=short", "call", "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    return {path: parts["org.bluez.Adapter1"]["Powered"]["data"] for path, parts in json.loads(said)["data"][0].items() if "org.bluez.Adapter1" in parts}


def _linux_bluetooth() -> bool | None:
    powered = list(_adapters().values())
    return powered[0] if len(powered) == 1 else None


def _turn_linux_bluetooth(on: bool) -> None:
    adapter, = _adapters()
    asked("busctl", "--system", "set-property", "org.bluez", adapter, "org.bluez.Adapter1", "Powered", "b", str(on).lower())


def _mac_device() -> str | None:
    found = re.findall(r"^Hardware Port: Wi-Fi\nDevice: (\w+)$", asked("/usr/sbin/networksetup", "-listallhardwareports"), re.M)
    return found[0] if len(found) == 1 else None


def _mac_wifi() -> bool | None:
    if _MAC_ADMINISTRATORS not in os.getgroups() or (device := _mac_device()) is None:
        return None
    said = asked("/usr/sbin/networksetup", "-getairportpower", device)
    return _STATES.get(said.rpartition(": ")[2])


def _turn_mac_wifi(on: bool) -> None:
    asked("/usr/sbin/networksetup", "-setairportpower", str(_mac_device()), "on" if on else "off")


_WAYS: dict[tuple[str, str], tuple[str, Read, Turn]] = {
    ("linux", "wifi"): ("nmcli", _linux_wifi, _turn_linux_wifi), ("linux", "bluetooth"): ("busctl", _linux_bluetooth, _turn_linux_bluetooth),
    ("darwin", "wifi"): ("networksetup", _mac_wifi, _turn_mac_wifi)}


def _state(read: Read) -> bool | None:
    try:
        return read()
    except (MediaError, ValueError, LookupError, TypeError):
        return None


def _change(read: Read, turn: Turn, on: bool, allowed: Callable[[], bool]) -> bool:
    if _state(read) is None or not allowed():
        return False
    turn(on)
    return settled(lambda: _state(read) is on)


def _resolve(read: Read, turn: Turn, key: str) -> Switch | None:
    return None if _state(read) is None else partial(confirmed, partial(_change, read, turn, _KEYS[key][1]))


_RADIO = WAIT_ANSWER + r"""
$radios = [Windows.Devices.Radios.Radio, Windows.Devices.Radios, ContentType=WindowsRuntime]
$access = [Windows.Devices.Radios.RadioAccessStatus, Windows.Devices.Radios, ContentType=WindowsRuntime]
$states = [Windows.Devices.Radios.RadioState, Windows.Devices.Radios, ContentType=WindowsRuntime]
$all = Wait-Answer ($radios::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$found = @($all | Where-Object { [string]$_.Kind -eq $kind })
if ($found.Count -ne 1) { exit }
$radio = $found[0]
"""
_TURN = r"""
if (@('On', 'Off') -notcontains [string]$radio.State) { exit }
if ([string](Wait-Answer ($radios::RequestAccessAsync()) $access 10000) -ne 'Allowed') { exit }
[Console]::WriteLine('ready')
if ([Console]::ReadLine() -ne 'send') { exit }
if ([string](Wait-Answer ($radio.SetStateAsync([Enum]::Parse($states, $wanted))) $access) -ne 'Allowed') { 'no'; exit }
$tries = 0
while ([string]$radio.State -ne $wanted) {
  if (++$tries -gt 30) { 'no'; exit }
  Start-Sleep -Milliseconds 50
}
'yes'
"""
_WINDOWS_KINDS = {"wifi": "WiFi", "bluetooth": "Bluetooth"}


def _after_access(command: list[str], allowed: Callable[[], bool]) -> bool:
    """The script waits for Windows' own question before it asks for permission. A yes that comes too late switches nothing."""
    turn, known = Lock(), Event()
    reply: Future[bool] = Future()
    ready = late = False

    def may_send() -> bool:
        nonlocal ready
        with turn:
            if late:
                return False
            ready = True
        known.set()
        return allowed()

    def run() -> None:
        try:
            reply.set_result(windows_reply(command, may_send))
        except Exception as error:  # told where the reply is awaited
            reply.set_exception(error)

    reply.add_done_callback(lambda _: known.set())
    Thread(target=run, daemon=True).start()
    known.wait(ACCESS_WITHIN_S)
    with turn:
        late = not ready
    if late:
        raise NothingSent(Message("failed.radioAccess"))
    return reply.result()


def _windows(key: str) -> Switch | None:
    radio, on = _KEYS[key]
    named = f"$kind = '{_WINDOWS_KINDS[radio]}'; $wanted = '{'On' if on else 'Off'}'\n{_RADIO}"
    try:
        said = windows_says(named + "[string]$radio.State")
    except MediaError:
        return None
    return partial(confirmed, partial(_after_access, powershell(named + _TURN))) if said in _STATES else None


def for_platform(platform: str) -> dict[str, Resolver]:
    if platform == "win32":
        return dict.fromkeys(_KEYS, _windows)
    return {key: partial(_resolve, *_WAYS[platform, radio][1:]) for key, (radio, _) in _KEYS.items()
            if (platform, radio) in _WAYS and shutil.which(_WAYS[platform, radio][0])}
