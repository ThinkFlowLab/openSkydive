"""Play, pause, next and previous: which sentences, what each system's player is told, and what is left as it was."""

import subprocess
import sys
from collections.abc import Callable

import pytest
from tests.test_local_answers import Told

from openskydive_bridge import computer_media, voice_decide
from openskydive_bridge.commands.media import MediaError, Wish
from openskydive_bridge.computer_media import LinuxMedia, WindowsMedia, computer_media as media_of
from openskydive_bridge.instant import media_request
from openskydive_bridge.scope import OneApp


def wish_of(words: str) -> str | None:
    command = media_request(words, None)
    return command.wish if command else None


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
    assert media_request(words, None) is None


def test_the_words_that_hold_a_task_stay_what_they_are():
    for word in voice_decide.HOLD:
        assert voice_decide.hold(word) and media_request(word, None) is None


class Player:
    def __init__(self, success: bool) -> None:
        self.success = success
        self.requests: list[Wish] = []

    def ask(self, wish: Wish, allowed: Callable[[], bool]) -> bool:
        assert allowed()
        self.requests.append(wish)
        return self.success


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "guide", "dry"])
async def test_requests_only_reach_the_player_in_act_mode(mode: str) -> None:
    player = Player(True)
    told = Told(mode=mode)
    told.session.use_media(player)
    await told.says("pause the music", "下一首")
    assert not told.planner.queries and not told.desktop.calls
    assert player.requests == (["pause", "next"] if mode == "act" else [])
    if mode == "act":
        assert told.said == ["The music is paused.", "已请求播放下一首。"]


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_a_restricted_task_cannot_send_a_media_command(held: dict[str, object]) -> None:
    player = Player(True)
    told = Told(**held)
    told.session.use_media(player)
    await told.says("next song")
    assert not player.requests and told.planner.queries


@pytest.mark.asyncio
async def test_a_failed_skip_is_never_replayed_by_the_planner() -> None:
    player = Player(False)
    told = Told()
    told.session.use_media(player)
    await told.says("next song")
    assert player.requests == ["next"] and not told.planner.queries and "failed" in told.kinds


@pytest.mark.asyncio
async def test_without_media_controls_the_agent_gets_the_request() -> None:
    assert (await Told().says("next song")).planner.queries


class Players:
    """The session bus with some players on it, as dbus-send shows it."""

    def __init__(self, states: dict[str, str], stuck: bool, can_skip: bool) -> None:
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
    players = Players(states, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert LinuxMedia().ask(wish, lambda: True) is done
    assert players.told == told


@pytest.mark.parametrize("wish", ["next", "previous", "pause"])
def test_linux_refuses_to_guess_between_active_players(monkeypatch, wish: Wish) -> None:
    players = Players({"a": "Playing", "b": "Playing"}, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask(wish, lambda: True)
    assert players.told == []


def test_a_player_that_does_not_follow_is_not_called_paused_and_one_without_a_next_song_is_not_told(monkeypatch):
    monkeypatch.setattr(computer_media, "asked", Players({"a": "Playing"}, True, True))
    assert not LinuxMedia().ask("pause", lambda: True)
    players = Players({"a": "Playing"}, False, False)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask("next", lambda: True) and players.told == []


def test_a_player_may_take_a_moment(monkeypatch):
    players, reads = Players({"a": "Playing"}, True, True), []

    def late(*command: str) -> str:
        reads.append(command[-1])
        if reads.count("string:PlaybackStatus") == 4:
            players.states["a"] = "Paused"
        return players(*command)
    monkeypatch.setattr(computer_media, "asked", late)
    monkeypatch.setattr(computer_media, "TAKES_WITHIN_S", 5.0)
    assert LinuxMedia().ask("pause", lambda: True)
    assert players.told == [("a", "Pause")]


@pytest.mark.parametrize("answer, done", (("yes", True), ("no", False), ("none", False), ("", False)))
def test_windows_asks_the_systems_media_controls(monkeypatch, answer, done):
    commands: list[tuple[str, ...]] = []
    monkeypatch.setattr(computer_media, "windows_reply", lambda command, check: commands.append(tuple(command)) or answer == "yes")
    assert WindowsMedia().ask("next", lambda: True) is done
    assert commands[0][0].endswith("powershell.exe") and "TrySkipNextAsync" in commands[0][-1]


def test_a_failing_tool_is_not_a_success(monkeypatch):
    def fails(*_: str, **__: float) -> str:
        raise MediaError("dbus-send: CalledProcessError") from subprocess.CalledProcessError(1, "dbus-send")
    monkeypatch.setattr(computer_media, "asked", fails)
    with pytest.raises(MediaError):
        LinuxMedia().ask("next", lambda: True)


def test_which_systems_have_it(monkeypatch):
    monkeypatch.setattr(computer_media.shutil, "which", lambda name: "/usr/bin/" + name)
    assert media_of("darwin") is None
    assert isinstance(media_of("win32"), WindowsMedia) and isinstance(media_of("linux"), LinuxMedia)
    monkeypatch.setattr(computer_media.shutil, "which", lambda name: None)
    assert media_of("linux") is None


@pytest.mark.parametrize("wish", ["play", "pause", "previous", "next"])
def test_linux_checks_permission_after_observing_the_player(monkeypatch, wish: Wish) -> None:
    players = Players({"a": "Paused" if wish == "play" else "Playing"}, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask(wish, lambda: False)
    assert not players.told


def test_windows_refuses_before_launch_after_a_stop(monkeypatch) -> None:
    monkeypatch.setattr(computer_media, "windows_reply", lambda *args: pytest.fail("started media command"))
    assert not WindowsMedia().ask("play", lambda: False)


@pytest.mark.parametrize("states", [{"one": "unknown"}, {str(i): "Stopped" for i in range(5)}])
def test_linux_requires_a_bounded_list_of_known_states(monkeypatch, states: dict[str, str]) -> None:
    players = Players(states, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask("play", lambda: True)
    assert not players.told


@pytest.mark.parametrize("program,seconds", [("dbus-send", 2)])
def test_media_process_has_a_deadline_and_checks_the_exit_status(monkeypatch, program: str, seconds: int) -> None:
    def run(command: tuple[str, ...], **options: object) -> subprocess.CompletedProcess[str]:
        assert options == {"stdin": subprocess.DEVNULL, "capture_output": True, "encoding": "utf-8", "errors": "replace",
                           "timeout": seconds, "check": True, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        if command[1] == "fail":
            raise subprocess.TimeoutExpired(command, seconds)
        return subprocess.CompletedProcess(command, 0, stdout=" yes\n")

    monkeypatch.setattr(subprocess, "run", run)
    assert computer_media.asked(program, "probe") == "yes"
    with pytest.raises(MediaError, match=program + ": TimeoutExpired"):
        computer_media.asked(program, "fail")


def test_a_deadline_stops_the_player_status_query(monkeypatch) -> None:
    clock = iter([1.0, 1.0, 1.1])
    monkeypatch.setattr(computer_media.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(computer_media.time, "sleep", lambda delay: pytest.fail("waited after deadline"))
    assert not computer_media.settled(lambda: False)


def test_four_players_are_within_the_limit(monkeypatch) -> None:
    players = Players({"a": "Playing", "b": "Paused", "c": "Paused", "d": "Stopped"}, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert LinuxMedia().ask("pause", lambda: True)
    assert players.told == [("a", "Pause")]


@pytest.mark.asyncio
async def test_an_unrelated_command_goes_to_the_planner_with_media_enabled() -> None:
    player = Player(True)
    told = Told()
    told.session.use_media(player)
    await told.says("show me the contents of the window")
    assert told.planner.queries and not player.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["private", "pause"])
async def test_a_change_during_player_lookup_cancels_the_request(change: str) -> None:
    told = Told()

    class Restricted:
        def ask(self, wish: Wish, allowed: Callable[[], bool]) -> bool:
            assert allowed()
            if change == "pause":
                told.session._arbiter.epoch += 1
            else:
                told.session._scope = OneApp("Notes")
            return allowed()

    told.session.use_media(Restricted())
    await told.says("pause the music")
    assert "failed" in told.kinds and not told.planner.queries


def test_stopped_is_not_reported_as_paused(monkeypatch) -> None:
    players = Players({"a": "Stopped"}, False, True)
    monkeypatch.setattr(computer_media, "asked", players)
    assert not LinuxMedia().ask("pause", lambda: True)
    assert not players.told


def test_a_second_player_started_during_the_skip_check(monkeypatch) -> None:
    players = Players({"a": "Paused", "b": "Playing"}, False, True)

    def bus(*command: str) -> str:
        value = players(*command)
        if command[-1] == "string:CanGoNext":
            players.states["a"] = "Playing"
        return value

    monkeypatch.setattr(computer_media, "asked", bus)
    assert not LinuxMedia().ask("next", lambda: True)
    assert not players.told


@pytest.mark.parametrize("permit", [True, False])
def test_windows_waits_for_permission_after_player_lookup(tmp_path, permit: bool) -> None:
    ready = tmp_path / "ready"
    action = tmp_path / "action"
    script = """import sys
from pathlib import Path
Path(sys.argv[1]).touch()
print('ready', flush=True)
if sys.stdin.readline().strip() == 'send':
    Path(sys.argv[2]).touch()
    print('yes')
"""
    assert computer_media.windows_reply([sys.executable, "-c", script, str(ready), str(action)],
                                        lambda: permit or not ready.exists()) is permit
    assert ready.exists() and action.exists() is permit


@pytest.mark.parametrize("reply,code,confirmed", [("yes", 0, True), ("yes", 1, False), ("none", 0, False)])
def test_windows_requires_a_successful_exit_and_result(reply: str, code: int, confirmed: bool) -> None:
    script = f"print({reply!r}); raise SystemExit({code})"
    assert computer_media.windows_reply([sys.executable, "-c", script], lambda: True) is confirmed
