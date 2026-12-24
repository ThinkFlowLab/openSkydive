"""Zero-model Instant fast path for finalized, strictly unambiguous browser tab and zoom commands.

Scope of the first milestone (#417):
- Matches only fresh, finalized requests on verified app/platform pairs (English and Chinese
  browser tab switching and zoom commands).
- Binds a concrete ``Target(app, window)`` before choosing the shortcut and rechecks it after
  any confirmation or pause: switching even between two windows of the same browser aborts
  dispatch instead of sending the shortcut to the newly focused window.
- Uses directed ``computer.app(...).press_key(...)`` input only; never falls back to global
  ``computer.press_key(...)`` (which ``Authorizer`` rejects on an unaimed run) and never runs
  untargeted scrolling.
- Prefers false negatives (fall back to the planner before committing) over false positives.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from typing import Callable, Mapping

from . import code_check
from .foreground import (
    Foreground,
    MacForeground,
    OWN_BUNDLE_ID,
    OWN_PROGRAM,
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
from .gate import takes_over_input
from .plan_steps import _RISKY_CHORDS, normalize_chord
from .scope import OneApp, Scope

SWITCH = "OPENSKYDIVE_INSTANT"
MAX_CHARS = 80
VERIFIED_PLATFORMS = frozenset({"darwin", "win32", "linux"})

# Verified web browsers whose tab-switch (Ctrl+Tab / Ctrl+Shift+Tab) and zoom
# (Cmd/Ctrl + = / - / 0) bindings are standard across macOS, Windows and Linux.
_BROWSER_NAMES = frozenset({
    "chrome",
    "google chrome",
    "chromium",
    "msedge",
    "edge",
    "microsoft edge",
    "safari",
    "safari浏览器",
    "firefox",
    "mozilla firefox",
    "brave",
    "brave browser",
    "arc",
    "orion",
    "zen",
    "zen browser",
    "opera",
    "vivaldi",
    "duckduckgo",
    "librewolf",
    "tor browser",
    "mullvad browser",
    "waterfox",
    "floorp",
    "sigmaos",
    "dia",
    "comet",
    "thorium",
    "yandex",
    "whale",
    "naver whale",
    "epiphany",
    "gnome web",
    "konqueror",
    "qqbrowser",
    "qq browser",
    "360chrome",
})

_BROWSER_FAMILY = re.compile(
    r"^(?:google\s+chrome|chromium|microsoft\s+edge|mozilla\s+firefox|firefox|safari|brave(?:\s+browser)?|opera)"
    r"(?:\s.*)?$"
)

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

# Guardrails: any negation, question, or compound-task cue forces fallback to the planner.
_NEGATION_EN = re.compile(
    r"\b(?:don't|dont|do\s+not|not|never|no|cancel|stop|avoid|why|how|what|when|where)\b|\?",
    re.IGNORECASE,
)
_NEGATION_ZH = re.compile(r"[不别別勿没沒吗嗎呢吧么麼？?]|怎么|为什么|为何|禁止|取消|停止")
_TASKY_EN = re.compile(
    r"\b(?:and|then|into|onto|with|for|from|about|after|before|until|so|that|which|if|to)\b|[,;:!]",
    re.IGNORECASE,
)
_TASKY_ZH = re.compile(
    r"然后|接着|并且|而且|顺便|查一下|搜一下|搜索|发送|发给|删除|购买|付款|支付|提交|点击|[，,；;：:！!、]"
)

_POLITE_PREFIX = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|hey\s+openskydive|openskydive)\s+|(?:请|麻烦|帮我)\s*)+",
    re.IGNORECASE,
)
_POLITE_SUFFIX = re.compile(r"(?:\s+please|\s*一下)?[.。]*$", re.IGNORECASE)

# First-PR grammar: exact English and Chinese browser tab switching & zoom only.
_EN_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.IGNORECASE)
_EN_ZOOM = re.compile(r"^zoom\s+(in|out|reset)$|^reset\s+zoom$", re.IGNORECASE)
_ZH_TAB = re.compile(r"^(?:切换?到?|切到?)?(下|上)一个?(?:标签页?|tab)$", re.IGNORECASE)
_ZH_ZOOM = re.compile(r"^(放大|缩小)(?:页面|视图)?$|^(恢复默认大小|重置缩放|恢复缩放)$")


@dataclass(frozen=True)
class Target:
    """A concrete desktop window bound before choosing and dispatching an instant shortcut.

    ``app`` is the app name as the driver knows it (e.g. ``"Google Chrome"``).
    ``window`` is an OS window identifier (CGWindowNumber on macOS, HWND on Windows, XID on Linux)
    so switching between two windows of the same browser is detected and aborts dispatch.
    ``driver_window`` is an optional driver window index passed to ``App.press_key(..., window=N)``.
    """

    app: str
    window: int | str
    driver_window: int | None = None


TargetReader = Callable[[], Target | None]


@dataclass(frozen=True)
class Intent:
    """A parsed zero-model browser intent before target/platform code generation."""

    action: str  # "next_tab" | "prev_tab" | "zoom_in" | "zoom_out" | "zoom_reset"
    cjk: bool = False


@dataclass(frozen=True)
class InstantStep:
    """One verified, target-bound desktop step produced without calling a model."""

    action: str
    title: str
    code: str
    summary: str
    dry_summary: str
    skipped_summary: str
    target: Target
    risky: bool = False


def enabled(env: Mapping[str, str]) -> bool:
    """On by default unless OPENSKYDIVE_INSTANT=0."""
    return (env.get(SWITCH) or "").strip() != "0"


def _platform_key(platform: str | None) -> str:
    raw = (platform or sys.platform).casefold()
    if raw.startswith("linux"):
        return "linux"
    return raw


def is_browser(app: str | None) -> bool:
    """Whether ``app`` is a known web browser where tab and zoom shortcuts are verified."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.(?:exe|app)$", "", app.strip().casefold()).strip()
    return bool(name) and (name in _BROWSER_NAMES or bool(_BROWSER_FAMILY.match(name)))


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text).replace("’", "'").strip()
    return re.sub(r"\s+", " ", s)


def _strip_polite(text: str) -> str:
    s = _POLITE_PREFIX.sub("", text).strip()
    stripped = _POLITE_SUFFIX.sub("", s).strip()
    return stripped or s


def _is_excluded(text: str) -> bool:
    if not text or "\n" in text or "\r" in text or len(text) > MAX_CHARS:
        return True
    if _NEGATION_EN.search(text) or _NEGATION_ZH.search(text):
        return True
    if _TASKY_ZH.search(text):
        return True
    if _TASKY_EN.search(text):
        # Allow exact "go/switch to (the) next/previous tab" while keeping "to" blocked everywhere else.
        cleaned = _strip_polite(text).casefold()
        if not _EN_TAB.match(cleaned):
            return True
    return False


def match(text: str) -> Intent | None:
    """Return a strictly matched browser tab/zoom ``Intent``, or ``None`` to fall back to the planner."""
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or "\n" in raw or "\r" in raw or len(raw) > MAX_CHARS:
        return None
    norm = _normalize(raw)
    if _is_excluded(norm):
        return None
    cleaned = _strip_polite(norm)
    if not cleaned:
        return None

    cjk = bool(_CJK.search(norm))
    low = cleaned.casefold()

    if m := _EN_TAB.match(low):
        action = "next_tab" if m.group(1) == "next" else "prev_tab"
        return Intent(action, cjk=cjk)
    if m := _ZH_TAB.match(cleaned):
        action = "next_tab" if m.group(1) == "下" else "prev_tab"
        return Intent(action, cjk=cjk)

    if m := _EN_ZOOM.match(low):
        sub = m.group(1)
        action = "zoom_reset" if (sub is None or sub == "reset") else f"zoom_{sub}"
        return Intent(action, cjk=cjk)
    if m := _ZH_ZOOM.match(cleaned):
        action = "zoom_reset" if m.group(2) else ("zoom_in" if m.group(1) == "放大" else "zoom_out")
        return Intent(action, cjk=cjk)

    return None


def _chord(action: str, platform: str) -> str:
    mod = "cmd" if platform == "darwin" else "ctrl"
    return {
        "next_tab": "ctrl+tab",
        "prev_tab": "ctrl+shift+tab",
        "zoom_in": f"{mod}+=",
        "zoom_out": f"{mod}+-",
        "zoom_reset": f"{mod}+0",
    }[action]


_LABELS_EN: dict[str, tuple[str, str]] = {
    "next_tab": ("Switch to next tab", "Switched to the next tab."),
    "prev_tab": ("Switch to previous tab", "Switched to the previous tab."),
    "zoom_in": ("Zoom in", "Zoomed in."),
    "zoom_out": ("Zoom out", "Zoomed out."),
    "zoom_reset": ("Reset zoom", "Reset zoom."),
}

_LABELS_ZH: dict[str, tuple[str, str]] = {
    "next_tab": ("切换到下一个标签页", "已切换到下一个标签页。"),
    "prev_tab": ("切换到上一个标签页", "已切换到上一个标签页。"),
    "zoom_in": ("放大页面", "已放大。"),
    "zoom_out": ("缩小页面", "已缩小。"),
    "zoom_reset": ("恢复默认大小", "已恢复默认大小。"),
}


def _use_zh(intent: Intent, language: str | None) -> bool:
    if language:
        return "chinese" in language.casefold() or "中文" in language
    return intent.cjk


def target_matches(bound: Target, current: Target | None, scope: Scope) -> str | None:
    """Verify ``current`` still names the exact ``bound`` window and honors ``scope``; else return refusal note."""
    if current is None:
        return "Not run: the target window could not be verified before sending the shortcut."
    if current.app.casefold() != bound.app.casefold() or current.window != bound.window:
        return "Not run: the target window changed before the shortcut was sent."
    if isinstance(scope, OneApp) and current.app.casefold() != scope.name.casefold():
        return "Not run: Private mode shares another app than the target window."
    return None


def build_step(
    intent: Intent,
    *,
    target: Target | None,
    scope: Scope,
    platform: str | None = None,
    language: str | None = None,
) -> InstantStep | None:
    """Build a directed, scope-checked ``InstantStep`` bound to ``target``, or ``None`` to fall back."""
    plat = _platform_key(platform)
    if plat not in VERIFIED_PLATFORMS:
        return None
    if target is None or not target.app.strip() or target.window is None or target.window == "":
        return None

    app_name = target.app.strip()
    if isinstance(scope, OneApp):
        if not scope.name or app_name.casefold() != scope.name.casefold():
            return None
        # Use the exact shared app name expected by OneApp._binds_app.
        app_name = scope.name

    if not is_browser(app_name):
        return None

    chord = _chord(intent.action, plat)
    if target.driver_window is not None:
        code = (
            f"computer.app({json.dumps(app_name, ensure_ascii=False)})"
            f".press_key({json.dumps(chord)}, window={int(target.driver_window)})"
        )
    else:
        code = f"computer.app({json.dumps(app_name, ensure_ascii=False)}).press_key({json.dumps(chord)})"

    # Hard invariants: directed app input only (never global takeover), passes Private mode and code_check.
    if takes_over_input(code) or scope.refusal(code) is not None or code_check.check(code) is not None:
        return None

    zh = _use_zh(intent, language)
    labels = _LABELS_ZH if zh else _LABELS_EN
    title, summary = labels[intent.action]
    dry_summary = f"预览完成：{title}（未执行）。" if zh else f"Dry run: {title} (nothing clicked or pressed)."
    skipped_summary = f"已跳过：{title}。" if zh else f"Skipped: {title}."
    risky = normalize_chord(chord) in _RISKY_CHORDS

    bound = Target(app=app_name, window=target.window, driver_window=target.driver_window)
    return InstantStep(
        action=intent.action,
        title=title,
        code=code,
        summary=summary,
        dry_summary=dry_summary,
        skipped_summary=skipped_summary,
        target=bound,
        risky=risky,
    )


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


def _mac_front_window(pid: int | None) -> tuple[str, int] | None:
    """Return ``(owner_name, CGWindowNumber)`` for the frontmost on-screen layer-0 window.

    When ``pid`` is an integer, only a layer-0 window owned by ``pid`` matches.
    When ``pid`` is ``None`` (openSkydive's own bar is focused), returns the topmost non-openSkydive
    layer-0 window on the current Space.
    """
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    except OSError:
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

    kCFStringEncodingUTF8 = 0x08000100
    kCFNumberSInt64Type = 4
    kCGWindowListOptionOnScreenOnly = 1
    kCGWindowListExcludeDesktopElements = 16

    k_owner = cf.CFStringCreateWithCString(None, b"kCGWindowOwnerName", kCFStringEncodingUTF8)
    k_pid = cf.CFStringCreateWithCString(None, b"kCGWindowOwnerPID", kCFStringEncodingUTF8)
    k_num = cf.CFStringCreateWithCString(None, b"kCGWindowNumber", kCFStringEncodingUTF8)
    k_layer = cf.CFStringCreateWithCString(None, b"kCGWindowLayer", kCFStringEncodingUTF8)
    arr = cg.CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, 0)
    if not arr:
        for key in (k_owner, k_pid, k_num, k_layer):
            if key:
                cf.CFRelease(key)
        return None

    def _cf_int(dictionary: int, key: int) -> int | None:
        val = cf.CFDictionaryGetValue(dictionary, key)
        if not val:
            return None
        out = ctypes.c_int64(0)
        return out.value if cf.CFNumberGetValue(val, kCFNumberSInt64Type, ctypes.byref(out)) else None

    buf = ctypes.create_string_buffer(512)

    def _cf_str(dictionary: int, key: int) -> str | None:
        val = cf.CFDictionaryGetValue(dictionary, key)
        if not val:
            return None
        if cf.CFStringGetCString(val, buf, len(buf), kCFStringEncodingUTF8):
            return buf.value.decode("utf-8", "replace").strip() or None
        return None

    found: tuple[str, int] | None = None
    try:
        count = cf.CFArrayGetCount(arr)
        for i in range(count):
            entry = cf.CFArrayGetValueAtIndex(arr, i)
            if not entry:
                continue
            if _cf_int(entry, k_layer) != 0:
                continue
            owner = _cf_str(entry, k_owner)
            if pid is not None:
                if _cf_int(entry, k_pid) != pid:
                    continue
            else:
                if not owner or owner.casefold() == OWN_PROGRAM:
                    continue
            win_id = _cf_int(entry, k_num)
            if win_id is not None and win_id > 0:
                found = (owner or "", win_id)
                break
    finally:
        cf.CFRelease(arr)
        for key in (k_owner, k_pid, k_num, k_layer):
            if key:
                cf.CFRelease(key)
    return found


def _mac_front_state() -> tuple[str, int | None]:
    """Return ``('own', None)`` when openSkydive's bar is frontmost, ``('app', pid)`` for another app, or ``('unknown', None)``."""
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
            owner, win_id = hit
            name = owner or (fg.name(pid) if pid is not None else None)
            if not name or name.casefold() == OWN_PROGRAM:
                return None
            return Target(app=name, window=win_id)

        pid = fg.front()
        if pid is None:
            return None
        hit = _mac_front_window(pid)
        if hit is None:
            return None
        owner, win_id = hit
        name = fg.name(pid) or owner
        if not name:
            return None
        return Target(app=name, window=win_id)

    return read


def _win_target_reader() -> TargetReader | None:
    user32, kernel32 = _user32(), _kernel32()
    if user32 is None or kernel32 is None:
        return None
    _declare_show(user32, kernel32)
    show = WindowsShow(user32, kernel32)

    def _canonical(stem: str) -> str:
        return _WIN_BROWSER_DRIVER_NAMES.get(stem.casefold(), stem)

    def read() -> Target | None:
        try:
            hwnd = user32.GetForegroundWindow()
            if hwnd:
                name = show._program(hwnd)
                if name and name.casefold() != OWN_PROGRAM:
                    return Target(app=_canonical(name), window=int(hwnd))
                if name and name.casefold() == OWN_PROGRAM:
                    for win, _title, prog in show._listed():
                        if prog and prog.casefold() != OWN_PROGRAM:
                            return Target(app=_canonical(prog), window=int(win))
            return None
        except (OSError, AttributeError, ValueError, TypeError):
            return None

    return read


def _linux_target_reader() -> TargetReader | None:
    from . import x11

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
    local_host = _short_host(socket.gethostname())

    def read() -> Target | None:
        try:
            active = display.cardinals(display.root, "_NET_ACTIVE_WINDOW")
            if not active or not active[0]:
                return None
            win_id = int(active[0])
            machine = display.text(win_id, "WM_CLIENT_MACHINE")
            if machine is not None and _short_host(machine) != local_host:
                return None
            pids = display.cardinals(win_id, "_NET_WM_PID")
            if not pids or not (0 < pids[0] < 2 ** 31):
                return None
            pid = int(pids[0])
            comm_path = f"/proc/{pid}/comm"
            if not os.path.exists(comm_path):
                return None
            with open(comm_path, encoding="utf-8", errors="replace") as fh:
                name = fh.read().strip()
            if not name or name.casefold() == OWN_PROGRAM:
                return None
            return Target(app=name, window=win_id)
        except (OSError, ValueError):
            return None

    return read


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
