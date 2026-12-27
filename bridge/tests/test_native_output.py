"""Native output calls with simulated devices."""

import ctypes
from types import SimpleNamespace

import pytest

from openskydive_bridge.commands.sound import Level, NoSound
from openskydive_bridge.computer_sound import output_for
from openskydive_bridge.native_output import MacSound, WindowsSound


class CoreAudio:
    """Core Audio in memory, laid out as Windows does; no Windows was asked. ``fails``: the method that gives an error."""

    def __init__(self, monkeypatch, fails: str = "", started: int = 0) -> None:
        self.level, self.muted, self.events, self._fails, self._started, self._kept = 0.42, 1, [], fails, started, []
        p, pp = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        self._volume = self._thing("volume", {
            7: (self._set_level, ctypes.c_float, p), 9: (self._get_level, ctypes.POINTER(ctypes.c_float)),
            14: (self._set_mute, ctypes.c_int, p), 15: (self._get_mute, ctypes.POINTER(ctypes.c_int))})
        self.identity = ctypes.create_unicode_buffer("A")
        self.freed = []
        self._device = self._thing("device", {3: (self._activate, p, ctypes.c_uint, p, pp), 5: (self._id, pp)})
        self._enumerator = self._thing("enumerator", {4: (self._default, ctypes.c_int, ctypes.c_int, pp)})
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=self), raising=False)

    def _thing(self, name: str, methods: dict[int, tuple]) -> int:
        methods[2] = (lambda this: self.events.append(f"{name} released") or 0,)
        table = (ctypes.c_void_p * 20)()
        for place, (does, *types) in methods.items():
            called = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(does)
            self._kept.append(called)
            table[place] = ctypes.cast(called, ctypes.c_void_p).value
        thing = ctypes.pointer(ctypes.c_void_p(ctypes.addressof(table)))
        self._kept += [table, thing]
        return ctypes.addressof(thing.contents)

    def _result(self, method: str) -> int:
        return -2147023728 if method == self._fails else 0

    def CoInitializeEx(self, _reserved: None, kind: int) -> int:  # noqa: N802 - Windows' own name
        assert kind == 0
        return self._started

    def CoUninitialize(self) -> None:  # noqa: N802
        self.events.append("ended")

    def CoCreateInstance(self, _class: object, _outer: None, _where: int, _kind: object, found: object) -> int:  # noqa: N802
        found._obj.value = None if self._fails == "create" else self._enumerator
        return self._result("create")

    def _default(self, _this: int, plays: int, multimedia: int, found: object) -> int:
        assert (plays, multimedia) == (0, 1)
        if self._fails != "default":
            found[0] = self._device
        return self._result("default")

    def _id(self, _this: int, found: object) -> int:
        found[0] = ctypes.addressof(self.identity)
        return self._result("get id")

    def CoTaskMemFree(self, value: ctypes.c_void_p) -> None:
        self.freed.append(value.value)

    def _activate(self, _this: int, _kind: int, _where: int, _more: None, found: object) -> int:
        found[0] = self._volume
        return 0

    def _get_level(self, _this: int, level: object) -> int:
        level[0] = self.level
        return self._result("get level")

    def _get_mute(self, _this: int, muted: object) -> int:
        muted[0] = self.muted
        return 0

    def _set_level(self, _this: int, level: float, _event: None) -> int:
        self.level = level
        return 0

    def _set_mute(self, _this: int, muted: int, _event: None) -> int:
        self.muted = muted
        return self._result("set mute")


CLOSED = ["volume released", "device released", "enumerator released", "ended"]


def test_windows_reads_and_sets_the_default_output_and_lets_go_of_it(monkeypatch):
    audio, sound = CoreAudio(monkeypatch), WindowsSound()
    assert sound.level() == Level(42, True) and audio.events == CLOSED
    sound.set_percent(30, 42), sound.set_muted(False)
    assert (round(audio.level, 3), audio.muted, sound.level()) == (0.3, 0, Level(30, False)) and audio.events == CLOSED * 4


@pytest.mark.parametrize("fails, closed", (
    ("create", ["ended"]), ("default", ["enumerator released", "ended"]), ("get level", CLOSED)))
def test_windows_without_an_output_has_no_level(monkeypatch, fails, closed):
    audio = CoreAudio(monkeypatch, fails)
    with pytest.raises(NoSound, match="0x80070490"):
        WindowsSound().level()
    assert audio.events == closed


def test_windows_says_when_it_did_not_mute(monkeypatch):
    CoreAudio(monkeypatch, "set mute")
    with pytest.raises(NoSound):
        WindowsSound().set_muted(True)


def test_a_thread_that_windows_had_started_already_is_not_ended(monkeypatch):
    audio = CoreAudio(monkeypatch, started=-2147417850)
    assert WindowsSound().level() == Level(42, True) and audio.events == CLOSED[:3]

def test_a_different_windows_endpoint_never_receives_the_unmute(monkeypatch: pytest.MonkeyPatch) -> None:
    audio, sound = CoreAudio(monkeypatch), WindowsSound()
    sound.set_percent(10, 42)
    assert sound.level() == Level(10, True)
    audio.identity.value, audio.level = "B", 1.0
    with pytest.raises(NoSound):
        sound.set_muted(False)
    assert audio.muted and len(audio.freed) == 3



@pytest.mark.parametrize("platform,kind", [("darwin", MacSound), ("win32", WindowsSound)])
def test_native_output_selection(platform: str, kind: type) -> None:
    assert output_for(platform) is kind


class MacAudio:
    def __init__(self) -> None:
        self.active = 11
        self.devices = {11: {"vmvc": 0.42, "mute": 1}, 12: {"vmvc": 1.0, "mute": 1}}
        self.failed = ""

    def access(self, device: int, address: object, size: int, qualifier: None, length: object, value: object) -> int:
        selector, scope, element = address._obj
        key = selector.to_bytes(4, "big").decode()
        assert scope.to_bytes(4, "big") == (b"glob" if key == "dOut" else b"outp")
        assert size == element == 0 and qualifier is None
        if key == self.failed:
            return -1
        if key == "dOut":
            assert device == 1
            value._obj.value = self.active
        elif length == 4:
            self.devices[device][key] = value._obj.value
        else:
            assert length._obj.value == 4
            value._obj.value = self.devices[device][key]
        return 0


@pytest.fixture
def mac_audio(monkeypatch: pytest.MonkeyPatch) -> MacAudio:
    audio = MacAudio()
    api = SimpleNamespace(AudioObjectGetPropertyData=audio.access, AudioObjectSetPropertyData=audio.access)
    monkeypatch.setattr(ctypes, "CDLL", lambda path: api)
    return audio


def test_mac_switch_after_volume_check(mac_audio: MacAudio) -> None:
    output = MacSound()
    assert output.level() == Level(42, True)
    output.set_percent(10, 42)
    assert output.level() == Level(10, True)
    mac_audio.active = 12
    output.set_muted(False)
    assert output.level() == Level(10, False)
    assert MacSound().level() == Level(100, True)


@pytest.mark.parametrize("failed", ["dOut", "vmvc", "mute"])
def test_failed_mac_read(mac_audio: MacAudio, failed: str) -> None:
    mac_audio.failed = failed
    with pytest.raises(NoSound):
        MacSound().level()


def test_mac_refuses_missing_device_and_rejected_writes(mac_audio: MacAudio) -> None:
    output = MacSound()
    mac_audio.active = 0
    with pytest.raises(NoSound):
        output.level()
    mac_audio.active, mac_audio.failed = 11, "mute"
    with pytest.raises(NoSound):
        output.set_muted(True)


@pytest.mark.parametrize("status", [-2147024882, -2147418113])
def test_windows_refuses_uninitialized_threads(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    audio = CoreAudio(monkeypatch, started=status)
    with pytest.raises(NoSound, match=f"0x{status & 0xFFFFFFFF:08x}"):
        WindowsSound().set_muted(False)
    assert audio.muted and not audio.events and not audio.freed


def test_windows_balances_an_existing_compatible_apartment(monkeypatch: pytest.MonkeyPatch) -> None:
    audio = CoreAudio(monkeypatch, started=1)
    assert WindowsSound().level() == Level(42, True) and audio.events == CLOSED
