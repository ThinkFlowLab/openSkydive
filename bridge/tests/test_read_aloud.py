"""Reading the selected text aloud: whose words ask for it, what is said when nothing can be read, and what ends the sound."""

import asyncio
import ctypes
import json
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import openskydive_bridge.session as session_mod
from openskydive_bridge import computer_voice, real_desktop, x11_selection
from openskydive_bridge.computer_voice import on_the_element, speech_for
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import Target, wants_reading
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.read_aloud import LONGEST, Speech, Voice
from openskydive_bridge.scope import EveryApp, OneApp, Scope
from openskydive_bridge.session import Session
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

SECRETIVE = "Dear Ann, the garden is lovely."
LETTER = Target("TextEdit", 7, "Letter", visible_count=1)
# Stands in for the voice: it writes down what it was given and goes on for as long as told.
SPEAKER = "import sys, time, pathlib; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read()); time.sleep(float(sys.argv[2])); sys.exit(int(sys.argv[3]))"


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


class Room:
    """A session with a voice that only writes, and the text that is selected."""

    def __init__(self, folder: Path, selected: str | None, *, lasts: float = 0, ends_with: int = 0, one_line: bool = False,
                 scope: Scope = EveryApp(), confirm_all: bool = False) -> None:
        self.heard, self.events, self.planner, self.asked = folder / "heard", [], RecordingPlanner(), []

        async def selection(target: Target) -> str | None:
            self.asked.append(target)
            return selected

        def command(text: str) -> list[str]:
            return [sys.executable, "-c", SPEAKER, str(self.heard), str(lasts), str(ends_with)]

        self.session = Session(self.planner, lambda _: None, confirm=True, confirm_all=confirm_all, scope=scope, instant=True,
                               driving=Driving(FakeDesktop(), lambda _: None), instant_target=lambda: LETTER)
        self.session.use_speech(Speech(selection, Voice(command, (), one_line)))
        self.session._emit = self.session._to_the_app(_auto_ack_keys(self.session, self.events))

    async def says(self, words: str = "read this to me", mode: str = "act", kind: str = "start") -> None:
        await self.session.handle(Command(kind, {"task": "t", "text": words, "mode": mode}))

    async def ends(self) -> str:
        end: Event = await _wait_for(self.events, "done", "failed", "stopped")
        return end.fields.get("summary") or end.fields.get("reason") or end.type

    async def speaks(self) -> None:
        async with asyncio.timeout(10):
            while not self.heard.exists() or not self.heard.read_bytes():
                await asyncio.sleep(0.02)


@pytest.mark.parametrize("words, asks", (
    ("read this to me", True), ("Read it aloud.", True), ("please read the selected text out loud", True), ("read the selection", False),
    ("读给我听", True), ("请把这段话读给我听", True), ("朗读选中的文字", True), ("念给我听", True), ("朗读", True), ("把选中的内容读出来", True),
    ("read this", False), ("read this email to me and answer it", False), ("read my mail to me", False), ("don't read this to me", False),
    ("读给我听吗", False), ("读一下新闻", False), ("read this to me?", False), ("read this to Ann", False),
))
def test_only_the_whole_sentence_asks_for_it(words, asks):
    assert wants_reading(words) is asks


@pytest.mark.asyncio
@pytest.mark.parametrize("words, summary", (("read this to me", "Read the selected text aloud."), ("读给我听", "已朗读选中的文字。")))
async def test_the_voice_gets_the_selected_text_and_nobody_else_does(words, summary, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    room = Room(tmp_path, SECRETIVE)
    await room.says(words)
    assert await room.ends() == summary
    assert room.heard.read_text(encoding="utf-8") == SECRETIVE and room.asked == [LETTER] and room.planner.queries == []
    told = json.dumps([event.fields for event in room.events], ensure_ascii=False, default=str) + caplog.text
    assert "garden" not in told
    await room.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ("stop", "pause", "close"))
async def test_the_sound_ends_at_once(end, tmp_path):
    room = Room(tmp_path, SECRETIVE, lasts=30)
    began = asyncio.get_running_loop().time()
    await room.says()
    await room.speaks()
    if end == "close":
        await room.session.close()
    else:
        command = Command(end, {"task": "t"})
        room.session.arrived(command)
        await room.session.handle(command)
        assert await room.ends() in ("stopped", "Stopped reading.")
        await room.session.close()
    assert asyncio.get_running_loop().time() - began < 10


@pytest.mark.asyncio
async def test_what_ends_the_sound_elsewhere_runs_too(tmp_path):
    room, hushed = Room(tmp_path, SECRETIVE, lasts=30), tmp_path / "hushed"
    voice = room.session._speech.voice
    hush = (sys.executable, "-c", f"open({str(hushed)!r}, 'w').write('x')")
    room.session.use_speech(Speech(room.session._speech.selected, Voice(voice.command, hush, False)))
    await room.says()
    await room.speaks()
    await room.session.handle(Command("stop", {"task": "t"}))
    assert hushed.exists()
    await room.session.close()


@pytest.mark.asyncio
async def test_the_reading_ends_also_when_the_speech_service_does_not_answer(tmp_path):
    room = Room(tmp_path, SECRETIVE, lasts=30)
    room.session.use_speech(Speech(room.session._speech.selected, Voice(room.session._speech.voice.command, ("no-such-program",), False)))
    await room.says()
    await room.speaks()
    await room.session.handle(Command("stop", {"task": "t"}))
    assert await room.ends() == "stopped"
    await room.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("selected, summary", (("", "No selected text found. Select the text to read first."), (" \n", "No selected text found. Select the text to read first.")))
async def test_with_nothing_selected_it_says_so(selected, summary, tmp_path):
    room = Room(tmp_path, selected)
    await room.says()
    assert await room.ends() == summary and not room.heard.exists() and room.planner.queries == []
    await room.session.close()


@pytest.mark.asyncio
async def test_a_selection_that_cannot_be_read_is_for_the_model_and_hands_count_again(tmp_path):
    room = Room(tmp_path, None)
    await room.says()
    assert await room.ends() == "Planner handled it." and len(room.planner.queries) == 1 and "read this to me" in room.planner.queries[0]
    room.session._task_hands_off = SimpleNamespace()
    assert room.session._hands_pause()
    room.session._mode = "dry"
    assert not room.session._hands_pause()
    room.session._mode, room.session._task_hands_off = "act", None
    assert not room.session._hands_pause()
    await room.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", (OSError("no automation"), ValueError("not JSON"), TimeoutError()))
async def test_a_selection_that_fails_is_for_the_model_too(error, tmp_path):
    async def fails(target: Target) -> str | None:
        raise error

    room = Room(tmp_path, None)
    room.session.use_speech(Speech(fails, room.session._speech.voice))
    await room.says()
    assert await room.ends() == "Planner handled it."
    await room.session.close()


@pytest.mark.asyncio
async def test_scrolling_along_does_not_pause_it(tmp_path):
    room = Room(tmp_path, SECRETIVE, lasts=30)
    await room.says()
    await room.speaks()
    room.session._task_hands_off = SimpleNamespace()
    assert not room.session._hands_pause()
    room.session._task_hands_off = None
    assert not room.session._hands_pause()
    await room.session.close()


@pytest.mark.asyncio
async def test_while_voice_listens_nothing_is_read(tmp_path):
    room = Room(tmp_path, SECRETIVE)
    room.session.live = SimpleNamespace(on=True)
    agent_said = []

    async def begin(task, request, agent, **_):
        agent_said.append(await agent.run(request, "", lambda kind, data: None, None))

    room.session._begin = begin
    await room.says()
    assert agent_said == ["Voice is listening and would hear the computer read. Turn voice off, then ask again."] and room.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ({"scope": OneApp("TextEdit")}, {"confirm_all": True}))
async def test_with_one_app_shared_or_every_step_asked_about_the_model_gets_it(held, tmp_path):
    room = Room(tmp_path, SECRETIVE, **held)
    await room.says()
    assert await room.ends() == "Planner handled it." and room.asked == []
    await room.session.close()


@pytest.mark.asyncio
async def test_right_after_an_answer_this_can_mean_the_answer(tmp_path):
    room = Room(tmp_path, SECRETIVE)
    await room.says("write a poem")
    await room.ends()
    room.events.clear()
    await room.says(kind="follow_up")
    assert await room.ends() == "Planner handled it." and room.asked == []
    await room.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, summary", (("dry", "Dry run: Read the selected text aloud (nothing clicked or pressed)."), ("guide", "Read the selected text aloud")))
async def test_dry_run_and_guide_leave_the_selection_unread(mode, summary, tmp_path):
    room = Room(tmp_path, SECRETIVE)
    await room.says(mode=mode)
    assert await room.ends() == summary and room.asked == []
    await room.session.close()


@pytest.mark.asyncio
async def test_a_long_text_is_read_in_part_and_it_says_so(tmp_path):
    room = Room(tmp_path, "a" * (LONGEST + 1))
    await room.says()
    assert await room.ends() == "Read the first 20,000 characters of the selected text aloud." and len(room.heard.read_bytes()) == LONGEST
    await room.session.close()


@pytest.mark.asyncio
async def test_a_text_of_the_longest_length_is_read_whole(tmp_path):
    room = Room(tmp_path, "a" * LONGEST)
    await room.says()
    assert await room.ends() == "Read the selected text aloud."
    await room.session.close()


@pytest.mark.asyncio
async def test_a_pause_while_the_selection_is_read_leaves_it_unread(tmp_path):
    room = Room(tmp_path, None)

    async def paused_meanwhile(target: Target) -> str | None:
        await room.session.handle(Command("pause", {"task": "t"}))
        return SECRETIVE

    room.session.use_speech(Speech(paused_meanwhile, room.session._speech.voice))
    await room.says()
    assert await room.ends() == "Not run: the task was interrupted before anything was sent." and not room.heard.exists()
    await room.session.close()


@pytest.mark.asyncio
async def test_without_a_voice_the_model_gets_it(tmp_path):
    room = Room(tmp_path, SECRETIVE)
    room.session.use_speech(None)
    await room.says()
    assert await room.ends() == "Planner handled it." and room.asked == []
    await room.session.close()


@pytest.mark.asyncio
async def test_a_voice_that_reads_line_by_line_gets_one_line(tmp_path):
    room = Room(tmp_path, "one\ntwo\r\n three", one_line=True)
    await room.says()
    await room.ends()
    assert room.heard.read_text() == "one two three"
    await room.session.close()


@pytest.mark.asyncio
async def test_a_voice_that_fails_is_a_failure(tmp_path):
    room = Room(tmp_path, SECRETIVE, ends_with=1)
    await room.says()
    assert await room.ends() == "openSkydive could not finish this command: Read the selected text aloud."
    await room.session.close()


TREE = 'Window 0: "Letter", App: "TextEdit"; computer.app(\'instance:A:1\').read(window=0).\nTree: full\n0 standard window Letter\n\t'


@pytest.mark.parametrize("line, selected", (
    ("3 text area (text-input, reports focus) Value: Dear Ann, Selected text: Dear", "Dear"),
    ('3 text area (text-input, reports focus) Value: x, Selected text: "one, two\\n\\"three\\"", Actions: a', 'one, two\n"three"'),
    ('3 text area (text-input, reports focus) Value: x, Selected text: ""', ""),
    ("3 text area (text-input, reports focus) Value: x", None), ("3 text area (text-input, reports focus) Value: x\nSelection [3]: [4,4) UTF-16", ""),
    ("3 text area (text-input, reports focus) Value: x\nSelection [3]: [4,14) UTF-16", None),
    ("3 text area (text-input, reports focus) Value: x\nSelection [30]: [4,4) UTF-16", None), ("3 text area (text-input) Selected text: Dear", None),
    ("3 secure text field (text-input, reports focus) Selected text: abc", None),
))
def test_what_the_mac_driver_says_is_selected(line, selected):
    assert on_the_element(TREE + line) == selected


@pytest.mark.parametrize("platform, there, program", (("darwin", None, "/usr/bin/say"), ("linux", "/usr/bin/spd-say", "spd-say")))
def test_each_system_has_a_voice_and_the_text_is_not_in_its_command(platform, there, program, monkeypatch):
    monkeypatch.setattr(computer_voice.shutil, "which", lambda name: there)
    asked: list[tuple[str, ...]] = []
    monkeypatch.setattr(computer_voice, "asked", lambda *words: asked.append(words) or "Anna  de_DE  # Hallo\nTing Ting   zh_CN    # 你好\n")
    voice = speech_for(platform).voice
    assert (voice.one_line, bool(voice.hush)) == ((True, True) if platform == "linux" else (False, False))
    english, chinese = voice.command("hello garden"), voice.command("你好花园")
    assert english[0] == program and "garden" not in " ".join(english) and "花园" not in " ".join(chinese) and english != chinese
    assert platform != "darwin" or chinese[1:3] == ["-v", "Ting Ting"]
    assert platform != "linux" or asked[0] == ("spd-say", "--list-output-modules")  # the service runs before a stop can come


def test_without_a_speech_program_linux_leaves_it_to_the_model(monkeypatch):
    monkeypatch.setattr(computer_voice.shutil, "which", lambda name: None)
    assert speech_for("linux") is None and speech_for("win32") is None


class X11:
    """An X server with a selection. ``answers``: whether its owner gives the text."""

    def __init__(self, owner: int, text: bytes | None, *, answers: bool = True, left: int = 0, kind: int = 2) -> None:
        self._owner, self._text, self._answers, self._left, self._kind, self.closed = owner, text, answers, left, kind, False
        self._buffer = ctypes.create_string_buffer(text or b"")

    def XInternAtom(self, display, name, only) -> int:  # noqa: N802
        assert only == 0
        return {b"PRIMARY": 1, b"UTF8_STRING": 2, b"OPENSKYDIVE_SELECTED": 3}[name]

    def XGetSelectionOwner(self, display, primary) -> int:  # noqa: N802
        return self._owner

    def XPending(self, display) -> int:  # noqa: N802
        return self._answers

    def XConnectionNumber(self, display) -> int:  # noqa: N802
        return self._read

    def XNextEvent(self, display, event) -> None:  # noqa: N802
        event._obj.type, event._obj.answer.property = 31, 0 if self._text is None else 3

    def XGetWindowProperty(self, *given) -> int:  # noqa: N802
        assert given[:7] == (1, 77, 3, 0, 1 << 20, 1, 0)
        kind, _, count, left, data = (each._obj for each in given[-5:])
        kind.value, count.value, left.value, data.value = self._kind, len(self._text), self._left, ctypes.addressof(self._buffer)
        return 0

    def XCloseDisplay(self, display) -> None:  # noqa: N802
        self.closed = True

    def XDefaultRootWindow(self, *_) -> int:  # noqa: N802
        return 1

    def XCreateSimpleWindow(self, *given) -> int:  # noqa: N802
        assert given == (1, 1, 0, 0, 1, 1, 0, 0, 0)
        return 77

    def XConvertSelection(self, *given) -> None:  # noqa: N802
        assert given == (1, 1, 2, 3, 77, 0)

    XFlush = XFree = XDefaultRootWindow


WINDOW = (5 << 21) + 40


@pytest.mark.parametrize("server, selected", (
    (X11((5 << 21) + 9, "Dear Ann 花园".encode()), "Dear Ann 花园"), (X11(0, b"old"), ""), (X11((6 << 21) + 40, b"of another app"), ""),
    (X11((5 << 21) + 9, None), None), (X11((5 << 21) + 9, b"x", left=1), None), (X11((5 << 21) + 9, b"x", kind=9), None),
))
def test_x11_gives_only_the_selection_of_the_program_in_front(server, selected, monkeypatch):
    monkeypatch.setattr(x11_selection, "_library", lambda: server)
    monkeypatch.setattr(x11_selection.x11, "connect", lambda lib: 1)
    assert x11_selection.selected_in(WINDOW) == selected and server.closed


def test_x11_does_not_wait_for_ever(monkeypatch):
    server = X11((5 << 21) + 9, b"x", answers=False)
    monkeypatch.setattr(x11_selection, "_library", lambda: server)
    monkeypatch.setattr(x11_selection.select, "select", lambda *_: ([], [], []))
    monkeypatch.setattr(x11_selection.x11, "connect", lambda lib: 1)
    server._read = 0
    assert x11_selection.selected_in(WINDOW) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("reply, selected", (
    ({"content": [{"type": "text", "text": TREE + "3 text area (text-input, reports focus) Selected text: Dear"}], "isError": False}, "Dear"),
    ({"content": [{"type": "text", "text": "INSTANT_ABORT:missing"}], "isError": False}, None),
    ({"content": [{"type": "text", "text": TREE + "3 text area (text-input, reports focus) Selected text: Dear"}], "isError": True}, None),
))
async def test_on_a_mac_a_driver_without_a_log_reads_it_and_ends(reply, selected, monkeypatch):
    calls = []

    class Desktop:
        @asynccontextmanager
        async def turn(self):
            yield

        async def call(self, title, code):
            calls.append(code)
            return reply

        async def close(self):
            calls.append("closed")

    monkeypatch.setattr(computer_voice, "UnloggedDesktop", Desktop)
    assert await speech_for("darwin").selected(LETTER) == selected
    assert calls[1:] == ["closed"] and "read(view='tree'" in calls[0] and "press_key" not in calls[0]


@pytest.mark.skipif(sys.platform == "win32", reason="only a Mac reads the selection through a driver")
def test_that_driver_keeps_no_log(monkeypatch, tmp_path):
    connection = pytest.importorskip("computer_use_agent.connection")
    diagnostics = pytest.importorskip("computer_use_mcp.diagnostics")
    monkeypatch.setattr(connection, "McpConnection", lambda config: config)
    folder = real_desktop.UnloggedDesktop()._connected().env["COMPUTER_USE_LOG_DIR"]
    assert "COMPUTER_USE_LOG_DIR" not in real_desktop.ComputerUseDesktop()._connected().env
    kept, dropped = diagnostics.Journal(tmp_path), diagnostics.Journal(folder)
    for journal in (kept, dropped):
        journal.record({"kind": "result", "text": SECRETIVE})
    assert SECRETIVE in kept.path.read_text(encoding="utf-8") and not dropped.path.exists() and "logError" in dropped.metadata()
