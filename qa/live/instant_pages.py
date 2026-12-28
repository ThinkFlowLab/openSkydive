"""The browser for instant_browser.py: a Chrome with a profile and pages of its own, asked over its debugging port."""

import contextlib
import http.server
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from sys import platform
from typing import TypeVar

from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import connect

from instant_bench import _activate_pid_macos, _find_chrome
from instant_commands import Tab, Window
from instant_live import Clock
from openskydive_bridge import instant

PAGE = """<!doctype html><meta charset="utf-8"><title>{name}</title>
<body style="margin:0;height:5000px;font:60px sans-serif;background:linear-gradient({colour},#fff)">
<div style="padding:40px">{name}</div>{field}{controls}{lines}</body>"""
FIELD = '<textarea autofocus style="margin:0 40px;font:40px sans-serif" rows="2">abc</textarea>'
# In the page Two. The number lies in the middle of the window, where a wheel over it would change it while it has the keyboard.
_OPTIONS = "".join(f"<option>{number}</option>" for number in range(12))
CONTROLS = """<style>#held > * {position:fixed;left:40px;font-size:20px} #held > .area {inset:0;overflow:auto;background:#fff} #held > .area + div {inset:0 0 0 auto;width:56px;background:#ccc} [hidden] {display:none}</style>
<div id="held"><select title="list" size="4" style="top:120px">%s</select><select title="closed list" style="top:240px">%s</select>
<input title="number" type="number" style="top:50%%;left:50%%;width:300px;height:160px;transform:translate(-50%%,-50%%)">
<input title="slider" type="range" style="top:280px"><textarea title="text" style="top:310px;width:120px">a b</textarea>
<button title="button" style="top:380px">b</button><input title="check box" type="checkbox" style="top:420px">
<a title="link" href="#held" style="top:450px">link</a><span style="top:480px"><input name="r" type="radio"><input title="radio" name="r" type="radio"></span>
<div class="area" tabindex="-1" title="only an area scrolls" hidden><div style="height:5000px;background:repeating-linear-gradient(#fff 0 40px,#9cf 40px 80px)">area</div></div><div hidden>strip</div></div>
<script>
const held = document.getElementById('held'), area = held.querySelector('.area'), named = title => held.querySelector(`[title="${title}"]`);
const lists = held.querySelectorAll('select');
const strip = area.nextElementSibling;
const background = document.body.style.backgroundImage;
function give(title) {
  const wide = title.startsWith('wide ');
  document.body.style.width = wide ? '6000px' : '';
  document.body.style.backgroundImage = wide ? 'repeating-linear-gradient(90deg, #fff 0 59px, #9cf 59px 137px)' : background;
  title = title.replace(/^wide /, '');
  strip.hidden = !title.endsWith('beside a strip');
  area.hidden = strip.hidden && title !== area.title;
  area.style.right = strip.hidden ? '' : '56px';
  document.body.style.height = title === 'a very long page' ? '500000px' : '5000px';
  document.body.contentEditable = title === 'a page to write in';
  document.documentElement.style.overflow = area.hidden ? '' : 'hidden';
  lists.forEach(list => list.selectedIndex = 5);
  named('number').value = named('slider').value = 50;
  named('radio').checked = true;
  if (area.hidden) window.scrollTo({left: wide ? 1500 : 0, top: 1500, behavior: 'instant'});
  else area.scrollTop = 1500;
  document.activeElement.blur();
  const page = ['page', 'a very long page', 'the page beside a strip', 'a page to write in'].includes(title);
  named('number').style.left = title === 'number at right' ? 'calc(100%% - 150px)' : '50%%';
  const holder = page ? document.body : named(title.replace(' beside a strip', '').replace(' at right', ''));
  holder?.focus({preventScroll: true});
  if (!page && !strip.hidden) held.append(holder);
  holder?.focus({preventScroll: true});
  return document.hasFocus() && document.activeElement === holder;
}
function values() {
  return [...lists].map(list => list.selectedIndex).concat([...held.querySelectorAll('input')].map(one => one.checked + one.value)).join();
}
</script>""" % (_OPTIONS, _OPTIONS)
LINES = "".join(f'<p style="padding:0 40px;color:#0006">{number}</p>' for number in range(1, 30))
NAMED = """<style>button, input, label, a {font: 24px sans-serif; margin: 0 8px}</style><div style="padding:0 32px;font:24px sans-serif">
<button>Count up</button><button>Delete draft</button><button>Twin</button><button>Twin</button><button disabled>Locked</button>
<a href="#here">More news</a></div><div style="padding:20px 32px;font:24px sans-serif">
<label><input type="checkbox">Rush order</label><label><input type="checkbox" checked>Gift wrap</label>
<input type="password" aria-label="Secret code" size="8"></div>
<style>[data-far] {position:absolute;left:32px;margin:0;font:24px sans-serif}</style>
<h2 data-far style="top:3600px">Delivery dates</h2><p data-far style="top:2400px">运费说明</p>
<div style="position:absolute;top:3000px;height:0;overflow:hidden"><p>Folded words</p></div>
<script>window.pressed = []; document.addEventListener('click', event => {
  const el = event.target;
  if (el.matches('button, a, [type=password], [type=checkbox]')) pressed.push(el.labels?.[0]?.textContent || el.textContent || el.ariaLabel) })</script>"""
COLOURS = {"Before": "#d8b4fe", "One": "#93c5fd", "Two": "#86efac", "Three": "#fcd34d", "Other": "#d1d5db"}
LOOK = """JSON.stringify({shown: document.visibilityState === 'visible', title: document.title, width: innerWidth,
 view: innerHeight, values: typeof values === 'function' ? values() : '',
 side: Math.round(scrollX), scroll: Math.round(typeof area === 'undefined' || area.hidden ? scrollY : area.scrollTop),
 bottom: Math.round(document.documentElement.scrollHeight - innerHeight),
 loaded: performance.timeOrigin, ready: document.readyState === 'complete', focused: document.hasFocus(),
 active: !window.pressed ? '' : document.activeElement.ariaLabel || document.activeElement.labels?.[0]?.textContent || document.activeElement.tagName,
 texts: [...document.querySelectorAll('[data-far]')].filter(el => { const at = el.getBoundingClientRect(); return at.top >= 0 && at.bottom <= innerHeight }).map(el => el.textContent),
 pressed: window.pressed || [], ticked: [...document.querySelectorAll('label input:checked')].map(el => el.parentElement.textContent),
 text: (document.querySelector('textarea') || {value: ''}).value})"""
Found = TypeVar("Found")
OPERAS_START_PAGE = "chrome://startpage"  # Opera keeps hidden ones that are no tabs
OPENS_WITHIN_S = 25.0
ANSWERS_WITHIN_S = 5.0
QUITS_WITHIN_S = 60.0
FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-search-engine-choice-screen", "--remote-debugging-port=0",
         "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding")

PROGRAMS = {
    "brave": ("brave-browser",),
    "edge": ("${ProgramFiles(x86)}/Microsoft/Edge/Application/msedge.exe",),
    "firefox": ("${ProgramFiles}/Mozilla Firefox/firefox.exe", "/Applications/Firefox.app/Contents/MacOS/firefox"),
    "opera": ("${LOCALAPPDATA}/Programs/Opera/opera.exe", "${ProgramFiles}/Opera/opera.exe", "/Applications/Opera.app/Contents/MacOS/Opera"),
}


def page(name: str) -> str:
    controls = NAMED if os.environ.get("OPENSKYDIVE_TEST_NAMED") == "true" else CONTROLS
    return PAGE.format(name=name, colour=COLOURS[name], field=FIELD if name == "Three" else "",
                       controls=controls if name == "Two" else "", lines=LINES)


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        name = urllib.parse.unquote(self.path.strip("/"))
        body = page(name).encode() if name in COLOURS else b""
        self.send_response(200 if body else 404)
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


class DevTools:
    """Chrome's debugging port."""

    def __init__(self, port: int) -> None:
        self._port = port

    def targets(self) -> list[dict]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self._port}/json/list", timeout=ANSWERS_WITHIN_S) as answer:
            return [target for target in json.load(answer) if target["type"] == "page"]

    def ask(self, target: dict, method: str, params: dict) -> dict:
        with connect(target["webSocketDebuggerUrl"], open_timeout=ANSWERS_WITHIN_S, max_size=None) as line:
            line.send(json.dumps({"id": 1, "method": method, "params": params}))
            while (answer := json.loads(line.recv(timeout=ANSWERS_WITHIN_S))).get("id") != 1:
                pass  # an event of the page
        return answer.get("result", {})

    def looks(self) -> list[dict]:
        """Every page in every window. One that closes meanwhile is left out."""
        found = []
        for target in self.targets():
            try:
                look = json.loads(self.ask(target, "Runtime.evaluate", {"expression": LOOK})["result"]["value"])
                if look["shown"] or not target["url"].startswith(OPERAS_START_PAGE):
                    found.append({**look, "id": target["id"], "window": self.ask(target, "Browser.getWindowForTarget", {})["windowId"]})
            except (OSError, KeyError, ValueError, WebSocketException):
                continue
        return found


def window_in(looks: list[dict], others: set[int]) -> Window | None:
    """The window under test, or None while it has no page in front, as when one loads."""
    mine = [look for look in looks if look["window"] not in others]
    front = [look for look in mine if look["shown"] and look["ready"]]
    if len(front) != 1:
        return None
    look = front[0]
    tab = Tab(look["title"], look["width"], look["scroll"], look["bottom"], look["loaded"], look["text"], look["focused"],
              look["values"], look["view"], tuple(look["pressed"]), tuple(look["ticked"]), look["side"],
              look["active"], tuple(look["texts"]))
    return Window(tuple(sorted(look["id"] for look in mine)), tab)


def titles_in(looks: list[dict], others: set[int]) -> list[str]:
    """The pages of the window under test that have loaded."""
    return sorted(look["title"] for look in looks if look["window"] not in others and look["ready"])


def bookmarks_in(profile: Path) -> int:
    path = profile / "Default" / "Bookmarks"
    return path.read_text(encoding="utf-8").count('"type": "url"') if path.exists() else 0


def port_in(profile: Path) -> int | None:
    """The debugging port that Chrome chose, once it has written it down."""
    path = profile / "DevToolsActivePort"
    words = path.read_text().split() if path.exists() else []
    return int(words[0]) if words else None


def _test_browser() -> str:
    name = os.environ.get("OPENSKYDIVE_TEST_BROWSER", "chrome")
    if name == "chrome":
        return _find_chrome()
    places = [os.path.expandvars(place) for place in PROGRAMS[name]]
    for place in places:
        if program := shutil.which(place):
            return program
    raise FileNotFoundError(f"{name}: {places}")


class Browser:
    """Two windows: one that no command is for, and in front of it the one under test."""

    def __init__(self, chrome_flags: tuple[str, ...], clock: Clock) -> None:
        program = _test_browser()
        self._clock = clock
        self._server = _Server(("127.0.0.1", 0), _Pages)
        threading.Thread(target=self._server.serve_forever, name="instant-pages", daemon=True).start()
        self._folder = tempfile.TemporaryDirectory(prefix="openskydive-instant-", ignore_cleanup_errors=True)
        self._profile = Path(self._folder.name)
        self._program = self._command(program, chrome_flags)
        self._process = self._open_first(self._url("Other", "localhost"))
        try:
            self._open_pages()
        except BaseException:
            self.close()
            raise

    def _command(self, program: str, flags: tuple[str, ...]) -> list[str]:
        return [program, f"--user-data-dir={self._profile}", *FLAGS, *flags, "--new-window"]

    def _open_first(self, url: str) -> subprocess.Popen[bytes]:
        return self._open("--window-position=40,60", "--window-size=700,600", url)

    def _open_tested(self, *urls: str) -> None:
        # Started as a person would: Windows gives the front to a window of a program that was just started.
        self._open("--window-position=200,120", "--window-size=1000,700", *urls)

    def _reader(self) -> DevTools | None:
        port = port_in(self._profile)
        return DevTools(port) if port else None

    def _bookmarks(self) -> int:
        return bookmarks_in(self._profile)

    def _open_pages(self) -> None:
        self._devtools = self._until(self._reader, "The browser opened no debugging port")
        self._others = self._until(lambda: {look["window"] for look in self._devtools.looks()}, "the first window did not open")
        self._open_tested(*map(self._url, ("Before", "Two", "Three")))
        self._until_titles(["Before", "Three", "Two"])
        first = next(target for target in self._devtools.targets() if target["title"] == "Before")
        self._devtools.ask(first, "Page.navigate", {"url": self._url("One")})
        self._until_titles(["One", "Three", "Two"])
        self._devtools.ask(first, "Page.bringToFront", {})
        _activate_pid_macos(self._process.pid)
        self._until(lambda: self.window().front.focused, "the window under test did not come to the front")

    def _until(self, found: Callable[[], Found], what: str) -> Found:
        deadline = self._clock.now() + OPENS_WITHIN_S
        while not (value := found()):
            if self._clock.now() >= deadline:
                raise SystemExit(f"{what} within {OPENS_WITHIN_S:.0f} s")
            self._clock.sleep(0.125)
        return value

    def _until_titles(self, titles: list[str]) -> None:
        self._until(lambda: titles_in(self._devtools.looks(), self._others) == titles, f"the pages {titles} did not open")

    def _url(self, name: str, host: str = "127.0.0.1") -> str:
        """The window that no command is for has a host of its own, because the browser zooms all pages of a host."""
        return f"http://{host}:{self._server.server_port}/{name}"

    def _open(self, *rest: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([*self._program, *rest], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def addresses(self) -> dict[str, str]:
        return {page["id"]: page["url"] for page in self._devtools.targets()}

    def open_address(self, address: str) -> bool:
        self._open(address)
        return True

    def wait_for_site(self, correct: Callable[[dict[str, str]], bool]) -> dict[str, str]:
        def snapshot() -> dict[str, str]:
            pages = self.addresses()
            return pages if correct(pages) else {}

        try:
            return self._until(snapshot, "Chrome did not show the requested address in a new tab")
        except SystemExit as error:
            pages = self.addresses()
            raise SystemExit(f"{error}. Chrome has {len(pages)} pages: {pages}") from error

    def window(self) -> Window:
        return self._until(lambda: window_in(self._devtools.looks(), self._others), "no page was in front")

    def panel_visible(self, panel: str, title: str) -> bool:
        probe = Path(__file__).with_name("edge_panel.ps1")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(probe), str(self._process.pid), panel],
                                capture_output=True, text=True, check=True, timeout=ANSWERS_WITHIN_S)
        owners = result.stdout.splitlines()
        return len(owners) == 1 and re.match(re.escape(title) + r"(?: and [0-9]+ more pages?)? - ", owners[0]) is not None

    def shown_id(self) -> str:
        return next(look["id"] for look in self._devtools.looks() if look["window"] not in self._others and look["shown"])

    def _page_shown(self) -> dict:
        front_id = self.shown_id()
        return next(target for target in self._devtools.targets() if target["id"] == front_id)

    def media_probe(self, expression: str) -> object:
        result = self._devtools.ask(self._page_shown(), "Runtime.evaluate",
                                    {"expression": expression, "returnByValue": True, "awaitPromise": True})
        return result["result"]["value"]

    def give_the_keyboard(self, control: str) -> None:
        """Puts the page Two back as it was, away from its top, with this control in use."""
        answer = self._devtools.ask(self._page_shown(), "Runtime.evaluate", {"expression": f"give({json.dumps(control)})"})
        if answer.get("result", {}).get("value") is not True:
            raise RuntimeError(f"The browser could not focus {control}: {answer}")
        self._clock.sleep(0.15)  # the browser tells the system what has the keyboard a little later

    def extra_rows(self) -> tuple[bool, ...]:
        window = instant._mac_front_window(self._process.pid) if platform == "darwin" else None
        return window[4] if window else ()

    def back_to_the_page(self, before: tuple[bool, ...]) -> None:
        """Clicks the page's margin, as a person would to close a small window of Chrome's."""
        page_shown = self._page_shown()
        self._devtools.ask(page_shown, "Page.bringToFront", {})
        for kind in ("mousePressed", "mouseReleased"):
            self._devtools.ask(page_shown, "Input.dispatchMouseEvent", {"type": kind, "x": 5, "y": 5, "button": "left", "clickCount": 1})

        if platform == "darwin":
            self._until(lambda: self._only_page_windows(before), "The browser did not close its popup")

    def _only_page_windows(self, before: tuple[bool, ...]) -> bool:
        window = instant._mac_front_window(self._process.pid)
        if window is None:
            return False
        _, _, _, count, extra_rows = window
        return count == len(self._others) + 1 and extra_rows in ((), before)

    def close_others(self) -> None:
        siblings = [page for page in self._devtools.targets()
                    if self._devtools.ask(page, "Browser.getWindowForTarget", {})["windowId"] in self._others]
        for target in siblings:
            with contextlib.suppress(WebSocketException):  # Chrome can close the socket before replying.
                self._devtools.ask(target, "Page.close", {})
        closing = {page["id"] for page in siblings}
        self._until(lambda: closing.isdisjoint(page["id"] for page in self._devtools.targets()), "the other window did not close")

    def others(self) -> list[tuple]:
        """What the other windows show, to see that no command reached them."""
        return [(look["title"], look["width"], look["scroll"], look["loaded"])
                for look in self._devtools.looks() if look["window"] in self._others]

    def editor_selection(self) -> tuple[str, int, int]:
        editor, = (target for target in self._devtools.targets() if target["url"] == self._url("Three"))
        read = "((t) => [t.value, t.selectionStart, t.selectionEnd])(document.querySelector('textarea'))"
        result = self._devtools.ask(editor, "Runtime.evaluate", {"expression": read, "returnByValue": True})
        text, start, end = result["result"]["value"]
        return text, start, end

    def quit(self) -> int:
        """Quits Chrome as a person would, which writes what it still has to its files, and says how many bookmarks it kept."""
        any_page, *_ = self._devtools.targets()
        with contextlib.suppress(ConnectionClosed, TimeoutError):  # it can be gone before it answers, or slow: the wait tells
            self._devtools.ask(any_page, "Browser.close", {})
        self._process.wait(timeout=QUITS_WITHIN_S)
        return self._bookmarks()

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
        self._server.shutdown()
        self._folder.cleanup()
