"""Wi-Fi and Bluetooth: who may switch them, how, and what the radio says afterwards."""

import json
import time
from collections.abc import Callable
from threading import Event, current_thread
from unittest.mock import Mock

import pytest

from openskydive_bridge import computer_radios
from openskydive_bridge.computer_media import MediaError
from openskydive_bridge.computer_radios import for_platform
from openskydive_bridge.openjiuwen_shapes import NothingSent
from tests.test_local_answers import Told

WIFI, BLUETOOTH = ("wifi_on", "wifi_off"), ("bluetooth_on", "bluetooth_off")


class Tools:
    """nmcli, busctl and networksetup over two radios. ``ignores``: they accept a change and do not make it; ``fails``: a word that ends in an error."""

    def __init__(self, *, on: bool = True, permission: str = "yes", hardware: str = "enabled", devices: str = "ethernet\nwifi\nloopback",
                 adapters: int = 1, ports: str = "Wi-Fi", ignores: bool = False, fails: str = "") -> None:
        self.on, self.calls, self.fails, self.permission = on, [], fails, permission
        self._hardware, self._devices, self._adapters, self._ports, self._ignores = hardware, devices, adapters, ports, ignores

    def _turn(self, on: bool, *call: str) -> str:
        self.calls.append(call)
        self.on = self.on if self._ignores else on
        return ""

    def asked(self, *command: str) -> str:
        if self.fails and self.fails in command:
            raise MediaError("failed")
        match command:
            case ("env", "LC_ALL=C", "nmcli", "-t", *words):
                return self._nmcli(words)
            case ("busctl", "--system", "--json=short", "call", "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"):
                adapter = {"org.bluez.Adapter1": {"Powered": {"type": "b", "data": self.on}}}
                found = {"/org/bluez": {"org.bluez.AgentManager1": {}}} | {f"/org/bluez/hci{n}": adapter for n in range(self._adapters)}
                return json.dumps({"type": "a{oa{sa{sv}}}", "data": [found]})
            case ("busctl", "--system", "set-property", "org.bluez", path, "org.bluez.Adapter1", "Powered", "b", value):
                return self._turn(value == "true", path, value)
            case ("/usr/sbin/networksetup", "-listallhardwareports"):
                blocks = [f"Hardware Port: {port}\nDevice: en{n}\nEthernet Address: 0{n}:00" for n, port in enumerate(("Ethernet", *self._ports.split(",")))]
                return "\n\n".join(blocks)
            case ("/usr/sbin/networksetup", "-getairportpower", "en1"):
                return f"Wi-Fi Power (en1): {'On' if self.on else 'Off'}"
            case ("/usr/sbin/networksetup", "-setairportpower", "en1", value):
                return self._turn(value == "on", "en1", value)
        raise AssertionError(command)

    def _nmcli(self, words: list[str]) -> str:
        match words:
            case ["-f", "PERMISSION,VALUE", "general", "permissions"]:
                return f"org.freedesktop.NetworkManager.enable-disable-network:yes\norg.freedesktop.NetworkManager.enable-disable-wifi:{self.permission}"
            case ["-f", "TYPE", "device"]:
                return self._devices
            case ["-f", "WIFI-HW,WIFI", "radio"]:
                return f"{self._hardware}:{'enabled' if self.on else 'disabled'}"
            case ["radio", "wifi", value]:
                return self._turn(value == "on", "wifi", value)
        raise AssertionError(words)


@pytest.fixture
def system(monkeypatch):
    def with_(platform: str, tools: Tools, administrator: bool = True):
        monkeypatch.setattr(computer_radios, "asked", tools.asked)
        monkeypatch.setattr(computer_radios, "settled", lambda look: look())
        monkeypatch.setattr(computer_radios.shutil, "which", lambda tool: tool)
        monkeypatch.setattr(computer_radios.os, "getgroups", lambda: [20, 80] if administrator else [20], raising=False)
        return for_platform(platform)
    return with_


HOW = {("linux", "wifi_on"): ("wifi", "on"), ("linux", "wifi_off"): ("wifi", "off"), ("darwin", "wifi_on"): ("en1", "on"), ("darwin", "wifi_off"): ("en1", "off"),
       ("linux", "bluetooth_on"): ("/org/bluez/hci0", "true"), ("linux", "bluetooth_off"): ("/org/bluez/hci0", "false")}


@pytest.mark.parametrize("platform, key", HOW)
@pytest.mark.parametrize("was_on", (True, False))
def test_the_radio_is_switched_and_read_again(system, platform, key, was_on):
    tools = Tools(on=was_on)
    change = system(platform, tools)[key](key)
    assert not tools.calls and change(lambda: True) is True
    assert tools.calls == [HOW[platform, key]] and tools.on is key.endswith("_on")


@pytest.mark.parametrize("platform, key, trouble", (
    ("linux", "wifi_off", {"permission": "auth"}), ("linux", "wifi_off", {"permission": "no"}), ("linux", "wifi_on", {"hardware": "disabled"}),
    ("linux", "wifi_off", {"devices": "ethernet\nwifi-p2p"}), ("linux", "wifi_off", {"fails": "general"}),
    ("linux", "bluetooth_off", {"adapters": 0}), ("linux", "bluetooth_off", {"adapters": 2}), ("linux", "bluetooth_off", {"fails": "org.bluez"}),
    ("darwin", "wifi_off", {"ports": "Bluetooth PAN"}), ("darwin", "wifi_off", {"ports": "Wi-Fi,Wi-Fi"}), ("darwin", "wifi_off", {"fails": "-getairportpower"})))
def test_a_radio_that_is_missing_locked_or_not_the_only_one_is_for_the_model(system, platform, key, trouble):
    assert system(platform, Tools(**trouble))[key](key) is None


def test_a_mac_user_who_is_no_administrator_is_for_the_model(system):
    assert system("darwin", Tools(), administrator=False)["wifi_off"]("wifi_off") is None


@pytest.mark.parametrize("answer", ("{}", '{"data": []}', '{"data": [{"/org/bluez/hci0": {"org.bluez.Adapter1": {}}}]}', "?", "[]"))
def test_an_answer_that_cannot_be_read_is_for_the_model(system, monkeypatch, answer):
    ways = system("linux", Tools())
    monkeypatch.setattr(computer_radios, "asked", lambda *command: answer)
    assert ways["bluetooth_off"]("bluetooth_off") is None


@pytest.mark.parametrize("platform, key", HOW)
def test_nothing_is_switched_without_permission_or_once_it_cannot_be(system, platform, key):
    tools = Tools()
    change = system(platform, tools)[key](key)
    assert change(lambda: False) is False
    tools.permission, tools.fails = "no", {"darwin": "-getairportpower", "linux": "org.bluez"}[platform]
    assert change(lambda: True) is False and not tools.calls


@pytest.mark.parametrize("platform, key, trouble", (("linux", "wifi_off", {"ignores": True}), ("linux", "wifi_off", {"fails": "off"}),
                                                    ("linux", "bluetooth_off", {"ignores": True}), ("linux", "bluetooth_off", {"fails": "set-property"}),
                                                    ("darwin", "wifi_off", {"ignores": True}), ("darwin", "wifi_off", {"fails": "-setairportpower"})))
def test_a_change_that_nothing_confirms_is_unsure(system, platform, key, trouble):
    change = system(platform, Tools(**trouble))[key](key)
    with pytest.raises(TimeoutError):
        change(lambda: True)


@pytest.fixture
def windows(monkeypatch):
    def with_(says: str | Exception = "On", took: bool = True):
        read, reply = Mock(return_value=says, side_effect=says if isinstance(says, Exception) else None), Mock(side_effect=lambda command, allowed: allowed() and took)
        monkeypatch.setattr(computer_radios, "windows_says", read)
        monkeypatch.setattr(computer_radios, "windows_reply", reply)
        return read, reply, for_platform("win32")
    return with_


@pytest.mark.parametrize("key, kind, wanted", (("wifi_on", "WiFi", "On"), ("wifi_off", "WiFi", "Off"), ("bluetooth_on", "Bluetooth", "On"), ("bluetooth_off", "Bluetooth", "Off")))
@pytest.mark.parametrize("says", ("On", "Off"))
def test_windows_switches_the_one_radio_of_the_kind(windows, key, kind, wanted, says):
    read, reply, ways = windows(says)
    change, names = ways[key](key), f"$kind = '{kind}'; $wanted = '{wanted}'\n"
    assert read.call_args.args[0].startswith(names) and "SetStateAsync" not in read.call_args.args[0] and not reply.called
    assert "RequestAccessAsync" not in read.call_args.args[0]
    assert change(lambda: True) is True
    command = reply.call_args.args[0][-1]
    assert command.startswith(names) and command.index("RequestAccessAsync") < command.index("ReadLine") < command.index("SetStateAsync")


@pytest.mark.parametrize("says", ("", "Disabled", "Unknown", MediaError("powershell")))
def test_windows_without_the_one_radio_or_its_permission_is_for_the_model(windows, says):
    assert windows(says)[2]["wifi_off"]("wifi_off") is None


@pytest.fixture
def prompt(windows, monkeypatch):
    """Windows' own question: ``answer`` ends it, and the script goes on or ends."""
    answer, gives, sent = Event(), {"access": True}, []

    def asks(command: list[str], allowed: Callable[[], bool]) -> bool:
        answer.wait(2)
        sent.append(gives["access"] and allowed())
        return sent[-1]

    _, reply, ways = windows()
    reply.side_effect = asks
    monkeypatch.setattr(computer_radios, "ACCESS_WITHIN_S", 0.05)
    return answer, gives, sent, ways["wifi_off"]("wifi_off")


NOT_YET = "Windows has not allowed openSkydive to switch this radio yet. If Windows asks, answer it, then try again."


def test_a_yes_to_windows_that_comes_too_late_switches_nothing(prompt):
    answer, _, sent, change = prompt
    asked = Mock(return_value=True)
    with pytest.raises(NothingSent, match=NOT_YET):
        change(asked)
    answer.set()
    deadline = time.monotonic() + 2
    while not sent and time.monotonic() < deadline:
        time.sleep(0.005)
    assert sent == [False] and not asked.called


def test_a_no_to_windows_is_told_as_nothing_sent(prompt, monkeypatch):
    answer, gives, _, change = prompt
    monkeypatch.setattr(computer_radios, "ACCESS_WITHIN_S", 2)
    gives["access"] = False
    answer.set()
    with pytest.raises(NothingSent, match=NOT_YET):
        change(lambda: True)


def test_a_powershell_that_does_not_start_sent_nothing(windows):
    _, reply, ways = windows()
    reply.side_effect = MediaError("no such program")
    with pytest.raises(NothingSent):
        ways["wifi_off"]("wifi_off")(lambda: True)


def test_an_error_after_the_change_was_sent_is_unsure(windows):
    _, reply, ways = windows()

    def breaks(command: list[str], allowed: Callable[[], bool]) -> bool:
        assert allowed() and current_thread().daemon
        raise MediaError("gone")

    reply.side_effect = breaks
    with pytest.raises(TimeoutError):
        ways["wifi_off"]("wifi_off")(lambda: True)


@pytest.mark.asyncio
async def test_the_person_reads_that_nothing_changed(prompt):
    answer, *_ = prompt
    told = Told()
    told.session.use_settings(for_platform("win32"))
    await told.says("turn wifi on")
    answer.set()
    assert told.kinds[-1] == "failed" and told.said == [NOT_YET] and told.detail == "nothing changed" and not told.planner.queries


def test_windows_is_unsure_of_a_change_that_nothing_confirms(windows):
    change = windows(took=False)[2]["wifi_off"]("wifi_off")
    assert change(lambda: False) is False
    with pytest.raises(TimeoutError):
        change(lambda: True)


@pytest.mark.parametrize("platform, tools, keys", (("darwin", ("networksetup",), WIFI), ("linux", ("nmcli",), WIFI), ("linux", ("busctl",), BLUETOOTH),
                                                   ("linux", ("nmcli", "busctl"), WIFI + BLUETOOTH), ("linux", (), ()), ("win32", (), WIFI + BLUETOOTH)))
def test_only_documented_ways_are_offered(monkeypatch, platform, tools, keys):
    monkeypatch.setattr(computer_radios.shutil, "which", lambda tool: tool if tool in tools else None)
    assert set(for_platform(platform)) == set(keys)
