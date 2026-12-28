"""Zero-model Instant fast path for finalized, strictly unambiguous browser tab and zoom commands.

Scope of the first milestone (#417):
- Matches only finalized requests on verified app/platform pairs (English and Chinese
  browser tab switching and zoom commands).
- Binds a concrete ``Target(app, window)`` before choosing the shortcut and rechecks it after
  any confirmation or pause: switching even between two windows of the same browser aborts
  dispatch instead of sending the shortcut to the newly focused window.
- Directs wheel turns and keys to the bound app. Windows permits one physical shortcut while the target remains in front.
- Prefers false negatives (fall back to the planner before committing) over false positives.
"""

from __future__ import annotations

import ctypes
import inspect
import json
import re
import socket
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from . import code_check, commands, driver_patches, x11
from .chords import RISKY_CHORDS, normalize_chord
from .commands.aimed import Aimed
from .commands.shortcut import Shortcut, Way, Wheel, chord_of, sentence, shown_keys
from .commands.media import Request, request
from .commands.speech import READ_ALOUD
from .commands.websites import Page, destination
from .commands.sound import Change
from .driver_options import background_input
from .foreground import (
    browser_window, instant_window, is_cloaked,
    Foreground,
    MacForeground,
    OWN_BUNDLE_ID,
    OWN_PROGRAM,
    Window,
    WindowsShow,
    _BUNDLE_ID,
    _PID,
    _declare_show,
    _kernel32,
    _lsappinfo,
    _short_host,
    _user32,
    _value,
)
from .gate import keys_to_front, takes_over_input
from .messages import Message
from .page_wheel import Seen, after_focus, turn_lines
from .scope import OneApp, Scope

SWITCH = "OPENSKYDIVE_INSTANT"
MAX_CHARS = 80
VERIFIED_PLATFORMS = frozenset({"darwin", "win32", "linux"})

ABORT_PREFIX = "INSTANT_ABORT:"
MARKER_VERIFIED = "INSTANT_VERIFIED"
MARKER_SENT = "INSTANT_SENT"
TIMING_PREFIX = "INSTANT_TIMING "
BINDING_PREFIX = "INSTANT_BINDING "
APP_PREFIX = "INSTANT_APP "  # the name by which the Linux driver found the app, and by which it knows the numbers of its elements
WINDOW_CACHE_TTL_S = 15.0
RETRY_AFTER_S = 0.3
MARKER_PRESSED = "INSTANT_PRESSED"  # from here on something was sent
NOTHING_SENT = "Effect: none"  # a line of its own in the driver's errors

_KEY_OBSERVE_NONE_SUPPORTED: bool | None = None


def supports_press_key_observe_none() -> bool:
    """Whether the installed computer-use driver supports ``App.press_key(..., observe='none')``."""
    global _KEY_OBSERVE_NONE_SUPPORTED
    if _KEY_OBSERVE_NONE_SUPPORTED is not None:
        return _KEY_OBSERVE_NONE_SUPPORTED
    try:
        from computer_use.client.computer import App

        _KEY_OBSERVE_NONE_SUPPORTED = "observe" in inspect.signature(App.press_key).parameters
    except Exception:  # noqa: BLE001 - optional driver import
        _KEY_OBSERVE_NONE_SUPPORTED = False
    return _KEY_OBSERVE_NONE_SUPPORTED

# Verified web browser display names and explicit official release channels only.
# Helper/renderer/companion processes (e.g. "Safari Helper", "Google Chrome Helper",
# "Firefox Notes", "Microsoft Edge WebView2") are intentionally excluded.
_BROWSER_NAMES = frozenset({
    "chrome",
    "google chrome",
    "google chrome beta",
    "google chrome canary",
    "google chrome dev",
    "chromium",
    "msedge",
    "edge",
    "microsoft edge",
    "microsoft edge beta",
    "microsoft edge dev",
    "microsoft edge canary",
    "safari",
    "safari technology preview",
    "safari浏览器",
    "firefox",
    "mozilla firefox",
    "firefox developer edition",
    "firefox nightly",
    "firefox beta",
    "brave",
    "brave browser",
    "brave browser beta",
    "brave browser nightly",
    "arc",
    "orion",
    "zen",
    "zen browser",
    "opera",
    "opera gx",
    "vivaldi",
    "duckduckgo",
    "librewolf",
    "tor browser",
    "mullvad browser",
    "waterfox",
    "floorp",
})

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

_POLITE_PREFIX = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|hey\s+openskydive|openskydive)\s+|(?:请|麻烦|帮我)\s*)+",
    re.IGNORECASE,
)
_POLITE_SUFFIX = re.compile(r"(?:\s+please|\s*一下)?[.。]*$", re.IGNORECASE)


@dataclass(frozen=True)
class Target:
    """A concrete desktop window bound before choosing and dispatching an instant shortcut.

    ``app`` is the app name as the driver knows it (e.g. ``"Google Chrome"``).
    ``window`` is an OS window identifier (CGWindowNumber on macOS, HWND on Windows, XID on Linux)
    so switching between two windows of the same browser is detected and aborts dispatch.
    ``title`` is the OS window title when available, used to uniquely match the driver window ref.
    ``visible_count`` is the number of on-screen normal windows of ``app`` observed in WindowServer
    Z-order when ``window`` was frontmost (macOS), allowing safe front-window binding when the
    bridge process itself lacks Screen Recording permission for window titles.
    ``program`` is what the driver finds the app's windows by, where that is not ``app``. On Windows it is the program's file
    name without its ending: the name the driver shows is the app's ID when a browser runs with a profile of its own. On
    Linux it is the class of the window.
    ``small_window`` is one of the browser's own in front of ``window``, such as the one of a new bookmark (Windows).
    ``driver_window`` is an optional pre-resolved driver window ref (for callers/tests).
    """

    app: str
    window: int | str
    title: str | None = None
    driver_window: int | None = None
    visible_count: int | None = None
    program: str | None = None
    small_window: int | None = None
    mac_rows: tuple[bool, ...] = ()  # Normal windows in the driver’s front-to-back listing.
    x11_pid: int | None = None

    @property
    def clean_title(self) -> str | None:
        return (self.title.strip() or None) if isinstance(self.title, str) else None

    @property
    def listed_as(self) -> str:
        """What the driver finds the app's windows by."""
        return self.program or self.app.strip()


TargetReader = Callable[[], Target | None]


@dataclass(frozen=True)
class Intent:
    """The command somebody asked for, and whether in Chinese characters."""

    command: Shortcut | Aimed
    cjk: bool = False
    heard: re.Match[str] | None = None  # the words, for an ``Aimed`` command, which has a name in them

    @property
    def action(self) -> str:
        return self.command.action


@dataclass(frozen=True)
class InstantTiming:
    """Privacy-safe per-stage timing breakdown for one Instant command (numbers and fixed codes only).

    Never carries command text, window titles, app names, screenshots, audio or typed values.
    """

    action: str  # Shortcut.action
    mode: str  # "act" | "dry" | "guide"
    scope: str  # "every_app" | "one_app"
    outcome: str  # "verified" | "sent" | "abort" | "not_run" | "uncertain" | "error" | "stopped"
    total_ms: float
    target_lookup_ms: float
    build_step_ms: float
    authorize_ms: float | None = None
    recheck_ms: float | None = None
    driver_call_ms: float | None = None
    cua_window_lookup_ms: float | None = None
    cua_input_ms: float | None = None
    cua_verify_ms: float | None = None
    driver_overhead_ms: float | None = None
    abort_code: str | None = None
    # True when the driver script did not expose per-stage CUA timings (e.g. Private/OneApp mode
    # where scope forbids imports, or a call that failed before emitting script timings).
    driver_timing_combined: bool = False
    # True whenever ``cua_input_ms`` is present and post-write observation was not skipped.
    input_includes_postwrite_observation: bool = False
    # True when a verified warm-worker (app_id, window_ref) binding was reused without pre-dispatch list_windows.
    window_cache_hit: bool = False
    error_kind: str | None = None  # one of the fixed words of error_kind.py

    def as_log_fields(self) -> dict[str, str | float | bool | None]:
        """Return privacy-safe fields suitable for ``RunLog.mark``."""
        fields: dict[str, str | float | bool | None] = {
            "action": self.action,
            "mode": self.mode,
            "scope": self.scope,
            "outcome": self.outcome,
            "total_ms": self.total_ms,
            "target_lookup_ms": self.target_lookup_ms,
            "build_step_ms": self.build_step_ms,
            "driver_timing_combined": self.driver_timing_combined,
            "input_includes_postwrite_observation": self.input_includes_postwrite_observation,
            "window_cache_hit": self.window_cache_hit,
        }
        optional: dict[str, str | float | None] = {
            "authorize_ms": self.authorize_ms,
            "recheck_ms": self.recheck_ms,
            "driver_call_ms": self.driver_call_ms,
            "cua_window_lookup_ms": self.cua_window_lookup_ms,
            "cua_input_ms": self.cua_input_ms,
            "cua_verify_ms": self.cua_verify_ms,
            "driver_overhead_ms": self.driver_overhead_ms,
            "abort_code": self.abort_code,
            "error_kind": self.error_kind,
        }
        return fields | {name: value for name, value in optional.items() if value is not None}


@dataclass(frozen=True)
class CachedWindowBinding:
    """Verified warm-worker driver window binding, valid only while OS window identity, scope, worker, and holds match."""

    app: str  # casefolded app display name
    os_window: int | str
    title: str | None
    visible_count: int | None
    app_id: int
    window_ref: int
    worker_token: object
    holds: int
    saved_at: float
    match_title: bool = True
    ttl_s: float = WINDOW_CACHE_TTL_S

    def matches(
        self,
        target: Target,
        *,
        worker_token: object,
        holds: int,
        now: float,
    ) -> bool:
        if now - self.saved_at > self.ttl_s:
            return False
        if worker_token is not self.worker_token or holds != self.holds:
            return False
        if target.app.strip().casefold() != self.app or target.window != self.os_window:
            return False
        if self.visible_count is not None and target.visible_count != self.visible_count:
            return False
        if self.match_title:
            clean_title = target.clean_title
            if clean_title != self.title:
                return False
        return True


@dataclass(frozen=True)
class Turn:
    wheel: Wheel
    title: Message
    shared_app: str | None  # in Private mode, where the app goes by its name


@dataclass(frozen=True)
class InstantStep:
    """One verified, target-bound desktop step produced without calling a model."""

    action: str
    title: str
    code: str
    verified_summary: str
    sent_summary: str
    dry_summary: str
    guide_summary: str
    failed_summary: Message
    skipped_summary: str
    target: Target
    cjk: bool = False
    risky: bool = False
    skip_postwrite_observe: bool = False
    bound_app: int | None = None  # the driver's number for the app, when an earlier command found it
    turn: Turn | None = None  # this step only looks at the window, and the wheel turns next
    look: InstantStep | None = None  # this step turns the wheel; the look to go back to when the driver no longer knows the window
    seen: Seen | None = None  # the window as it was before that turn
    aim: tuple[Aimed, re.Match[str]] | None = None
    real_keys: str | None = None  # the chord it may press once on the person's keyboard (Windows)
    linux_lookup: bool = False
    text: tuple[Shortcut, str] | None = None  # this step only looks at an app that is no browser, and this command's keys go next
    asks: bool = False  # in both modes

    @property
    def used_window_cache(self) -> bool:
        return self.bound_app is not None and self.look is None

    @property
    def command_title(self) -> str:
        return self.title if self.turn is None else self.turn.title

    def shown_summary(self, mode: str) -> str:
        """What a step says that was only shown."""
        return self.guide_summary if mode == "guide" else self.dry_summary

    @property
    def summary(self) -> str:
        """Default honest summary when no state change was verified."""
        return self.sent_summary


def enabled(env: Mapping[str, str]) -> bool:
    """On by default unless OPENSKYDIVE_INSTANT=0."""
    return (env.get(SWITCH) or "").strip() != "0"


def _platform_key(platform: str | None) -> str:
    raw = (platform or sys.platform).casefold()
    if raw.startswith("linux"):
        return "linux"
    return raw


def is_browser(app: str | None) -> bool:
    """Whether ``app`` is an explicitly verified web browser display name or release channel."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.(?:exe|app)$", "", app.strip().casefold()).strip()
    return bool(name) and name in _BROWSER_NAMES


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text).replace("’", "'").strip()
    return re.sub(r"\s+", " ", s)


def _strip_polite(text: str) -> str:
    s = _POLITE_PREFIX.sub("", text).strip()
    stripped = _POLITE_SUFFIX.sub("", s).strip()
    return stripped or s


def whole_command(text: str) -> str | None:
    """``text`` without its polite words, when it is short enough to be one command; else None."""
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or "\n" in raw or "\r" in raw or len(raw) > MAX_CHARS:
        return None
    return _strip_polite(_normalize(raw))


def match(text: str) -> Intent | None:
    """The command that is the whole of ``text``, or ``None`` to fall back to the planner."""
    said = whole_command(text)
    if said is None:
        return None
    words = said.casefold()
    cjk = bool(_CJK.search(_normalize(text)))
    if (command := commands.asked(words)) is not None:
        return Intent(command, cjk=cjk)
    if (aimed := commands.asked_aimed(words)) is not None:
        return Intent(aimed[0], cjk=cjk, heard=aimed[1])
    return None


def _speaks_chinese(language: str | None, cjk: bool) -> bool:
    return "chinese" in language.casefold() or "中文" in language if language else cjk


def _numeric_command(text: str) -> str | None:
    said = whole_command(text)
    if not said or any(not c.isdecimal() and any(map(str.isdecimal, _normalize(c))) for c in text):
        return None
    return said


def answer(text: str, language: str | None, now: Callable[[], datetime], *, after_the_model: bool) -> Message | None:
    """Answer one local question or leave the request to the model."""
    if not (said := _numeric_command(text)):
        return None
    if (asked := commands.question(said)) is None:
        return None
    question, heard = asked
    if question.may_mean_the_answer and after_the_model:
        return None
    reply = question.reply(heard, now())
    return None if reply is None else reply.spoken(_speaks_chinese(language, bool(_CJK.search(text))))


def answer_in_chinese(text: str, language: str | None) -> bool:
    return _speaks_chinese(language, bool(_CJK.search(text)))


def unavailable_answer(first: Message, text: str, language: str | None) -> Message:
    """The clock or zone changed after the question was accepted."""
    if first.code in {"done.dayUntil", "done.daysUntil"}:
        day = first.values["date"]
        message, chinese = Message("done.datePassed", date=day), f"{day} 已经过了。"
    else:
        message, chinese = Message("done.timeUnavailable"), "无法重新查询时间。"
    return message.worded(chinese) if _speaks_chinese(language, bool(_CJK.search(text))) else message


_LOCK_SCREEN = sentence(r"lock (?:the |my )?(?:screen|computer|pc|laptop)", r"锁屏|锁定(?:屏幕|电脑)|(?:把)?(?:屏幕|电脑)锁(?:上|定|起来)")


def lock_request(text: str, language: str | None) -> bool | None:
    said = whole_command(text)
    if not said or not _LOCK_SCREEN.fullmatch(said.casefold()):
        return None
    return answer_in_chinese(text, language)


_SCREENSHOT = sentence(r"(?:(?:take|make|grab) a )?screen ?shot(?: of (?:the|my) (?:whole |entire )?screen)?",
                       r"截(?:个|一?张)?(?:屏|图)|截取屏幕|屏幕截图")


def wants_screenshot(text: str) -> bool:
    said = whole_command(text)
    return bool(said and _SCREENSHOT.fullmatch(said.casefold()))


_DARK = r"(?:深色|暗黑|暗色|黑暗)模式"
_ON = r"(?:打开|开启|切换到|切到|换成|使用)"


_USE_DARK = sentence(r"(?:turn on|enable|switch to|use) (?:the )?dark mode|(?:turn |switch )?(?:the )?dark mode(?: on)?", rf"{_ON}?{_DARK}")
_USE_LIGHT = sentence(r"(?:turn off|disable) (?:the )?dark mode|(?:turn |switch )?(?:the )?dark mode off|(?:turn on|enable|switch to|use) (?:the )?light mode|light mode(?: on)?",
                            rf"(?:关闭|关掉|退出){_DARK}|{_ON}?(?:浅色|亮色|明亮)模式")


def appearance(text: str) -> bool | None:
    said = whole_command(text)
    if not said:
        return None
    if _USE_DARK.fullmatch(said.casefold()):
        return True
    if _USE_LIGHT.fullmatch(said.casefold()):
        return False
    return None


def theme_request(text: str, language: str | None) -> tuple[bool, bool] | None:
    dark = appearance(text)
    if dark is None:
        return None
    return dark, _speaks_chinese(language, bool(_CJK.search(text)))


def wants_reading(text: str) -> bool:
    said = whole_command(text)
    return bool(said and READ_ALOUD.fullmatch(said.casefold()))


def media_request(text: str, language: str | None) -> Request | None:
    said = whole_command(text)
    return request(said, _speaks_chinese(language, bool(_CJK.search(text)))) if said else None


def website(text: str, language: str | None) -> Page | None:
    said = whole_command(text)
    if not said:
        return None
    return destination(said, text, _speaks_chinese(language, bool(_CJK.search(text))))


def sound_change(text: str, language: str | None) -> tuple[Change, re.Match[str], bool] | None:
    """The change of the sound that a request is, what was heard in it, and whether to answer in Chinese."""
    if not (said := _numeric_command(text)) or (asked := commands.change(said.casefold())) is None:
        return None
    return *asked, _speaks_chinese(language, bool(_CJK.search(text)))


def target_matches(bound: Target, current: Target | None, scope: Scope) -> Message | None:
    """Verify ``current`` still names the exact ``bound`` window, title, and scope; else return refusal note."""
    if current is None:
        return Message("done.windowUnread")
    if (current.app.casefold(), current.window, current.program, current.x11_pid) != (
        bound.app.casefold(), bound.window, bound.program, bound.x11_pid
    ):
        return Message("done.windowChanged")
    if bound.title is not None and current.title != bound.title:
        return Message("done.titleChanged")
    if bound.visible_count is not None and (current.visible_count, current.mac_rows) != (bound.visible_count, bound.mac_rows):
        return Message("done.windowsChanged")
    if isinstance(scope, OneApp) and current.app.casefold() != scope.name.casefold():
        return Message("done.otherApp")
    return None


def _presses(app: str, chord: str, rest: str, retry: bool) -> list[str]:
    """The lines that press the keys, each to the app and never to whatever is in front.

    With ``retry`` the press is tried once more when the driver says that it sent nothing: its first call can come before
    it is ready. Not on Windows, where the permission for the real keyboard ends with the first try."""
    press = f"{app}.press_key({json.dumps(chord)}{rest})"
    return _retry_press(press, []) if retry else [press, f"print({json.dumps(MARKER_PRESSED)})"]


def _retry_press(press: str, recheck: list[str]) -> list[str]:
    return [
        "for last in (False, True):",
        "    try:",
        f"        {press}",
        "    except Exception as error:",
        f"        if last or {json.dumps(NOTHING_SENT)} not in map(str.strip, str(error).splitlines()):",
        "            raise",
        f"        time.sleep({RETRY_AFTER_S})",
        *_indented(recheck, "        "),
        "    else:",
        f"        print({json.dumps(MARKER_PRESSED)})",
        "        break",
    ]


_HISTORY = {"cmd+[": "Back", "cmd+]": "Forward"}


def _mac_layout() -> str:
    if sys.platform != "darwin" or threading.current_thread() is not threading.main_thread():
        return ""
    handles = _mac_cg_handles()
    if not handles:
        return ""
    cf = handles["cf"]
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    carbon.TISCopyCurrentKeyboardLayoutInputSource.restype = ctypes.c_void_p
    carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p
    carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    key = ctypes.c_void_p.in_dll(carbon, "kTISPropertyInputSourceID")
    source = carbon.TISCopyCurrentKeyboardLayoutInputSource()
    if not source:
        return ""
    try:
        layout = carbon.TISGetInputSourceProperty(source, key)
        buf = ctypes.create_string_buffer(256)
        if layout and cf.CFStringGetCString(layout, buf, len(buf), 0x08000100):
            return buf.value.decode()
        return ""
    finally:
        cf.CFRelease(source)


def _menu_item(name: str, chord: str | None) -> str | None:
    if chord not in _HISTORY or name.casefold() not in {"chrome", "google chrome"}:
        return None
    layouts = ("German", "French", "Spanish", "Spanish-ISO", "Italian")
    return _HISTORY[chord] if _mac_layout() in {"com.apple.keylayout." + layout for layout in layouts} else None


def _history_titles(title: str | None) -> tuple[str, ...]:
    return (title, title + " - Google Chrome") if title else ()


def _history(app: str, window: str, title: str | None, item: str) -> list[str]:
    """History belongs to the active window. A visited page can have the same name as a command."""
    names = _history_titles(title)
    quoted = tuple(json.dumps(name, ensure_ascii=False) for name in names)
    return [
        f"browser = {app}",
        f"ref = {window}",
        'menu = browser.read(view="tree", menu_path=["History"], window=ref, full=True)',
        "rows = [line.strip() for line in menu.text.split(chr(10))]",
        f"names = {quoted!r}",
        "suffix = ' (main, current, reports input, not expanded); window=' + str(ref)",
        "sources = ['Window ' + str(ref) + ': ' + name + suffix for name in names]",
        "reports = [line.partition(': ')[2] for line in rows if line.startswith('Reported input window:')]",
        "scope = 'Scope: application menu.'",
        "actions = rows[rows.index(scope)+1:] if rows.count(scope) == 1 else []",
        f"label = 'menu item {item}, Shortcut: '",
        "entries = [line.partition(' ') for line in actions]",
        "keys = [(key, text[len(label):]) for key, _, text in entries if key.isdecimal() and text.startswith(label)]",
        "keys = [(key, value[1:-1] if value.startswith(chr(34)) and value.endswith(chr(34)) else value) for key, value in keys]",
        "items = [int(key) for key, value in keys if value[:-1] == '⌘']",
        f"headings = [line for line in rows if line.startswith({('Window ', *_SUPPLEMENTS)!r})]",
        "focused = [line for line in headings if any(flag in line.rsplit(chr(34), 1)[-1] for flag in ('current', 'reports input'))]",
        "group = []",
        "for key, _, text in entries:",
        "    if text == 'menu item (disabled)':",
        "        break",
        "    group.append(key)",
        "same = len(focused) == 1 and focused[0] in sources and all(r in ('unknown', str(ref)) for r in reports)",
        "gaps = ('Directory partial:', 'Menu discovery partial:', 'Tree: diff', 'Tree: partial', 'Tree: unavailable',",
        "        'Menu tree partial:', 'Application menu tree partial:', 'Window menu tree partial:')",
        "complete = len(group) < len(entries) and not any(row.startswith(gaps) for row in rows)",
        "if same and complete and len(items) == 1 and str(items[0]) in group:",
        '    browser.element(items[0], window=ref).perform_action("AXPress")',
        f"    print({json.dumps(MARKER_PRESSED)})",
        "else:",
        f"    print({json.dumps(ABORT_PREFIX + 'ambiguous')})",
    ]


def _does(app: str, window: str, chord: str | None, observe: str, retry: bool, menu: str | None, title: str | None) -> list[str]:
    if chord is None:
        return [_look(app, window)]
    if menu is not None:
        return _history(app, window, title, menu)
    return _presses(app, chord, f", window={window}{observe}", retry)


def _look(app: str, window: str) -> str:
    return f'{app}.read(view="image", window={window})'


def _indented(lines: list[str], indent: str) -> list[str]:
    return [indent + line for line in lines]


def _reuse(target: Target, platform: str, chord: str, menu: str | None, binding: tuple[int, int] | None) -> tuple[int, int] | None:
    if platform == "darwin" and (menu or target.mac_rows or normalize_chord(chord) in RISKY_CHORDS):
        return None
    return binding


def _build_every_app_code(
    app_name: str,
    chord: str | None,
    title: str | None,
    *,
    mac_rows: tuple[bool, ...],
    menu: str | None,
    command: Shortcut | Aimed,
    visible_count: int | None = None,
    platform: str,
    surely: bool,
    skip_postwrite_observe: bool = False,
) -> str:
    """Build a metadata-only window-catalogue lookup + directed press_key script for macOS/Windows.

    Without a ``chord`` it takes a picture of the window.

    Establishes a valid driver window reference on a fresh worker (no prior observation needed),
    refuses to guess when the catalogue is incomplete or multiple windows are ambiguous, and
    optionally checks for a title change after tab switching.
    """
    app_lit = json.dumps(app_name, ensure_ascii=False)
    title_lit = json.dumps(title, ensure_ascii=False) if title else "None"
    count_lit = str(int(visible_count)) if visible_count is not None and visible_count > 0 else "None"
    obs_arg = ', observe="none"' if skip_postwrite_observe else ""
    lines = [
        "import time",
        "t0 = time.perf_counter()",
        # A window whose page changes at this moment can be missing from the list: nothing is sent yet, so it is looked at again.
        "for last in (False, True):",
        f"    cat = computer.list_windows(app_name={app_lit})",
        "    if last or (cat.windows and not cat.stop_reasons):",
        "        break",
        f"    time.sleep({RETRY_AFTER_S})",
        "lookup_ms = (time.perf_counter() - t0) * 1000.0",
        "if cat.stop_reasons:",
        f"    print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)))",
        f"    print({json.dumps(ABORT_PREFIX + 'incomplete')})",
        "else:",
        f"    expected = {title_lit}",
        f"    expected_count = {count_lit}",
        f"    normal = {mac_rows!r}",
        "    def matches_title(shown, wanted):",
        "        if not shown:",
        "            return False",
        "        if shown == wanted:",
        "            return True",
        "        if '…' in shown:",
        "            head, tail = shown.split('…', 1)",
        "            return wanted.startswith(head) and wanted.endswith(tail)",
        "        return False",
        "    row = None",
        "    abort = None",
        "    pages = [r for r, keep in zip(cat.windows, normal) if keep] if normal else cat.windows",
        "    if normal and len(normal) != len(cat.windows):",
        "        abort = 'ambiguous'",
        "    elif expected is not None:",
        "        rows = [r for r in pages if matches_title(r.title, expected)]",
        "        if len(rows) == 0:",
        "            abort = 'missing'",
        "        elif len(rows) != 1:",
        "            abort = 'ambiguous'",
        "        else:",
        "            row = rows[0]",
        f"    elif {surely!r} and (normal or expected_count is not None and expected_count != len(cat.windows)):",
        "        abort = 'ambiguous'",
        "    elif normal:",
        "        choices = [r for r in pages if r.title]",
        "        if choices and choices[0].app_is_foreground is True:",
        "            row = choices[0]",
        "        else:",
        "            abort = 'ambiguous'",
        "    elif len(cat.windows) == 0:",
        "        abort = 'missing'",
        "    elif len(cat.windows) == 1:",
        "        row = cat.windows[0]",
        "    else:",
        "        candidates = [r for r in cat.windows if r.title] or list(cat.windows)",
        f"        if len(candidates) == 1{' == len(cat.windows)' if surely else ''}:",
        "            row = candidates[0]",
        # On screen, a browser's window without a title counts too: Chrome has one while its address bar is in use.
        # What asks first can lose something, and does not go to a window that is only the likely one.
        f"        elif expected_count in (len(candidates){'' if surely else ', len(cat.windows)'},):",
        "            if candidates[0].app_is_foreground is True:",
        "                row = candidates[0]",
        "            else:",
        "                abort = 'not_foreground'",
        "        else:",
        "            abort = 'ambiguous'",
        "    if abort is not None:",
        f"        print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)))",
        f"        print({json.dumps(ABORT_PREFIX)} + abort)",
        "    else:",
        "        t1 = time.perf_counter()",
        *_indented(["computer.app(row.app_id).read(view='tree', window=row.window_ref, full=True)"] if _reads_words(command, chord) else
                   _does("computer.app(row.app_id)", "row.window_ref", chord, obs_arg, platform != "win32", menu, title), " " * 8),
        "        input_ms = (time.perf_counter() - t1) * 1000.0",
        f"        print({json.dumps(BINDING_PREFIX)} + 'app_id=' + str(row.app_id) + ' window_ref=' + str(row.window_ref))",
    ]
    if command.retitles:
        lines.extend([
            "        before = (row.title or '').strip()",
            "        if before:",
            "            t2 = time.perf_counter()",
            f"            after = computer.list_windows(app_name={app_lit})",
            "            verify_ms = (time.perf_counter() - t2) * 1000.0",
            "            same = [r for r in after.windows if r.window_ref == row.window_ref]",
            "            now = (same[0].title or '').strip() if (not after.stop_reasons and len(same) == 1) else None",
            f"            print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)) + ' input=' + str(round(input_ms, 1)) + ' verify=' + str(round(verify_ms, 1)))",
            "            if now and now != before:",
            f"                print({json.dumps(MARKER_VERIFIED)})",
            "            else:",
            f"                print({json.dumps(MARKER_SENT)})",
            "        else:",
            f"            print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)) + ' input=' + str(round(input_ms, 1)))",
            f"            print({json.dumps(MARKER_SENT)})",
        ])
    else:
        lines.extend([
            f"        print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)) + ' input=' + str(round(input_ms, 1)))",
            f"        print({json.dumps(MARKER_SENT)})",
        ])
    return "\n".join(lines)


def _build_cached_every_app_code(
    app_name: str,
    chord: str,
    *,
    app_id: int,
    window_ref: int,
    verify_tab_change: bool,
    retry: bool,
    before_title: str | None = None,
    skip_postwrite_observe: bool = False,
) -> str:
    """Build a compact warm-worker script reusing a verified ``(app_id, window_ref)`` binding.

    Tab-switch verification compares the post-action title only against the current command's
    rechecked ``before_title`` (never a stale title carried over from an earlier command).
    When no trustworthy pre-action title is available, emits ``MARKER_SENT`` only.
    """
    app_lit = json.dumps(app_name, ensure_ascii=False)
    obs_arg = ', observe="none"' if skip_postwrite_observe else ""
    aid = int(app_id)
    wref = int(window_ref)
    if not verify_tab_change or not before_title:
        return "\n".join([
            "import time",
            "t1 = time.perf_counter()",
            *_presses(f"computer.app({aid})", chord, f", window={wref}{obs_arg}", retry),
            "input_ms = (time.perf_counter() - t1) * 1000.0",
            f"print({json.dumps(BINDING_PREFIX)} + 'app_id={aid} window_ref={wref}')",
            f"print({json.dumps(TIMING_PREFIX)} + 'input=' + str(round(input_ms, 1)))",
            f"print({json.dumps(MARKER_SENT)})",
        ])
    before_lit = json.dumps(before_title, ensure_ascii=False)
    return "\n".join([
        "import time",
        f"before = {before_lit}",
        "t1 = time.perf_counter()",
        *_presses(f"computer.app({aid})", chord, f", window={wref}{obs_arg}", retry),
        "input_ms = (time.perf_counter() - t1) * 1000.0",
        "t2 = time.perf_counter()",
        f"after = computer.list_windows(app_name={app_lit})",
        "verify_ms = (time.perf_counter() - t2) * 1000.0",
        f"same = [r for r in after.windows if r.window_ref == {wref}]",
        "now = (same[0].title or '').strip() if (not after.stop_reasons and len(same) == 1) else None",
        "unchanged = bool(now and (now == before or ('…' in now and before.startswith(now.split('…', 1)[0]) and before.endswith(now.split('…', 1)[1]))))",
        f"print({json.dumps(BINDING_PREFIX)} + 'app_id={aid} window_ref={wref}')",
        f"print({json.dumps(TIMING_PREFIX)} + 'input=' + str(round(input_ms, 1)) + ' verify=' + str(round(verify_ms, 1)))",
        f"print({json.dumps(MARKER_VERIFIED)} if (now and not unchanged) else {json.dumps(MARKER_SENT)})",
    ])


def _linux_title(title: str) -> str:
    quoted = re.escape(_root_title(json.dumps(title, ensure_ascii=False)))
    if "," in title or title.startswith(('"', "(reports focus) ")):
        return quoted
    return rf"(?:{quoted}|{re.escape(title)})"


def linux_window_root(title: str) -> str:
    name = _linux_title(title)
    return rf'^[0-9]+ (?:standard |browser )?(?:window|frame|dialog) (?:\(reports focus\) )?{name}(?:, (?:Document|Actions): |, Value: \ufffc, Secondary Actions: |$)'


def _requires_linux_focus(chord: str | None) -> bool:
    return chord is None or _is_risky(chord)


def _linux_action(chord: str | None, recheck: list[str]) -> list[str]:
    if chord is None:
        return [f'print({json.dumps(APP_PREFIX)} + called + " window=" + str(found[0]))',
                "app.read(view='tree', window=found[0], full=True)", "found = []"]
    return _retry_press(f"app.press_key({json.dumps(chord)}, window=found[0])", recheck)


def _linux_names(target: Target, chord: str | None) -> tuple[str, str] | None:
    program = target.program
    if not program or program != program.strip() or "\x00" in program or len(program) > 4000:
        return None
    # Several browser channels can share a process name and window title.
    if chord is not None and program.casefold().startswith(target.app.strip().casefold() + "-"):
        return (program, program) if driver_patches.checks_linux_classes() else None
    return program, program.replace("-", " ").title()


def _build_linux_code(target: Target, title: str | None, chord: str | None, command: Shortcut | Aimed) -> str | None:
    """For Linux, whose driver has no list of windows: a read of the app names them, and the keys go to the one with ``title``."""
    names = _linux_names(target, chord)
    if names is None or title is None:
        return None
    strict = _requires_linux_focus(chord)
    sent = json.dumps(MARKER_SENT)
    program, accessible = names
    root = linux_window_root(title)
    # The input guard treats function parameters as possible app selectors.
    def matching(rows: str) -> str:
        return f"[ref for ref, same in ({rows} or {{}}).items() if same]"

    recheck = [
        "current, reported = windows()",
        f"if {matching('current')} != found or reported.difference(found):",
        f"    print({json.dumps(ABORT_PREFIX + 'ambiguous')})",
        "    found = []",
        "    break",
    ]
    return "\n".join([
        "import re",
        "import time",
        f"wanted = {json.dumps(json.dumps(title, ensure_ascii=False), ensure_ascii=False)}",
        f"called = {json.dumps(program, ensure_ascii=False)}", "app = computer.app(called)",
        "def windows():",
        "    try:",
        "        lines = app.read(view='tree', full=True).text.split(chr(10))",
        "    except ComputerUseError as error:",
        "        if (error.code, error.target, error.effect) != ('element_not_found', 'application', 'none'):",
        "            raise",
        "        return {}, set()",
        f"    supplements = [line.rsplit(chr(34), 1)[-1] for line in lines if line.startswith({_SUPPLEMENTS!r})]",
        "    if any('current' in flags or 'reports input' in flags for flags in supplements):",
        "        return None, set()",
        "    if 'Tree: unavailable' in lines:",
        "        index = lines.index('Tree: unavailable') + 1",
        "        if index < len(lines) and '(current, not expanded); window=' in lines[index] and lines[index] in lines[:index-1]:",
        "            lines = lines[:index] + lines[index+1:]",
        "    lines = [line for line in lines if not re.match('Window [0-9]+ tree partial: ', line)]",
        "    named = [re.match('Window ([0-9]+)[:,] (.*)', line) for line in lines if line.startswith('Window ') and line[7:8].isdecimal()]",
        "    if len(named) == 2 and all(named) and 'Tree: unavailable' in lines:",
        "        first, current = named",
        "        if (first[1] == current[1] and first[2].startswith(wanted + ', App: ')",
        "                and current[2] == wanted + ' (current, not expanded); window=' + current[1]):",
        "            named = [current]",
        "    matched = {int(name[1]): name[2].startswith(wanted) for name in named if name and name[2].startswith('\"')}",
        "    hidden = [name for name in named if name and name[2].startswith(('App: ', '('))]",
        "    reports = [line.partition(': ')[2] for line in lines if line.startswith('Reported input window:')]",
        "    expanded = None",
        "    if len(hidden) == 1 and 'Tree: full' in lines:",
        "        start = max(lines.index('Tree: full'), lines.index(hidden[0][0])) + 1",
        "        body = lines[start:]",
        "        if body and body[0] == 'AX: collected; Image: not requested.':",
        "            body = body[1:]",
        "        if body and body[0] in ('Index is 0-based.', 'Index is 0-based. Row/Column are 1-based.'):",
        "            body = body[1:]",
        "        first = next((line for line in body if line.strip()), '')",
        f"        if re.match({json.dumps(root, ensure_ascii=False)}, first):",
        "            matched[int(hidden[0][1])] = True",
        "        elif (reports == ['unknown'] and hidden[0][2] == '(current); window=' + hidden[0][1]",
        "              and re.fullmatch(r'[0-9]+ window [^(),…\\s][^,…]*, Value: ￼, Secondary Actions: .+', first)):",
        "            expanded = int(hidden[0][1])",
        "            matched[expanded] = False",
        "    if any(ref != 'unknown' and not (ref.isdecimal() and int(ref) in matched) for ref in reports):",
        "        return None, set()",
        "    if not named or len(matched) != len(named) or any(line.startswith('Directory partial:') for line in lines):",
        "        return None, set()",
        "    flags = {int(name[1]): name[2].rsplit('\"', 1)[-1] for name in named}",
        "    active = {ref for ref, text in flags.items() if 'current' in text or 'reports input' in text}",
        # Current identifies the expanded accessibility tree. Only a separate report identifies input focus.
        *([] if strict else ["    active.discard(expanded)"]),
        *([] if strict or command in commands.text.COMMANDS else [
            "    if reports == ['unknown'] and 'Tree: unavailable' in lines and len(active) == 1:",
            "        selected = next(iter(active))",
            "        if flags[selected] == ' (current, not expanded); window=' + str(selected):",
            "            active.discard(selected)",
        ]),
        "    active.update(int(ref) for ref in reports if ref.isdecimal())",
        "    return matched, active",
        "t0 = time.perf_counter()",
        "before, active = windows()",
        *(["if before == {}:", f"    called = {json.dumps(accessible, ensure_ascii=False)}", "    app = computer.app(called)", "    before, active = windows()"]
          if accessible != program else []),
        f"found = {matching('before')}",
        "lookup_ms = (time.perf_counter() - t0) * 1000.0",
        "if len(found) != 1 or active.difference(found):",
        f"    print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)))",
        f"    print({json.dumps(ABORT_PREFIX)} + ('incomplete' if before is None else 'ambiguous' if found else 'missing'))",
        "else:",
        "    t1 = time.perf_counter()",
        *_indented(_linux_action(chord, recheck), "    "),
        "    if found:",
        "        input_ms = (time.perf_counter() - t1) * 1000.0",
        f"        print({json.dumps(TIMING_PREFIX)} + 'lookup=' + str(round(lookup_ms, 1)) + ' input=' + str(round(input_ms, 1)))",
        f"        print({json.dumps(MARKER_VERIFIED)} if (windows()[0] or {{}}).get(found[0]) is False else {sent})" if command.retitles else f"        print({sent})",
    ])


_SUPPLEMENTS = ("Menu source ", "Popup source ", "Application content source ", "Interface source ",
                "Menu for window=", "Popup for window=", "Content for window=")


def _root_title(quoted: str) -> str:
    """The accessibility renderer escapes control characters and Unicode line separators."""
    return re.sub(r"[\x7f-\x9f\u2028\u2029]", lambda m: f"\\u{ord(m[0]):04x}", quoted)


def _private_directory(app_name: str, title: str | None, single: bool, history: bool) -> list[str]:
    """The driver can put a window name on its accessibility root or in its heading."""
    names = _history_titles(title) if history else (title, title.removesuffix(" - " + app_name)) if title else ()
    quoted = tuple(json.dumps(name, ensure_ascii=False) for name in names)
    return [
        f"app = computer.app({json.dumps(app_name)})",
        'obs = app.read(view="tree")',
        "lines = obs.text.split(chr(10))",
        f"expected = {quoted!r}",
        "rows = [line[7:].partition(' ') for line in lines if line.startswith('Window ') and line[7:8].isdecimal()]",
        "rows = [(key, text) for key, sep, text in rows if not text.startswith('tree partial: ')]",
        "headers = {int(key[:-1]): text for key, text in rows if key.endswith(':') and key[:-1].isdecimal() and text.startswith('\"')}",
        "if len(rows) == 1 and 'Tree: full' in lines:",
        "    key, label = rows[0]",
        "    slot = key[:-1]",
        "    root = [line for line in lines[lines.index('Tree: full')+1:] if line.strip()]",
        "    direct = key.endswith(',') and label.startswith('App: ') and lines[0].startswith('Window ')",
        "    member = key.endswith(':') and label.startswith('(') and root and root[0] == 'Window ' + key + ' ' + label",
        "    if member:",
        "        root = root[1:]",
        "    if root and root[0].startswith('AX: '):",
        "        root = root[1:]",
        "    if root and root[0].startswith('Reported AX focus in window ' + slot + ' at capture: element '):",
        "        root = root[1:]",
        "    if root and root[0] in ('Index is 0-based.', 'Index is 0-based. Row/Column are 1-based.'):",
        "        root = root[1:]",
        "    if root and slot.isdecimal() and (direct or member):",
        "        number, sep, role = root[0].partition(' ')",
        "        name = role.removeprefix('standard ').removeprefix('browser ')",
        "        if number.isdecimal() and name.startswith('window '):",
        "            actual = name[7:]",
        "            if actual.startswith(chr(34)):",
        f"                titles = {tuple(map(_root_title, quoted))!r}",
        "                match = any(actual == t or actual.startswith(t + ', ') for t in titles)",
        "            else:",
        f"                match = actual.partition(',')[0] in {names!r}",
        "            if match or (not expected and actual):",
        "                headers[int(key[:-1])] = expected[0] if expected else actual",
        f"supplements = [line.rsplit(chr(34), 1)[-1] for line in lines if line.startswith({_SUPPLEMENTS!r})]",
        "occupied = any('current' in flags or 'reports input' in flags for flags in supplements)",
        "flags = {i: text.rsplit('\"', 1)[-1] for i, text in headers.items()}",
        "active = {i for i, detail in flags.items() if 'current' in detail or 'reports input' in detail}",
        "reports = [line.partition(': ')[2] for line in lines if line.startswith('Reported input window:')]",
        "focus = 'Reported AX focus in window '",
        "reports.extend(line[len(focus):].partition(' ')[0] for line in lines if line.startswith(focus))",
        f"mine = [i for i, text in headers.items() if text.startswith(expected) or ({single} and not expected and len(rows) == 1)]",
        "if (occupied or len(mine) != 1 or len(headers) != len(rows) or active.difference(mine) or any(line.startswith('Directory partial:') for line in lines)",
        "        or any(ref not in ('unknown', str(mine[0])) for ref in reports)):",
        f"    print({json.dumps(ABORT_PREFIX + 'ambiguous')})",
        "else:",
        "    window = mine[0]",
    ]


def _build_one_app_code(app_name: str, chord: str | None, title: str | None, single: bool, menu: str | None) -> str:
    sends = [
        _look("app", "window"),
        f"print({json.dumps(BINDING_PREFIX + 'app_id=0 window_ref=')} + str(window))",
    ] if chord is None else [f"app.press_key({json.dumps(chord)}, window=window)"]
    if menu is not None:
        sends = _history("app", "window", title, menu)
    return "\n".join([
        *_private_directory(app_name, title, single, menu is not None),
        *_indented(sends, "    "),
        f"    print({json.dumps(MARKER_SENT)})",
    ])


def abort_message(code: str, *, cjk: bool = False) -> Message:
    """Human-readable refusal message for an in-script window-binding abort."""
    name, chinese = {
        "incomplete": ("incomplete", "未执行：窗口列表不完整，未能安全确认目标窗口。"),
        "missing": ("missing", "未执行：目标浏览器窗口已不存在。"),
        "not_foreground": ("notInFront", "未执行：浏览器已不在前台，已停止发送快捷键。"),
        "ambiguous": ("ambiguous", "未执行：检测到多个匹配窗口，无法唯一确定目标窗口。"),
    }.get(code, ("unsure", "未执行：未能确认目标浏览器窗口。"))
    message = Message(f"done.{name}")
    return message.worded(chinese) if cjk else message


def _on_the_keyboard(chord: str | None, platform: str) -> str | None:
    return chord if platform == "win32" else None


def target_of(command: Shortcut | Aimed, target: Target | None) -> Target | None:
    """None where a small window with a text field of its own is in front, and copy, paste and the like may mean that one."""
    if target is not None and target.small_window is not None and (isinstance(command, Aimed) or command in commands.text.COMMANDS):
        return None
    return target


def _reads_words(command: Shortcut | Aimed, chord: str | None) -> bool:
    """Whether this only looks, at the words of the window. A turn of the wheel looks at its picture."""
    return chord is None and (isinstance(command, Aimed) or command.place != "browsers")


def _takes_text(app_name: str, command: Shortcut, platform: str, scope: Scope) -> bool:
    """Whether an app that is no browser may get this command. What kind of app it is, is read later (text_agent.py)."""
    if command.place == "browsers" or is_browser(app_name) or app_name.casefold() == OWN_PROGRAM or isinstance(scope, OneApp):
        return False
    return platform != "win32" or driver_patches.offers_app_shortcuts() and not background_input(system=platform)


def _takes_shortcuts(app_name: str, command: Shortcut, platform: str, scope: Scope) -> bool:
    if platform not in command.keys or command.place == "apps" or not is_browser(app_name) or not command.runs_in(app_name):
        return False
    if platform == "darwin":
        return True
    if platform == "linux":
        return not isinstance(scope, OneApp)
    return not isinstance(scope, OneApp) and driver_patches.offers_real_keys() and not background_input(system=platform)


def _window_code(command: Shortcut, target: Target, title: str | None, platform: str, shared_app: str | None, cached: tuple[int, int] | None, *,
                 menu: str | None, surely: bool, skip_observe: bool) -> str | None:
    chord, retry = chord_of(command.keys[platform]), platform != "win32"
    if platform == "linux":
        return _build_linux_code(target, title, chord, command) if chord else None
    if shared_app is not None:
        return _build_one_app_code(shared_app, chord, title, target.visible_count == 1, menu)
    if cached is not None:
        return _build_cached_every_app_code(
            target.listed_as,
            chord,
            app_id=cached[0],
            window_ref=cached[1],
            verify_tab_change=command.retitles,
            retry=retry,
            before_title=title,
            skip_postwrite_observe=skip_observe,
        )
    return _build_every_app_code(
        target.listed_as,
        chord,
        title,
        mac_rows=target.mac_rows,
        menu=menu,
        command=command,
        visible_count=target.visible_count if platform == "darwin" else None,
        platform=platform,
        surely=surely,
        skip_postwrite_observe=skip_observe,
    )


def turn_step(look: InstantStep, seen: Seen, check_ax: bool) -> InstantStep:
    turn = look.turn
    assert turn is not None
    app = seen.app_id if turn.shared_app is None else json.dumps(turn.shared_app)
    code = [*turn_lines(f"computer.app({app})", seen, turn.wheel, MARKER_PRESSED), f"print({json.dumps(MARKER_SENT)})"]
    if check_ax:
        code = after_focus(code, seen.window_ref, ABORT_PREFIX + "missing")
    return replace(look, title=turn.title, code="\n".join(code), turn=None, look=look, seen=seen,
                   bound_app=None if turn.shared_app is not None else seen.app_id)


def shown_step(step: InstantStep) -> InstantStep:
    if step.turn is None:
        return step
    code = f"computer.app({json.dumps(step.target.app)}).scroll({json.dumps(step.turn.wheel.direction)})"
    return replace(step, title=step.turn.title, code=code, turn=None)


def _with_wheel_look(step: InstantStep, wheel: Way, shared_app: str | None) -> InstantStep:
    if not isinstance(wheel, Wheel):
        return step
    look = Message("step.look")
    return replace(step, title=look.worded("查看窗口") if step.cjk else look, turn=Turn(wheel, step.title, shared_app))


def _only_to_the_app(code: str, scope: Scope) -> bool:
    return not (takes_over_input(code) or keys_to_front(code) or scope.refusal(code) is not None or code_check.check(code) is not None)


def _is_risky(chord: str | None) -> bool:
    return chord is not None and normalize_chord(chord) in RISKY_CHORDS


def _leaves_out_the_read(asked: bool | None) -> bool:
    return supports_press_key_observe_none() if asked is None else asked


def not_done(title: Message, zh: bool) -> tuple[Message, Message]:
    dry, skipped = Message("done.dryRun", title=title), Message("done.skipped", title=title)
    if zh:
        return dry.worded(f"预览完成：{title}（未执行）。"), skipped.worded(f"已跳过：{title}。")
    return dry, skipped


def _excluded(target: Target, command: Aimed) -> bool:
    return target.app.casefold() == OWN_PROGRAM or target.small_window is not None or command.only_browsers and not is_browser(target.app)


def look_code(command: Shortcut | Aimed, target: Target, platform: str) -> str | None:
    if platform == "linux":
        return _build_linux_code(target, target.clean_title, None, command)
    return _build_every_app_code(target.listed_as, None, target.clean_title, mac_rows=target.mac_rows,
                                 visible_count=target.visible_count if platform == "darwin" else None,
                                 command=command, menu=None, platform=platform, surely=True)


def _text_step(command: Shortcut, target: Target, scope: Scope, platform: str, zh: bool) -> InstantStep | None:
    code, chord = look_code(command, target, platform), command.keys[platform]
    if code is None or not _only_to_the_app(code, scope):
        return None
    assert isinstance(chord, str), "a text command is a shortcut"
    title, failed = _named(command, zh)
    dry, skipped = not_done(title, zh)
    sent = _sent_summary(chord, zh, None)
    return InstantStep(action=command.action, title=title, code=code, verified_summary=sent, sent_summary=sent, dry_summary=dry,
                       guide_summary=_guide_summary(title, chord, zh, None), failed_summary=failed, skipped_summary=skipped, target=target,
                       cjk=zh, linux_lookup=platform == "linux", text=(command, chord), asks=command.asks)


def _named(command: Shortcut, zh: bool) -> tuple[Message, Message]:
    """What the person reads of the command, and when it failed."""
    title = Message(f"step.{command.step}")
    if not zh:
        return title, Message("failed.instantFailed", title=title)
    title = title.worded(command.step_zh)
    return title, Message("failed.instantFailed", title=title).worded(f"openSkydive 未能完成此命令：{title}。")


def _look_step(command: Aimed, intent: Intent, target: Target, scope: Scope, platform: str, language: str | None) -> InstantStep | None:
    if isinstance(scope, OneApp) or intent.heard is None or _excluded(target, command):
        return None
    code = look_code(command, target, platform)
    if code is None or not _only_to_the_app(code, scope):
        return None
    zh = _speaks_chinese(language, intent.cjk)
    name = intent.heard["name"]
    title = Message(f"step.{command.step}", name=name)
    if zh:
        title = title.worded(command.step_zh.format(name=name))
    dry, skipped = not_done(title, zh)
    return InstantStep(action=command.action, title=title, code=code, verified_summary="", sent_summary="", dry_summary=dry,
                       guide_summary=title, failed_summary=Message("failed.instantFailed", title=title),
                       skipped_summary=skipped, target=target, cjk=zh, aim=(command, intent.heard), linux_lookup=platform == "linux")


def _identified(target: Target) -> bool:
    return bool(target.app.strip()) and target.window not in (None, "")


def build_step(
    intent: Intent,
    *,
    target: Target | None,
    scope: Scope,
    platform: str | None = None,
    language: str | None = None,
    cached_binding: tuple[int, int] | None = None,
    skip_postwrite_observe: bool | None = None,
) -> InstantStep | None:
    """Build a directed, scope-checked ``InstantStep`` bound to ``target``, or ``None`` to fall back."""
    plat = _platform_key(platform)
    if plat not in VERIFIED_PLATFORMS:
        return None
    if target is None or not _identified(target):
        return None

    app_name = target.app.strip()
    if isinstance(scope, OneApp):
        if not scope.name or app_name.casefold() != scope.name.casefold():
            return None
        # Use the exact shared app name expected by OneApp._binds_app.
        app_name = scope.name

    if isinstance(intent.command, Aimed):
        return _look_step(intent.command, intent, target, scope, plat, language)
    if _takes_text(app_name, intent.command, plat, scope):
        return _text_step(intent.command, target, scope, plat, _speaks_chinese(language, intent.cjk))
    if not _takes_shortcuts(app_name, intent.command, plat, scope):
        return None

    way = intent.command.keys[plat]
    chord = chord_of(way)
    risky = _is_risky(chord)
    clean_title = target.clean_title
    shared_app = app_name if isinstance(scope, OneApp) else None
    menu = _menu_item(app_name, chord)
    window_keys = chord if plat != "linux" and shared_app is None else None
    cached = _reuse(target, plat, window_keys, menu, cached_binding) if window_keys is not None else None
    skip_observe = window_keys is not None and _leaves_out_the_read(skip_postwrite_observe)
    code = _window_code(intent.command, target, clean_title, plat, shared_app, cached, menu=menu, surely=risky, skip_observe=skip_observe)

    if code is None or not _only_to_the_app(code, scope):
        return None

    zh = _speaks_chinese(language, intent.cjk)
    command = intent.command
    (title, failed_summary), verified_summary = _named(command, zh), Message(f"done.{command.done}")
    if zh:
        verified_summary = verified_summary.worded(command.done_zh)
    dry_summary, skipped_summary = not_done(title, zh)
    bound = Target(
        app=app_name,
        window=target.window,
        title=clean_title,
        driver_window=target.driver_window,
        visible_count=target.visible_count,
        mac_rows=target.mac_rows,
        program=target.program,
        x11_pid=target.x11_pid,
    )
    step = InstantStep(
        action=intent.action,
        title=title,
        code=code,
        verified_summary=verified_summary,
        sent_summary=_sent_summary(way, zh, menu),
        dry_summary=dry_summary,
        guide_summary=_guide_summary(title, way, zh, menu),
        failed_summary=failed_summary,
        skipped_summary=skipped_summary,
        target=bound,
        cjk=zh,
        risky=risky,
        skip_postwrite_observe=skip_observe,
        bound_app=None if cached is None else cached[0],
        real_keys=_on_the_keyboard(chord, plat),
    )
    return _with_wheel_look(step, way, shared_app)


def _guide_summary(title: Message, way: Way, zh: bool, menu: str | None) -> Message:
    chord = chord_of(way)
    if menu is not None:
        message, chinese = Message("done.guideHistory", item=menu), f"在 History 菜单中选择 {menu}。"
    elif chord is None:
        message, chinese = Message("done.guideWheel", title=title), f"用鼠标滚轮或触控板可{title}。"
    else:
        keys = shown_keys(chord)
        message, chinese = Message("done.guide", keys=keys, title=title), f"按 {keys} 可{title}。"
    return message.worded(chinese) if zh else message


def _sent_summary(way: Way, zh: bool, menu: str | None) -> Message:
    if menu is not None:
        message, chinese = Message("done.menuSent"), "已发送菜单命令。"
    elif isinstance(way, Wheel):
        message, chinese = Message("done.notMoved"), "已发送滚动操作，无法确认页面是否移动。"
    else:
        message, chinese = Message("done.shortcutSent"), "已发送快捷键。"
    return message.worded(chinese) if zh else message


def plan(
    text: str,
    *,
    target: Target | None,
    scope: Scope,
    platform: str | None = None,
    language: str | None = None,
) -> InstantStep | None:
    """Match ``text`` and build its verified, window-bound ``InstantStep``, or ``None``."""
    intent = match(text)
    if intent is None:
        return None
    return build_step(intent, target=target, scope=scope, platform=platform, language=language)


# ---- Platform foreground window readers (concrete app + window identity) -------------------------

_WIN_BROWSER_DRIVER_NAMES: dict[str, str] = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Firefox",
    "brave": "Brave Browser",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "arc": "Arc",
    "chromium": "Chromium",
}


_MAC_CG_CACHE: dict[str, Any] | None = None
_MAC_WS_CACHE: dict[str, Any] | None = None


def _mac_cg_handles() -> dict[str, Any] | None:
    """Lazily load and cache macOS CoreGraphics/CoreFoundation handles and constant CFString keys."""
    global _MAC_CG_CACHE
    if _MAC_CG_CACHE is not None:
        return _MAC_CG_CACHE or None
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    except OSError:
        _MAC_CG_CACHE = {}
        return None
    c_void_p = ctypes.c_void_p
    cg.CGWindowListCopyWindowInfo.restype = c_void_p
    cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [c_void_p]
    cf.CFArrayGetValueAtIndex.restype = c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [c_void_p, ctypes.c_long]
    cf.CFDictionaryGetValue.restype = c_void_p
    cf.CFDictionaryGetValue.argtypes = [c_void_p, c_void_p]
    cf.CFStringCreateWithCString.restype = c_void_p
    cf.CFStringCreateWithCString.argtypes = [c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFNumberGetValue.argtypes = [c_void_p, ctypes.c_long, c_void_p]
    cf.CFRelease.argtypes = [c_void_p]
    utf8 = 0x08000100
    _MAC_CG_CACHE = {
        "cg": cg,
        "cf": cf,
        "k_owner": cf.CFStringCreateWithCString(None, b"kCGWindowOwnerName", utf8),
        "k_name": cf.CFStringCreateWithCString(None, b"kCGWindowName", utf8),
        "k_pid": cf.CFStringCreateWithCString(None, b"kCGWindowOwnerPID", utf8),
        "k_num": cf.CFStringCreateWithCString(None, b"kCGWindowNumber", utf8),
        "k_alpha": cf.CFStringCreateWithCString(None, b"kCGWindowAlpha", utf8),
        "k_layer": cf.CFStringCreateWithCString(None, b"kCGWindowLayer", utf8),
        "k_bounds": cf.CFStringCreateWithCString(None, b"kCGWindowBounds", utf8),
        "k_width": cf.CFStringCreateWithCString(None, b"Width", utf8),
        "k_height": cf.CFStringCreateWithCString(None, b"Height", utf8),
    }
    return _MAC_CG_CACHE


def _mac_nsworkspace_front() -> tuple[str, int | None] | None:
    """In-process macOS frontmost app lookup via AppKit NSWorkspace (~0.07 ms, zero subprocess forks)."""
    global _MAC_WS_CACHE
    if _MAC_WS_CACHE is None:
        try:
            objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
            ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
            c_void_p = ctypes.c_void_p
            objc.objc_getClass.restype = c_void_p
            objc.objc_getClass.argtypes = [ctypes.c_char_p]
            objc.sel_registerName.restype = c_void_p
            objc.sel_registerName.argtypes = [ctypes.c_char_p]
            ws_cls = objc.objc_getClass(b"NSWorkspace")
            if not ws_cls:
                _MAC_WS_CACHE = {}
                return None
            _MAC_WS_CACHE = {
                "ws_cls": ws_cls,
                "send_ptr": ctypes.CFUNCTYPE(c_void_p, c_void_p, c_void_p)(("objc_msgSend", objc)),
                "send_int": ctypes.CFUNCTYPE(ctypes.c_int, c_void_p, c_void_p)(("objc_msgSend", objc)),
                "send_cstr": ctypes.CFUNCTYPE(ctypes.c_char_p, c_void_p, c_void_p)(("objc_msgSend", objc)),
                "sel_shared": objc.sel_registerName(b"sharedWorkspace"),
                "sel_front": objc.sel_registerName(b"frontmostApplication"),
                "sel_pid": objc.sel_registerName(b"processIdentifier"),
                "sel_bid": objc.sel_registerName(b"bundleIdentifier"),
                "sel_utf8": objc.sel_registerName(b"UTF8String"),
            }
        except (OSError, AttributeError):
            _MAC_WS_CACHE = {}
            return None
    if not _MAC_WS_CACHE:
        return None
    try:
        ws = _MAC_WS_CACHE["send_ptr"](_MAC_WS_CACHE["ws_cls"], _MAC_WS_CACHE["sel_shared"])
        if not ws:
            return None
        app = _MAC_WS_CACHE["send_ptr"](ws, _MAC_WS_CACHE["sel_front"])
        if not app:
            return None
        pid = int(_MAC_WS_CACHE["send_int"](app, _MAC_WS_CACHE["sel_pid"]))
        bid_ns = _MAC_WS_CACHE["send_ptr"](app, _MAC_WS_CACHE["sel_bid"])
        bundle = None
        if bid_ns:
            raw_bid = _MAC_WS_CACHE["send_cstr"](bid_ns, _MAC_WS_CACHE["sel_utf8"])
            if raw_bid:
                bundle = raw_bid.decode("utf-8", "replace")
        if bundle == OWN_BUNDLE_ID:
            return ("own", None)
        return ("app", pid) if pid > 0 else ("unknown", None)
    except Exception:  # noqa: BLE001 - fall back cleanly to lsappinfo
        return None


def _normal_row(width: float, height: float, layer: int | None) -> bool:
    return layer == 0 and width >= 200 and height >= 140


def _mac_front_window(pid: int | None) -> tuple[str, int, str | None, int, tuple[bool, ...]] | None:
    """Track ordinary windows within the driver's visible rows in WindowServer order."""
    handles = _mac_cg_handles()
    if handles is None:
        return None
    cg = handles["cg"]
    cf = handles["cf"]
    k_owner = handles["k_owner"]
    k_name = handles["k_name"]
    k_pid = handles["k_pid"]
    k_num = handles["k_num"]
    k_layer = handles["k_layer"]
    k_bounds = handles["k_bounds"]
    k_width = handles["k_width"]
    k_height = handles["k_height"]

    kCFStringEncodingUTF8 = 0x08000100
    kCFNumberSInt64Type = 4
    kCGWindowListOptionOnScreenOnly = 1
    kCGWindowListExcludeDesktopElements = 16
    kCFNumberFloat64Type = 6

    arr = cg.CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, 0)
    if not arr:
        return None

    def _cf_int(dictionary: int, key: int) -> int | None:
        val = cf.CFDictionaryGetValue(dictionary, key)
        if not val:
            return None
        out = ctypes.c_int64(0)
        return out.value if cf.CFNumberGetValue(val, kCFNumberSInt64Type, ctypes.byref(out)) else None

    def _cf_float(dictionary: int, key: int) -> float | None:
        val = cf.CFDictionaryGetValue(dictionary, key)
        if not val:
            return None
        out = ctypes.c_double(0.0)
        return out.value if cf.CFNumberGetValue(val, kCFNumberFloat64Type, ctypes.byref(out)) else None

    buf = ctypes.create_string_buffer(1024)

    def _cf_str(dictionary: int, key: int) -> str | None:
        val = cf.CFDictionaryGetValue(dictionary, key)
        if not val:
            return None
        if cf.CFStringGetCString(val, buf, len(buf), kCFStringEncodingUTF8):
            return buf.value.decode("utf-8", "replace").strip() or None
        return None

    found: tuple[str, int, str | None] | None = None
    rows: dict[str, list[bool]] = {}

    def record(entry: int, owner: str) -> bool:
        bounds = cf.CFDictionaryGetValue(entry, k_bounds)
        if not bounds or _cf_float(entry, handles["k_alpha"]) == 0:
            return False
        width, height = _cf_float(bounds, k_width), _cf_float(bounds, k_height)
        if width is None or height is None or min(width, height) <= 1:
            return False
        normal = _normal_row(width, height, _cf_int(entry, k_layer))
        rows.setdefault(owner.casefold(), []).append(normal)
        return normal

    try:
        count = cf.CFArrayGetCount(arr)
        for i in range(count):
            entry = cf.CFArrayGetValueAtIndex(arr, i)
            if not entry:
                continue
            owner = _cf_str(entry, k_owner)
            win_id = _cf_int(entry, k_num)
            if win_id is None or win_id <= 0 or not record(entry, owner or ""):
                continue
            if found is not None:
                continue
            if pid is not None:
                if _cf_int(entry, k_pid) != pid:
                    continue
            else:
                if not owner or owner.casefold() == OWN_PROGRAM:
                    continue
            title = _cf_str(entry, k_name)
            found = (owner or "", win_id, title)
    finally:
        cf.CFRelease(arr)
    if found is None:
        return None
    owner_name, win_id, title = found
    order = rows[owner_name.casefold()]
    return owner_name, win_id, title, sum(order), tuple(order) if False in order else ()


def _mac_front_state() -> tuple[str, int | None]:
    """Return ``('own', None)`` when openSkydive's bar is frontmost, ``('app', pid)`` for another app, or ``('unknown', None)``."""
    fast = _mac_nsworkspace_front()
    if fast is not None:
        return fast
    try:
        asn = _lsappinfo("front").strip()
        if not asn:
            return ("unknown", None)
        info = _lsappinfo("info", "-only", "pid", "-only", "bundleid", asn)
    except (OSError, subprocess.SubprocessError):
        return ("unknown", None)
    pid, bundle = _value(_PID.search(info)), _value(_BUNDLE_ID.search(info))
    if bundle == OWN_BUNDLE_ID:
        return ("own", None)
    return ("app", int(pid)) if pid else ("unknown", None)


def _mac_window_fields(hit: tuple) -> tuple[str, int, str | None, int | None, tuple[bool, ...]]:
    if len(hit) == 2:
        return hit[0], hit[1], None, None, ()
    if len(hit) == 3:
        return hit[0], hit[1], hit[2], None, ()
    return hit[0], hit[1], hit[2], hit[3], hit[4] if len(hit) == 5 else ()


def _mac_target_reader(foreground: Foreground | None) -> TargetReader:
    use_default = foreground is None or isinstance(foreground, MacForeground)
    fg = foreground if foreground is not None else MacForeground()

    def read() -> Target | None:
        if use_default:
            state, pid = _mac_front_state()
            if state == "unknown":
                return None
            hit = _mac_front_window(None if state == "own" else pid)
            if hit is None:
                return None
            owner, win_id, title, vis, rows = _mac_window_fields(hit)
            name = owner or (fg.name(pid) if pid is not None else None)
            if not name or name.casefold() == OWN_PROGRAM:
                return None
            return Target(app=name, window=win_id, title=title, visible_count=vis, mac_rows=rows)

        pid = fg.front()
        if pid is None:
            return None
        hit = _mac_front_window(pid)
        if hit is None:
            return None
        owner, win_id, title, vis, rows = _mac_window_fields(hit)
        name = fg.name(pid) or owner
        if not name:
            return None
        return Target(app=name, window=win_id, title=title, visible_count=vis, mac_rows=rows)

    return read


def _window_for_keys(user32, front: int) -> tuple[int, int | None] | None:
    """The window a command is for, and the small one of the browser's own that is in front of it."""
    window = browser_window(user32, front)
    if window is None or not instant_window(user32, window, is_cloaked):
        return None
    return int(window), None if window == front else int(front)


def _under_the_bar(user32, listed: list[Window]) -> Window | None:
    """The first window behind openSkydive's own. None when its program is not known, or a dialog of its own waits for an answer."""
    for window, title, program in listed:
        if program.casefold() != OWN_PROGRAM and instant_window(user32, window, is_cloaked):
            return (window, title, program) if program and user32.IsWindowEnabled(window) else None
    return None


def _win_target_reader() -> TargetReader | None:
    user32, kernel32 = _user32(), _kernel32()
    if user32 is None or kernel32 is None:
        return None
    _declare_show(user32, kernel32)
    show = WindowsShow(user32, kernel32)

    def _canonical(stem: str) -> str:
        return _WIN_BROWSER_DRIVER_NAMES.get(stem.casefold(), stem)

    def _window_title(hwnd: int) -> str | None:
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip() or None

    def read() -> Target | None:
        try:
            hwnd = user32.GetForegroundWindow()
            if hwnd:
                name = show._program(hwnd)
                if name and name.casefold() != OWN_PROGRAM:
                    if (found := _window_for_keys(user32, hwnd)) is None:
                        return None
                    window, small = found
                    return Target(app=_canonical(name), window=window, title=_window_title(window), program=name, small_window=small)
                if name and name.casefold() == OWN_PROGRAM:
                    if (found := _under_the_bar(user32, show._listed())) is None:
                        return None
                    win, title, prog = found
                    return Target(app=_canonical(prog), window=int(win), title=(title.strip() or None), program=prog)
            return None
        except (OSError, AttributeError, ValueError, TypeError):
            return None

    return read


_PROCESSES = Path("/proc")


def _linux_program(pid: int) -> str | None:
    """The name of the program that runs as ``pid``."""
    try:
        return (_PROCESSES / str(pid) / "comm").read_text(encoding="utf-8", errors="replace").strip() or None
    except OSError:
        return None


def _active_x11_window(display: x11.Display, local_host: str, active: list[int] | None) -> Target | None:
    if not active or not active[0]:
        return None
    win_id = int(active[0])
    machine = display.text(win_id, "WM_CLIENT_MACHINE")
    if machine is not None and _short_host(machine) != local_host:
        return None
    pids = display.cardinals(win_id, "_NET_WM_PID")
    if not pids or not (0 < pids[0] < 2 ** 31):
        return None
    name = _linux_program(int(pids[0]))
    if name is None:
        return None
    return Target(app=name, window=win_id, x11_pid=int(pids[0]), title="".join(display.texts(win_id, "_NET_WM_NAME")).strip() or None,
                  program=next(reversed(display.texts(win_id, "WM_CLASS")), None))


def _linux_target_reader() -> TargetReader | None:
    display = x11.open_display()
    if display is None:
        return None
    try:
        supported = display.cardinals(display.root, "_NET_SUPPORTED") or []
    except (OSError, ValueError):
        supported = []
    if not display.atom("_NET_ACTIVE_WINDOW") or display.atom("_NET_ACTIVE_WINDOW") not in supported:
        display.close()
        return None
    return X11Reader(display, _short_host(socket.gethostname()))


def _leaving_bar(active: list[int], target: Target | None) -> bool:
    return active == [0] or target is not None and target.app.casefold() == OWN_PROGRAM


@dataclass(frozen=True)
class X11Reader:
    display: x11.Display
    local_host: str

    def __call__(self) -> Target | None:
        return self._read(False)

    def for_request(self, expected: object) -> Target | None:
        match expected:
            case [window, pid] if type(window) is int and type(pid) is int:
                target = self._read(True)
                if target and (target.window, target.x11_pid) == (window, pid):
                    return target
        return None

    def _read(self, wait: bool) -> Target | None:
        try:
            active = self.display.cardinals(self.display.root, "_NET_ACTIVE_WINDOW")
            target = _active_x11_window(self.display, self.local_host, active)
            if wait and active and _leaving_bar(active, target):
                if not self.display.wait_for_switch(active[0], 0.2):
                    return None
                active = self.display.cardinals(self.display.root, "_NET_ACTIVE_WINDOW")
                target = _active_x11_window(self.display, self.local_host, active)
            return target if target and target.app.casefold() != OWN_PROGRAM else None
        except (OSError, ValueError):
            return None


def desktop_target_reader(
    platform: str | None = None,
    foreground: Foreground | None = None,
) -> TargetReader | None:
    """Best-effort OS foreground window reader returning concrete ``Target(app, window)``, or None."""
    plat = _platform_key(platform)
    if plat == "darwin":
        return _mac_target_reader(foreground)
    if plat == "win32":
        return _win_target_reader()
    if plat == "linux":
        return _linux_target_reader()
    return None
