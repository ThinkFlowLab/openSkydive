"""Offline self-test of second_start.py, on a stand-in app that is right or wrong in one way. No display needed:
  bridge/.venv/bin/python qa/linux-smoke/selftest_second_start.py
"""
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import second_start  # noqa: E402

# Shows its bar as a file named after its process. `right` is one copy a folder; each other word is one mistake.
APP = '''#!{python}
import fcntl, json, os, sys, time, uuid
from pathlib import Path
home, bars, how = Path(os.environ["OPENSKYDIVE_HOME"]), Path({bars!r}), {how!r}
print("panicked at" if how == "panics" else "fine", os.environ.get("TEST_API_KEY"), flush=True)
lock = open(home / "lock", "a")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    if how not in ("no bar", "two copies"):
        (home / "ask").write_text("")
    if how != "two copies":
        sys.exit(3 if how == "ends badly" else 0)
again = (home / "mcp.json").exists()
if how == "never again" and again:
    sys.exit(0)
bar = bars / str(os.getpid())
if how == "two copies":
    bar.write_text("")
if json.loads((home / "settings.json").read_text())["mcpEnabled"]:
    (home / "mcp.json").write_text(uuid.uuid4().hex)
if how == "dies the second time" and again:
    sys.exit(0)
end = time.monotonic() + 60
while time.monotonic() < end:
    if (home / "ask").exists():
        (home / "ask").unlink()
        bar.unlink() if how == "toggles" and bar.exists() else bar.write_text("")
    time.sleep(0.01)
'''


def alive(pid: str) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    return True


def run(how: str) -> tuple[int, list[str], str]:
    """The exit code, the lines that failed, and what the app printed."""
    with tempfile.TemporaryDirectory() as folder:
        bars = Path(folder) / "bars"
        bars.mkdir()
        app = Path(folder) / "app"
        app.write_text(APP.format(python=sys.executable, bars=str(bars), how=how))
        app.chmod(0o755)
        second_start.ring.X = lambda: None
        shown = {"title": second_start.ring.BAR, "viewable": True}
        others = [{**shown, "viewable": False}, {**shown, "title": "another window"}]
        second_start.ring.read = lambda x, pointer: [] if pointer else others + [
            shown for bar in bars.iterdir() if alive(bar.name)]
        out = Path(folder) / "not made yet" / "out"
        if how != "right":
            out.mkdir(parents=True)
        sys.argv = ["second_start.py", "--app", str(app), "--out", str(out)]
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = second_start.main()
        failed = [line[6:] for line in said.getvalue().splitlines() if line.startswith("FAIL")]
        return code, failed, "".join(log.read_text() for log in sorted(out.iterdir()))


second_start.STARTS_S, second_start.STAYS_S = 2, 0.3
os.environ["TEST_API_KEY"] = "not-a-key"
code, failed, printed = run("right")
assert (code, failed) == (0, []), failed
assert printed == "fine None\n" * 7, printed
for how, expected in {
    "two copies": ["bar closed: the app started again ends by itself, with None", "bar closed: the first copy's bar is on screen",
                   "bar open: the app started again ends by itself, with None", "bar open: the first copy's bar is on screen",
                   "only the first copy runs", "the link for other agents still leads to it",
                   "a copy with another settings folder runs beside it", "of two starts at once one goes on",
                   "and its bar is on screen"],
    "no bar": ["bar closed: the first copy's bar is on screen", "bar open: the first copy's bar is on screen",
               "and its bar is on screen"],
    "toggles": ["bar open: the first copy's bar is on screen"],
    "ends badly": ["bar closed: the app started again ends by itself, with 3", "bar open: the app started again ends by itself, with 3"],
    "never again": ["after a kill the next start goes on"],
    "dies the second time": ["after a kill the next start goes on"],
    "panics": ["no Rust panic in the app's output"],
}.items():
    code, failed, _ = run(how)
    assert (code, failed) == (1, expected), (how, failed)
sys.argv = ["second_start.py"]
try:
    with contextlib.redirect_stderr(io.StringIO()):
        second_start.main()
    raise AssertionError("it ran without an app")
except SystemExit as error:
    assert error.code == 2, error.code
print("second_start.py tells a right app from seven wrong ones")
