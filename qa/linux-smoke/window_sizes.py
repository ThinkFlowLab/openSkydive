"""The mascot and a missed reminder fit what they draw at the system's text size, in demo mode: no model, no key.

  xvfb-run -a -s "-screen 0 1920x1080x24" dbus-run-session -- sh -c 'openbox & xcompmgr & sleep 1; \
      PYTHONPATH=qa bridge/.venv/bin/python qa/linux-smoke/window_sizes.py --app src-tauri/target/debug/openskydive \
      --out /tmp/window-sizes'

It needs a compositor (xcompmgr): without one the app keeps the mascot hidden. smoke.py checks the bar.

Exits 0 when every check passes, 1 when one fails. The app's output is left in --out for the CI artifact.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

from isolated_x11 import require_test_display
from openskydive_bridge.timer_file import Entry, Schedule
from second_start import Desk, STARTS_S, STAYS_S, new_home, wait_for
from smoke import TEXT_SCALES, ring, scaled

# Title, and the page's width and height in CSS pixels: MASCOT_PX in app.rs, and alarm_window.rs with one reminder.
WINDOWS = (("openSkydive mascot", 136, 136), ("openSkydive alarm", 340, 156))
SETTLES_S = 10  # a window that is on screen has its size by then


def size_of(x: ring.X, title: str) -> tuple[int, int] | None:
    """The size of the window on screen with this title."""
    for window in x.subtree(x.root):
        if x.name(window) == title:
            shown, width, height, _, _ = x.attrs(window)
            if shown:
                return width, height
    return None


def check(x: ring.X, app: subprocess.Popen[bytes], text_scale: float) -> list[tuple[bool, str]]:
    def ended() -> bool:
        return app.poll() is not None

    results = []
    for title, width, height in WINDOWS:
        want = (scaled(width, text_scale), scaled(height, text_scale))
        wait_for(lambda: ended() or size_of(x, title), STARTS_S)
        wait_for(lambda: ended() or size_of(x, title) == want, SETTLES_S)
        got = size_of(x, title)
        results.append((got == want, f"[text scale {text_scale}] {title}: {got} (want {want})"))
    wait_for(ended, STAYS_S)
    code = app.poll()
    how = "" if code is None else f" (it ended with {code})"
    results.append((code is None, f"[text scale {text_scale}] the app is still running{how}"))
    return results


def no_panic(out: Path, text_scale: float) -> tuple[bool, str]:
    logs = "".join(log.read_text(errors="replace") for log in out.glob("start-*.log"))
    return "panicked" not in logs, f"[text scale {text_scale}] no Rust panic in the app's output"


def home_with_a_missed_reminder() -> Path:
    home = new_home()
    missed = Entry(id="one", kind="reminder", text="test reminder", due=int(time.time()) - 120)
    schedule = Schedule(version=1, timers=[missed])
    (home / "timers.json").write_text(schedule.model_dump_json(exclude_none=True), encoding="utf-8")
    return home


def main() -> int:
    require_test_display()
    parser = argparse.ArgumentParser(description="Check the size of the mascot and of a missed reminder.")
    parser.add_argument("--app", required=True, help="the built app binary")
    parser.add_argument("--out", type=Path, required=True, help="where the app's output goes")
    args = parser.parse_args()
    x = ring.X()
    results = []
    for text_scale in TEXT_SCALES:
        out = args.out / str(text_scale)
        out.mkdir(parents=True, exist_ok=True)
        desk = Desk(["env", f"GDK_DPI_SCALE={text_scale}", args.app], out, x)
        try:
            app = desk.start(home_with_a_missed_reminder())
            results += check(x, app, text_scale)
        finally:
            desk.kill()
        results.append(no_panic(out, text_scale))
    for ok, line in results:
        print(("PASS  " if ok else "FAIL  ") + line)
    print(f"app output: {args.out}")
    return 0 if all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
