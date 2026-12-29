"""GNOME's Do Not Disturb is its setting for notification banners, and is read back after a change."""

import subprocess
from types import SimpleNamespace

import pytest

from openskydive_bridge import do_not_disturb
from openskydive_bridge.do_not_disturb import for_platform

BANNERS = ["org.gnome.desktop.notifications", "show-banners"]
GNOME = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}


class Settings:
    """gsettings over one setting. ``ignores``: it accepts a change and does not make it; ``fails``: this word ends in an error."""

    def __init__(self, banners: str = "true", writable: str = "true", ignores: bool = False, fails: str = "") -> None:
        self.banners, self.calls, self.fails = banners, [], fails
        self._writable, self._ignores = writable, ignores

    def run(self, command: list[str], **options: object) -> SimpleNamespace:
        assert command[0] == "gsettings" and command[2:4] == BANNERS and options["timeout"] == 2
        if command[1] == self.fails:
            raise subprocess.CalledProcessError(1, command)
        match command[1]:
            case "writable":
                return SimpleNamespace(stdout=f"{self._writable}\n")
            case "get":
                return SimpleNamespace(stdout=f"{self.banners}\n")
        self.calls.append(command[4])
        self.banners = self.banners if self._ignores else command[4]
        return SimpleNamespace(stdout="")


@pytest.fixture
def gnome(monkeypatch):
    def with_(settings: Settings):
        monkeypatch.setattr(subprocess, "run", settings.run)
        monkeypatch.setattr(do_not_disturb.shutil, "which", lambda tool: tool if tool == "gsettings" else None)
        return for_platform("linux", GNOME)
    return with_


@pytest.mark.parametrize("key, before, after", (("dnd_on", "true", "false"), ("dnd_off", "false", "true"), ("dnd_on", "false", "false")))
def test_gnome_turns_the_banners_off_and_on(gnome, key, before, after):
    settings = Settings(before)
    change = gnome(settings)[key](key)
    assert not settings.calls and change(lambda: True) is True
    assert settings.calls == [after] and settings.banners == after


@pytest.mark.parametrize("trouble", ({"writable": "false"}, {"writable": ""}, {"fails": "writable"}))
def test_a_setting_that_is_locked_or_missing_is_for_the_model(gnome, trouble):
    assert gnome(Settings(**trouble))["dnd_on"]("dnd_on") is None


def test_it_asks_for_permission_before_the_change(gnome):
    settings = Settings()
    assert gnome(settings)["dnd_on"]("dnd_on")(lambda: False) is False and not settings.calls


@pytest.mark.parametrize("trouble", ({"ignores": True}, {"fails": "set"}, {"fails": "get"}))
def test_a_change_that_nothing_confirms_is_unsure(gnome, trouble):
    change = gnome(Settings(**trouble))["dnd_on"]("dnd_on")
    with pytest.raises(TimeoutError):
        change(lambda: True)


@pytest.mark.parametrize("system, env, tool", (("win32", {}, True), ("darwin", {}, True), ("linux", {}, True), ("linux", {"XDG_CURRENT_DESKTOP": "KDE"}, True),
                                               ("linux", {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, True), ("linux", GNOME, False)))
def test_no_other_desktop_has_a_documented_way(monkeypatch, system, env, tool):
    monkeypatch.setattr(do_not_disturb.shutil, "which", lambda name: name if tool else None)
    assert for_platform(system, env) == {}
