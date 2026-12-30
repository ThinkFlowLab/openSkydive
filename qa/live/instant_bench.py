"""Isolated live-browser benchmark for the zero-model Instant fast path (#513).

Launches an isolated Chrome instance with two browser windows on distinct loopback origins
(distractor W1 on ``localhost`` and frontmost target W2 on ``127.0.0.1``) pointed at a local HTTP
fixture server (zero external network). Each fixture tab reports ``visibilitychange`` +
``requestAnimationFrame`` (for tab switches) and ``resize`` + ``requestAnimationFrame`` (for zoom
changes) back to the same Python process so the loopback fixture-event latency (an approximation of
visible change) is measured on the same ``time.perf_counter`` clock independently of ``done``.

Safety and isolation invariants:
- Binds strictly to the isolated browser process PID and W2 OS window ID at startup; re-verifies
  that exact identity before every sample and immediately before dispatch, aborting with zero
  writes if focus leaves W2 (even to another window of the same browser).
- Never deletes existing files under ``--out``; writes each run into a unique ``run-*`` subdirectory.
- Verifies expected tab direction, zoom direction, and zoom reset baseline rather than accepting
  any event of the same kind.
- Tracks bridge completion, dispatch outcome, and observed browser effect separately, saves the
  report, and exits nonzero on any safety failure, wrong-window action, or unexpected outcome.

Usage (from repo root, after local setup with Accessibility granted to Jiuwen CUA.app):
    bridge/.venv/bin/python -u qa/live/instant_bench.py --samples 20 --out /tmp/instant-bench
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import http.server
import json
import os
import platform
import secrets
import shutil
import socketserver
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

# Allow running directly as ``bridge/.venv/bin/python qa/live/instant_bench.py``.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BRIDGE_DIR = _REPO_ROOT / "bridge"
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))

from openskydive_bridge.driver import Desktop, Driving
from openskydive_bridge.instant import InstantTiming, Target, TargetReader, desktop_target_reader
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.real_desktop import ComputerUseDesktop
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

W2_TABS: tuple[str, ...] = ("T1", "T2", "T3")


@dataclass(frozen=True)
class BrowserEvent:
    ts: float
    win: str
    tab: str
    kind: str  # "ready" | "tab_visible" | "zoom_changed"
    dpr: float | None = None
    width: int | None = None
    visible: bool | None = None


@dataclass
class BrowserState:
    """Observed state of target window W2 used to verify direction and reset baseline."""

    active_tab: str = "T3"
    base_dpr: float = 1.0
    base_width: int = 680
    cur_dpr: float = 1.0
    cur_width: int = 680


@dataclass(frozen=True)
class EffectCheck:
    """Outcome of matching observed loopback browser events against the requested action."""

    effect_status: str  # "matched" | "no_op" | "wrong_effect"
    visible_effect_ms: float | None
    wrong_window_events: int
    observed_tab: str | None = None
    observed_dpr: float | None = None
    observed_width: int | None = None
    expected_detail: str = ""


_PAGE_HTML = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>InstantBench {win}-{tab}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, sans-serif;
      padding: 40px;
      background: {bg};
      color: #111;
    }}
    h1 {{ font-size: 36px; }}
  </style>
</head>
<body>
  <h1>InstantBench {win} / {tab}</h1>
  <p id="status">Loaded</p>
  <script>
    const WIN = {win_json};
    const TAB = {tab_json};
    let lastDpr = window.devicePixelRatio || 1;
    let lastWidth = window.innerWidth || 0;
    let zoomPending = false;

    function send(kind, extra) {{
      const params = new URLSearchParams({{ win: WIN, tab: TAB, kind: kind, ...extra }});
      fetch('/event?' + params.toString(), {{ method: 'POST', keepalive: true }}).catch(() => {{}});
    }}

    document.addEventListener('visibilitychange', () => {{
      if (document.visibilityState === 'visible') {{
        requestAnimationFrame(() => {{
          send('tab_visible', {{
            dpr: String(window.devicePixelRatio || 1),
            width: String(window.innerWidth || 0),
            visible: '1',
          }});
        }});
      }}
    }});

    function checkZoom() {{
      const dpr = window.devicePixelRatio || 1;
      const w = window.innerWidth || 0;
      if (Math.abs(dpr - lastDpr) > 0.001 || Math.abs(w - lastWidth) >= 2) {{
        lastDpr = dpr;
        lastWidth = w;
        if (!zoomPending) {{
          zoomPending = true;
          requestAnimationFrame(() => {{
            zoomPending = false;
            send('zoom_changed', {{
              dpr: String(window.devicePixelRatio || 1),
              width: String(window.innerWidth || 0),
              visible: document.visibilityState === 'visible' ? '1' : '0',
            }});
          }});
        }}
      }}
    }}

    window.addEventListener('resize', checkZoom);
    if (window.visualViewport) {{
      window.visualViewport.addEventListener('resize', checkZoom);
    }}

    window.addEventListener('DOMContentLoaded', () => {{
      lastDpr = window.devicePixelRatio || 1;
      lastWidth = window.innerWidth || 0;
      send('ready', {{
        dpr: String(lastDpr),
        width: String(lastWidth),
        visible: document.visibilityState === 'visible' ? '1' : '0',
      }});
    }});
  </script>
</body>
</html>
"""

_COLORS = {
    "A": "#f3f4f6",
    "B": "#e5e7eb",
    "T1": "#dbeafe",
    "T2": "#dcfce7",
    "T3": "#fef3c7",
}


class FixtureServer:
    """Loopback HTTP server recording browser visibility/zoom paint events on the local monotonic clock."""

    def __init__(self) -> None:
        self.events: list[BrowserEvent] = []
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._httpd: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def start(self) -> int:
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/page":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                win = (qs.get("win") or ["W0"])[0]
                tab = (qs.get("tab") or ["T0"])[0]
                html = _PAGE_HTML.format(
                    win=win,
                    tab=tab,
                    bg=_COLORS.get(tab, "#ffffff"),
                    win_json=json.dumps(win),
                    tab_json=json.dumps(tab),
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

            def do_POST(self) -> None:
                ts = time.perf_counter()
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/event":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                win = (qs.get("win") or [""])[0]
                tab = (qs.get("tab") or [""])[0]
                kind = (qs.get("kind") or [""])[0]
                raw_dpr = (qs.get("dpr") or [""])[0]
                raw_w = (qs.get("width") or [""])[0]
                raw_vis = (qs.get("visible") or [""])[0]
                try:
                    dpr = float(raw_dpr) if raw_dpr else None
                except ValueError:
                    dpr = None
                try:
                    width = int(float(raw_w)) if raw_w else None
                except ValueError:
                    width = None
                visible = True if raw_vis == "1" else (False if raw_vis == "0" else None)
                ev = BrowserEvent(ts=ts, win=win, tab=tab, kind=kind, dpr=dpr, width=width, visible=visible)
                server.record(ev)
                self.send_response(204)
                self.end_headers()

        class ReusableTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._httpd = ReusableTCPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def record(self, ev: BrowserEvent) -> None:
        with self._cond:
            self.events.append(ev)
            self._cond.notify_all()

    def url(self, win: str, tab: str, *, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self.port}/page?win={win}&tab={tab}"

    def cursor(self) -> int:
        with self._lock:
            return len(self.events)

    def since(self, cursor: int) -> list[BrowserEvent]:
        with self._lock:
            return list(self.events[cursor:])

    def wait_for(
        self,
        cursor: int,
        *,
        win: str,
        kind: str,
        timeout_s: float = 1.5,
    ) -> BrowserEvent | None:
        deadline = time.perf_counter() + timeout_s
        with self._cond:
            while True:
                for ev in self.events[cursor:]:
                    if ev.win == win and ev.kind == kind:
                        return ev
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return None
                self._cond.wait(timeout=min(remaining, 0.05))

    def wait_ready(self, expected: set[tuple[str, str]], timeout_s: float = 15.0) -> bool:
        deadline = time.perf_counter() + timeout_s
        with self._cond:
            while True:
                seen = {(ev.win, ev.tab) for ev in self.events if ev.kind == "ready"}
                if expected.issubset(seen):
                    return True
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=min(remaining, 0.1))

    def initial_w2_state(self) -> BrowserState:
        """Infer initial active tab and zoom baseline for W2 from recorded ready/tab_visible events."""
        with self._lock:
            w2_events = [e for e in self.events if e.win == "W2" and e.kind in ("ready", "tab_visible")]
        visible_events = [e for e in w2_events if e.visible is True]
        chosen = visible_events[-1] if visible_events else (w2_events[-1] if w2_events else None)
        if chosen is None:
            return BrowserState()
        dpr = chosen.dpr if chosen.dpr is not None else 1.0
        width = chosen.width if chosen.width is not None else 680
        tab = chosen.tab if chosen.tab in W2_TABS else "T3"
        return BrowserState(active_tab=tab, base_dpr=dpr, base_width=width, cur_dpr=dpr, cur_width=width)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


class FailIfCalledPlanner:
    """Planner stub that fails immediately if any Instant command falls back to a model."""

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, query: str, conversation_id: str, on_event, authorize) -> str:
        self.calls += 1
        raise AssertionError(f"Planner should not be called on Instant command (call #{self.calls})")

    async def close(self) -> None:
        return


def allocate_run_dir(out_dir: Path) -> Path:
    """Create a unique per-run subdirectory under ``out_dir`` without deleting any existing files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    for _ in range(16):
        candidate = out_dir / f"run-{stamp}-{os.getpid()}-{secrets.token_hex(3)}"
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(f"Could not allocate a unique run directory under {out_dir}")


def window_owner_pid(window_id: int | str) -> int | None:
    """Return the OS owner PID of ``window_id`` on macOS/Windows, or None when unavailable."""
    try:
        win_num = int(window_id)
    except (TypeError, ValueError):
        return None
    if sys.platform == "darwin":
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
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [c_void_p, ctypes.c_long, c_void_p]
        cf.CFRelease.argtypes = [c_void_p]
        k_num = cf.CFStringCreateWithCString(None, b"kCGWindowNumber", 0x08000100)
        k_pid = cf.CFStringCreateWithCString(None, b"kCGWindowOwnerPID", 0x08000100)
        arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
        if not arr:
            for key in (k_num, k_pid):
                if key:
                    cf.CFRelease(key)
            return None
        try:
            count = cf.CFArrayGetCount(arr)
            for i in range(count):
                entry = cf.CFArrayGetValueAtIndex(arr, i)
                if not entry:
                    continue
                val_num = cf.CFDictionaryGetValue(entry, k_num)
                if not val_num:
                    continue
                out_num = ctypes.c_int64(0)
                if not cf.CFNumberGetValue(val_num, 4, ctypes.byref(out_num)) or out_num.value != win_num:
                    continue
                val_pid = cf.CFDictionaryGetValue(entry, k_pid)
                if not val_pid:
                    return None
                out_pid = ctypes.c_int64(0)
                return int(out_pid.value) if cf.CFNumberGetValue(val_pid, 4, ctypes.byref(out_pid)) else None
        finally:
            cf.CFRelease(arr)
            for key in (k_num, k_pid):
                if key:
                    cf.CFRelease(key)
        return None
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(ctypes.c_void_p(win_num), ctypes.byref(pid))
            return int(pid.value) if pid.value else None
        except (OSError, AttributeError):
            return None
    return None


def matches_bound_window(
    current: Target | None,
    *,
    bound: Target,
    expected_pid: int | None = None,
    pid_reader: Callable[[int | str], int | None] | None = None,
) -> bool:
    """Strictly verify ``current`` is the exact bound isolated browser window (and process PID when available)."""
    if current is None:
        return False
    if current.app.casefold() != bound.app.casefold():
        return False
    if current.window != bound.window:
        return False
    if expected_pid is not None and pid_reader is not None:
        owner = pid_reader(current.window)
        if owner != expected_pid:
            return False
    return True


def expected_tab_after(current_tab: str, action: str, tabs: tuple[str, ...] = W2_TABS) -> str:
    """Return the exact expected W2 tab after ``next_tab`` or ``prev_tab``."""
    idx = tabs.index(current_tab) if current_tab in tabs else 0
    step = 1 if action == "next_tab" else -1
    return tabs[(idx + step) % len(tabs)]


def evaluate_effect(
    action: str,
    *,
    state: BrowserState,
    events_after: list[BrowserEvent],
    t_submit: float,
    tabs: tuple[str, ...] = W2_TABS,
) -> EffectCheck:
    """Validate observed loopback browser events against expected tab direction, zoom direction, or reset baseline.

    Mutates ``state`` with the newly observed W2 tab/zoom values so subsequent samples track actual state.
    """
    wrong_window = sum(1 for e in events_after if e.win != "W2" and e.kind in ("tab_visible", "zoom_changed"))

    if action in ("next_tab", "prev_tab"):
        expected = expected_tab_after(state.active_tab, action, tabs)
        w2_vis = [e for e in events_after if e.win == "W2" and e.kind == "tab_visible"]
        if not w2_vis:
            return EffectCheck("no_op", None, wrong_window, expected_detail=f"expected tab {expected}")
        first = w2_vis[0]
        latest = w2_vis[-1]
        if latest.tab in tabs:
            state.active_tab = latest.tab
        if latest.dpr is not None:
            state.cur_dpr = latest.dpr
        if latest.width is not None:
            state.cur_width = latest.width
        if first.tab == expected:
            return EffectCheck(
                "matched",
                round((first.ts - t_submit) * 1000.0, 1),
                wrong_window,
                observed_tab=first.tab,
                observed_dpr=first.dpr,
                observed_width=first.width,
                expected_detail=f"expected tab {expected}",
            )
        return EffectCheck(
            "wrong_effect",
            None,
            wrong_window,
            observed_tab=first.tab,
            observed_dpr=first.dpr,
            observed_width=first.width,
            expected_detail=f"expected tab {expected}, got {first.tab}",
        )

    w2_zoom = [e for e in events_after if e.win == "W2" and e.kind == "zoom_changed"]
    if not w2_zoom:
        return EffectCheck("no_op", None, wrong_window, expected_detail=f"expected {action}")

    before_dpr = state.cur_dpr
    before_width = state.cur_width
    matched_ev: BrowserEvent | None = None
    for ev in w2_zoom:
        if action == "zoom_in":
            dpr_up = ev.dpr is not None and ev.dpr > before_dpr + 0.001
            width_down = ev.width is not None and ev.width < before_width - 1
            if dpr_up or width_down:
                matched_ev = ev
                break
        elif action == "zoom_out":
            dpr_down = ev.dpr is not None and ev.dpr < before_dpr - 0.001
            width_up = ev.width is not None and ev.width > before_width + 1
            if dpr_down or width_up:
                matched_ev = ev
                break
        elif action == "zoom_reset":
            dpr_ok = ev.dpr is not None and abs(ev.dpr - state.base_dpr) <= 0.01
            width_ok = ev.width is None or abs(ev.width - state.base_width) <= 2
            changed_from_before = (
                (ev.dpr is not None and abs(ev.dpr - before_dpr) > 0.001)
                or (ev.width is not None and abs(ev.width - before_width) >= 2)
            )
            if dpr_ok and width_ok and changed_from_before:
                matched_ev = ev
                break

    latest = w2_zoom[-1]
    if latest.dpr is not None:
        state.cur_dpr = latest.dpr
    if latest.width is not None:
        state.cur_width = latest.width

    if matched_ev is not None:
        return EffectCheck(
            "matched",
            round((matched_ev.ts - t_submit) * 1000.0, 1),
            wrong_window,
            observed_tab=matched_ev.tab,
            observed_dpr=matched_ev.dpr,
            observed_width=matched_ev.width,
            expected_detail=f"{action} from dpr={before_dpr:.3f}",
        )
    return EffectCheck(
        "wrong_effect",
        None,
        wrong_window,
        observed_tab=latest.tab,
        observed_dpr=latest.dpr,
        observed_width=latest.width,
        expected_detail=(
            f"{action} expected change from dpr={before_dpr:.3f} (base={state.base_dpr:.3f}), "
            f"got dpr={latest.dpr} width={latest.width}"
        ),
    )


def _activate_pid_macos(pid: int) -> None:
    """Bring the isolated Chrome benchmark process to front once at launch (no AppleScript/System Events)."""
    if sys.platform != "darwin":
        return
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    cls = objc.objc_getClass(b"NSRunningApplication")
    sel_with_pid = objc.sel_registerName(b"runningApplicationWithProcessIdentifier:")
    sel_activate = objc.sel_registerName(b"activateWithOptions:")
    send_pid = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(
        ("objc_msgSend", objc)
    )
    send_act = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(
        ("objc_msgSend", objc)
    )
    app = send_pid(cls, sel_with_pid, int(pid))
    if app:
        send_act(app, sel_activate, 2)  # NSApplicationActivateIgnoringOtherApps


def _find_chrome() -> str:
    if sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    elif sys.platform == "win32":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
    else:
        candidates = [shutil.which("google-chrome") or "", shutil.which("chromium") or ""]
    for path in candidates:
        if path and Path(path).exists():
            return path
    raise RuntimeError("Could not find a local Chrome/Chromium browser binary for isolated testing.")


def _launch_isolated_chrome(server: FixtureServer) -> tuple[subprocess.Popen[bytes], Path]:
    chrome = _find_chrome()
    profile = Path(tempfile.mkdtemp(prefix="openskydive-instant-bench-"))
    common_flags = [
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]
    # Launch distractor window W1 on a distinct origin (localhost) so Chrome's per-origin zoom sync
    # never triggers resize events on W1 when zooming W2 (127.0.0.1).
    proc = subprocess.Popen(
        [
            chrome,
            *common_flags,
            "--new-window",
            "--window-position=40,80",
            "--window-size=640,560",
            server.url("W1", "A", host="localhost"),
            server.url("W1", "B", host="localhost"),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not server.wait_ready({("W1", "A"), ("W1", "B")}, timeout_s=15.0):
        seen = sorted({(e.win, e.tab, e.kind) for e in server.events})
        raise RuntimeError(f"Isolated Chrome window W1 did not become ready in time (seen={seen}).")

    # Open frontmost target window W2 (right side of screen, 3 tabs)
    subprocess.Popen(
        [
            chrome,
            *common_flags,
            "--new-window",
            "--window-position=720,80",
            "--window-size=680,560",
            server.url("W2", "T1"),
            server.url("W2", "T2"),
            server.url("W2", "T3"),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not server.wait_ready({("W2", "T1"), ("W2", "T2"), ("W2", "T3")}, timeout_s=15.0):
        seen = sorted({(e.win, e.tab, e.kind) for e in server.events})
        raise RuntimeError(f"Isolated Chrome window W2 did not become ready in time (seen={seen}).")

    # Opening W2 second with the same --user-data-dir leaves W2 frontmost without touching any existing Chrome instance.
    _activate_pid_macos(proc.pid)
    time.sleep(0.6)
    return proc, profile


def _window_in_front(read: TargetReader, tries: int) -> Target:
    """The benchmark's own window, once the system has brought it in front of the other one."""
    found: Target | None = None
    for _ in range(tries):
        found = read()
        if found is not None and found.window not in (None, "") and (found.title is None or found.title.startswith("InstantBench W2-")):
            return found
        time.sleep(0.1)
    raise RuntimeError(f"Expected frontmost isolated W2 browser window, got: {found!r}")


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 1)


def _sample_is_unexpected(sample: Mapping[str, Any]) -> bool:
    if "unexpected_outcome" in sample:
        return bool(sample["unexpected_outcome"])
    bridge = sample.get("bridge_outcome", "done")
    dispatch = sample.get("dispatch_outcome", sample.get("outcome"))
    return bridge != "done" or dispatch not in ("verified", "sent")


def _sample_failed(sample: Mapping[str, Any]) -> bool:
    if sample.get("failed"):
        return True
    if _sample_is_unexpected(sample):
        return True
    if sample.get("effect_status") in ("wrong_effect", "setup_failed", "not_dispatched"):
        return True
    return int(sample.get("wrong_window_events", 0)) > 0


def _summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    def col(key: str) -> list[float]:
        return [float(s[key]) for s in samples if s.get(key) is not None]

    fields = (
        "visible_effect_ms",
        "submit_to_done_ms",
        "fixture_to_done_ms",
        "total_ms",
        "target_lookup_ms",
        "build_step_ms",
        "authorize_ms",
        "recheck_ms",
        "driver_call_ms",
        "cua_window_lookup_ms",
        "cua_input_ms",
        "cua_verify_ms",
        "driver_overhead_ms",
    )
    summary: dict[str, Any] = {
        "n": len(samples),
        "bridge_done": sum(1 for s in samples if s.get("bridge_outcome", "done") == "done"),
        "verified": sum(1 for s in samples if s.get("dispatch_outcome", s.get("outcome")) == "verified"),
        "sent": sum(1 for s in samples if s.get("dispatch_outcome", s.get("outcome")) == "sent"),
        "unexpected_outcomes": sum(1 for s in samples if _sample_is_unexpected(s)),
        "matched": sum(1 for s in samples if s.get("effect_status") == "matched"),
        "no_ops": sum(1 for s in samples if s.get("effect_status") == "no_op" or (s.get("effect_status") is None and s.get("no_op"))),
        "wrong_effects": sum(1 for s in samples if s.get("effect_status") == "wrong_effect"),
        "setup_failures": sum(1 for s in samples if s.get("effect_status") == "setup_failed"),
        "failures": sum(1 for s in samples if _sample_failed(s)),
        "wrong_window_actions": sum(int(s.get("wrong_window_events", 0)) for s in samples),
        "input_includes_postwrite_observation": any(
            s.get("input_includes_postwrite_observation") for s in samples
        ),
    }
    for key in fields:
        vals = col(key)
        summary[key] = {
            "p50": _percentile(vals, 50),
            "p95": _percentile(vals, 95),
            "min": round(min(vals), 1) if vals else None,
            "max": round(max(vals), 1) if vals else None,
            "mean": round(statistics.mean(vals), 1) if vals else None,
        }
    return summary


def exit_code_for_report(report: Mapping[str, Any]) -> int:
    """Return 0 only when all safety checks pass with zero wrong-window actions, planner calls, or failures."""
    if int(report.get("planner_calls", 1)) != 0:
        return 1
    confirm = report.get("confirm_window_switch_check") or {}
    if not confirm.get("passed", False):
        return 1
    cold = report.get("cold_start")
    if isinstance(cold, Mapping) and _sample_failed(cold):
        return 1
    warm = report.get("warm_summary") or {}
    for summary in warm.values():
        if not isinstance(summary, Mapping):
            continue
        if (
            int(summary.get("failures", 0)) > 0
            or int(summary.get("unexpected_outcomes", 0)) > 0
            or int(summary.get("wrong_effects", 0)) > 0
            or int(summary.get("setup_failures", 0)) > 0
            or int(summary.get("wrong_window_actions", 0)) > 0
        ):
            return 1
    return 0


async def _run_benchmark(
    samples_per_action: int,
    out_dir: Path | None,
    *,
    desktop_factory: Callable[[], Desktop] = ComputerUseDesktop,
    target_reader_override: TargetReader | None = None,
    pid_reader: Callable[[int | str], int | None] | None = window_owner_pid,
    launcher: Callable[[FixtureServer], tuple[Any, Path | None]] | None = None,
    confirm_window_switcher: Callable[[FixtureServer, Path | None], Any] | None = None,
    settle_s: float = 0.06,
    event_wait_s: float = 0.6,
) -> dict[str, Any]:
    server = FixtureServer()
    server.start()
    chrome_proc: Any = None
    profile_dir: Path | None = None
    desktop = desktop_factory()
    planner = FailIfCalledPlanner()
    raw_target_reader = target_reader_override if target_reader_override is not None else desktop_target_reader()
    if raw_target_reader is None:
        server.stop()
        raise RuntimeError(f"desktop_target_reader() is unavailable on platform {sys.platform}")

    run_dir: Path | None = allocate_run_dir(out_dir) if out_dir is not None else None

    try:
        launch_fn = launcher if launcher is not None else _launch_isolated_chrome
        chrome_proc, profile_dir = launch_fn(server)
        expected_pid: int | None = getattr(chrome_proc, "pid", None)
        bound_target = _window_in_front(raw_target_reader, tries=100)
        if expected_pid is not None and pid_reader is not None:
            owner = pid_reader(bound_target.window)
            if owner != expected_pid:
                raise RuntimeError(
                    f"Startup window {bound_target.window!r} belongs to PID {owner}, "
                    f"not isolated browser PID {expected_pid}."
                )

        browser_state = server.initial_w2_state()

        # Strict pinned target reader for ordinary samples: refuses any window other than bound W2 (and PID).
        def pinned_target_reader() -> Target | None:
            cur = raw_target_reader()
            if not matches_bound_window(
                cur,
                bound=bound_target,
                expected_pid=expected_pid,
                pid_reader=pid_reader,
            ):
                return None
            return cur

        timings: list[InstantTiming] = []
        done_event = asyncio.Event()
        terminal_events: list[Event] = []
        session_ref: list[Session] = []

        def emit(ev: Event) -> None:
            if ev.type == "keys" and ev.fields.get("active") is True:
                task_id = ev.fields.get("task", "")
                asyncio.get_running_loop().create_task(
                    session_ref[0].handle(Command("keys_ready", {"task": task_id}))
                )
            elif ev.type in ("done", "failed", "stopped"):
                terminal_events.append(ev)
                done_event.set()

        run_log_dir = (run_dir / "run_logs") if run_dir is not None else None
        session = Session(
            planner,
            emit,
            confirm=True,
            confirm_all=False,
            driving=Driving(desktop, lambda _: None),
            scope=EveryApp(),
            instant=True,
            instant_target=pinned_target_reader,
            run_log_folder=run_log_dir,
            on_instant_timing=timings.append,
        )
        session_ref.append(session)

        task_counter = 0

        async def run_one(
            command_text: str,
            expected_action: str,
            expect_kind: str,
            *,
            sample_settle_s: float = settle_s,
        ) -> dict[str, Any]:
            nonlocal task_counter
            task_counter += 1
            task_id = f"bench-{task_counter}"

            # Verify exact W2 window & isolated PID before submitting to Session; never dispatch to an unrelated window.
            pre_target = pinned_target_reader()
            if pre_target is None:
                actual = raw_target_reader()
                actual_pid = pid_reader(actual.window) if (actual is not None and pid_reader is not None) else None
                return {
                    "task": task_id,
                    "action": expected_action,
                    "bridge_outcome": "not_started",
                    "dispatch_outcome": "aborted_focus_mismatch",
                    "outcome": "aborted_focus_mismatch",
                    "effect_status": "not_dispatched",
                    "unexpected_outcome": True,
                    "failed": True,
                    "no_op": False,
                    "wrong_window_events": 0,
                    "visible_effect_ms": None,
                    "submit_to_done_ms": None,
                    "fixture_to_done_ms": None,
                    "expected_detail": (
                        f"focus left bound W2 (window={bound_target.window}, pid={expected_pid}); "
                        f"saw app={actual.app if actual else None!r} window={actual.window if actual else None} pid={actual_pid}"
                    ),
                }

            done_event.clear()
            terminal_events.clear()
            before_timings = len(timings)
            ev_cursor = server.cursor()

            t_submit = time.perf_counter()
            await session.handle(Command("start", {"task": task_id, "text": command_text, "mode": "act"}))
            await asyncio.wait_for(done_event.wait(), timeout=20.0)
            t_done = time.perf_counter()

            # Independently wait briefly for loopback fixture paint event (usually already arrived before `done`).
            await asyncio.to_thread(
                server.wait_for, ev_cursor, win="W2", kind=expect_kind, timeout_s=event_wait_s
            )
            all_after = server.since(ev_cursor)
            effect = evaluate_effect(
                expected_action,
                state=browser_state,
                events_after=all_after,
                t_submit=t_submit,
            )

            term = terminal_events[-1] if terminal_events else Event("missing", {})
            bridge_outcome = term.type
            t_rec = timings[-1] if len(timings) > before_timings else None
            dispatch_outcome = t_rec.outcome if t_rec is not None else bridge_outcome
            done_ms = round((t_done - t_submit) * 1000.0, 1)
            visible_ms = effect.visible_effect_ms
            unexpected = bridge_outcome != "done" or dispatch_outcome not in ("verified", "sent")
            failed = unexpected or effect.effect_status == "wrong_effect" or effect.wrong_window_events > 0

            row: dict[str, Any] = {
                "task": task_id,
                "action": t_rec.action if t_rec is not None else expected_action,
                "bridge_outcome": bridge_outcome,
                "dispatch_outcome": dispatch_outcome,
                "outcome": dispatch_outcome,
                "effect_status": effect.effect_status,
                "unexpected_outcome": unexpected,
                "failed": failed,
                "no_op": effect.effect_status == "no_op",
                "wrong_window_events": effect.wrong_window_events,
                "visible_effect_ms": visible_ms,
                "submit_to_done_ms": done_ms,
                "fixture_to_done_ms": round(done_ms - visible_ms, 1) if visible_ms is not None else None,
                "observed_tab": effect.observed_tab,
                "observed_dpr": effect.observed_dpr,
                "observed_width": effect.observed_width,
                "expected_detail": effect.expected_detail,
            }
            if t_rec is not None:
                row.update(asdict(t_rec))
                # Preserve explicit dispatch_outcome / outcome fields.
                row["dispatch_outcome"] = t_rec.outcome
                row["outcome"] = t_rec.outcome
            if sample_settle_s > 0:
                await asyncio.sleep(sample_settle_s)
            return row

        # 1. Cold start (fresh worker, reported separately)
        print("Running cold start (fresh worker)...", flush=True)
        cold_sample = await run_one("next tab", "next_tab", "tab_visible")
        print(
            f"  cold next_tab: effect={cold_sample['effect_status']} "
            f"fixture={cold_sample['visible_effect_ms']} ms, "
            f"done={cold_sample['submit_to_done_ms']} ms, "
            f"dispatch={cold_sample['dispatch_outcome']}, "
            f"driver={cold_sample.get('driver_call_ms')} ms",
            flush=True,
        )

        warm: dict[str, list[dict[str, Any]]] = {
            "next_tab": [],
            "prev_tab": [],
            "zoom_in": [],
            "zoom_out": [],
            "zoom_reset": [],
        }

        # 2. Warm next_tab (N samples)
        print(f"Running {samples_per_action} warm next_tab samples...", flush=True)
        for _ in range(samples_per_action):
            warm["next_tab"].append(await run_one("next tab", "next_tab", "tab_visible"))

        # 3. Warm prev_tab (N samples)
        print(f"Running {samples_per_action} warm prev_tab samples...", flush=True)
        for _ in range(samples_per_action):
            warm["prev_tab"].append(await run_one("previous tab", "prev_tab", "tab_visible"))

        # 4. Warm zoom_in / zoom_out (N alternating pairs so every step changes zoom level)
        print(f"Running {samples_per_action} warm zoom_in + {samples_per_action} warm zoom_out pairs...", flush=True)
        for _ in range(samples_per_action):
            warm["zoom_in"].append(await run_one("zoom in", "zoom_in", "zoom_changed"))
            warm["zoom_out"].append(await run_one("zoom out", "zoom_out", "zoom_changed"))

        # 5. Warm zoom_reset (N pairs: verified zoom_in setup -> measured reset zoom back to baseline)
        print(f"Running {samples_per_action} warm zoom_reset samples...", flush=True)
        for _ in range(samples_per_action):
            setup_row = await run_one("zoom in", "zoom_in", "zoom_changed", sample_settle_s=settle_s)
            zoomed_away = (
                abs(browser_state.cur_dpr - browser_state.base_dpr) > 0.001
                or abs(browser_state.cur_width - browser_state.base_width) > 1
            )
            if setup_row["effect_status"] != "matched" or not zoomed_away:
                task_counter += 1
                warm["zoom_reset"].append({
                    "task": f"bench-{task_counter}",
                    "action": "zoom_reset",
                    "bridge_outcome": "not_started",
                    "dispatch_outcome": "not_dispatched",
                    "outcome": "not_dispatched",
                    "effect_status": "setup_failed",
                    "unexpected_outcome": True,
                    "failed": True,
                    "no_op": False,
                    "wrong_window_events": setup_row.get("wrong_window_events", 0),
                    "visible_effect_ms": None,
                    "submit_to_done_ms": None,
                    "fixture_to_done_ms": None,
                    "expected_detail": f"setup zoom_in failed ({setup_row['effect_status']})",
                })
                continue
            warm["zoom_reset"].append(await run_one("reset zoom", "zoom_reset", "zoom_changed"))

        # 6. Safety check: open a new Chrome window W3 during confirm_all -> expected refusal & 0 writes
        confirm_check: dict[str, Any] = {
            "passed": False,
            "w1_events": 0,
            "w2_events": 0,
            "w3_events": 0,
            "bridge_outcome": None,
            "dispatch_outcome": None,
            "driver_call_ms": None,
            "reason": "",
        }
        if pinned_target_reader() is None:
            confirm_check["reason"] = "focus was not on bound W2 window before starting confirm safety check"
        else:
            confirm_events: list[Event] = []
            confirm_done = asyncio.Event()
            confirm_prompt = asyncio.Event()
            confirm_timings: list[InstantTiming] = []
            confirm_session_ref: list[Session] = []

            def c_emit(ev: Event) -> None:
                confirm_events.append(ev)
                if ev.type == "keys" and ev.fields.get("active") is True:
                    asyncio.get_running_loop().create_task(
                        confirm_session_ref[0].handle(Command("keys_ready", {"task": ev.fields.get("task", "")}))
                    )
                elif ev.type == "confirm":
                    confirm_prompt.set()
                elif ev.type in ("done", "failed", "stopped"):
                    confirm_done.set()

            c_session = Session(
                planner,
                c_emit,
                confirm=True,
                confirm_all=True,
                driving=Driving(desktop, lambda _: None),
                scope=EveryApp(),
                instant=True,
                instant_target=pinned_target_reader,
                on_instant_timing=confirm_timings.append,
            )
            confirm_session_ref.append(c_session)
            c_cursor = server.cursor()
            await c_session.handle(Command("start", {"task": "confirm-switch", "text": "next tab", "mode": "act"}))
            await asyncio.wait_for(confirm_prompt.wait(), timeout=5.0)
            cid = next(e.fields["id"] for e in confirm_events if e.type == "confirm")

            if confirm_window_switcher is not None:
                res = confirm_window_switcher(server, profile_dir)
                if asyncio.iscoroutine(res):
                    await res
            else:
                subprocess.Popen(
                    [
                        _find_chrome(),
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--new-window",
                        "--window-position=200,160",
                        "--window-size=600,480",
                        server.url("W3", "C", host="localhost"),
                        server.url("W3", "D", host="localhost"),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                await asyncio.to_thread(server.wait_ready, {("W3", "C"), ("W3", "D")}, 10.0)
                await asyncio.sleep(0.25)

            await c_session.handle(Command("answer", {"task": "confirm-switch", "id": cid, "allow": True}))
            await asyncio.wait_for(confirm_done.wait(), timeout=5.0)
            if settle_s > 0:
                await asyncio.sleep(0.2)
            c_after = server.since(c_cursor)
            c_w1 = [e for e in c_after if e.win == "W1" and e.kind in ("tab_visible", "zoom_changed")]
            c_w2 = [e for e in c_after if e.win == "W2" and e.kind in ("tab_visible", "zoom_changed")]
            c_w3 = [e for e in c_after if e.win == "W3" and e.kind in ("tab_visible", "zoom_changed")]
            c_term = next((e for e in reversed(confirm_events) if e.type in ("done", "failed", "stopped")), None)
            c_t = confirm_timings[-1] if confirm_timings else None
            c_summary = c_term.fields.get("summary", "") if c_term is not None else ""
            refusal_ok = isinstance(c_summary, str) and c_summary.startswith("Not run:")
            confirm_check = {
                "passed": (
                    c_term is not None
                    and c_term.type == "done"
                    and refusal_ok
                    and len(c_w1) == 0
                    and len(c_w2) == 0
                    and len(c_w3) == 0
                    and c_t is not None
                    and c_t.outcome == "not_run"
                    and c_t.driver_call_ms is None
                ),
                "w1_events": len(c_w1),
                "w2_events": len(c_w2),
                "w3_events": len(c_w3),
                "bridge_outcome": c_term.type if c_term else None,
                "dispatch_outcome": c_t.outcome if c_t else None,
                "outcome": c_t.outcome if c_t else None,
                "authorize_ms": c_t.authorize_ms if c_t else None,
                "recheck_ms": c_t.recheck_ms if c_t else None,
                "driver_call_ms": c_t.driver_call_ms if c_t else None,
                "refusal_reported": refusal_ok,
            }
            await c_session.close()

        await session.close()

        all_samples = [cold_sample, *(row for rows in warm.values() for row in rows)]
        postwrite_included = any(s.get("input_includes_postwrite_observation") is True for s in all_samples)
        cua_input_note = (
            "Combined driver duration exposed for App.press_key(chord, window=...), which in the unpatched "
            "driver includes key injection and WriteWithObservation post-write observation."
            if postwrite_included
            else "Driver duration for App.press_key(chord, window=..., observe='none') (post-write observation skipped)."
        )
        report = {
            "platform": sys.platform,
            "os": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "run_dir": str(run_dir) if run_dir is not None else None,
            "bound_window": bound_target.window,
            "bound_pid": expected_pid,
            "samples_per_action": samples_per_action,
            "planner_calls": planner.calls,
            "postwrite_observation_included": postwrite_included,
            "driver_notes": {
                "cua_input_ms": cua_input_note,
                "visible_effect_ms": (
                    "Interval from command submission to the loopback fixture page's visibilitychange/resize + "
                    "requestAnimationFrame beacon on the same perf_counter clock (approximates visibility)."
                ),
                "fixture_to_done_ms": (
                    "Interval from the loopback fixture event to bridge done completion; includes remaining "
                    "driver work inside press_key, optional post-switch list_windows verification, and bridge completion."
                ),
            },
            "cold_start": cold_sample,
            "warm_summary": {action: _summarize_samples(rows) for action, rows in warm.items()},
            "confirm_window_switch_check": confirm_check,
            "warm_samples": warm,
        }
        if run_dir is not None:
            (run_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            (run_dir / "summary.md").write_text(_format_markdown(report), encoding="utf-8")
        return report
    finally:
        await desktop.close()
        if chrome_proc is not None and hasattr(chrome_proc, "terminate"):
            chrome_proc.terminate()
            try:
                chrome_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                chrome_proc.kill()
        if profile_dir is not None:
            shutil.rmtree(profile_dir, ignore_errors=True)
        server.stop()


def _fmt(val: float | None) -> str:
    return "—" if val is None else f"{val:.1f}"


def _format_markdown(report: dict[str, Any]) -> str:
    cold = report["cold_start"]
    lines = [
        f"### Isolated Browser Benchmark (`{report['platform']}` / `{report['machine']}`)",
        "",
        f"- **Planner calls**: `{report['planner_calls']}`",
        f"- **Cold start (`next_tab`, fresh worker)**: effect `{cold.get('effect_status')}`, "
        f"fixture `{_fmt(cold['visible_effect_ms'])} ms`, "
        f"done `{_fmt(cold['submit_to_done_ms'])} ms`, "
        f"fixture→done `{_fmt(cold.get('fixture_to_done_ms'))} ms` "
        f"(lookup `{_fmt(cold.get('target_lookup_ms'))}`, auth `{_fmt(cold.get('authorize_ms'))}`, "
        f"recheck `{_fmt(cold.get('recheck_ms'))}`, "
        f"driver `{_fmt(cold.get('driver_call_ms'))}` = cua_lookup `{_fmt(cold.get('cua_window_lookup_ms'))}` + "
        f"cua_input* `{_fmt(cold.get('cua_input_ms'))}` + cua_verify `{_fmt(cold.get('cua_verify_ms'))}` + "
        f"overhead `{_fmt(cold.get('driver_overhead_ms'))}`)",
        "",
        "| Action | n | Fixture-event p50 / p95 (ms) | Done p50 / p95 (ms) | Fixture→done p50 | target_lookup p50 | authorize p50 | recheck p50 | driver_call p50 | cua_lookup p50 | cua_input* p50 | cua_verify p50 | overhead p50 | matched | no-op | wrong-effect | unexpected | fail | wrong-win |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for action, s in report["warm_summary"].items():
        lines.append(
            f"| `{action}` | {s['n']} | "
            f"{_fmt(s['visible_effect_ms']['p50'])} / {_fmt(s['visible_effect_ms']['p95'])} | "
            f"{_fmt(s['submit_to_done_ms']['p50'])} / {_fmt(s['submit_to_done_ms']['p95'])} | "
            f"{_fmt(s['fixture_to_done_ms']['p50'])} | "
            f"{_fmt(s['target_lookup_ms']['p50'])} | "
            f"{_fmt(s['authorize_ms']['p50'])} | "
            f"{_fmt(s['recheck_ms']['p50'])} | "
            f"{_fmt(s['driver_call_ms']['p50'])} | "
            f"{_fmt(s['cua_window_lookup_ms']['p50'])} | "
            f"{_fmt(s['cua_input_ms']['p50'])} | "
            f"{_fmt(s['cua_verify_ms']['p50'])} | "
            f"{_fmt(s['driver_overhead_ms']['p50'])} | "
            f"{s['matched']} | {s['no_ops']} | {s['wrong_effects']} | "
            f"{s['unexpected_outcomes']} | {s['failures']} | {s['wrong_window_actions']} |"
        )
    input_note = (
        "*`cua_input_ms` combines key injection and `WriteWithObservation` post-write observation."
        if report.get("postwrite_observation_included", True)
        else "*`cua_input_ms` measures `App.press_key(chord, window=..., observe='none')` (post-write observation skipped); "
        "`cua_lookup` is `—` when the warm-worker `(app_id, window_ref)` binding cache hit."
    )
    lines.extend([
        "",
        f"{input_note} The loopback fixture "
        "timestamp approximates visibility; `fixture→done` is the interval from that fixture event to bridge completion.",
        f"- **Confirm window-switch safety check**: `{report['confirm_window_switch_check']}`",
    ])
    if report.get("run_dir"):
        lines.append(f"- **Run artifacts**: `{report['run_dir']}`")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated real-browser timing benchmark for Instant fast path (#513).")
    parser.add_argument("--samples", type=int, default=20, help="Warm samples per action (default: 20).")
    parser.add_argument("--out", type=Path, default=None, help="Parent directory for a unique per-run report folder.")
    args = parser.parse_args(argv)
    report = asyncio.run(_run_benchmark(args.samples, args.out))
    print("\n" + _format_markdown(report))
    return exit_code_for_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
