"""Starts the built app again while it runs, in demo mode with a temporary settings folder: no model, no key, no input.

  xvfb-run -a -s "-screen 0 1920x1080x24" dbus-run-session -- sh -c 'openbox & sleep 1; \
      bridge/.venv/bin/python qa/linux-smoke/second_start.py --app src-tauri/target/debug/openskydive'

The second start must end by itself and the first copy must show its bar, whether that copy has just started or its bar
is open already. After the first copy is killed, the next start must go on. A copy with another settings folder runs
beside it. On Windows it runs the same way on a desktop nobody uses: python qa\\linux-smoke\\second_start.py --app ...

Exits 0 when every check passes, 1 when one fails.
"""

import argparse
import functools
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BAR = "openSkydive"
STARTS_S = 60
ENDS_S = 20


def wait_for(what, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.1)
    return False


@functools.cache
def display(connect):
    """One connection to the X server for the whole check: it takes only so many."""
    return connect()


def bars_shown() -> int:
    """How many bars are on screen, by the window's title."""
    if sys.platform != "win32":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live"))
        import linux_ring_check as ring
        x = display(ring.X)
        return sum(w["title"] == BAR and w["viewable"] for w in ring.read(x, False))
    import ctypes
    from ctypes import wintypes
    user32, shown = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window, _):
        title = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(window, title, 64)
        if title.value == BAR and user32.IsWindowVisible(window):
            shown.append(window)
        return True

    user32.EnumWindows(each, 0)
    return len(shown)


class Apps:
    """The app's processes, which end with this check."""

    def __init__(self, app: str, out: Path):
        self.app, self.out, self.started = app, out, []

    def start(self, home: Path) -> subprocess.Popen:
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        env.update(OPENSKYDIVE_FAKE="1", OPENSKYDIVE_HOME=str(home), OPENSKYDIVE_MCP_FILE=str(home / "mcp.json"),
                   OPENSKYDIVE_TRACE_LAYOUT="1", RUST_BACKTRACE="1")
        with open(self.out / f"start-{len(self.started) + 1}.log", "wb") as log:
            self.started.append(subprocess.Popen([self.app], stdout=log, stderr=subprocess.STDOUT, env=env))
        return self.started[-1]

    def end(self) -> None:
        for app in self.started:
            if app.poll() is None:
                app.kill()
            app.wait()


def new_home() -> Path:
    home = Path(tempfile.mkdtemp(prefix="openskydive-home-"))
    (home / "settings.json").write_text(json.dumps({"mcpEnabled": True}))
    return home


def token(home: Path) -> str:
    try:
        return json.loads((home / "mcp.json").read_text())["token"]
    except (OSError, ValueError):
        return ""


def ends(app: subprocess.Popen, seconds: float = ENDS_S) -> bool:
    return wait_for(lambda: app.poll() is not None, seconds)


def check(apps: Apps) -> list[tuple[bool, str]]:
    results = []

    def note(ok: bool, line: str) -> None:
        results.append((ok, line))

    home = new_home()
    first = apps.start(home)
    note(wait_for(lambda: token(home), STARTS_S), "the first start opens the link for other agents")
    door = token(home)
    for bar in ("closed", "open"):
        again = apps.start(home)
        note(ends(again), f"bar {bar}: the app started again ends by itself")
        note(again.poll() == 0, f"bar {bar}: it ends with 0 ({again.poll()})")
        note(wait_for(lambda: bars_shown() == 1, ENDS_S), f"bar {bar}: one bar is on screen ({bars_shown()})")
        time.sleep(2)
        note(bars_shown() == 1, f"bar {bar}: it stays there")
    note(first.poll() is None, "the first copy still runs")
    note(token(home) == door, "the link for other agents still leads to the first copy")
    beside = apps.start(new_home())
    note(not ends(beside, 8), "a copy with another settings folder runs beside it")
    beside.kill()
    first.kill()
    first.wait()
    after = apps.start(home)
    note(wait_for(lambda: token(home) not in ("", door), STARTS_S), "after a kill the next start opens the link anew")
    note(after.poll() is None, "and goes on running")
    after.kill()
    after.wait()
    fresh = new_home()
    both = [apps.start(fresh), apps.start(fresh)]
    note(wait_for(lambda: any(app.poll() is not None for app in both), STARTS_S), "of two starts at once one ends")
    note(wait_for(lambda: bars_shown() == 1, STARTS_S), f"and the bar of the other opens ({bars_shown()})")
    note(sum(app.poll() is None for app in both) == 1, "and that one goes on running")
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--app", required=True, help="the built app binary")
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="second-start-"), help="where the app's output goes")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    apps = Apps(str(Path(a.app).resolve()), out)
    try:
        results = check(apps)
    finally:
        apps.end()
    for log in sorted(out.glob("start-*.log")):
        text = log.read_text(errors="replace")
        results.append(("panicked" not in text, f"no Rust panic in {log.name}"))
        print(f"--- {log.name}\n{text[-1500:]}")
    for ok, line in results:
        print(("PASS  " if ok else "FAIL  ") + line)
    return 0 if all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
