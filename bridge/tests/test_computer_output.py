"""Which connected output is certainly the headphones or the speakers, and whether it is the default afterwards."""

import json
import subprocess
from copy import deepcopy
from types import SimpleNamespace

import pytest

from openskydive_bridge import computer_output, computer_sound
from openskydive_bridge.computer_output import for_platform


def port(name: str, kind: str, availability: str = "available") -> dict[str, str]:
    return {"name": name, "type": kind, "availability": availability}


def sink(name: str, *ports: dict[str, str], form: str = "") -> dict[str, object]:
    return {"name": name, "ports": list(ports), "active_port": ports[0]["name"] if ports else None,
            "properties": {"device.form_factor": form} if form else {}}


class Pulse:
    """pactl over a list of outputs. ``ignores`` names a change that it accepts and does not make; ``unplugs``: the port goes with the change."""

    def __init__(self, *sinks: dict[str, object], ignores: str = "", fails: str = "", garbled: bool = False, unplugs: bool = False) -> None:
        self.sinks, self.default, self.calls = deepcopy(sinks), "elsewhere", []
        self._ignores, self.fails, self._garbled, self._unplugs = ignores, fails, garbled, unplugs

    def run(self, command: tuple[str, ...], **options: object) -> SimpleNamespace:
        assert options["env"]["LC_ALL"] == "C" and options["timeout"] == 2.0
        what = list(command[1:])
        if self.fails and self.fails in what:
            raise subprocess.CalledProcessError(1, command)
        match what:
            case ["--format=json", "list", "sinks"]:
                return SimpleNamespace(stdout="?" if self._garbled and self.calls else json.dumps(self.sinks))
            case ["get-default-sink"]:
                return SimpleNamespace(stdout=self.default + "\n")
        self.calls.append(what)
        if self._ignores not in what[:1]:
            if what[0] == "set-default-sink":
                self.default = what[1]
            else:
                next(one for one in self.sinks if one["name"] == what[1])["active_port"] = what[2]
        if self._unplugs:
            self.sinks[0]["ports"][1]["availability"] = "not available"
        return SimpleNamespace(stdout="")


@pytest.fixture
def linux(monkeypatch):
    def with_(pulse: Pulse):
        monkeypatch.setattr(computer_sound.subprocess, "run", pulse.run)
        monkeypatch.setattr(computer_output.shutil, "which", lambda tool: tool)
        monkeypatch.setattr(computer_output, "settled", lambda look: look())
        return for_platform("linux")
    return with_


LAPTOP = (port("speaker", "Speaker", "availability unknown"), port("socket", "Headphones"))


@pytest.mark.parametrize("kind, sinks, calls", (
    ("headphones", (sink("card", *LAPTOP),), [["set-sink-port", "card", "socket"], ["set-default-sink", "card"]]),
    ("speakers", (sink("card", *LAPTOP),), [["set-sink-port", "card", "speaker"], ["set-default-sink", "card"]]),
    ("headphones", (sink("card", LAPTOP[0], port("socket", "Headphones", "not available")), sink("bt", port("out", "Headset"), form="headset")),
     [["set-sink-port", "bt", "out"], ["set-default-sink", "bt"]]),
    ("headphones", (sink("card", LAPTOP[0]), sink("usb", port("analog", "Analog", "availability unknown"), form="headphone")), [["set-default-sink", "usb"]]),
    ("speakers", (sink("hdmi", port("tv", "HDMI")), sink("box", form="speaker")), [["set-default-sink", "box"]]),
))
def test_linux_uses_the_one_that_is_certain(linux, kind, sinks, calls):
    pulse = Pulse(*sinks)
    change = linux(pulse)[kind](kind)
    assert not pulse.calls and change(lambda: True) and pulse.calls == calls


@pytest.mark.parametrize("kind, sinks", (
    ("headphones", (sink("card", LAPTOP[0], port("socket", "Headphones", "not available")),)),
    ("headphones", (sink("card", LAPTOP[0], port("socket", "Headphones", "availability unknown")),)),
    ("headphones", (sink("card", *LAPTOP), sink("bt", form="headset"))),
    ("headphones", (sink("bt", port("out", "Bluetooth", "not available"), form="headset"),)),
    ("headphones", (sink("card", port("line", "Line")),)),
    ("speakers", (sink("card", LAPTOP[0]), sink("box", form="speaker"))),
    ("speakers", (sink("hdmi", port("tv", "HDMI")),)),
    ("speakers", ()),
    ("speakers", ({"name": "card"},)),
))
def test_linux_leaves_none_or_several_to_the_model(linux, kind, sinks):
    pulse = Pulse(*sinks)
    assert linux(pulse)[kind](kind) is None and not pulse.calls


def test_linux_without_an_answer_leaves_it_to_the_model(linux):
    assert linux(Pulse(fails="sinks"))["speakers"]("speakers") is None


@pytest.mark.parametrize("trouble", ({"ignores": "set-default-sink"}, {"ignores": "set-sink-port"}, {"fails": "set-sink-port"}, {"fails": "set-default-sink"},
                                     {"fails": "get-default-sink"}, {"garbled": True}, {"unplugs": True}))
def test_linux_is_unsure_of_a_change_that_nothing_confirms(linux, trouble):
    pulse = Pulse(sink("card", *LAPTOP), **trouble)
    change = linux(pulse)["headphones"]("headphones")
    with pytest.raises(TimeoutError):
        change(lambda: True)


@pytest.mark.parametrize("later", ((sink("card", LAPTOP[0], port("socket", "Headphones", "not available")),), (sink("card", *LAPTOP), sink("bt", form="headphone")), ()))
def test_linux_changes_nothing_once_the_choice_is_no_longer_certain(linux, later):
    pulse = Pulse(sink("card", *LAPTOP))
    change = linux(pulse)["headphones"]("headphones")
    pulse.sinks = later
    assert change(lambda: True) is False and not pulse.calls


def test_linux_without_a_second_answer_changes_nothing(linux):
    pulse = Pulse(sink("card", *LAPTOP))
    change = linux(pulse)["headphones"]("headphones")
    pulse.fails = "sinks"
    assert change(lambda: True) is False and not pulse.calls


@pytest.mark.parametrize("answers", ([False], [True, False]))
def test_linux_asks_for_permission_before_the_change(linux, answers):
    pulse, asked = Pulse(sink("card", *LAPTOP)), iter(answers)
    change = linux(pulse)["headphones"]("headphones")
    assert change(lambda: next(asked)) is False and not pulse.calls


def test_linux_leaves_the_default_when_permission_ends_after_the_port(linux):
    pulse, asked = Pulse(sink("card", *LAPTOP)), iter((True, True, False))
    change = linux(pulse)["headphones"]("headphones")
    with pytest.raises(TimeoutError):
        change(lambda: next(asked))
    assert [call[0] for call in pulse.calls] == ["set-sink-port"]


class CoreAudio:
    """Devices by number: the terminal type of each output stream, and whether it can be the default."""

    def __init__(self, devices: dict[int, tuple[list[int], int]], *, takes: bool = True, fails: bytes = b"") -> None:
        self.default, self.set, self._takes, self._fails = 1000, [], takes, fails
        self.connect(devices)

    def connect(self, devices: dict[int, tuple[list[int], int]]) -> None:
        self.devices = devices
        self._terms = {device * 100 + n: term for device, (terms, _) in devices.items() for n, term in enumerate(terms)}

    def _values(self, thing: int, where: object) -> list[int]:
        selector, scope, element = where._obj
        name = selector.to_bytes(4, "big")
        assert scope.to_bytes(4, "big") == (b"outp" if name in (b"stm#", b"dflt") else b"glob") and element == 0
        match name:
            case b"dev#" if thing == 1:
                return list(self.devices)
            case b"dOut" if thing == 1:
                return [self.default]
            case b"stm#":
                return [device_stream for device_stream in self._terms if device_stream // 100 == thing]
            case b"dflt":
                return [self.devices[thing][1]]
            case b"term":
                return [self._terms[thing]]
        raise AssertionError(name)

    def AudioObjectGetPropertyDataSize(self, thing, where, qualifier_size, qualifier, size) -> int:
        assert (qualifier_size, qualifier) == (0, None)
        size._obj.value = 4 * len(self._values(thing, where))
        return int(self._fails == b"size")

    def AudioObjectGetPropertyData(self, thing, where, qualifier_size, qualifier, size, into) -> int:
        assert (qualifier_size, qualifier) == (0, None)
        for place, value in enumerate(self._values(thing, where)):
            into._obj[place] = value
        return int(self._fails == where._obj[0].to_bytes(4, "big"))

    def AudioObjectSetPropertyData(self, thing, where, qualifier_size, qualifier, size, value) -> int:
        assert (thing, where._obj[0].to_bytes(4, "big"), where._obj[1].to_bytes(4, "big"), size, qualifier_size, qualifier) == (1, b"dOut", b"glob", 4, 0, None)
        self.set.append(value._obj.value)
        self.default = value._obj.value if self._takes else self.default
        return int(self._fails == b"set")


HEADPHONES, SPEAKERS = int.from_bytes(b"hdph", "big"), 0x0301


@pytest.fixture
def mac(monkeypatch):
    def with_(audio: CoreAudio):
        monkeypatch.setattr(computer_output, "_core_audio", lambda: audio)
        monkeypatch.setattr(computer_output, "settled", lambda look: look())
        return for_platform("darwin")
    return with_


@pytest.mark.parametrize("kind, devices, chosen", (
    ("headphones", {7: ([SPEAKERS], 1), 8: ([HEADPHONES], 1)}, 8), ("speakers", {7: ([SPEAKERS], 1), 8: ([HEADPHONES], 1)}, 7),
    ("headphones", {8: ([0x0302, 0x0302], 1)}, 8), ("headphones", {8: ([0x0402], 1), 9: ([], 1)}, 8),
    ("speakers", {7: ([int.from_bytes(b"spkr", "big")], 1), 8: ([SPEAKERS], 0)}, 7), ("speakers", {7: ([0x0304], 1)}, 7)))
def test_mac_uses_the_one_that_is_certain(mac, kind, devices, chosen):
    audio = CoreAudio(devices)
    change = mac(audio)[kind](kind)
    assert not audio.set and change(lambda: True) and audio.set == [chosen]


@pytest.mark.parametrize("kind, devices", (
    ("headphones", {7: ([SPEAKERS], 1)}), ("headphones", {7: ([HEADPHONES], 1), 8: ([HEADPHONES], 1)}), ("headphones", {7: ([HEADPHONES, SPEAKERS], 1)}),
    ("headphones", {7: ([0], 1)}), ("speakers", {})))
def test_mac_leaves_none_or_several_to_the_model(mac, kind, devices):
    assert mac(CoreAudio(devices))[kind](kind) is None


@pytest.mark.parametrize("trouble", (b"size", b"dev#", b"term"))
def test_mac_without_an_answer_leaves_it_to_the_model(mac, trouble):
    assert mac(CoreAudio({8: ([HEADPHONES], 1)}, fails=trouble))["headphones"]("headphones") is None


@pytest.mark.parametrize("trouble", ({"takes": False}, {"fails": b"dOut"}))
def test_mac_is_unsure_of_a_change_that_nothing_confirms(mac, trouble):
    change = mac(CoreAudio({8: ([HEADPHONES], 1)}, **trouble))["headphones"]("headphones")
    with pytest.raises(TimeoutError):
        change(lambda: True)


def test_mac_reports_a_refused_change(mac):
    assert mac(CoreAudio({8: ([HEADPHONES], 1)}, fails=b"set"))["headphones"]("headphones")(lambda: True) is False


@pytest.mark.parametrize("later", ({}, {8: ([HEADPHONES], 1), 9: ([HEADPHONES], 1)}))
def test_mac_changes_nothing_once_the_choice_is_no_longer_certain(mac, later):
    audio = CoreAudio({8: ([HEADPHONES], 1)})
    change = mac(audio)["headphones"]("headphones")
    audio.connect(later)
    assert change(lambda: True) is False and not audio.set


def test_mac_asks_for_permission_before_the_change(mac):
    audio, asked = CoreAudio({8: ([HEADPHONES], 1)}), iter((True, False))
    assert mac(audio)["headphones"]("headphones")(lambda: next(asked)) is False and not audio.set


def test_windows_and_a_linux_without_pactl_have_no_documented_way(monkeypatch):
    monkeypatch.setattr(computer_output.shutil, "which", lambda tool: None)
    assert for_platform("win32") == for_platform("linux") == {}
