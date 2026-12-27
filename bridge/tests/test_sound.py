"""The sound of the computer: which words change it, how, and when the request is for the model."""

import asyncio
import ctypes
import subprocess
import threading
from types import SimpleNamespace

import pytest

from openskydive_bridge import commands, computer_sound, local_agent
from openskydive_bridge.commands.sound import Level, NoSound, number, stayed
from openskydive_bridge.computer_sound import LinuxSound, MacSound, WindowsSound
from openskydive_bridge.instant import answer, match, sound_change
from openskydive_bridge.local_agent import SoundAgent
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests.test_instant import _wait_for
from tests.test_local_answers import Told, _on_a_mac, clock  # noqa: F401 - the fixture is used here too


class FakeSound:
    """An output; ``refuses`` names what fails: reading it, setting it, or nothing said of a change that did not happen."""

    def __init__(self, percent: int = 50, muted: bool = False, refuses: str = "") -> None:
        self.now, self.set, self._refuses = Level(percent, muted), [], refuses

    def level(self) -> Level:
        if self._refuses == "reading":
            raise NoSound("no output")
        return self.now

    def _take(self, what: str, wanted: Level) -> None:
        self.set.append(what)
        if self._refuses == "setting":
            raise NoSound("it broke")
        self.now = self.now if self._refuses == "silently" else wanted

    def set_percent(self, wanted: int, now: int) -> None:
        self._take(f"{now} to {wanted}", Level(wanted, self.now.muted))

    def set_muted(self, muted: bool) -> None:
        self._take("muted", Level(self.now.percent, muted))


@pytest.mark.parametrize("words, start, end", (
    ("louder", (50, False), (60, False)), ("turn the volume up", (50, False), (60, False)), ("Volume up.", (50, False), (60, False)),
    ("turn it up a bit", (50, False), (60, False)), ("make it louder", (50, True), (60, False)), ("大声点", (50, False), (60, False)),
    ("调大音量", (95, False), (100, False)), ("louder", (120, False), (120, False)),
    ("quieter please", (50, False), (40, False)), ("turn it down", (5, False), (0, False)), ("make it a bit quieter", (50, True), (40, True)),
    ("小声一点", (50, False), (40, False)), ("声音小一点", (50, False), (40, False)), ("turn down the volume", (50, False), (40, False)),
    ("volume to thirty", (50, True), (30, False)), ("set the volume to 35%", (50, False), (35, False)), ("volume 100", (50, False), (100, False)),
    ("volume to half", (20, False), (50, False)), ("volume twenty-five percent", (50, False), (25, False)), ("volume 0", (50, False), (0, False)),
    ("音量调到百分之20", (50, False), (20, False)), ("把声音调到最大", (50, False), (100, False)),
    ("调低音量", (50, False), (40, False)), ("调高音量", (50, False), (60, False)), ("把声音调大", (50, False), (60, False)),
    ("把音量调小一点", (50, False), (40, False)), ("音量调到三十", (50, False), (30, False)), ("turn the volume up to 30", (50, False), (30, False)),
    ("turn down the volume to 20", (50, False), (20, False)), ("set volume 40", (50, False), (40, False)), ("volume 35%", (50, False), (35, False)),
    ("mute", (50, False), (50, True)), ("turn off the sound", (50, False), (50, True)), ("mute the computer", (50, True), (50, True)),
    ("静音", (50, False), (50, True)), ("关掉声音", (50, False), (50, True)),
    ("unmute", (50, True), (50, False)), ("turn the sound back on", (50, True), (50, False)), ("取消静音", (50, True), (50, False)),
))
def test_what_each_sentence_does(words, start, end):
    change, heard, _ = sound_change(words, None)
    assert change.wants(heard, Level(*start)) == Level(*end)


@pytest.mark.parametrize("words", (
    "volume to 300", "volume 101", "volume to banana", "volume thirty zero", "声音3", "volume up to", "音量调到三百", "volume twenty ten", "volume 5²", "up", "down", "a bit up", "make it up",
    "mute me", "mute the microphone", "don't mute", "louder music on Spotify", "turn it off", "volume", "音量", "别静音", "louder and pause",
))
def test_what_is_for_the_model(words):
    asked = sound_change(words, None)
    assert asked is None or asked[0].wants(asked[1], Level(50, False)) is None


@pytest.mark.parametrize("words, value", (("thirty", 30), ("ninety nine", 99), ("nineteen", 19), ("a hundred", 100), ("zero", 0), ("100", 100), ("101", None)))
def test_numbers(words, value):
    assert number(words) == value


def test_no_sentence_is_of_two_kinds():
    for words in ("louder", "volume 30", "mute", "静音"):
        assert match(words) is None and answer(words, None, clock, after_the_model=False) is None
    assert all(sound_change(words, None) is None for words in ("scroll down", "tab 3", "what time is it?", "12 * 7"))
    assert len({*commands.ALL, *commands.QUESTIONS, *commands.CHANGES}) == len(commands.ALL) + len(commands.QUESTIONS) + len(commands.CHANGES)


@pytest.mark.parametrize("before, wanted, now, not_taken", (
    ((50, False), (80, False), (50, False), True), ((50, False), (80, False), (52, False), True), ((50, False), (80, False), (78, False), False),
    ((50, False), (80, False), (20, False), False),  # somebody else set it meanwhile, or the output goes no further
    ((50, False), (52, False), (50, False), False), ((50, False), (53, False), (51, False), False), ((50, False), (54, False), (51, False), True),
    ((50, True), (50, False), (50, True), True), ((50, True), (50, False), (50, False), False), ((50, True), (50, True), (50, True), False),
    ((50, True), (80, False), (80, True), True)))
def test_when_an_output_did_not_take_the_change(before, wanted, now, not_taken):
    assert stayed(Level(*before), Level(*wanted), Level(*now)) is not_taken


async def goes_on(title: str, code: str) -> None:
    assert (title, code) == ("Set the volume", "") or title in ("Turn the volume up", "Turn the volume down", "Mute the sound", "Turn the sound on")


def agent_for(words: str, sound: FakeSound) -> SoundAgent:
    change, heard, _ = sound_change(words, None)
    return SoundAgent(change, heard, sound, lambda: 0, mode="act", chinese=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, start, steps, now", (
    ("volume 80", (50, True), ["50 to 80", "muted"], (80, False)), ("volume to 50", (50, True), ["muted"], (50, False)),
    ("volume to 50", (50, False), [], (50, False)), ("mute", (120, False), ["muted"], (120, True))))
async def test_only_what_differs_is_set(words, start, steps, now):
    sound = FakeSound(*start)
    await agent_for(words, sound).run("", "", lambda kind, data: None, goes_on)
    assert (sound.set, sound.now) == (steps, Level(*now))


@pytest.mark.asyncio
async def test_after_a_pause_the_level_of_now_counts():
    """"Louder" at 50, a pause, and the person turns it to 20 meanwhile."""
    sound = FakeSound(50)

    async def pauses(title: str, code: str) -> None:
        if not sound.set:
            sound.now = Level(20, False)

    agent = agent_for("louder", sound)
    agent._epoch = lambda: sound.now.percent
    assert await agent.run("", "", lambda kind, data: None, pauses) == "The volume is at 30%."


@pytest.mark.asyncio
@pytest.mark.parametrize("words, mode, said", (
    ("louder", "act", False), ("quieter", "act", False), ("volume to 30", "act", False), ("mute", "act", False), ("unmute", "act", True),
    ("louder", "dry", True), ("mute", "guide", True)))
async def test_what_cloud_voice_says_of_it(words, mode, said):
    """A volume is heard, and after "mute" nothing is; what did not happen is said."""
    change, heard, _ = sound_change(words, None)
    agent = SoundAgent(change, heard, FakeSound(50, words == "unmute"), lambda: 0, mode=mode, chinese=False)
    answer = await agent.run("", "", lambda kind, data: None, goes_on)
    assert agent.aloud(answer, "") == (answer if said else "") and agent.aloud("", "It failed.") == "It failed."


@pytest.mark.asyncio
async def test_between_two_changes_the_task_may_be_held_back():
    sound, asked = FakeSound(50, True), []

    async def once(title: str, code: str) -> str | None:
        asked.append(title)
        return "Not run" if len(asked) == 2 else None

    assert await agent_for("volume 80", sound).run("", "", lambda kind, data: None, once) == "Not run" and sound.set == ["50 to 80"]


@pytest.mark.asyncio
async def test_a_stop_ends_the_change_where_it_is():
    sound, began, goes = FakeSound(50, True), threading.Event(), threading.Event()
    at_once = sound.set_percent

    def slow(wanted: int, now: int) -> None:
        began.set()
        goes.wait(2)
        at_once(wanted, now)

    sound.set_percent = slow
    told = Told(sound=sound)
    await told.session.handle(Command("start", {"task": "t", "text": "volume 80", "mode": "act"}))
    await asyncio.to_thread(began.wait, 2)
    await told.session.handle(Command("stop", {"task": "t"}))
    goes.set()
    await asyncio.sleep(0.05)
    await told.session.close()
    assert sound.set == ["50 to 80"] and sound.now.muted


@pytest.mark.asyncio
async def test_an_output_that_does_not_answer_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(local_agent, "ANSWERS_WITHIN_S", 0.05)
    sound, goes = FakeSound(), threading.Event()
    sound.set_percent = lambda wanted, now: goes.wait(2)
    told = await Told(sound=sound).says("volume 80")
    goes.set()
    assert told.said == ["This command may or may not have run: Set the volume."] and told.planner.queries == []


@pytest.mark.parametrize("words, value", (("三十", 30), ("二十五", 25), ("十", 10), ("十二", 12), ("九十九", 99), ("零", 0), ("五", 5), ("一百", 100)))
def test_chinese_numbers(words, value):
    assert number(words) == value
    assert sound_change(f"音量调到{words}", None)[0].action == "volume"


@pytest.mark.asyncio
@pytest.mark.parametrize("words, said, now", (
    ("volume 30", "The volume is at 30%.", (30, False)), ("音量调到30", "音量为 30%。", (30, False)),
    ("mute", "The computer's sound is muted. Your microphone setting is unchanged.", (50, True)), ("静音", "电脑已静音，麦克风没有变化。", (50, True)),
    ("unmute", "The computer's sound is on. Your microphone did not change.", (50, False)),
    ("取消静音", "电脑的声音已打开，麦克风没有变化。", (50, False))))
async def test_a_change_needs_no_window_no_model_and_no_question(words, said, now):
    sound = FakeSound()
    told = await Told(sound=sound).says(words)
    assert (told.said, told.planner.queries, told.desktop.calls, sound.now) == ([said], [], [], Level(*now))
    assert not {"confirm", "task_model"} & set(told.kinds)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, words, said", (
    ("dry", "mute", "Dry run: Mute the sound (nothing clicked or pressed)."), ("dry", "静音", "预览完成：静音（未执行）。"),
    ("guide", "louder", "Press the volume keys to turn the volume up."), ("guide", "静音", "按 静音键 可静音。"),
    ("guide", "大声点", "按 音量键 可调大音量。")))
async def test_dry_run_says_what_it_would_do_and_guide_what_you_can_do(mode, words, said):
    sound = FakeSound()
    told = await Told(mode=mode, sound=sound).says(words)
    assert (told.said, told.planner.queries, sound.set) == ([said], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("words, held", (
    ("volume 30", {"scope": OneApp("Notes")}), ("mute", {"confirm_all": True}), ("mute", {"instant": False}), ("volume 300", {}),
    ("mute", {"sound": FakeSound(refuses="reading")}), ("mute", {"sound": None})))
async def test_what_is_for_the_model_leaves_the_sound_alone(words, held):
    options = {"sound": FakeSound(), **held}
    told = await Told(**options).says(words)
    assert len(told.planner.queries) == 1 and words in told.planner.queries[0]
    assert options["sound"] is None or options["sound"].set == []


@pytest.mark.asyncio
@pytest.mark.parametrize("refuses", ("setting", "silently"))
async def test_a_change_that_did_not_happen_is_a_failure_and_not_tried_by_the_model(refuses):
    told = await Told(sound=FakeSound(refuses=refuses)).says("volume 80")
    assert told.said == ["openSkydive could not finish this command: Set the volume."] and told.planner.queries == [] and "failed" in told.kinds
    assert told.detail == "something may have changed; check the app"


@pytest.mark.asyncio
@pytest.mark.parametrize("before, words, asked", (
    ("write the summary", "turn it down", 2), ("write the summary", "louder", 1), ("write the summary", "volume 3", 2), ("write the summary", "volume to 3", 1), ("write the summary", "音量3", 1), ("volume 30", "turn it down", 0), ("volume 30", "copy that", 0)))
async def test_it_can_mean_what_the_model_just_did(before, words, asked):
    told = await Told(sound=FakeSound()).says(before, words)
    assert len(told.planner.queries) == asked


@pytest.mark.asyncio
async def test_nothing_is_set_when_the_task_may_not_go_on():
    async def refuses(title: str, code: str) -> str:
        return f"Not run: {title}"

    change, heard, _ = sound_change("静音", None)
    sound = FakeSound()
    agent = SoundAgent(change, heard, sound, lambda: 0, mode="act", chinese=True)
    assert await agent.run("静音", "c", lambda kind, data: None, refuses) == "Not run: Mute the sound" and sound.set == []
    await agent.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("setting, value", [("_private", True), ("_scope", OneApp("Notes")), ("_confirm_all", True)])
async def test_restrictions_chosen_while_the_sound_is_read_leave_it_alone(setting: str, value: object) -> None:
    sound = FakeSound()
    told = Told(sound=sound)

    def level() -> Level:
        setattr(told.session, setting, value)
        return Level(50, False)

    sound.level = level
    await told.says("mute")
    assert sound.set == []


@pytest.mark.parametrize("platform, kind", (("darwin", MacSound), ("win32", WindowsSound), ("linux", LinuxSound)))
def test_each_system_has_its_own_sound(platform, kind):
    assert type(computer_sound.computer_sound(platform)) is kind


class Tool:
    """The system's own tool: what it is asked, and its answers by a word of the question."""

    def __init__(self, monkeypatch, **answers: str) -> None:
        self.asked: list[tuple[str, ...]] = []
        self._answers = answers
        monkeypatch.setattr(computer_sound.subprocess, "run", self._run)

    def _run(self, command: tuple[str, ...], *, env: dict[str, str], check: bool, timeout: float, capture_output: bool, text: bool) -> SimpleNamespace:
        assert env["LC_ALL"] == "C" and "PATH" in env and check and timeout and capture_output and text
        self.asked.append(command)
        return SimpleNamespace(stdout=next((said for word, said in self._answers.items() if word in " ".join(command)), ""))


MAC = "output volume:42, input volume:75, alert volume:100, output muted:{}\n"
PACTL = "Volume: front-left: 27525 /  42% / -22.61 dB,   front-right: 19661 /  30% / -31.37 dB\n        balance 0.00\n"


@pytest.mark.parametrize("sound, answers, level", (
    (MacSound(), {"settings": MAC.format("true")}, Level(42, True)), (MacSound(), {"settings": MAC.format("false")}, Level(42, False)),
    (LinuxSound(), {"volume": PACTL, "mute": "Mute: yes\n"}, Level(42, True)), (LinuxSound(), {"volume": PACTL, "mute": "Mute: no\n"}, Level(42, False))))
def test_the_level_is_read_from_the_systems_own_tool(monkeypatch, sound, answers, level):
    Tool(monkeypatch, **answers)
    assert sound.level() == level


@pytest.mark.parametrize("sound, answers", (
    (MacSound(), {"settings": "output volume:missing value, input volume:75, alert volume:100, output muted:missing value"}),
    (MacSound(), {"settings": "output volume:42, output muted:missing value"}), (LinuxSound(), {})))
def test_an_output_without_a_sound_of_its_own_has_no_level(monkeypatch, sound, answers):
    Tool(monkeypatch, **answers)
    with pytest.raises(NoSound):
        sound.level()


@pytest.mark.parametrize("sound, asked", (
    (MacSound(), [("/usr/bin/osascript", "-e", "set volume output volume 30"), ("/usr/bin/osascript", "-e", "set volume output muted true"),
                  ("/usr/bin/osascript", "-e", "set volume output muted false")]),
    (LinuxSound(), [("pactl", "set-sink-volume", "@DEFAULT_SINK@", "-20%"), ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"),
                    ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "0")])))
def test_what_the_tool_is_told(monkeypatch, sound, asked):
    tool = Tool(monkeypatch)
    sound.set_percent(30, 50), sound.set_muted(True), sound.set_muted(False)
    assert tool.asked == asked


@pytest.mark.parametrize("error", (FileNotFoundError(), subprocess.TimeoutExpired("pactl", 1), subprocess.CalledProcessError(1, "pactl")))
def test_a_tool_that_is_missing_or_fails_is_no_sound(monkeypatch, error):
    def fails(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(computer_sound.subprocess, "run", fails)
    with pytest.raises(NoSound, match="pactl"):
        LinuxSound().level()


class CoreAudio:
    """Core Audio in memory, laid out as Windows does; no Windows was asked. ``fails``: the method that gives an error."""

    def __init__(self, monkeypatch, fails: str = "", started: int = 0) -> None:
        self.level, self.muted, self.events, self._fails, self._started, self._kept = 0.42, 1, [], fails, started, []
        p, pp = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        self._volume = self._thing("volume", {
            7: (self._set_level, ctypes.c_float, p), 9: (self._get_level, ctypes.POINTER(ctypes.c_float)),
            14: (self._set_mute, ctypes.c_int, p), 15: (self._get_mute, ctypes.POINTER(ctypes.c_int))})
        self._device = self._thing("device", {3: (self._activate, p, ctypes.c_uint, p, pp)})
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

@pytest.mark.asyncio
@pytest.mark.parametrize("level", [100, 65, 13, 12])
async def test_an_output_must_be_within_two_points_before_unmuting(level: int) -> None:
    sound = FakeSound(100, True)
    def drift(wanted: int, now: int) -> None:
        sound.now = Level(level, True)
    sound.set_percent = drift
    told = await Told(sound=sound).says("volume to 10")
    assert sound.now.muted == ("failed" in told.kinds) == (level > 12) and not told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("restriction", ["pause", "private_mode"])
@pytest.mark.parametrize("words", ["louder", "unmute"])
async def test_restrictions_during_the_final_read(restriction: str, words: str) -> None:
    sound, reading, release = FakeSound(50, True), asyncio.Event(), threading.Event()
    loop, calls = asyncio.get_running_loop(), []
    def slow() -> Level:
        calls.append(sound.now)
        if len(calls) == 2:
            loop.call_soon_threadsafe(reading.set)
            assert release.wait(2)
        return calls[-1]
    sound.level = slow
    told = Told(sound=sound)
    await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await asyncio.wait_for(reading.wait(), 2)
    command = Command(restriction, {"task": "t", "on": True})
    told.session.arrived(command)
    await told.session.handle(command)
    sound.now = Level(10, True)
    release.set()
    if restriction == "pause":
        await told.session.handle(Command("resume", {"task": "t"}))
    await _wait_for(told._events, "failed", "done")
    await told.session.close()
    assert sound.now == (Level(10, True) if restriction == "private_mode" else Level(20 if words == "louder" else 10, False))
