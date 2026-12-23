"""Lets the installed app update itself from a local server and checks that the release runs afterwards.

Usage: in_app.py <app program> <release folder> <the release's program> <another installed file> <the release's file>
The app program is one built with the feature update-test (qa/update/build-test-app.sh). The release folder has the
signed update files and latest.json (scripts/sign-updates.sh). It replaces the installed app: CI only.
Both files must differ from the release's before, and be the release's afterwards.

First an --mcp session runs from the app, as another agent's would: the app must leave its files alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REFUSED = "Something still uses openSkydive's files"
RELEASES = "https://github.com/ThinkFlowLab/openSkydive/releases/download/"
SETTLES_S = 10  # an app or a session that still runs after this stays
UPDATES_S = 300  # a download, a check and an install


def sha256(path: Path) -> str | None:
    """None while an installer writes or swaps the file."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def ids(app: Path) -> set[int]:
    """The processes that run the app's own program."""
    if os.name == "nt":
        script = f"(Get-Process | Where-Object Path -eq '{app}').Id"
        found = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True)
    else:
        found = subprocess.run(["pgrep", "-f", f"^{app}$"], capture_output=True, text=True)
    return {int(line) for line in found.stdout.split()}


def serve(folder: Path) -> str:
    """The address of the release's latest.json on this computer, with its files' addresses changed to match."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    listed = (folder / "latest.json").read_text(encoding="utf-8")
    version = json.loads(listed)["version"]
    (folder / "local.json").write_text(listed.replace(f"{RELEASES}v{version}/", base), encoding="utf-8")
    return base + "local.json"


def start(app: Path, manifest: str, log: Path) -> subprocess.Popen[bytes]:
    home = Path(tempfile.mkdtemp())
    environment = {**os.environ, "OPENSKYDIVE_TEST_UPDATE": manifest, "OPENSKYDIVE_FAKE": "1",
                   "OPENSKYDIVE_HOME": str(home), "OPENSKYDIVE_MCP_FILE": str(home / "mcp.json")}
    with log.open("wb") as output:
        return subprocess.Popen([str(app)], env=environment, stdout=output, stderr=subprocess.STDOUT)


def fail(why: str, log: Path) -> None:
    sys.exit(f"FAILED: {why}. The app said:\n{log.read_text(errors='replace')}")


def wait(what: str, done: Callable[[], bool], log: Path) -> None:
    until = time.monotonic() + UPDATES_S
    while not done():
        if time.monotonic() > until:
            fail(f"{what}: not in {UPDATES_S} s", log)
        time.sleep(0.2)
    print(f"{what}: yes", flush=True)


def refuses_beside_an_agent(app: Path, installed: Callable[[], list[str | None]], manifest: str, log: Path) -> None:
    before = installed()
    agent = subprocess.Popen([str(app), "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    time.sleep(SETTLES_S)
    first = start(app, manifest, log)
    wait("With another agent's session open the app says so", lambda: REFUSED in log.read_text(errors="replace"), log)
    if agent.poll() is not None or installed() != before:
        fail("the app was replaced, or the agent's session ended", log)
    first.kill()
    first.wait()
    agent.communicate(timeout=UPDATES_S)  # ends its input, as a client that quits does


def main(arguments: list[str]) -> None:
    app, release, program, other, others = (Path(argument).resolve() for argument in arguments)
    log = Path(tempfile.mkdtemp()) / "app.log"
    wanted = [sha256(program), sha256(others)]

    def installed() -> list[str | None]:
        return [sha256(app), sha256(other)]

    if set(installed()) & set(wanted):
        sys.exit("FAILED: an installed file is the release's already")
    manifest = serve(release)
    refuses_beside_an_agent(app, installed, manifest, log)

    updater = start(app, manifest, log)
    wait("The files are the release's", lambda: installed() == wanted, log)
    wait("The app that installed it ended", lambda: updater.poll() is not None, log)
    wait("The release was started", lambda: bool(ids(app)), log)
    time.sleep(SETTLES_S)
    if not ids(app):
        fail("the release did not keep running", log)
    print("The app updated itself and runs again.")


if __name__ == "__main__":
    main(sys.argv[1:])
