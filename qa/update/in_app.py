"""Lets the installed app update itself from a local server and checks that the release's own program runs afterwards.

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
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REFUSED = "Something still uses openSkydive's files"
RELEASES = "https://github.com/ThinkFlowLab/openSkydive/releases/download/"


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
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    listed = json.loads((folder / "latest.json").read_text(encoding="utf-8"))
    for entry in listed["platforms"].values():
        assert entry["url"].startswith(RELEASES), entry
        entry["url"] = base + entry["url"].rsplit("/", 1)[1]
    (folder / "local.json").write_text(json.dumps(listed), encoding="utf-8")
    return base + "local.json"


def start(app: Path, manifest: str, log: Path) -> subprocess.Popen[bytes]:
    home = Path(tempfile.mkdtemp())
    environment = {**os.environ, "OPENSKYDIVE_TEST_UPDATE": manifest, "OPENSKYDIVE_FAKE": "1",
                   "OPENSKYDIVE_HOME": str(home), "OPENSKYDIVE_MCP_FILE": str(home / "mcp.json")}
    with log.open("wb") as output:
        return subprocess.Popen([str(app)], env=environment, stdout=output, stderr=subprocess.STDOUT)


def wait(what: str, done, log: Path, seconds: int = 300) -> None:
    until = time.monotonic() + seconds
    while not done():
        if time.monotonic() > until:
            sys.exit(f"FAILED: {what} did not happen in {seconds} s. The app said:\n{log.read_text(errors='replace')}")
        time.sleep(1)
    print(f"{what}: yes", flush=True)


def main() -> None:
    app, release, program, other, others = (Path(argument).resolve() for argument in sys.argv[1:6])
    before, wanted = [sha256(app), sha256(other)], [sha256(program), sha256(others)]
    assert before[0] != wanted[0] and before[1] != wanted[1], "the installed files are the release's already"
    manifest, log = serve(release), Path(tempfile.mkdtemp()) / "app.log"

    agent = subprocess.Popen([str(app), "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    time.sleep(10)
    assert agent.poll() is None, "the --mcp session ended by itself"
    first = start(app, manifest, log)
    wait("With another agent's session open the app says to close it", lambda: REFUSED in log.read_text(errors="replace"), log)
    assert [sha256(app), sha256(other)] == before, "the app was replaced under another agent's session"
    first.kill()
    first.wait()
    assert agent.stdin is not None
    agent.stdin.close()
    agent.wait(timeout=60)

    second = start(app, manifest, log)
    wait("The app was replaced by the release", lambda: [sha256(app), sha256(other)] == wanted, log)
    wait("The app that installed it ended", lambda: second.poll() is not None, log, 60)
    wait("The release was started", lambda: bool(ids(app) - {second.pid}), log, 120)
    time.sleep(10)
    assert ids(app), "the release did not keep running"
    print("The app updated itself and runs again.")


if __name__ == "__main__":
    main()
