"""Moving the video in the browser in front: which player is told what, what is said, and what goes to the model."""

import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace

import pytest
from tests.test_commands import CHROME
from tests.test_local_answers import Told

from openskydive_bridge import computer_media, computer_video, video_agent
from openskydive_bridge.commands.media import MediaError
from openskydive_bridge.commands.video import Seek, moved
from openskydive_bridge.computer_video import LinuxVideo, Playing, WindowsVideo
from openskydive_bridge.instant import Target, video_request
from openskydive_bridge.local_agent import CommandPreview, LocalAccess
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.video_agent import VideoAgent

FRONT = Target("chrome", window=5, title="(2) Night trains - YouTube - Google Chrome", program="chrome", x11_pid=77)


def wish(words: str) -> Seek:
    found = video_request(words, None)
    assert found is not None
    return found


class Player:
    """``place``: where the video ends up; None when the window has none. ``error``: the player failed."""

    def __init__(self, place: float | None, error: bool = False, during: Callable[[], None] = lambda: None) -> None:
        self.place, self.error, self.during = place, error, during
        self.asked: list[tuple[str, int]] = []
        self.sent = 0

    def seek(self, target: Target, wish: Seek, allowed: Callable[[], bool]) -> float | None:
        assert target == CHROME
        self.asked.append((wish.way, wish.seconds))
        self.during()
        if self.place is None:
            return None
        if not allowed():
            return None
        self.sent += 1
        if self.error:
            raise MediaError("did not move")
        return self.place


async def say(player: Player, *words: str, **held: object) -> Told:
    told = Told(**held)
    told.session.use_video(player)
    return await told.says(*words)


@pytest.mark.asyncio
async def test_the_answer_is_the_place_that_the_player_reports() -> None:
    player = Player(150.4)
    told = await say(player, "skip 30 seconds", "跳到2分30秒")
    assert (told.said, player.asked) == (["The video is at 2:30.", "视频现在在 2:30。"], [("by", 30), ("to", 150)])
    assert not told.planner.queries and not told.desktop.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, words, said", (("dry", "go back 10 seconds", "Dry run: Skip the video back by 0:10 (nothing clicked or pressed)."), ("guide", "从头播放", "从头播放视频")))
async def test_a_preview_asks_no_player(mode: str, words: str, said: str) -> None:
    player = Player(1.0)
    told = await say(player, words, mode=mode)
    assert (told.said, player.asked, told.planner.queries) == ([said], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ({"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}))
async def test_a_restricted_task_asks_no_player(held: dict[str, object]) -> None:
    player = Player(1.0)
    assert (await say(player, "skip 30 seconds", **held)).planner.queries and not player.asked


@pytest.mark.asyncio
async def test_without_one_video_the_model_gets_the_words_once() -> None:
    told = await say(Player(None), "skip 30 seconds")
    query, = told.planner.queries
    assert "skip 30 seconds" in query and "failed" not in told.kinds


@pytest.mark.asyncio
async def test_a_reader_that_fails_before_anything_was_sent_leaves_it_to_the_model() -> None:
    def fails() -> None:
        raise MediaError("no answer")

    told = await say(Player(1.0, during=fails), "skip 30 seconds")
    assert len(told.planner.queries) == 1 and "failed" not in told.kinds


@pytest.mark.asyncio
async def test_a_move_that_was_not_seen_is_unsure_and_is_not_tried_by_the_model() -> None:
    player = Player(1.0, error=True)
    told = await say(player, "skip 30 seconds")
    assert player.sent == 1 and not told.planner.queries
    assert told.kinds[-1] == "failed" and "may or may not" in told.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("target", (None, replace(CHROME, app="TextEdit")))
async def test_only_a_browser_in_front_has_the_video(target: Target | None) -> None:
    player, told = Player(1.0), Told()
    told.session.use_video(player)
    told.session._instant_target = lambda: target
    await told.says("skip 30 seconds")
    assert told.planner.queries and not player.asked


@pytest.mark.asyncio
@pytest.mark.parametrize("slow", (1, 2))
async def test_a_window_that_is_read_too_slowly_gets_nothing(monkeypatch: pytest.MonkeyPatch, slow: int) -> None:
    monkeypatch.setattr(video_agent, "WINDOW_WITHIN_S", 0.05)
    player, told, reads = Player(1.0), Told(), []

    def window() -> Target:
        reads.append(None)
        if len(reads) == slow:
            time.sleep(0.3)
        return CHROME

    told.session.use_video(player)
    told.session._instant_target = window
    await told.says("skip 30 seconds")
    assert not player.sent and len(player.asked) == slow - 1 and len(told.planner.queries) == 2 - slow


@pytest.mark.asyncio
async def test_a_window_that_cannot_be_read_leaves_it_to_the_model() -> None:
    def fails() -> Target:
        raise OSError("no display")

    player, told = Player(1.0), Told()
    told.session.use_video(player)
    told.session._instant_target = fails
    await told.says("skip 30 seconds")
    assert told.planner.queries and not player.asked


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ("pause", "private"))
async def test_what_is_held_while_the_player_is_looked_for_is_not_sent(change: str) -> None:
    told = Told()

    def hold() -> None:
        if change == "pause":
            told.session._arbiter.epoch += 1
        else:
            told.session._scope = OneApp("Notes")

    player = Player(1.0, during=hold)
    told.session.use_video(player)
    await told.says("skip 30 seconds")
    assert player.asked and not player.sent and not told.planner.queries
    assert told.said == ["Not run: the task was interrupted before anything was sent."]


async def alone(place: float | None, epochs: list[int | None], start: int | None) -> tuple[VideoAgent, str, list[str]]:
    """The agent by itself. ``epochs``: what the desk's count of holds is at each look; the last one stays."""
    handed: list[str] = []

    async def hand_over(conversation_id: str, on_event: object, authorize: object) -> str:
        handed.append(conversation_id)
        return "The model did it."

    async def nothing(*_: str) -> None:
        return None

    access = LocalAccess(lambda: epochs.pop(0) if len(epochs) > 1 else epochs[0], hand_over, None, None)
    agent = VideoAgent(wish("skip 30 seconds"), Player(place), lambda: CHROME, EveryApp(), access, CommandPreview("act", nothing))
    if start is not None:
        agent.bind(start)
    return agent, await agent.run("", "c", lambda kind, data: None, nothing), handed


@pytest.mark.asyncio
@pytest.mark.parametrize("epochs, start", (([None], None), ([4], 3), ([3], None)))
async def test_a_hold_before_the_look_ends_it(epochs: list[int | None], start: int | None) -> None:
    _, said, handed = await alone(1.0, epochs, start)
    assert said == "Not run: the task was interrupted before anything was sent." and not handed


@pytest.mark.asyncio
async def test_only_what_the_model_answered_is_read_out() -> None:
    agent, said, handed = await alone(None, [3], 3)
    assert (said, handed, agent.aloud(said, "")) == ("The model did it.", ["c"], said)
    agent, said, handed = await alone(9.0, [3], 3)
    assert (said, handed, agent.aloud(said, "")) == ("The video is at 0:09.", [], "")


@pytest.mark.asyncio
async def test_a_move_that_was_made_is_told_after_a_hold() -> None:
    assert (await alone(9.0, [3, 3, 4], 3))[1] == "The video is at 0:09."


@pytest.mark.asyncio
@pytest.mark.parametrize("now, said", (
    (replace(CHROME, window=8), "Not run: the target window changed before anything was sent."), (replace(CHROME, title="Mail - Google Chrome"), None), (None, None),
))
async def test_another_window_in_front_before_the_move_ends_it(now: Target | None, said: str | None) -> None:
    told, windows = Told(), [CHROME, now]
    told.session._instant_target = lambda: windows.pop(0) if len(windows) > 1 else windows[0]
    player = Player(1.0)
    told.session.use_video(player)
    await told.says("skip 30 seconds")
    assert player.asked and not player.sent and not told.planner.queries
    assert told.said[0].startswith("Not run") and (said is None or told.said == [said])


@pytest.mark.asyncio
async def test_other_words_ask_no_player() -> None:
    player = Player(1.0)
    assert (await say(player, "skip the boring part")).planner.queries and not player.asked


def playing(**changes: object) -> Playing:
    return Playing(source="Chrome", title="Night trains", track="", status="Playing", seekable=True, position=10.0, end=300.0, rate=1.0, at=0.0).model_copy(update=changes)


@pytest.mark.parametrize("title, changes, found", (
    ("(2) Night  trains - YouTube - Google Chrome", {}, True), ("NIGHT TRAINS", {}, True), ("夜车_哔哩哔哩 - Google Chrome", {"title": "夜车"}, True),
    ("Night trainspotting - Google Chrome", {}, False), ("Overnight trains", {}, False), ("Other clip - YouTube - Google Chrome", {"title": "YouTube"}, False), ("3 Idiots - Player", {"title": "3 Idiots"}, True),
    ("Hello world - Stack Overflow - Google Chrome", {"title": "Hello"}, False), ("(22) WhatsApp - Google Chrome", {"title": "22"}, False), ("Self-help guide - Google Chrome", {"title": "Self"}, False),
    ("Hello, goodbye - YouTube", {"title": "Hello"}, False), ("Hello - YouTube", {"title": "Hello"}, True), ("▶ Hello | Site", {"title": "Hello"}, True), ("(99+) Hello · Site", {"title": "Hello"}, True), ("Hello", {"title": "Hello"}, True), ("Mail - Google Chrome", {}, False), (None, {}, False),
    ("Night trains", {"title": " "}, False), ("Night trains", {"status": "Paused"}, True), ("Night trains", {"status": "Stopped"}, False),
    ("Night trains", {"seekable": False}, False), ("Night trains", {"end": 0.0}, False), ("Night trains", {"end": 0.5}, True), ("Night trains", {"end": 86400.0}, True), ("Night trains", {"end": 86400.5}, False),
))
def test_the_window_title_and_the_player_say_whether_it_is_the_one_in_front(title: str | None, changes: dict[str, object], found: bool) -> None:
    one = playing(**changes)
    assert computer_video._in_front(replace(FRONT, title=title), [one]) == (one if found else None)


def test_two_that_the_title_fits_are_none() -> None:
    assert computer_video._in_front(FRONT, [playing(), playing(status="Paused")]) is None
    assert computer_video._in_front(FRONT, [playing(), playing(title="Other")]) == playing()


PROPERTIES = '''method return time=1798448312.320176 sender=:1.0 -> destination=:1.14 serial=72 reply_serial=2
   array [
      dict entry(
         string "CanSeek"
         variant             boolean true
      )
      dict entry(
         string "Metadata"
         variant             array [
               dict entry(
                  string "mpris:length"
                  variant                      int64 300008000
               )
               dict entry(
                  string "mpris:trackid"
                  variant                      object path "/org/chromium/Track1"
               )
               dict entry(
                  string "xesam:title"
                  variant                      string "TITLE"
               )
            ]
      )
      dict entry(
         string "PlaybackStatus"
         variant             string "Playing"
      )
      dict entry(
         string "Rate"
         variant             double 1
      )
      dict entry(
         string "Position"
         variant             int64 POSITION
      )
   ]'''


class Bus:
    """The session bus of a hosted Linux desktop with Chrome, as dbus-send showed it. ``pids``: the players and their processes."""

    def __init__(self, pids: dict[str, int], follows: bool = True) -> None:
        self.pids, self.follows = pids, follows
        self.position = 10_000_000
        self.told: list[tuple[str, ...]] = []

    def __call__(self, *command: str) -> str:
        assert command[:2] == ("dbus-send", "--session")
        name = next(word.removeprefix("--dest=") for word in command if word.startswith("--dest="))
        if command[-1].endswith(".ListNames"):
            return "array [\n      org.freedesktop.DBus" + "".join(f"      {player}" for player in self.pids) + "   ]"
        if command[-2].endswith(".GetConnectionUnixProcessID"):
            return f"method return time=1 sender=org.freedesktop.DBus\n   uint32 {self.pids[command[-1].removeprefix('string:')]}"
        if command[-2].endswith(".GetAll"):
            title = "Night trains" if name.endswith("chromium.instance1") else 'Say "hi" twice'
            return PROPERTIES.replace("TITLE", title).replace("POSITION", str(self.position))
        self.told.append((name, *command[-3:]))
        if self.follows:
            self.position = int(command[-1].removeprefix("int64:"))
        return ""


CHROMIUM = "org.mpris.MediaPlayer2.chromium.instance1"


def on(monkeypatch: pytest.MonkeyPatch, bus: Bus) -> Bus:
    monkeypatch.setattr(computer_media, "asked", bus)
    monkeypatch.setattr(computer_video, "asked", bus)
    monkeypatch.setattr(computer_media, "TAKES_WITHIN_S", 0.0)
    return bus


@pytest.mark.parametrize("words, place", (("skip 30 seconds", 40), ("go back 20 seconds", 0), ("go to 2:30", 150), ("start over", 0)))
def test_linux_moves_the_player_of_that_browser(monkeypatch: pytest.MonkeyPatch, words: str, place: int) -> None:
    bus = on(monkeypatch, Bus({CHROMIUM: 77, "org.mpris.MediaPlayer2.vlc": 5}))
    assert LinuxVideo().seek(FRONT, wish(words), lambda: True) == place
    assert bus.told == [(CHROMIUM, "org.mpris.MediaPlayer2.Player.SetPosition", "objpath:/org/chromium/Track1", f"int64:{place * 1_000_000}")]


def test_a_title_with_quotes_is_read_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, Bus({"org.mpris.MediaPlayer2.brave": 77}))
    assert LinuxVideo().seek(replace(FRONT, title='Say "hi" twice - Brave'), wish("start over"), lambda: True) == 0


@pytest.mark.parametrize("pids, words, permit", (
    ({CHROMIUM: 78}, "start over", True), ({}, "start over", True), ({CHROMIUM: 77}, "go to 9:00", True), ({CHROMIUM: 77}, "start over", False),
    ({CHROMIUM: 77} | {f"org.mpris.MediaPlayer2.p{number}": 5 for number in range(4)}, "start over", True),
))
def test_linux_sends_nothing_without_that_video_that_second_or_permission(monkeypatch: pytest.MonkeyPatch, pids: dict[str, int], words: str, permit: bool) -> None:
    bus = on(monkeypatch, Bus(pids))
    assert LinuxVideo().seek(FRONT, wish(words), lambda: permit) is None
    assert not bus.told


def test_a_player_that_does_not_say_where_it_is_is_not_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = Bus({CHROMIUM: 77})
    on(monkeypatch, bus)
    monkeypatch.setattr(computer_video, "asked", lambda *command: bus(*command).replace('string "Position"', 'string "Elsewhere"'))
    assert LinuxVideo().seek(FRONT, wish("start over"), lambda: True) is None and not bus.told


@pytest.mark.parametrize("words", ("skip 2 seconds", "skip 3 seconds", "skip 5 seconds"))
def test_linux_does_not_take_an_ignored_short_skip_for_a_move(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    on(monkeypatch, Bus({CHROMIUM: 77}, follows=False))
    with pytest.raises(MediaError):
        LinuxVideo().seek(FRONT, wish(words), lambda: True)


def test_a_linux_player_plays_at_its_own_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = Bus({CHROMIUM: 77})
    monkeypatch.setattr(computer_video, "asked", lambda *command: bus(*command).replace("double 1", "double 1.75"))
    assert LinuxVideo()._playing(CHROMIUM).rate == 1.75
    monkeypatch.setattr(computer_video, "asked", lambda *command: bus(*command).replace('string "Rate"', 'string "Speed"'))
    assert LinuxVideo()._playing(CHROMIUM).rate == 1


def test_four_linux_players_are_few_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, Bus({CHROMIUM: 77} | {f"org.mpris.MediaPlayer2.p{number}": 5 for number in range(3)}))
    assert LinuxVideo().seek(FRONT, wish("start over"), lambda: True) == 0


def test_linux_does_not_say_done_when_the_video_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = on(monkeypatch, Bus({CHROMIUM: 77}, follows=False))
    with pytest.raises(MediaError):
        LinuxVideo().seek(FRONT, wish("go to 2:30"), lambda: True)
    assert len(bus.told) == 1


# A stand-in for PowerShell: it tells the media, takes the number and the ticks, and tells the media again.
WINDOWS = """
import base64, json, sys
media, follows, log = json.loads(sys.argv[1]), sys.argv[2] == "True", sys.argv[3]
def tell(): print(base64.b64encode(json.dumps(media).encode()).decode(), flush=True)
tell()
order = sys.stdin.readline().split()
if order:
    open(log, "w").write(" ".join(order))
    tell()
    if follows: media[int(order[0])]["position"] = int(order[1]) / 1e7 + 0.2
    tell()
"""


def windows(tmp_path, media: list[Playing], follows: bool) -> WindowsVideo:
    said = "[" + ",".join(one.model_dump_json() for one in media) + "]"
    return WindowsVideo([sys.executable, "-c", WINDOWS, said, str(follows), str(tmp_path / "order")])


@pytest.mark.parametrize("source, program", (("Chrome", "chrome"), ("MSEdge", "msedge"), ("Chrome.UserData.2", "chrome"), ("brave.exe", "brave")))
def test_windows_moves_the_media_of_that_browser(tmp_path, source: str, program: str) -> None:
    other = playing(source="Spotify.exe", position=0.0)
    player = windows(tmp_path, [other, playing(source=source, title="夜车")], True)
    assert player.seek(replace(FRONT, title="夜车 - Browser", program=program), wish("skip 30 seconds"), lambda: True) == pytest.approx(40.2)
    assert (tmp_path / "order").read_text() == "1 400000000"


@pytest.mark.parametrize("media, words, permit", (
    ([], "start over", True), ([playing(source="MSEdge")], "start over", True), ([playing(end=0.0)], "start over", True), ([playing()], "go to 9:00", True),
    ([playing()], "start over", False),
))
def test_windows_sends_nothing_without_that_video_that_second_or_permission(tmp_path, media: list[Playing], words: str, permit: bool) -> None:
    assert windows(tmp_path, media, True).seek(FRONT, wish(words), lambda: permit) is None
    assert not (tmp_path / "order").exists()


@pytest.mark.parametrize("words", ("skip 2 seconds", "skip 3 seconds", "go to 2:30"))
def test_windows_does_not_say_done_when_the_video_stays(tmp_path, words: str) -> None:
    with pytest.raises(MediaError, match="did not move"):
        windows(tmp_path, [playing()], False).seek(FRONT, wish(words), lambda: True)


@pytest.mark.parametrize("command", ([sys.executable, "-c", ""], ["/no/such/program"], [sys.executable, "-c", "print('W3si')"], [sys.executable, "-c", "print('W3t9XQ==')"]))
def test_a_windows_reader_that_says_nothing_is_an_error(command: list[str]) -> None:
    with pytest.raises(MediaError):
        WindowsVideo(command).seek(FRONT, wish("start over"), lambda: pytest.fail("asked for permission"))


def test_a_windows_reader_that_hangs_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_video, "ENDS_WITHIN_S", 0.2)
    with pytest.raises(MediaError):
        WindowsVideo([sys.executable, "-c", "import time; time.sleep(30)"]).seek(FRONT, wish("start over"), lambda: True)


@pytest.mark.parametrize("status, rate, skip, passed, ignored", (
    ("Paused", 1.0, 2, 1.0, True), ("Paused", 1.0, 3, 1.0, True), ("Paused", 1.0, 5, 1.0, True),
    ("Playing", 1.0, 2, 2.0, True), ("Playing", 1.0, 3, 2.0, True), ("Playing", 1.0, 5, 3.0, True), ("Playing", 2.0, 5, 2.0, True), ("Playing", 2.0, 3, 1.5, True),
    ("Paused", 1.0, 2, 1.0, False), ("Playing", 1.0, 2, 2.0, False), ("Playing", 1.0, 3, 2.0, False), ("Playing", 2.0, 5, 2.0, False), ("Playing", 1.0, -10, 1.0, False), ("Playing", 1.0, -10, 1.0, True),
))
def test_playback_alone_is_no_move(status: str, rate: float, skip: int, passed: float, ignored: bool) -> None:
    before = playing(position=50.0, status=status, rate=rate, at=100.0)
    played = passed * rate if status == "Playing" else 0.0
    now = before.model_copy(update={"position": 50.0 + played + (0 if ignored else skip), "at": 100.0 + passed})
    assert now.is_at(50.0 + skip, before) is not ignored


@pytest.mark.parametrize("changes, there", (
    ({}, True), ({"position": 42.0}, True), ({"position": 42.1}, False), ({"position": 38.0}, True), ({"position": 37.9}, False),
    ({"title": "Next"}, False), ({"track": "2"}, False), ({"source": "x"}, False), ({"seekable": False}, False), ({"end": 0.0}, False),
))
def test_only_the_same_video_near_the_place_is_there(changes: dict[str, object], there: bool) -> None:
    before = playing(position=5.0, status="Paused")
    assert before.model_copy(update={"position": 40.0} | changes).is_at(40.0, before) is there


@pytest.mark.parametrize("skip, stalled, after, ignored", (
    (-2, 1.0, "Playing", True), (-2, 1.5, "Paused", True), (-2, 2.0, "Playing", True), (-3, 1.4, "Paused", True), (2, 1.0, "Playing", True), (2, 1.0, "Paused", True),
    (-2, 0.8, "Playing", False), (-2, 0.8, "Paused", False), (-10, 1.5, "Paused", False), (2, 1.0, "Paused", False), (30, 2.0, "Playing", False),
))
def test_a_video_that_stands_still_for_a_moment_did_not_move(skip: int, stalled: float, after: str, ignored: bool) -> None:
    before = playing(position=50.0, at=100.0)
    now = before.model_copy(update={"position": 50.0 + (0 if ignored else skip), "at": 100.0 + stalled, "status": after})
    assert now.is_at(50.0 + skip, before) is not ignored


def test_a_video_that_was_started_meanwhile_can_have_played_on() -> None:
    before = playing(position=50.0, at=100.0, status="Paused")
    assert not before.model_copy(update={"position": 52.0, "at": 102.0, "status": "Playing"}).is_at(52.0, before)
    assert before.model_copy(update={"position": 81.5, "at": 102.0, "status": "Playing"}).is_at(80.0, before)


@pytest.mark.parametrize("before, now, place, played, there", (
    (50, 51, 52, 0, False), (50, 51.25, 52, 0, False), (50, 51.5, 52, 0, True), (50, 54, 54, 4, False), (50, 54.5, 54, 4, False), (50, 54.75, 54, 4, True), (50, 58, 54, 4, True),
    (50, 60, 58, 0, True), (50, 60.25, 58, 0, False), (50, 49.5, 48, 1, False), (50, 49.25, 48, 1, False), (50, 49, 48, 1, True), (50, 38, 40, 1, True), (50, 37.75, 40, 1, False), (50, 43, 40, 1, True), (50, 43.25, 40, 1, False),
    (0.25, 0.25, 0, 0, True), (0.5, 0.5, 0, 0, False),
))
def test_a_move_is_clearly_nearer_to_the_place_than_playing_on_or_standing_still(before: float, now: float, place: float, played: float, there: bool) -> None:
    assert moved(before, now, place, played, 2.0) is there


def test_a_video_that_is_at_the_time_already_is_there() -> None:
    before = playing(position=150.0, status="Paused")
    assert before.is_at(150.25, before)


@pytest.mark.parametrize("old, there", ((0.0, True), (0.4, True), (0.5, False), (0.6, False)))
def test_a_video_that_is_at_the_start_is_at_the_start(old: float, there: bool) -> None:
    before = playing(position=old, status="Paused")
    assert before.is_at(0.0, before) is there


def test_which_systems_have_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer_video.shutil, "which", lambda name: "/usr/bin/" + name)
    assert computer_video.computer_video("darwin") is None
    windows_player = computer_video.computer_video("win32")
    assert isinstance(windows_player, WindowsVideo) and windows_player._command[-1].rstrip().endswith("Say-Media }")
    assert isinstance(computer_video.computer_video("linux"), LinuxVideo)
    monkeypatch.setattr(computer_video.shutil, "which", lambda name: None)
    assert computer_video.computer_video("linux") is None
