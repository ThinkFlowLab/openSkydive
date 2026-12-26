"""The browser for instant_browser.py: a Chrome with a profile and pages of its own, asked over its debugging port."""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from websockets.sync.client import connect

from instant_bench import _activate_pid_macos, _find_chrome
from instant_commands import Tab, Window

PAGE = """<!doctype html><meta charset="utf-8"><title>{name}</title>
<body style="margin:0;height:5000px;font:60px sans-serif;background:linear-gradient({colour},#fff)">
<div style="padding:40px">{name}</div>{field}{lines}</body>"""
FIELD = '<textarea autofocus style="margin:0 40px;font:40px sans-serif" rows="2">abc</textarea>'
# What a command can press by its name: one of a kind, one that is hard to take back, two with one name, one that is off.
CONTROLS = """<style>button, input, label, a {font: 24px sans-serif; margin: 0 8px}</style><div style="padding:0 32px;font:24px sans-serif">
<button>Count up</button><button>Delete draft</button><button>Twin</button><button>Twin</button><button disabled>Locked</button>
<a href="#here">More news</a></div><div style="padding:20px 32px;font:24px sans-serif">
<label><input type="checkbox">Rush order</label><label><input type="checkbox" checked>Gift wrap</label>
<input type="password" aria-label="Secret code" size="8"></div>
<script>window.pressed = []; document.addEventListener('click', event => {
  if (event.target.matches('button, a, [type=password]')) pressed.push(event.target.textContent || event.target.ariaLabel) })</script>"""
COLOURS = {"Before": "#d8b4fe", "One": "#93c5fd", "Two": "#86efac", "Three": "#fcd34d", "Other": "#d1d5db"}
LOOK = """JSON.stringify({shown: document.visibilityState === 'visible', title: document.title, width: innerWidth,
 scroll: Math.round(scrollY), bottom: Math.round(document.documentElement.scrollHeight - innerHeight),
 loaded: performance.timeOrigin, ready: document.readyState === 'complete', focused: document.hasFocus(),
 text: (document.querySelector('textarea') || {value: ''}).value, pressed: window.pressed || [],
 ticked: [...document.querySelectorAll('[type=checkbox]')].filter(box => box.checked).map(box => box.parentElement.textContent)})"""
OPENS_WITHIN_S = 25.0
FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-search-engine-choice-screen", "--remote-debugging-port=0",
         "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
         *(("--force-renderer-accessibility",) if sys.platform == "linux" else ()))
# On Linux a Chrome that was started without this and the flag above shows the driver no tree at all.
ACCESSIBLE = {**os.environ, "ACCESSIBILITY_ENABLED": "1"} if sys.platform == "linux" else None


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        name = urllib.parse.unquote(self.path.strip("/"))
        lines = "".join(f'<p style="padding:0 40px;color:#0006">{number}</p>' for number in range(1, 30))
        field = {"Two": CONTROLS, "Three": FIELD}.get(name, "")
        body = PAGE.format(name=name, colour=COLOURS.get(name, "#fff"), field=field, lines=lines).encode()
        self.send_response(200 if name in COLOURS else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


class _Server(http.server.ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Without HTTPServer's look for the computer's full name, for which macOS asks about the local network."""
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]


def _until(found: Callable[[], object], what: str) -> object:
    deadline = time.monotonic() + OPENS_WITHIN_S
    while time.monotonic() < deadline:
        if value := found():
            return value
        time.sleep(0.1)
    raise SystemExit(f"{what} within {OPENS_WITHIN_S:.0f} s")


class Browser:
    """Two windows: one that no command is for, and in front of it the one under test."""

    def __init__(self, extra: tuple[str, ...]) -> None:
        self._server = _Server(("127.0.0.1", 0), _Pages)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self._folder = tempfile.TemporaryDirectory(prefix="openskydive-instant-", ignore_cleanup_errors=True)
        self._profile = Path(self._folder.name)
        self._chrome = [_find_chrome(), f"--user-data-dir={self._profile}", *FLAGS, *extra, "--new-window"]
        self._process = self._open("--window-position=40,60", "--window-size=700,600", self._url("Other", "localhost"))
        try:
            self._open_pages()
        except BaseException:
            self.close()
            raise

    def _open_pages(self) -> None:
        _until(self._port_file, "Chrome opened no debugging port")
        self._port = int(self._port_file())
        _until(lambda: len(self._looks()) == 1, "the first window did not open")
        self._others = {look["window"] for look in self._looks()}
        # Started as a person would: Windows gives the front to a window of a program that was just started.
        self._open("--window-position=200,120", "--window-size=1000,700", *map(self._url, ("Before", "Two", "Three")))
        _until(lambda: self._names() == ["Before", "Three", "Two"], "the second window did not open")
        first = next(target for target in self._targets() if target["title"] == "Before")
        self._ask(first, "Page.navigate", {"url": self._url("One")})
        _until(lambda: self._names() == ["One", "Three", "Two"], "the window under test did not get its three pages")
        self._ask(first, "Page.bringToFront", {})
        _activate_pid_macos(self._process.pid)
        _until(lambda: self.window().front.focused, "the window under test did not come to the front")

    def show(self, name: str) -> None:
        """Brings the tab with this page to the front of the window under test, without a key."""
        self._ask(next(look for look in self._targets() if look["title"] == name), "Page.bringToFront", {})
        _until(lambda: self.window().front.name == name, f"{name} did not come to the front")

    def _names(self) -> list[str]:
        return sorted(look["title"] for look in self._looks() if look["window"] not in self._others and look["ready"])

    def _url(self, name: str, host: str = "127.0.0.1") -> str:
        """The window that no command is for has a host of its own, because the browser zooms all pages of a host."""
        return f"http://{host}:{self._server.server_port}/{name}"

    def _open(self, *rest: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([*self._chrome, *rest], env=ACCESSIBLE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _port_file(self) -> str:
        path = self._profile / "DevToolsActivePort"
        return path.read_text().split()[0] if path.exists() else ""

    def _targets(self) -> list[dict]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self._port}/json/list", timeout=5) as answer:
            return [target for target in json.load(answer) if target["type"] == "page"]

    def _ask(self, target: dict, method: str, params: dict) -> dict:
        with connect(target["webSocketDebuggerUrl"], open_timeout=5, max_size=None) as line:
            line.send(json.dumps({"id": 1, "method": method, "params": params}))
            while (answer := json.loads(line.recv(timeout=5))).get("id") != 1:
                pass
        return answer.get("result", {})

    def _looks(self) -> list[dict]:
        """Every page in every window. One that closes meanwhile is left out."""
        found = []
        for target in self._targets():
            try:
                look = json.loads(self._ask(target, "Runtime.evaluate", {"expression": LOOK})["result"]["value"])
                found.append({**look, "id": target["id"], "window": self._ask(target, "Browser.getWindowForTarget", {})["windowId"]})
            except (OSError, KeyError, ValueError, TimeoutError):
                continue
        return found

    def window(self) -> Window:
        """The window under test. While a page loads, no tab may be in front yet; it is looked at again."""
        def shown() -> tuple[list[dict], dict] | None:
            mine = [look for look in self._looks() if look["window"] not in self._others]
            front = [look for look in mine if look["shown"] and look["ready"]]
            return (mine, front[0]) if len(front) == 1 else None

        mine, front = _until(shown, "no page was in front")
        tab = Tab(front["title"], front["width"], front["scroll"], front["bottom"], front["loaded"], front["text"], front["focused"],
                  tuple(front["pressed"]), tuple(front["ticked"]))
        return Window(tuple(sorted(look["id"] for look in mine)), tab, self._bookmarks())

    def others(self) -> list[tuple]:
        """What the other windows show, to see that no command reached them."""
        return [(look["title"], look["width"], look["scroll"], look["loaded"]) for look in self._looks() if look["window"] in self._others]

    def _bookmarks(self) -> int:
        path = self._profile / "Default" / "Bookmarks"
        return path.read_text(encoding="utf-8").count('"type": "url"') if path.exists() else 0

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
        self._server.shutdown()
        self._folder.cleanup()
