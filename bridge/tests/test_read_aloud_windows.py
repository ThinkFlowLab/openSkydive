"""Reading the selected text aloud on Windows: what is selected where the keyboard is, by UI Automation or by the text box's messages."""

import ctypes
from ctypes import CFUNCTYPE, POINTER, c_int, c_long, c_void_p, cast

import pytest

from openskydive_bridge import computer_voice, edit_selection, page_focus
from openskydive_bridge.computer_voice import speech_for
from openskydive_bridge.instant import Target

NOTEPAD = Target("Notepad", 7, "Letter - Notepad", program="Notepad")


def test_the_voice_is_the_computers_own_and_the_text_is_not_in_its_command():
    voice = speech_for("win32").voice
    english, chinese = voice.command("hello garden"), voice.command("你好花园")
    assert english[0] == "powershell.exe" and "garden" not in " ".join(english) and "花园" not in " ".join(chinese)
    assert "zh-CN" in chinese[-1] and "zh-CN" not in english[-1] and (voice.one_line, voice.hush) == (False, ())


class Windows:
    """UI Automation with one control that has the keyboard and these ranges of selected text."""

    def __init__(self, *ranges: str | None, password: bool = False, says: bool = True, fails: int = 0) -> None:
        self.freed, self._texts, self._keep = 0, [None if text is None else ctypes.create_unicode_buffer(text) for text in ranges], []
        items = [self.thing(_12=(3, lambda _, most, out, text=text: self._out(out, text and most == c_void_p(-1).value and ctypes.addressof(text) or None))) for text in self._texts]
        found = self.thing(_3=(2, lambda _, out: self._number(out, len(items))), _4=(3, lambda _, index, out: self._out(out, items[index or 0])))
        pattern = self.thing(_5=(2, lambda _, out: self._out(out, found) or fails))
        control = self.thing(_35=(2, lambda _, out: self._number(out, password)), _14=(4, lambda _, kind, face, out: self._out(out, pattern if says else None)))
        self._root = self.thing(_8=(2, lambda _, out: self._out(out, control)))

    def thing(self, **places) -> int:
        functions = {2: CFUNCTYPE(c_long, c_void_p)(lambda _: 0)}
        for name, (count, function) in places.items():
            functions[int(name[1:])] = CFUNCTYPE(c_long, *[c_void_p] * count)(function)
        table = (c_void_p * 40)(*(cast(functions[place], c_void_p).value if place in functions else None for place in range(40)))
        start = c_void_p(ctypes.addressof(table))
        self._keep.append((functions, table, start))
        return ctypes.addressof(start)

    @staticmethod
    def _out(out: int, value: int | None) -> int:
        cast(out, POINTER(c_void_p))[0] = value
        return 0

    @staticmethod
    def _number(out: int, value: int) -> int:
        cast(out, POINTER(c_int))[0] = value
        return 0

    def CoCreateInstance(self, kind, outer, where, face, out) -> None:  # noqa: N802 - named as in ctypes
        cast(out, POINTER(c_void_p))[0] = self._root

    def CoInitializeEx(self, *_: object) -> None:  # noqa: N802
        pass

    CoUninitialize = CLSIDFromString = CoInitializeEx

    def SysFreeString(self, text: object) -> None:  # noqa: N802
        self.freed += 1


@pytest.mark.parametrize("windows, selected", (
    (Windows("Dear Ann"), "Dear Ann"), (Windows("one", "two"), "one\ntwo"), (Windows(""), ""), (Windows(None), ""), (Windows(), ""),
    (Windows("hunter2", password=True), None), (Windows("x", says=False), None), (Windows("x", fails=-1), None),
))
def test_windows_tells_what_is_selected_where_the_keyboard_is(windows, selected, monkeypatch):
    monkeypatch.setattr(ctypes, "OleDLL", lambda name: windows, raising=False)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: windows, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", CFUNCTYPE, raising=False)
    assert page_focus.selected_text() == selected
    assert selected is None or windows.freed == len(windows._texts)


@pytest.mark.asyncio
@pytest.mark.parametrize("by_message", (False, True))
@pytest.mark.parametrize("fronts, selected", (((None, "9:8", "9:7"), "Dear Ann"), (("9:8",), None), (("9:17",), None)))
async def test_windows_waits_until_the_bar_gave_the_keyboard_back(fronts, selected, by_message, monkeypatch):
    left = list(fronts)

    def front() -> tuple[str, str] | None:
        window = left.pop(0) if len(left) > 1 else left[0]
        return window and ("Notepad", window)

    monkeypatch.setattr(computer_voice, "FRONT_WITHIN_S", 0.3)
    monkeypatch.setattr(computer_voice.foreground, "shortcut_window", front)
    monkeypatch.setattr(computer_voice, "selected_text", lambda: None if by_message else "Dear Ann")
    monkeypatch.setattr(computer_voice.foreground, "_user32", lambda: TextBox("Dear Ann", (0, 8)))
    if selected is None:
        with pytest.raises(TimeoutError):
            await speech_for("win32").selected(NOTEPAD)
    else:
        assert await speech_for("win32").selected(NOTEPAD) == selected


class TextBox:
    """Windows with the keyboard in this control. ``answers``: the messages it answers."""

    def __init__(self, text: str, selected: tuple[int, int], *, kind: str = "Edit", style: int = 0, answers: tuple[int, ...] = (0x0E, 0xB0, 0x0D), box: int = 5) -> None:
        self._text, self._selected, self._kind, self._style, self._answers, self._box = text, selected, kind, style, answers, box

    def GetGUIThreadInfo(self, thread, info) -> int:  # noqa: N802
        assert thread == 0 and info._obj.size == ctypes.sizeof(info._obj)
        info._obj.focus = self._box
        return int(self._box >= 0)

    def GetClassNameW(self, window, text, size) -> None:  # noqa: N802
        text.value = self._kind

    def GetWindowLongW(self, window, which) -> int:  # noqa: N802
        return self._style if which == -16 else 0

    def SendMessageTimeoutW(self, window, message, first, second, flags, wait, result) -> int:  # noqa: N802
        if message not in self._answers:
            return 0
        if message == 0x0E:
            result._obj.value = len(self._text.encode("utf-16-le")) // 2
        elif message == 0xB0:
            first._obj.value, second._obj.value = self._selected
        else:
            assert first.value == len(second) == len(self._text.encode("utf-16-le")) // 2 + 1
            second.value = self._text
        return 1


@pytest.mark.parametrize("windows, selected", (
    (TextBox("Dear Ann", (0, 4)), "Dear"), (TextBox("Dear Ann", (5, 8)), "Ann"), (TextBox("\U0001f600 Ann", (3, 6)), "Ann"), (TextBox("x", (1, 1)), ""),
    (TextBox("", (0, 0)), ""), (TextBox("hunter2", (0, 7), style=0x20), None), (TextBox("x", (0, 1), kind="Button"), None), (TextBox("x", (0, 1), box=0), None),
    (TextBox("x", (0, 1), box=-1), None), (TextBox("x", (0, 1), answers=(0xB0, 0x0D)), None), (TextBox("x", (0, 1), answers=(0x0E, 0x0D)), None),
    (TextBox("x", (0, 1), answers=(0x0E, 0xB0)), None),
))
def test_a_classic_text_box_tells_its_selection_by_messages(windows, selected):
    assert edit_selection.selected_in_edit(windows) == selected
