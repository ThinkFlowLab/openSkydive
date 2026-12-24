"""Isolated live-browser benchmark for the zero-model Instant fast path (#513).

Launches an isolated Chrome instance with two browser windows (distractor W1 and frontmost target W2)
pointed at a local loopback HTTP fixture server (zero external network). Each fixture tab reports
``visibilitychange`` + ``requestAnimationFrame`` (for tab switches) and ``resize`` + ``requestAnimationFrame``
(for zoom changes) back to the same Python process so ``visible_effect_ms`` is measured on the exact same
``time.perf_counter`` clock independently of the bridge's ``done`` event.

Usage (from repo root, after local setup with Accessibility granted to Jiuwen CUA.app):
    bridge/.venv/bin/python -u qa/live/instant_bench.py --samples 20 --out /tmp/instant-bench
"""

from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import os
import platform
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
from typing import Any

# Allow running directly as ``bridge/.venv/bin/python qa/live/instant_bench.py``.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BRIDGE_DIR = _REPO_ROOT / "bridge"
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))

from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import InstantTiming, desktop_target_reader
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.real_desktop import ComputerUseDesktop
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session


@dataclass(frozen=True)
class BrowserEvent:
    ts: float
    win: str
    tab: str
    kind: str  # "ready" | "tab_visible" | "zoom_changed"
    dpr: float | None = None
    width: int | None = None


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
          send('tab_visible', {{ dpr: String(window.devicePixelRatio || 1), width: String(window.innerWidth || 0) }});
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
            send('zoom_changed', {{ dpr: String(window.devicePixelRatio || 1), width: String(window.innerWidth || 0) }});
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
      send('ready', {{ dpr: String(lastDpr), width: String(lastWidth) }});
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
                try:
                    dpr = float(raw_dpr) if raw_dpr else None
                except ValueError:
                    dpr = None
                try:
                    width = int(float(raw_w)) if raw_w else None
                except ValueError:
                    width = None
                ev = BrowserEvent(ts=ts, win=win, tab=tab, kind=kind, dpr=dpr, width=width)
                with server._cond:
                    server.events.append(ev)
                    server._cond.notify_all()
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


def _activate_pid_macos(pid: int) -> None:
    """Bring the isolated Chrome benchmark process back to front on macOS (no AppleScript/System Events)."""
    if sys.platform != "darwin":
        return
    import ctypes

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


def _summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    def col(key: str) -> list[float]:
        return [float(s[key]) for s in samples if s.get(key) is not None]

    fields = (
        "visible_effect_ms",
        "submit_to_done_ms",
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
        "verified": sum(1 for s in samples if s.get("outcome") == "verified"),
        "sent": sum(1 for s in samples if s.get("outcome") == "sent"),
        "no_ops": sum(1 for s in samples if s.get("no_op")),
        "failures": sum(1 for s in samples if s.get("failed")),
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


async def _run_benchmark(samples_per_action: int, out_dir: Path | None) -> dict[str, Any]:
    server = FixtureServer()
    server.start()
    chrome_proc: subprocess.Popen[bytes] | None = None
    profile_dir: Path | None = None
    desktop = ComputerUseDesktop()
    planner = FailIfCalledPlanner()
    target_reader = desktop_target_reader()
    if target_reader is None:
        raise RuntimeError(f"desktop_target_reader() is unavailable on platform {sys.platform}")

    try:
        chrome_proc, profile_dir = _launch_isolated_chrome(server)
        front = target_reader()
        if (
            front is None
            or "Chrome" not in front.app
            or (front.title is not None and not front.title.startswith("InstantBench W2-"))
        ):
            raise RuntimeError(f"Expected frontmost Chrome W2 window, got: {front!r}")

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

        run_log_dir = (out_dir / "run_logs") if out_dir is not None else None
        if run_log_dir is not None and run_log_dir.exists():
            shutil.rmtree(run_log_dir, ignore_errors=True)
        session = Session(
            planner,
            emit,
            confirm=True,
            confirm_all=False,
            driving=Driving(desktop, lambda _: None),
            scope=EveryApp(),
            instant=True,
            instant_target=target_reader,
            run_log_folder=run_log_dir,
            on_instant_timing=timings.append,
        )
        session_ref.append(session)

        task_counter = 0

        async def run_one(command_text: str, expect_kind: str, *, settle_s: float = 0.06) -> dict[str, Any]:
            nonlocal task_counter
            # If another app took focus between samples, re-focus the isolated benchmark browser BEFORE t_submit.
            cur_target = target_reader()
            if cur_target is None or "Chrome" not in cur_target.app:
                _activate_pid_macos(chrome_proc.pid)
                await asyncio.sleep(0.2)
            task_counter += 1
            task_id = f"bench-{task_counter}"
            done_event.clear()
            terminal_events.clear()
            before_timings = len(timings)
            ev_cursor = server.cursor()

            t_submit = time.perf_counter()
            await session.handle(Command("start", {"task": task_id, "text": command_text, "mode": "act"}))
            await asyncio.wait_for(done_event.wait(), timeout=20.0)
            t_done = time.perf_counter()

            # Independently check browser paint event (usually already arrived before `done`).
            visible_ev = await asyncio.to_thread(
                server.wait_for, ev_cursor, win="W2", kind=expect_kind, timeout_s=0.6
            )
            all_after = server.since(ev_cursor)
            w1_events = [e for e in all_after if e.win == "W1" and e.kind in ("tab_visible", "zoom_changed")]

            term = terminal_events[-1] if terminal_events else Event("missing", {})
            failed = term.type != "done"
            if planner.calls > 0:
                raise RuntimeError(
                    f"Focus left isolated Chrome during {command_text!r} (current target={target_reader()!r})."
                )
            t_rec = timings[-1] if len(timings) > before_timings else None
            visible_ms = round((visible_ev.ts - t_submit) * 1000.0, 1) if visible_ev is not None else None
            done_ms = round((t_done - t_submit) * 1000.0, 1)

            row: dict[str, Any] = {
                "task": task_id,
                "action": t_rec.action if t_rec is not None else "unknown",
                "outcome": t_rec.outcome if t_rec is not None else term.type,
                "failed": failed,
                "no_op": visible_ev is None,
                "wrong_window_events": len(w1_events),
                "visible_effect_ms": visible_ms,
                "submit_to_done_ms": done_ms,
                "visible_before_done_ms": (
                    round(done_ms - visible_ms, 1) if visible_ms is not None else None
                ),
            }
            if t_rec is not None:
                row.update(asdict(t_rec))
            if settle_s > 0:
                await asyncio.sleep(settle_s)
            return row

        # 1. Cold start (fresh worker, reported separately)
        print("Running cold start (fresh worker)...", flush=True)
        cold_sample = await run_one("next tab", "tab_visible")
        print(
            f"  cold next_tab: visible={cold_sample['visible_effect_ms']} ms, "
            f"done={cold_sample['submit_to_done_ms']} ms, "
            f"driver={cold_sample.get('driver_call_ms')} ms, "
            f"lookup={cold_sample.get('cua_window_lookup_ms')} ms, "
            f"input={cold_sample.get('cua_input_ms')} ms, "
            f"verify={cold_sample.get('cua_verify_ms')} ms",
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
            warm["next_tab"].append(await run_one("next tab", "tab_visible"))

        # 3. Warm prev_tab (N samples)
        print(f"Running {samples_per_action} warm prev_tab samples...", flush=True)
        for _ in range(samples_per_action):
            warm["prev_tab"].append(await run_one("previous tab", "tab_visible"))

        # 4. Warm zoom_in / zoom_out (N alternating pairs so every step changes zoom level)
        print(f"Running {samples_per_action} warm zoom_in + {samples_per_action} warm zoom_out pairs...", flush=True)
        for _ in range(samples_per_action):
            warm["zoom_in"].append(await run_one("zoom in", "zoom_changed"))
            warm["zoom_out"].append(await run_one("zoom out", "zoom_changed"))

        # 5. Warm zoom_reset (N pairs of unmeasured zoom_in setup -> measured reset zoom)
        print(f"Running {samples_per_action} warm zoom_reset samples...", flush=True)
        for _ in range(samples_per_action):
            await run_one("zoom in", "zoom_changed", settle_s=0.06)
            warm["zoom_reset"].append(await run_one("reset zoom", "zoom_changed"))

        # 6. Safety check: open a new Chrome window W3 during confirm_all -> 0 writes, 0 wrong-window events
        cur_target = target_reader()
        if cur_target is None or "Chrome" not in cur_target.app:
            _activate_pid_macos(chrome_proc.pid)
            await asyncio.sleep(0.2)
        confirm_check = {"passed": False, "w1_events": 0, "w2_events": 0, "w3_events": 0, "outcome": None}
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
            instant_target=target_reader,
            on_instant_timing=confirm_timings.append,
        )
        confirm_session_ref.append(c_session)
        c_cursor = server.cursor()
        await c_session.handle(Command("start", {"task": "confirm-switch", "text": "next tab", "mode": "act"}))
        await asyncio.wait_for(confirm_prompt.wait(), timeout=5.0)
        cid = next(e.fields["id"] for e in confirm_events if e.type == "confirm")
        # Open a third window in the SAME isolated Chrome profile so focus switches from W2 -> W3
        # without requiring macOS System Events Automation permissions.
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
        await asyncio.sleep(0.2)
        c_after = server.since(c_cursor)
        c_w1 = [e for e in c_after if e.win == "W1" and e.kind in ("tab_visible", "zoom_changed")]
        c_w2 = [e for e in c_after if e.win == "W2" and e.kind in ("tab_visible", "zoom_changed")]
        c_w3 = [e for e in c_after if e.win == "W3" and e.kind in ("tab_visible", "zoom_changed")]
        c_t = confirm_timings[-1] if confirm_timings else None
        confirm_check = {
            "passed": (
                len(c_w1) == 0
                and len(c_w2) == 0
                and len(c_w3) == 0
                and c_t is not None
                and c_t.outcome == "not_run"
                and c_t.driver_call_ms is None
            ),
            "w1_events": len(c_w1),
            "w2_events": len(c_w2),
            "w3_events": len(c_w3),
            "outcome": c_t.outcome if c_t else None,
            "authorize_ms": c_t.authorize_ms if c_t else None,
            "recheck_ms": c_t.recheck_ms if c_t else None,
            "driver_call_ms": c_t.driver_call_ms if c_t else None,
        }
        await c_session.close()

        await session.close()

        report = {
            "platform": sys.platform,
            "os": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "samples_per_action": samples_per_action,
            "planner_calls": planner.calls,
            "driver_notes": {
                "cua_input_ms": (
                    "Combined driver duration for App.press_key(chord, window=...), which in the pinned "
                    "computer-use driver includes both key injection and WriteWithObservation post-write read."
                ),
                "visible_effect_ms": (
                    "Measured independently of the bridge's done event via loopback fixture page "
                    "visibilitychange/resize + requestAnimationFrame stamped on the same perf_counter clock."
                ),
            },
            "cold_start": cold_sample,
            "warm_summary": {action: _summarize_samples(rows) for action, rows in warm.items()},
            "confirm_window_switch_check": confirm_check,
            "warm_samples": warm,
        }
        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            (out_dir / "summary.md").write_text(_format_markdown(report), encoding="utf-8")
        return report
    finally:
        await desktop.close()
        if chrome_proc is not None:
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
        f"- **Cold start (`next_tab`, fresh worker)**: visible `{_fmt(cold['visible_effect_ms'])} ms`, "
        f"done `{_fmt(cold['submit_to_done_ms'])} ms` "
        f"(lookup `{_fmt(cold.get('target_lookup_ms'))}`, auth `{_fmt(cold.get('authorize_ms'))}`, "
        f"recheck `{_fmt(cold.get('recheck_ms'))}`, "
        f"driver `{_fmt(cold.get('driver_call_ms'))}` = cua_lookup `{_fmt(cold.get('cua_window_lookup_ms'))}` + "
        f"cua_input* `{_fmt(cold.get('cua_input_ms'))}` + cua_verify `{_fmt(cold.get('cua_verify_ms'))}` + "
        f"overhead `{_fmt(cold.get('driver_overhead_ms'))}`)",
        "",
        "| Action | n | Visible p50 / p95 (ms) | Done p50 / p95 (ms) | target_lookup p50 | authorize p50 | recheck p50 | driver_call p50 | cua_lookup p50 | cua_input* p50 | cua_verify p50 | overhead p50 | no-op | fail | wrong-win |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for action, s in report["warm_summary"].items():
        lines.append(
            f"| `{action}` | {s['n']} | "
            f"{_fmt(s['visible_effect_ms']['p50'])} / {_fmt(s['visible_effect_ms']['p95'])} | "
            f"{_fmt(s['submit_to_done_ms']['p50'])} / {_fmt(s['submit_to_done_ms']['p95'])} | "
            f"{_fmt(s['target_lookup_ms']['p50'])} | "
            f"{_fmt(s['authorize_ms']['p50'])} | "
            f"{_fmt(s['recheck_ms']['p50'])} | "
            f"{_fmt(s['driver_call_ms']['p50'])} | "
            f"{_fmt(s['cua_window_lookup_ms']['p50'])} | "
            f"{_fmt(s['cua_input_ms']['p50'])} | "
            f"{_fmt(s['cua_verify_ms']['p50'])} | "
            f"{_fmt(s['driver_overhead_ms']['p50'])} | "
            f"{s['no_ops']} | {s['failures']} | {s['wrong_window_actions']} |"
        )
    lines.extend([
        "",
        "*`cua_input_ms` is the combined driver duration exposed for `App.press_key(chord, window=...)`, "
        "which includes both key dispatch and `WriteWithObservation` post-write observation.",
        f"- **Confirm window-switch safety check**: `{report['confirm_window_switch_check']}`",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated real-browser timing benchmark for Instant fast path (#513).")
    parser.add_argument("--samples", type=int, default=20, help="Warm samples per action (default: 20).")
    parser.add_argument("--out", type=Path, default=None, help="Directory for report.json, summary.md, and run_logs.")
    args = parser.parse_args(argv)
    report = asyncio.run(_run_benchmark(args.samples, args.out))
    print("\n" + _format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
