"""Lock, dark mode and screenshot: the sentences, the answers, and what each system is asked for."""

import ctypes
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageGrab
from tests.test_local_commands import FakeSound, computer, run

from openskydive_bridge import computer_system
from openskydive_bridge.commands.local import CannotDo, System
from openskydive_bridge.computer_sound import WindowsSound
from openskydive_bridge.instant import match_local
from openskydive_bridge.windows_shell import SCREENSHOTS, known_folder


class Desk:
    """A computer that can do all of it, and what was done to it."""

    def __init__(self) -> None:
        self.locked, self.dark, self.saved = False, None, []

    def lock(self) -> None:
        self.locked = True

    def set_dark(self, dark: bool) -> None:
        self.dark = dark

    def screenshot(self, name: str) -> Path:
        self.saved.append(name)
        return Path("/home/ada/Pictures/Screenshots") / name

    def computer(self, sound: FakeSound):
        system = System(lock=self.lock, set_dark=self.set_dark, dark_needs=None, screenshot=self.screenshot)
        return replace(computer(sound), system=system)


async def told(words: str, desk: Desk, **how) -> str:
    summary, asked = await run(words, FakeSound(), computer_=desk.computer, **how)
    assert asked == []
    return summary


@pytest.mark.asyncio
async def test_what_the_person_reads_and_what_was_done():
    desk = Desk()
    assert await told("lock the screen", desk) == "Locking the screen." and desk.locked
    assert await told("dark mode on", desk) == "Dark mode is on." and desk.dark is True
    assert await told("关闭深色模式", desk) == "深色模式已关闭。" and desk.dark is False
    assert await told("take a screenshot", desk) == "Saved Screenshot 2026-12-06 160400.png in Screenshots."
    assert desk.saved == ["Screenshot 2026-12-06 160400.png"]


@pytest.mark.asyncio
async def test_a_dry_run_changes_nothing():
    desk = Desk()
    for words in ("lock the screen", "dark mode off", "take a screenshot"):
        assert (await told(words, desk, mode="dry")).startswith("Dry run: ")
    assert (desk.locked, desk.dark, desk.saved) == (False, None, [])


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("lock the screen", "dark mode on", "dark mode off", "take a screenshot"))
async def test_what_a_system_cannot_do_is_for_the_agent(words):
    def bare(sound):
        return replace(computer(sound), system=System(lock=None, set_dark=None, dark_needs=None, screenshot=None))
    _, asked = await run(words, FakeSound(), computer_=bare)
    assert len(asked) == 1


@pytest.mark.parametrize("words, action", (
    ("lock my computer", "lock"), ("lock the screen please", "lock"), ("锁屏", "lock"), ("锁定屏幕", "lock"), ("把电脑锁上", "lock"),
    ("turn on dark mode", "dark"), ("switch to dark mode", "dark"), ("turn dark mode on", "dark"), ("dark mode", "dark"), ("打开深色模式", "dark"), ("切换到暗黑模式", "dark"),
    ("turn off dark mode", "light"), ("dark mode off", "light"), ("switch to light mode", "light"), ("切换到浅色模式", "light"),
    ("screenshot", "screenshot"), ("take a screenshot of the screen", "screenshot"), ("截图", "screenshot"), ("截个屏", "screenshot"), ("截一张图", "screenshot"),
    ("lock the door", None), ("unlock the screen", None), ("lock the screen in ten minutes", None), ("don't lock the screen", None), ("dark mode in Slack", None),
    ("take a screenshot and send it to Ann", None), ("take a screenshot of the Chrome window", None), ("how much battery is left?", None),
    ("sleep", None), ("shut down", None), ("restart the computer", None), ("log out", None), ("关机", None), ("睡眠", None), ("截图发给妈妈", None),
))
def test_what_each_sentence_asks_for(words, action):
    found = match_local(words, None)
    assert (found and found[0].action) == action


class Tool:
    """Stands in for the system's tools: answers by a word of the command, and keeps the commands."""

    def __init__(self, **answers: str) -> None:
        self.answers, self.asked = answers, []

    def __call__(self, *command: str) -> str:
        self.asked.append(command)
        return next((answer for word, answer in self.answers.items() if any(word in part.replace("-", "_") for part in command)), "")


GNOME = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_ID": "c2", "DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}


@pytest.fixture
def linux_tools(monkeypatch):
    monkeypatch.setattr(computer_system.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(computer_system, "LOCKS_WITHIN_S", 0.0)


def test_linux_locks_its_own_session_and_reads_it_back(monkeypatch, linux_tools):
    tool = Tool(LockedHint="yes")
    monkeypatch.setattr(computer_system, "asked", tool)
    computer_system.computer_system("linux", GNOME).lock()
    assert tool.asked[0] == ("loginctl", "lock-session", "c2")
    monkeypatch.setattr(computer_system, "asked", Tool(LockedHint="no"))
    with pytest.raises(CannotDo):
        computer_system.computer_system("linux", GNOME).lock()


def test_a_desktop_may_take_a_moment_to_lock(monkeypatch, linux_tools):
    answers = iter(("", "no", "no", "yes"))
    monkeypatch.setattr(computer_system, "LOCKS_WITHIN_S", 5.0)
    monkeypatch.setattr(computer_system, "asked", lambda *command: next(answers))
    computer_system.computer_system("linux", GNOME).lock()
    assert next(answers, None) is None


@pytest.mark.parametrize("dark, scheme", ((True, "prefer-dark"), (False, "default")))
def test_gnome_gets_the_colour_scheme(monkeypatch, linux_tools, dark, scheme):
    tool = Tool(get=f"'{scheme}'")
    monkeypatch.setattr(computer_system, "asked", tool)
    computer_system.computer_system("linux", GNOME).set_dark(dark)
    assert tool.asked[0] == ("gsettings", "set", "org.gnome.desktop.interface", "color-scheme", scheme)
    monkeypatch.setattr(computer_system, "asked", Tool(get="'other'"))
    with pytest.raises(CannotDo):
        computer_system.computer_system("linux", GNOME).set_dark(dark)


@pytest.mark.parametrize("env, lacks", (
    (GNOME, set()), (GNOME | {"XDG_CURRENT_DESKTOP": "KDE"}, {"set_dark"}), (GNOME | {"XDG_SESSION_TYPE": "wayland"}, {"screenshot"}),
    (GNOME | {"WAYLAND_DISPLAY": "wayland-0"}, {"screenshot"}), ({}, {"lock", "set_dark", "screenshot"}), (GNOME | {"XDG_SESSION_ID": "--all"}, {"lock"}),
))
def test_a_linux_desktop_offers_what_it_can_do(linux_tools, env, lacks):
    system = computer_system.computer_system("linux", env)
    assert {name for name in ("lock", "set_dark", "screenshot") if getattr(system, name) is None} == lacks


def test_linux_without_the_tools_offers_none_of_them(monkeypatch):
    monkeypatch.setattr(computer_system.shutil, "which", lambda name: None)
    system = computer_system.computer_system("linux", GNOME)
    assert system.lock is None and system.set_dark is None


def test_macos_leaves_the_lock_and_a_screenshot_to_the_agent():
    system = computer_system.computer_system("darwin", {})
    assert (system.lock, system.screenshot) == (None, None) and system.set_dark is not None


def test_windows_offers_all():
    system = computer_system.computer_system("win32", {})
    assert None not in (system.lock, system.set_dark, system.screenshot)


def test_a_picture_is_saved_in_a_new_file_only(monkeypatch, tmp_path):
    monkeypatch.setattr(computer_system, "_screen", lambda: Image.new("RGB", (4, 3)))
    name = f"Screenshot {datetime(2026, 12, 6):%Y}.png"
    folder = tmp_path / "Pictures" / "Screenshots"
    saved = computer_system.save_screen(folder, name)
    assert saved == folder / name and Image.open(saved).size == (4, 3)
    with pytest.raises(OSError):
        computer_system.save_screen(folder, name)
    assert computer_system.save_screen(folder, "second.png").exists()


def test_pictures_go_to_the_persons_own_folder(monkeypatch):
    monkeypatch.setattr(computer_system, "asked", lambda *command: "/home/ada/Bilder")
    assert computer_system.linux_screenshots() == Path("/home/ada/Bilder/Screenshots")

    def missing(*command: str) -> str:
        raise CannotDo("xdg-user-dir: FileNotFoundError")
    monkeypatch.setattr(computer_system, "asked", missing)
    assert computer_system.linux_screenshots() == Path.home() / "Pictures" / "Screenshots"


def test_the_picture_has_every_screen(monkeypatch):
    monkeypatch.setattr(ImageGrab, "grab", lambda all_screens: all_screens)
    assert computer_system._screen() is True


class Windows:
    """Stands in for the functions of Windows that the commands call."""

    def __init__(self, works: bool = True) -> None:
        self.works, self.told = works, []
        self.folder = ctypes.create_unicode_buffer("C:/Users/ada/Pictures/Screenshots")
        self.user32 = SimpleNamespace(LockWorkStation=lambda: int(works), SendMessageTimeoutW=lambda *words: self.told.append(words[3].value))
        self.shell32 = SimpleNamespace(SHGetKnownFolderPath=self._folder)
        self.ole32 = SimpleNamespace(CoTaskMemFree=lambda place: self.told.append("freed"))

    def _folder(self, which, make, user, found) -> int:
        found._obj.value = ctypes.addressof(self.folder)
        return 0 if self.works else -1


def test_windows_locks_and_knows_its_folder_for_screenshots(monkeypatch):
    windows = Windows()
    monkeypatch.setattr(ctypes, "windll", windows, raising=False)
    computer_system.computer_system("win32", {}).lock()
    assert known_folder(SCREENSHOTS) == Path("C:/Users/ada/Pictures/Screenshots") and windows.told == ["freed"]


def test_a_refusal_of_windows_is_no_success(monkeypatch):
    monkeypatch.setattr(ctypes, "windll", Windows(works=False), raising=False)
    system = computer_system.computer_system("win32", {})
    for refused in (system.lock, lambda: known_folder(SCREENSHOTS)):
        with pytest.raises(CannotDo):
            refused()


@pytest.mark.skipif(sys.platform == "win32", reason="there it would change this computer")
@pytest.mark.parametrize("dark, light", ((True, 0), (False, 1)))
def test_windows_sets_both_colours_and_tells_the_windows(monkeypatch, dark, light):
    class Key:
        def __enter__(self) -> "Key":
            return self

        def __exit__(self, *_: object) -> None:
            return

    values: dict[str, int] = {}
    registry = SimpleNamespace(HKEY_CURRENT_USER=1, KEY_READ=1, KEY_WRITE=2, REG_DWORD=4, CreateKeyEx=lambda *_, access: Key(),
                               SetValueEx=lambda key, name, reserved, kind, value: values.update({name: value, "reserved": reserved}))
    windows = Windows()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(ctypes, "windll", windows, raising=False)
    computer_system.computer_system("win32", {}).set_dark(dark)
    assert values == {"reserved": 0, "AppsUseLightTheme": light, "SystemUsesLightTheme": light} and windows.told == ["ImmersiveColorSet"]


@pytest.mark.parametrize("opened, level", ((0, 42), (-1, None)))
def test_windows_gives_the_volume_of_its_default_output(monkeypatch, opened, level):
    calls: list[int] = []

    def call(thing, place, types, *values) -> None:
        calls.append(place)
        if place == 9:  # GetMasterVolumeLevelScalar
            values[0]._obj.value = 0.42
    ole32 = SimpleNamespace(CoInitializeEx=lambda *_: 0, CoUninitialize=lambda: calls.append(0), CoCreateInstance=lambda *_: opened)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=ole32), raising=False)
    monkeypatch.setattr(WindowsSound, "_call", staticmethod(call))
    if level is None:
        with pytest.raises(CannotDo):
            WindowsSound().volume()
    else:
        assert WindowsSound().volume() == level
    assert calls[-1] == 0 and calls.count(2) == (3 if level else 0)  # every interface is let go
