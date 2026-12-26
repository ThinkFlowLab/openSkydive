"""Starts the built app again while it runs, in demo mode with a temporary settings folder: no model, no key, no input.

  xvfb-run -a -s "-screen 0 1920x1080x24" dbus-run-session -- sh -c 'openbox & sleep 1; \
      bridge/.venv/bin/python qa/linux-smoke/second_start.py --app src-tauri/target/debug/openskydive'

The second start must end by itself and the first copy must show its bar, also when the bar is open already. After the
first copy is killed, the next start must go on. A copy with another settings folder runs beside it, and of two starts
at once one ends.

Exits 0 when every check passes, 1 when one fails. The app's output is left in --out for the CI artifact.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.append(str(Path(__file__).parent))
from smoke import ring, wait_for  # noqa: E402

STARTS_S = 60  # an app that starts, or that ends because another one runs
STAYS_S = 8  # an app or a bar that is still there after this stays


class Desk:
    """The app's processes, and the bars they show."""

    def __init__(self, app: list[str], out: Path, x: "ring.X"):
        self.app, self.out, self.x = app, out, x
        self.started: list[subprocess.Popen] = []

    def start(self, home: Path) -> subprocess.Popen:
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        env.update(OPENSKYDIVE_FAKE="1", OPENSKYDIVE_HOME=str(home), OPENSKYDIVE_MCP_FILE=str(home / "mcp.json"),
                   RUST_BACKTRACE="1")
        with open(self.out / f"start-{len(self.started)}.log", "wb") as log:
            self.started.append(subprocess.Popen(self.app, stdout=log, stderr=subprocess.STDOUT, env=env))
        return self.started[-1]

    def bars(self) -> list[dict]:
        return [w for w in ring.read(self.x, False) if w["title"] == ring.BAR and w["viewable"]]

    def one_bar(self) -> bool:
        """One bar comes up, and stays."""
        if not wait_for(lambda: len(self.bars()) == 1, STARTS_S):
            return False
        time.sleep(STAYS_S)
        return len(self.bars()) == 1

    def running(self) -> list[subprocess.Popen]:
        return [app for app in self.started if app.poll() is None]

    def kill(self) -> None:
        for app in self.running():
            app.kill()
            app.wait()


def new_home() -> Path:
    home = Path(tempfile.mkdtemp(prefix="openskydive-home-"))
    # Later than any version, so no notice of an update opens.
    (home / "settings.json").write_text(json.dumps({"mcpEnabled": True, "lastVersion": "999.0.0"}))
    return home


def link(home: Path) -> str:
    """What the running copy wrote for other agents: a new one for each run of the app."""
    file = home / "mcp.json"
    return file.read_text() if file.exists() else ""


def check(desk: Desk) -> list[tuple[bool, str]]:
    results = []
    home = new_home()
    first = desk.start(home)
    results.append((bool(wait_for(lambda: link(home), STARTS_S)), "the first start writes the link for other agents"))
    written = link(home)
    for bar in ("closed", "open"):
        again = desk.start(home)
        wait_for(lambda: again.poll() is not None, STARTS_S)
        results.append((again.poll() == 0, f"bar {bar}: the app started again ends by itself, with {again.poll()}"))
        results.append((desk.one_bar(), f"bar {bar}: the first copy's bar is on screen"))
    results.append((desk.running() == [first], "only the first copy runs"))
    results.append((link(home) == written, "the link for other agents still leads to it"))
    desk.start(new_home())
    time.sleep(STAYS_S)
    results.append((len(desk.running()) == 2, "a copy with another settings folder runs beside it"))
    desk.kill()
    after = desk.start(home)
    wait_for(lambda: link(home) != written, STARTS_S)
    results.append((link(home) != written and desk.running() == [after], "after a kill the next start goes on"))
    desk.kill()
    fresh = new_home()
    both = [desk.start(fresh), desk.start(fresh)]
    wait_for(lambda: len(desk.running()) < len(both), STARTS_S)
    results.append((len(desk.running()) == 1, "of two starts at once one goes on"))
    results.append((desk.one_bar(), "and its bar is on screen"))
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--app", required=True, help="the built app binary")
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="second-start-"), help="where the app's output goes")
    a = ap.parse_args()
    out = Path(a.out)
    os.makedirs(out, exist_ok=True)
    desk = Desk([a.app], out, ring.X())
    try:
        results = check(desk)
    finally:
        desk.kill()
    logs = "".join(log.read_text(errors="replace") for log in out.glob("start-*.log"))
    results.append(("panicked" not in logs, "no Rust panic in the app's output"))
    for ok, line in results:
        print(("PASS  " if ok else "FAIL  ") + line)
    print(f"app output: {out}")
    return 0 if all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
