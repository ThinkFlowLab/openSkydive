"""Send a History command only to the selected browser window."""

import json
from types import SimpleNamespace

import pytest

from openskydive_bridge import instant
from openskydive_bridge.instant import Target, build_step, match
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_commands import listed

TITLE = "Docs über Küche - Google Chrome"
ROW = f'Window 1: {json.dumps(TITLE, ensure_ascii=False)} (main, current, reports input, not expanded); window=1'
MENU = f"""{ROW}
Window 2: "Other" (outside read scope); window=2
Scope: application menu.
0 menu
  1 menu item Home, Shortcut: ⇧⌘H
  2 menu item Back, Shortcut: ⌘Ö
  3 menu item Forward, Shortcut: ⌘Ä
  4 menu item (disabled)
  8 menu item Back"""


@pytest.fixture(autouse=True)
def german(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instant, "_mac_layout", lambda: "com.apple.keylayout.German")


def performed(words: str, menu: str, private: bool, cached: bool) -> list[tuple[int | str, int]]:
    target = Target("Google Chrome", 7, TITLE, visible_count=1)
    scope = OneApp(target.app) if private else EveryApp()
    step = build_step(match(words), target=target, scope=scope, platform="darwin", cached_binding=(5, 1) if cached else None)
    sent = []

    def read(**args: object) -> SimpleNamespace:
        if args == {"view": "tree"}:
            return SimpleNamespace(text=ROW)
        assert args == {"view": "tree", "menu_path": ["History"], "window": 1, "full": True}
        return SimpleNamespace(text=menu)

    def element(ref: int, *, window: int) -> SimpleNamespace:
        def perform_action(action: str) -> None:
            assert action == "AXPress"
            sent.append((ref, window))
        return SimpleNamespace(perform_action=perform_action)

    app = SimpleNamespace(element=element, read=read, press_key=lambda key, **options: sent.append((key, options["window"])))
    computer = SimpleNamespace(app={target.app: app, 5: app}.__getitem__, list_windows=lambda app_name: listed(TITLE))
    assert step is not None
    exec(step.code, {"computer": computer})
    return sent


@pytest.mark.parametrize("words,ref", [("go back", 2), ("前进", 3)])
@pytest.mark.parametrize("private,cached", [(False, False), (False, True), (True, False)])
def test_menu_uses_the_observed_shortcut(words: str, ref: int, private: bool, cached: bool) -> None:
    assert performed(words, MENU, private, cached) == [(ref, 1)]


@pytest.mark.parametrize("menu", [
    MENU.replace("Back,", "(disabled) Back,"),
    MENU.replace("Back,", "(disabled) Back,").replace("8 menu item Back", "8 menu item Back, Shortcut: ⌘K"),
    MENU.replace("(outside read scope)", "(current, reports input)"),
    MENU.replace("reports input, ", ""),
    MENU.replace("Window 1:", "Window 4:"),
    MENU.replace("Docs", "Other"),
    MENU.replace("Scope: application menu.", "Tree: full"),
    MENU.replace("2 menu item Back,", "2 menu item Go Back,"),
    MENU.replace("8 menu item Back", "8 menu item Back, Shortcut: ⌘Ö"),
])
def test_untrusted_or_changed_menu_never_gets_input(menu: str) -> None:
    assert not performed("go back", menu, False, False)

@pytest.mark.parametrize("layout", ["US", "ABC", "British"])
def test_other_layouts_keep_the_shortcut(monkeypatch: pytest.MonkeyPatch, layout: str) -> None:
    monkeypatch.setattr(instant, "_mac_layout", lambda: "com.apple.keylayout." + layout)
    assert performed("go back", "", False, False) == [("cmd+[", 1)]
    assert performed("前进", "", True, False) == [("cmd+]", 1)]

def test_the_menu_reference_can_change() -> None:
    assert performed("go back", MENU.replace("2 menu item Back", "52 menu item Back"), False, False) == [(52, 1)]

def test_a_standard_keyboard_keeps_the_cached_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instant, "_mac_layout", lambda: "com.apple.keylayout.US")
    target = Target("Google Chrome", 7, TITLE, visible_count=1)
    step = build_step(match("go back"), target=target, scope=EveryApp(), platform="darwin", cached_binding=(3, 5))
    assert step is not None and step.bound_app == 3


@pytest.mark.parametrize("private", [False, True])
def test_conflicting_focus_is_refused(private: bool) -> None:
    assert not performed("go back", "Reported input window: 2\n" + MENU, private, False)


def test_driver_menu_may_add_the_application_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(globals(), "TITLE", "Docs über Küche")
    assert performed("go back", MENU, False, False) == [(2, 1)]
    assert performed("go back", MENU, True, False) == [(2, 1)]


@pytest.mark.parametrize("words,item", [("go back", "Back"), ("前进", "Forward")])
def test_guide_uses_the_same_menu_as_the_command(words: str, item: str) -> None:
    target = Target("Google Chrome", 7, TITLE, visible_count=1)
    step = build_step(match(words), target=target, scope=EveryApp(), platform="darwin")
    assert "History" in str(step.guide_summary) and item in str(step.guide_summary)
    assert str(step.sent_summary) in ("Menu command sent.", "已发送菜单命令。")


def test_safari_keeps_its_own_shortcut() -> None:
    target = Target("Safari", 7, "Docs", visible_count=1)
    step = build_step(match("go back"), target=target, scope=EveryApp(), platform="darwin")
    assert step is not None and "Cmd+[" in str(step.guide_summary)


@pytest.mark.parametrize("words,rows", [("go back", (True,)), ("close tab", ())])
def test_window_order_and_risky_commands_require_fresh_selection(monkeypatch: pytest.MonkeyPatch, words: str, rows: tuple[bool, ...]) -> None:
    monkeypatch.setattr(instant, "_mac_layout", lambda: "com.apple.keylayout.US")
    target = Target("Google Chrome", 7, TITLE, visible_count=1, mac_rows=rows)
    step = build_step(match(words), target=target, scope=EveryApp(), platform="darwin", cached_binding=(3, 5))
    assert step is not None and step.bound_app is None


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("bad", [
    "Directory partial: timeout", "Menu discovery partial: budget exhausted",
    "Tree: diff", "Tree: partial", "Menu tree partial: depth limit", "Tree: unavailable",
])
def test_incomplete_history_is_never_clicked(bad: str, private: bool) -> None:
    assert not performed("go back", MENU + "\n" + bad, private, True)


def test_history_command_group_needs_a_boundary() -> None:
    assert not performed("go back", MENU.partition("4 menu item")[0], False, False)


@pytest.mark.parametrize("message", ["Application menu tree partial:", "Window menu tree partial:"])
def test_driver_menu_warnings_are_not_page_names(message: str) -> None:
    assert not performed("go back", MENU + "\n" + message + " timeout", False, False)
    shown = MENU.replace("Other", "Service unavailable").replace("8 menu item Back", "8 menu item A partial guide")
    assert performed("go back", shown, False, False) == [(2, 1)]


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("key", ['"⌘;"', '"⌘,"', '⌘´'])
def test_history_accepts_driver_quoted_and_plain_shortcuts(key: str, private: bool) -> None:
    menu = MENU.replace("⌘Ä", key).replace("Back, Shortcut: ⌘Ö", "(disabled) Back, Shortcut: ⌘Ñ")
    assert performed("前进", menu, private, False) == [(3, 1)]


@pytest.mark.parametrize("key", ['"⌘;" trailing', '"⌘;', '⌘;"', '"⌘;A"', '"⌘;" and delete', '"⇧⌘;"'])
def test_unrecognized_menu_shortcuts_refuse_input(key: str) -> None:
    assert not performed("前进", MENU.replace("⌘Ä", key), False, False)


@pytest.mark.parametrize("heading", ["Menu source 3", "Popup source 3", "Application content source 3", "Interface source 3",
                                     "Menu for window=1", "Popup for window=1", "Content for window=1", "Window 3"])
@pytest.mark.parametrize("flag", ["current", "reports input"])
@pytest.mark.parametrize("private", [False, True])
def test_other_input_sources_cannot_receive_a_history_click(heading: str, flag: str, private: bool) -> None:
    active = f'{heading}: "Other" ({flag}, not expanded)'
    assert not performed("go back", active + "\n" + MENU, private, True)
    passive = f'{heading}: "{flag}" (outside read scope)'
    assert performed("go back", passive + "\n" + MENU, private, True) == [(2, 1)]
