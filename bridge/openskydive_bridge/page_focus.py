"""Whether Home and End scroll the web page now: a list, a slider or a text field that has the keyboard takes them."""

import asyncio
import ctypes
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int, c_int16, c_long, c_ubyte, c_uint16, c_uint32, c_void_p, cast
from dataclasses import dataclass
from typing import TypeVar

Answer = TypeVar("Answer")
FocusReader = Callable[[], int | None]  # the kind of the control that has the keyboard, by Windows' number for it

# Home and End scroll the page while one of these has the keyboard. Any other control is for the agent.
PAGE = 50030
SCROLLS = frozenset({
    PAGE,
    50000,  # button
    50002,  # check box
    50005,  # link
    50013,  # radio button
})
NUMBER = 50016
TEXT_FIELD = 50004
ELSEWHERE = 0  # a button that is not in a page, but the browser's own
WINDOW = 50033  # what a browser answers until it has built the page's tree, which it starts when it is first asked
LOOKS_FOR_S = 2.0
LOOKS_EVERY_S = 0.05


@dataclass(frozen=True)
class PageFocus:
    """What has the keyboard, as ``read`` tells it."""

    read: FocusReader

    async def keys_scroll(self) -> bool:
        return await self._kind() in SCROLLS

    async def on_a_number(self) -> bool:
        return await self._kind() in (NUMBER, None)

    async def _kind(self) -> int | None:
        """None when it cannot be told in time."""
        try:
            async with asyncio.timeout(LOOKS_FOR_S):
                while (kind := await asyncio.to_thread(self.read)) in (None, WINDOW):
                    await asyncio.sleep(LOOKS_EVERY_S)
        except OSError:  # a TimeoutError is one
            return None
        return kind


def desktop_focus() -> PageFocus | None:
    return PageFocus(_focused_kind) if sys.platform == "win32" else None


class _Guid(ctypes.Structure):
    _fields_ = [("a", c_uint32), ("b", c_uint16), ("c", c_uint16), ("d", c_ubyte * 8)]


class _Answer(ctypes.Structure):
    _fields_ = [("kind", c_uint16), ("unused", c_uint16 * 3), ("truth", c_int16), ("rest", c_ubyte * 14)]


_AUTOMATION = "{ff48dba4-60ef-4201-aa87-54103eef594e}"  # CUIAutomation
_AUTOMATION_FACE = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"  # IUIAutomation
# Places in the interfaces' tables: of every object, the automation, a walker in the tree, and an element.
_RELEASE, _FOCUSED_ELEMENT, _WALKER, _PARENT, _CONTROL_TYPE = 2, 8, 14, 3, 21
_VALUE_IF_KNOWN = 11  # of an element: a property, and no made-up answer where it has none
_IS_READ_ONLY, _TRUTH = 30046, 11
_PATTERN_AS, _IS_PASSWORD, _SELECTION, _COUNT, _ITEM, _TEXT = 14, 35, 5, 3, 4, 12  # of an element, its text pattern, a list of ranges, a range
_TEXT_PATTERN, _TEXT_PATTERN_FACE = 10014, "{32eba289-3583-42c9-9c59-3b6d9a1e9b6a}"
_DEEPEST = 100  # levels of a page that are looked through


def _call(thing: c_void_p, place: int, *given: object) -> int:
    table = cast(thing, POINTER(POINTER(c_void_p))).contents
    method = ctypes.WINFUNCTYPE(c_long, c_void_p, *(c_void_p for _ in given))(table[place])
    return method(thing, *given)


def _guid(text: str) -> _Guid:
    guid = _Guid()
    ctypes.OleDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), byref(guid))
    return guid


def _focused_kind() -> int | None:
    return _asked(_kind_in_the_page)


def selected_text() -> str | None:
    """What is selected where the keyboard is, "" when nothing is. None: it is a password, or the control does not say."""
    return _asked(_selected_in_focus)


def _asked(question: Callable[[c_void_p], Answer]) -> Answer:
    """Asks UI Automation. Raises an OSError when Windows does not offer it."""
    ole, automation = ctypes.OleDLL("ole32"), c_void_p()
    ole.CoInitializeEx(None, 0)
    try:
        ole.CoCreateInstance(byref(_guid(_AUTOMATION)), None, 1, byref(_guid(_AUTOMATION_FACE)), byref(automation))
        with _given_back(automation):
            return question(automation)
    finally:
        ole.CoUninitialize()


@contextmanager
def _given_back(thing: c_void_p) -> Iterator[None]:
    try:
        yield
    finally:
        if thing:
            _call(thing, _RELEASE)


def _kind_in_the_page(automation: c_void_p) -> int | None:
    """The kind of the focused control, or ``ELSEWHERE`` for a button of the browser's own."""
    element, walker = c_void_p(), c_void_p()
    if _call(automation, _FOCUSED_ELEMENT, byref(element)):
        return None
    with _given_back(element):
        kind = _kind_of(element)
        if kind == PAGE:
            return TEXT_FIELD if _is_written_in(element) else PAGE
        if kind not in SCROLLS:
            return kind
        if _call(automation, _WALKER, byref(walker)):
            return None
        with _given_back(walker):
            return kind if _in_a_page(walker, element) else ELSEWHERE


def _selected_in_focus(automation: c_void_p) -> str | None:
    element, pattern, ranges = c_void_p(), c_void_p(), c_void_p()
    if _call(automation, _FOCUSED_ELEMENT, byref(element)):
        return None
    with _given_back(element):
        secret = c_int()
        if not element or _call(element, _IS_PASSWORD, byref(secret)) or secret.value:
            return None
        if _call(element, _PATTERN_AS, c_void_p(_TEXT_PATTERN), byref(_guid(_TEXT_PATTERN_FACE)), byref(pattern)) or not pattern:
            return None
        with _given_back(pattern):
            if _call(pattern, _SELECTION, byref(ranges)) or not ranges:
                return None
            with _given_back(ranges):
                return _joined(ranges)


def _joined(ranges: c_void_p) -> str:
    count, texts = c_int(), []
    _call(ranges, _COUNT, byref(count))
    for index in range(count.value):
        one, text = c_void_p(), c_void_p()
        _call(ranges, _ITEM, c_void_p(index), byref(one))
        with _given_back(one):
            _call(one, _TEXT, c_void_p(-1), byref(text))
            texts.append(ctypes.wstring_at(text) if text else "")
            ctypes.WinDLL("oleaut32").SysFreeString(text)
    return "\n".join(texts)


def _kind_of(element: c_void_p) -> int | None:
    kind = c_int()
    return None if not element or _call(element, _CONTROL_TYPE, byref(kind)) else kind.value


def _is_written_in(page: c_void_p) -> bool:
    """Firefox calls an editor that fills its page a page too."""
    answer = _Answer()
    failed = _call(page, _VALUE_IF_KNOWN, _IS_READ_ONLY, 1, byref(answer))
    editor = not failed and answer.kind == _TRUTH and not answer.truth
    ctypes.OleDLL("oleaut32").VariantClear(byref(answer))
    return editor


def _in_a_page(walker: c_void_p, element: c_void_p) -> bool:
    above, kind = [element], None
    try:
        while kind != PAGE and len(above) < _DEEPEST:
            parent = c_void_p()
            if _call(walker, _PARENT, above[-1], byref(parent)) or not parent:
                return False
            above.append(parent)
            kind = _kind_of(parent)
        return kind == PAGE
    finally:
        for each in above[1:]:
            _call(each, _RELEASE)
