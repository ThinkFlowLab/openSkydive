"""How the bridge asks Windows what has the keyboard, with a made-up UI Automation behind real tables of functions."""

import ctypes
from ctypes import CFUNCTYPE, POINTER, c_int, c_int16, c_long, c_void_p, cast

import pytest

from openskydive_bridge import page_focus

FAILED = -2147467259


class Thing:
    """A COM object: a pointer to a table in which the given places have functions."""

    def __init__(self, **places: object) -> None:
        self._functions = {int(name[1:]): function for name, function in places.items()}
        self._table = (c_void_p * 30)(*(cast(self._functions.get(place), c_void_p).value if place in self._functions else None for place in range(30)))
        self._start = c_void_p(ctypes.addressof(self._table))
        self.pointer = ctypes.addressof(self._start)


PAGE, BUTTON, LINK, SLIDER, GROUP, EDIT = 50030, 50000, 50005, 50015, 50026, 50004
TRUTH, OBJECT = 11, 13  # the kinds of an answer: a yes or no, and what Windows gives for a question that a control does not know


class Automation:
    """``kinds``: of the focused control and of what it lies in, from the inside out. ``fails``: the question that gets no answer.
    ``read_only``: what each says about being so, as (kind of the answer, answer)."""

    def __init__(self, *kinds: int, fails: str = "", read_only: tuple[int, int] = (TRUTH, -1)) -> None:
        self.calls: list[object] = []
        self._fails = fails
        asks, looks = CFUNCTYPE(c_long, c_void_p, c_void_p), CFUNCTYPE(c_long, c_void_p, c_void_p, c_void_p)
        released, tells = CFUNCTYPE(c_long, c_void_p), CFUNCTYPE(c_long, c_void_p, c_void_p, c_void_p, c_void_p)
        self.given: dict[int, int] = {}

        def giving(question: str, what):
            def answer(_: int, out: int) -> int:
                return self._gives(question, what(), out)
            return asks(answer)

        def thing(name: str, **places: object) -> Thing:
            return Thing(_2=released(lambda _: self.calls.append(f"{name} released") or 0), **places)

        def kind_of(number: int):
            def answer(_: int, out: int) -> int:
                cast(out, POINTER(c_int))[0] = number
                return FAILED if fails == "kind" else 0
            return asks(answer)

        def value_of(_: int, wanted: int, only_if_known: int, out: int) -> int:
            assert (wanted, only_if_known) == (30046, 1)
            cast(out, POINTER(c_int16))[0], cast(out, POINTER(c_int16))[4] = read_only
            return FAILED if fails == "value" else 0

        def parent_of(_: int, element: int, out: int) -> int:
            place = [each.pointer for each in self._elements].index(element) + 1
            return self._gives("parent", self._elements[place] if place < len(self._elements) else None, out)

        self._elements = [thing(f"element {n}", _21=kind_of(number), _11=tells(value_of)) for n, number in enumerate(kinds)]
        self._walker = thing("walker", _3=looks(parent_of))
        self._root = thing("automation", _8=giving("focus", lambda: self._elements[0] if kinds else None), _14=giving("walker", lambda: self._walker))

    def _gives(self, question: str, thing: Thing | None, out: int) -> int:
        cast(out, POINTER(c_void_p))[0] = None if thing is None or self._fails == question else thing.pointer
        return FAILED if self._fails == question else 0

    def OleDLL(self, name: str) -> "Automation":  # noqa: N802 - named as in ctypes
        assert name in ("ole32", "oleaut32")
        return self

    def VariantClear(self, answer: object) -> None:  # noqa: N802
        self.calls.append("answer cleared")

    def CoInitializeEx(self, reserved: None, model: int) -> None:  # noqa: N802
        self.calls.append(("started", model))

    def CoUninitialize(self) -> None:  # noqa: N802
        self.calls.append("ended")

    def CLSIDFromString(self, text: ctypes.c_wchar_p, guid: object) -> None:  # noqa: N802
        self.calls.append(text.value)

    def CoCreateInstance(self, kind: object, outer: None, where: int, face: object, out: object) -> None:  # noqa: N802
        self.calls.append(("made", where))
        cast(out, POINTER(c_void_p))[0] = self._root.pointer


@pytest.fixture
def asked(monkeypatch):
    def ask(automation: Automation) -> int | None:
        monkeypatch.setattr(ctypes, "OleDLL", automation.OleDLL, raising=False)
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", CFUNCTYPE, raising=False)
        monkeypatch.setattr(page_focus.sys, "platform", "win32")
        return page_focus.desktop_focus().read()
    return ask


def test_a_control_that_is_not_safe_is_named_and_everything_is_given_back(asked):
    windows = Automation(SLIDER, PAGE)
    assert asked(windows) == SLIDER
    assert windows.calls == [("started", 0), "{ff48dba4-60ef-4201-aa87-54103eef594e}", "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}", ("made", 1),
                             "element 0 released", "automation released", "ended"]


@pytest.mark.parametrize("kinds, kind", (
    ((PAGE,), PAGE), ((BUTTON, PAGE), BUTTON), ((LINK, GROUP, GROUP, PAGE), LINK), ((BUTTON, GROUP), page_focus.ELSEWHERE), ((BUTTON,), page_focus.ELSEWHERE),
))
def test_a_button_counts_only_inside_a_page(asked, kinds, kind):
    windows = Automation(*kinds)
    assert asked(windows) == kind
    assert sorted(call for call in windows.calls if str(call).endswith("released")) == sorted(
        [*(f"element {n} released" for n in range(len(kinds))), *["walker released"] * (kinds[0] != PAGE), "automation released"])


@pytest.mark.parametrize("read_only, fails, kind", (
    ((TRUTH, 0), "", EDIT), ((TRUTH, -1), "", PAGE), ((OBJECT, 0), "", PAGE), ((TRUTH, 0), "value", PAGE)))
def test_a_page_to_write_in_is_a_text_field(asked, read_only, fails, kind):
    """There Home and End move the caret. Firefox calls it a page all the same."""
    windows = Automation(PAGE, read_only=read_only, fails=fails)
    assert asked(windows) == kind and windows.calls.count("answer cleared") == 1


@pytest.mark.parametrize("levels, kind", ((98, BUTTON), (99, page_focus.ELSEWHERE)))
def test_a_page_without_an_end_is_not_looked_through_for_ever(asked, levels, kind):
    assert asked(Automation(BUTTON, *[GROUP] * levels, PAGE)) == kind


@pytest.mark.parametrize("windows, kind", (
    (Automation(), None), (Automation(BUTTON, PAGE, fails="focus"), None), (Automation(BUTTON, PAGE, fails="kind"), None),
    (Automation(BUTTON, PAGE, fails="walker"), None), (Automation(BUTTON, PAGE, fails="parent"), page_focus.ELSEWHERE),
), ids=("nothing", "focus", "kind", "walker", "parent"))
def test_what_windows_does_not_tell_is_never_safe(asked, windows, kind):
    assert asked(windows) == kind and windows.calls[-2:] == ["automation released", "ended"]


@pytest.mark.parametrize("platform", ("darwin", "linux"))
def test_only_windows_is_asked(monkeypatch, platform):
    monkeypatch.setattr(page_focus.sys, "platform", platform)
    assert page_focus.desktop_focus() is None
