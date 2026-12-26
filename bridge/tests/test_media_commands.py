"""Play, pause, next and previous: which sentences, what each system's player is told, and what is left as it was."""

import subprocess
from dataclasses import replace

import pytest
from tests.test_local_commands import FakeSound, computer, run

from openskydive_bridge import computer_media, voice_decide
from openskydive_bridge.commands.local import CannotDo
from openskydive_bridge.computer_media import LinuxMedia, WindowsMedia, computer_media as media_of
from openskydive_bridge.instant import match_local


class FakeMedia:
    def __init__(self, plays: bool = True) -> None:
        self.plays, self.asked = plays, []

    def ask(self, wish: str) -> bool:
        self.asked.append(wish)
        return self.plays


def wish_of(words: str) -> str | None:
    media = FakeMedia()
    if (found := match_local(words, None)) is None:
        return None
    command, heard, _ = found
    assert command.acts and command.offered(replace(computer(FakeSound()), media=media))
    assert command.do(heard, replace(computer(FakeSound()), media=media)) is not None
    return media.asked[0]


@pytest.mark.parametrize("words, wish", (
    ("play music", "play"), ("Resume the music, please", None), ("resume the music please", "play"), ("播放音乐", "play"), ("继续播放音乐", "play"),
    ("pause the music", "pause"), ("stop the music", "pause"), ("pause the video", "pause"), ("stop playing music", "pause"), ("暂停音乐", "pause"), ("停止播放", "pause"),
    ("next song", "next"), ("skip this song", "next"), ("play the next track", "next"), ("下一首", "next"), ("播放下一首歌", "next"), ("切歌", "next"),
    ("previous song", "previous"), ("go back to the previous track", "previous"), ("上一首", "previous"), ("回到上一首歌", "previous"),
))
def test_what_each_sentence_asks_the_player_for(words, wish):
    assert wish_of(words) == wish


@pytest.mark.parametrize("words", (
    "play", "pause", "stop", "continue", "resume", "go on", "wait", "next", "previous", "skip", "暂停", "停", "停一下", "继续", "播放", "继续执行", "继续播放", "下一个",
    "play Bohemian Rhapsody", "play music by Queen", "play some music on Spotify", "play a song", "don't pause the music", "pause the task", "pause the music and lock the screen",
))
def test_openskydives_own_words_and_a_song_by_name_are_no_media_command(words):
    assert match_local(words, None) is None


def test_the_words_that_hold_a_task_stay_what_they_are():
    for word in voice_decide.HOLD:
        assert voice_decide.hold(word) and match_local(word, None) is None


@pytest.mark.asyncio
async def test_a_computer_without_media_keys_gives_the_whole_request_to_the_agent():
    def bare(sound):
        return replace(computer(sound), media=None)
    for mode in ("act", "dry"):
        _, asked = await run("next song", FakeSound(), mode=mode, computer_=bare)
        assert len(asked) == 1 and "next song" in asked[0]


@pytest.mark.asyncio
async def test_with_nothing_that_plays_the_agent_gets_it_and_else_the_answer_says_what_happened():
    def silent(sound):
        return replace(computer(sound), media=FakeMedia(plays=False))

    def playing(sound):
        return replace(computer(sound), media=FakeMedia())
    assert len((await run("pause the music", FakeSound(), computer_=silent))[1]) == 1
    assert await run("pause the music", FakeSound(), computer_=playing) == ("The music is paused.", [])
    assert await run("下一首", FakeSound(), computer_=playing) == ("已切到下一首。", [])


class Players:
    """The session bus with some players on it, as dbus-send shows it."""

    def __init__(self, states: dict[str, str], stuck: bool = False, can_skip: bool = True) -> None:
        self.states, self.stuck, self.can_skip, self.told = states, stuck, can_skip, []

    def __call__(self, *command: str) -> str:
        assert command[:2] == ("dbus-send", "--session")
        name = next(word.removeprefix("--dest=") for word in command if word.startswith("--dest=")).removeprefix("org.mpris.MediaPlayer2.")
        match command[-1]:
            case "org.freedesktop.DBus.ListNames":
                names = "".join(f"      org.mpris.MediaPlayer2.{player}" for player in self.states)
                return f"array [\n      org.freedesktop.DBus      :1.7{names}   ]"
            case "string:PlaybackStatus":
                return f"variant       {self.states[name]}"
            case "string:CanGoNext" | "string:CanGoPrevious":
                return f"variant       boolean {str(self.can_skip).lower()}"
            case method:
                self.told.append((name, method.rpartition(".")[2]))
                if not self.stuck and method.endswith((".Play", ".Pause")):
                    self.states[name] = "Playing" if method.endswith(".Play") else "Paused"
                return ""


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(computer_media, "TAKES_WITHIN_S", 0.0)


@pytest.mark.parametrize("states, wish, told, done", (
    ({"a": "Paused", "b.instance12": "Playing"}, "pause", [("b.instance12", "Pause")], True),
    ({"a": "Stopped", "b": "Paused"}, "play", [("b", "Play")], True),
    ({"a": "Stopped"}, "play", [("a", "Play")], True),
    ({"a": "Paused", "b": "Playing"}, "next", [("b", "Next")], True),
    ({"a": "Paused"}, "previous", [("a", "Previous")], True),
    ({"a": "Paused"}, "pause", [], True), ({"a": "Paused", "b": "Playing"}, "play", [], True),
    ({}, "pause", [], False), ({}, "next", [], False),
))
def test_linux_tells_the_player_that_plays(monkeypatch, states, wish, told, done):
    players = Players(states)
    monkeypatch.setattr(computer_media, "asked", players)
    assert LinuxMedia().ask(wish) is done
    assert players.told == told


def test_linux_pauses_every_player_that_plays(monkeypatch):
    players = Players({"a": "Playing", "b": "Playing"})
    monkeypatch.setattr(computer_media, "asked", players)
    assert LinuxMedia().ask("pause") and set(players.states.values()) == {"Paused"}


def test_a_player_that_does_not_follow_is_not_called_paused_and_one_without_a_next_song_is_not_told(monkeypatch):
    monkeypatch.setattr(computer_media, "asked", Players({"a": "Playing"}, stuck=True))
    assert not LinuxMedia().ask("pause")
    players = Players({"a": "Playing"}, can_skip=False)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask("next") and players.told == []


def test_a_player_may_take_a_moment(monkeypatch):
    players, reads = Players({"a": "Playing"}, stuck=True), []

    def late(*command: str) -> str:
        reads.append(command[-1])
        if reads.count("string:PlaybackStatus") == 4:
            players.states["a"] = "Paused"
        return players(*command)
    monkeypatch.setattr(computer_media, "asked", late)
    monkeypatch.setattr(computer_media, "TAKES_WITHIN_S", 5.0)
    assert LinuxMedia().ask("pause")
    assert players.told == [("a", "Pause")]


@pytest.mark.parametrize("answer, done", (("yes", True), ("no", False), ("none", False), ("", False)))
def test_windows_asks_the_systems_media_controls(monkeypatch, answer, done):
    commands: list[tuple[str, ...]] = []
    monkeypatch.setattr(computer_media, "asked", lambda *command, **_: commands.append(command) or answer)
    assert WindowsMedia().ask("next") is done
    assert commands[0][0].endswith("powershell.exe") and "TrySkipNextAsync" in commands[0][-1]


def test_a_failing_tool_is_not_a_success(monkeypatch):
    def fails(*_: str, **__: float) -> str:
        raise CannotDo("dbus-send: CalledProcessError") from subprocess.CalledProcessError(1, "dbus-send")
    monkeypatch.setattr(computer_media, "asked", fails)
    with pytest.raises(CannotDo):
        LinuxMedia().ask("next")


def test_which_systems_have_it(monkeypatch):
    monkeypatch.setattr(computer_media.shutil, "which", lambda name: "/usr/bin/" + name)
    assert media_of("darwin") is None
    assert isinstance(media_of("win32"), WindowsMedia) and isinstance(media_of("linux"), LinuxMedia)
    monkeypatch.setattr(computer_media.shutil, "which", lambda name: None)
    assert media_of("linux") is None
