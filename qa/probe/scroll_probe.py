"""Probe for issue 787: which keys change a control that has the keyboard, and what a wheel turn does in its place.

  bridge/.venv/bin/python -u qa/probe/scroll_probe.py --out DIR

It sends real input to a Chrome of its own: only for GitHub's machines. Each line that starts with FACT is an observation.
"""

import argparse
import contextlib
import http.server
import io
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "qa/live"), str(HERE.parents[1] / "bridge")]
from computer_use import Computer  # noqa: E402
from PIL import Image, ImageGrab  # noqa: E402

import instant_pages  # noqa: E402
from bridge_task import Bridge  # noqa: E402
from focus_readers import focused, pointer_at, switch_on  # noqa: E402
from instant_bench import _activate_pid_macos, _find_chrome  # noqa: E402
from instant_live import TASK, Clock, ending_in, reply_to  # noqa: E402
from instant_pages import FLAGS, DevTools, port_in  # noqa: E402
from openskydive_bridge.instant import desktop_target_reader  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

MAC, WIN = sys.platform == "darwin", sys.platform == "win32"
FOCUS = ("number", "range", "radio", "listbox", "text", "select")
PAGE = """<!doctype html><meta charset="utf-8"><title>NAME</title><style>
body{margin:0;height:9000px;font:24px sans-serif;background:repeating-linear-gradient(#fff 0 90px,#def 90px 180px)}
.c{position:fixed;left:10px;font-size:22px} .mid{left:50%!important;top:50%!important;transform:translate(-50%,-50%);width:320px;height:160px}
#inner{display:none;position:fixed;left:15%;top:20%;width:70%;height:60%;overflow:auto;background:#fe9}
#app{display:none;position:fixed;inset:0;background:#fff} #nav{position:absolute;left:0;top:0;bottom:0;width:25%;background:#ccc}
#main{position:absolute;left:25%;top:0;bottom:0;right:0;overflow:auto}
</style><h1>NAME</h1>
<select id="select" class="c" style="top:10px">OPTIONS</select>
<select id="listbox" class="c" size="4" style="top:60px">OPTIONS</select>
<input id="number" class="c" type="number" style="top:220px;width:90px">
<input id="range" class="c" type="range" min="0" max="100" style="top:270px;width:90px">
<span id="radios" class="c" style="top:320px">RADIOS</span>
<textarea id="text" class="c" rows="2" style="top:360px;width:120px">one two</textarea>
<div id="inner"><div style="height:4000px;background:repeating-linear-gradient(#fe9 0 60px,#fc6 60px 120px)">inner</div></div>
<div id="app"><div id="nav">nav</div><div id="main"><div style="height:4000px">main</div></div></div>
<script>
let moves = 0, wheels = []; const by = id => document.getElementById(id), start = {};
addEventListener('mousemove', () => moves++);
const noted = e => wheels.push([e.deltaY, e.deltaMode, e.clientX, e.clientY]);
function put(focus, place, listens, y) {
  removeEventListener('wheel', noted); if (listens) addEventListener('wheel', noted, {passive: false});
  document.activeElement.blur(); document.querySelectorAll('.mid').forEach(e => e.classList.remove('mid'));
  by('select').selectedIndex = by('listbox').selectedIndex = 5; by('number').value = by('range').value = 50; by('r3').checked = true;
  by('inner').style.display = place === 'inner' ? 'block' : 'none'; by('inner').scrollTop = 1500; scrollTo(0, y);
  by('app').style.display = place === 'app' ? 'block' : 'none'; by('main').scrollTop = 1500; document.body.style.height = place === 'app' ? '100px' : '';
  if (focus !== 'none') { const e = by(focus === 'radio' ? 'r3' : focus); e.focus({preventScroll: true});
    if (place === 'over') (focus === 'radio' ? by('radios') : e).classList.add('mid'); }
  moves = 0; wheels = []; return look(); }
function look() { return JSON.stringify({y: Math.round(scrollY), inner: Math.round(by(getComputedStyle(by('app')).display === 'block' ? 'main' : 'inner').scrollTop), select: by('select').selectedIndex,
  listbox: by('listbox').selectedIndex, number: +by('number').value, range: +by('range').value,
  radio: +document.querySelector('[name=r]:checked').value, active: document.activeElement.id || document.activeElement.tagName,
  focused: document.hasFocus(), moves, wheels: wheels.slice(0, 3), turns: wheels.length, page: innerHeight, end: document.documentElement.scrollHeight - innerHeight}); }
</script>"""
PAGE = (PAGE.replace("OPTIONS", "".join(f"<option>option {n}</option>" for n in range(12)))
        .replace("RADIOS", "".join(f'<input type="radio" name="r" id="r{n}" value="{n}"{" checked" if n == 3 else ""}>' for n in range(1, 6))))
VALUES = ("select", "listbox", "number", "range", "radio")
FAR = 100 if MAC or WIN else 20  # on Linux a page takes 0.3 s and a call ends after 30 s
BEFORE = {"select": 5, "listbox": 5, "number": 50, "range": 50, "radio": 3}


class Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = PAGE.replace("NAME", self.path.strip("/")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self) -> None:
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]


def fact(*words: object) -> None:
    print("FACT", *words, flush=True)


def until(found, what: str, seconds: float = 30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError, KeyError, ValueError):
            if value := found():
                return value
        time.sleep(0.1)
    raise SystemExit(f"{what} within {seconds} s")


class Chrome:
    def __init__(self, flags: list[str]) -> None:
        server = Server(("127.0.0.1", 0), Pages)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.profile = Path(tempfile.mkdtemp(prefix="scroll-probe-"))
        self.command = [_find_chrome(), f"--user-data-dir={self.profile}", *FLAGS, *flags, "--new-window"]
        self.url = f"http://127.0.0.1:{server.server_port}/"
        self.process = subprocess.Popen([*self.command, "--window-position=40,60", "--window-size=700,600", self.url + "Behind"])
        self.tools = DevTools(until(lambda: port_in(self.profile), "no port"))
        until(lambda: self.target("Behind"), "no first page")
        subprocess.Popen([*self.command, "--window-position=200,120", "--window-size=1000,700", self.url + "Probe"])
        until(lambda: self.target("Probe"), "no second page")
        time.sleep(2)
        self.front("Probe")

    def target(self, title: str) -> dict | None:
        return next((t for t in self.tools.targets() if t["title"] == title), None)

    def front(self, title: str) -> None:
        self.tools.ask(self.target(title), "Page.bringToFront", {})
        _activate_pid_macos(self.process.pid)
        time.sleep(0.7)

    def js(self, code: str, title: str = "Probe") -> dict:
        return json.loads(self.tools.ask(self.target(title), "Runtime.evaluate", {"expression": code})["result"]["value"])

    def put(self, focus: str, place: str, listens: bool = False, y: int = 3000) -> dict:
        self.js(f"put('{focus}','{place}',{str(listens).lower()},{y})")
        time.sleep(0.15)
        return self.js("look()")

    def settled(self) -> tuple[dict, float]:
        """The page once it stands still, and when it last moved."""
        began = moved = time.monotonic()
        last = self.js("look()")
        while time.monotonic() - moved < 0.5 and time.monotonic() - began < 6:
            time.sleep(0.03)
            now = self.js("look()")
            if (now["y"], now["inner"], [now[v] for v in VALUES]) != (last["y"], last["inner"], [last[v] for v in VALUES]):
                moved, last = time.monotonic(), now
        return self.js("look()"), moved - began

    def reload(self) -> None:
        self.tools.ask(self.target("Probe"), "Page.reload", {})
        time.sleep(1)


def changes(before: dict, after: dict) -> str:
    said = [f"page {before['y']}->{after['y']}"] if before["y"] != after["y"] else ["page still"]
    said += [f"inner {before['inner']}->{after['inner']}"] if before["inner"] != after["inner"] else []
    said += [f"VALUE {v} {BEFORE[v]}->{after[v]}" for v in VALUES if after[v] != BEFORE[v]]
    return ", ".join(said)


class Driver:
    def __init__(self, computer: Computer, log: io.TextIOBase, out: Path) -> None:
        self.computer, self.log, self.out = computer, log, out
        self.bind()

    def bind(self) -> None:
        computer, out = self.computer, self.out
        if MAC or WIN:
            found = self.quiet("list_windows", lambda: computer.list_windows(app_name="Google Chrome" if MAC else "chrome"))
            fact("windows", [(r.app_id, r.window_ref, r.title) for r in found.windows], found.stop_reasons)
            row = next(r for r in found.windows if re.match("Probe|One", r.title or ""))
            self.app, self.window = computer.app(row.app_id), row.window_ref
        else:
            apps = self.quiet("list_apps", computer.list_apps)
            fact("driver apps", [(a.display_name, a.window_titles) for a in apps])
            self.app = computer.app(next(a for a in apps if any(re.match("Probe|Behind|One|Other", t) for t in a.window_titles)).id)
            text = self.quiet("first tree read", lambda: self.app.read(view="tree")).text
            (out / "linux-first-tree.txt").write_text(text, encoding="utf-8")
            line = next(x for x in text.splitlines() if x.startswith("Window ") and "window=" in x and re.search("\"(?:Probe|One)", x))
            self.window = int(re.search(r"window=(\d+)", line)[1])

    def quiet(self, what: str, call, say: bool = True):
        """The call's result, with what the driver prints kept in a file."""
        began = time.perf_counter()
        try:
            with contextlib.redirect_stdout(self.log):
                result = call()
        finally:
            self.ms = (time.perf_counter() - began) * 1000
        if say:
            fact("time", what, f"{self.ms:.0f} ms")
        return result

    def press(self, key: str) -> None:
        if WIN:
            from computer_use.session import real_keys

            real_keys.run_started(key)
        self.bound(key, lambda: self.app.press_key(key, window=self.window), say=False)

    def bound(self, what: str, call, say: bool):
        """Once more with the window looked up again, when the driver says that the one it knew is gone."""
        try:
            return self.quiet(what, call, say)
        except Exception as error:  # noqa: BLE001
            if "identity no longer exists" not in str(error):
                raise
            fact("REBIND", what, repr(str(error)[:90]))
            ImageGrab.grab().save(self.out / f"rebind-{int(time.time())}.png")
            time.sleep(1)
            self.bind()
            return self.quiet(what, call, say)

    def shot(self, say: bool = False) -> tuple[int, int]:
        seen = self.bound("read image", lambda: self.app.read(view="image", window=self.window), say=say)
        picture = getattr(seen, "source_screenshot", None) or seen.screenshot  # without the rulers at the edges
        return Image.open(io.BytesIO(bytes(picture))).size

    def scroll(self, direction: str, at: tuple[int, int], pages: float) -> str:
        try:
            self.quiet("scroll", lambda: self.app.scroll(direction, at=at, pages=pages, window=self.window), say=False)
        except Exception as error:  # noqa: BLE001 - a probe writes down what went wrong
            return f"ERROR {' / '.join(str(error).split(chr(10))[:4])}"
        return "sent"


def keys(chrome: Chrome, driver: Driver) -> None:
    """Question 1."""
    for focus in ("none", *FOCUS):
        for key in ("pagedown", "down", "home", "end", *(("cmd+up", "cmd+down") if MAC else ())):
            before = chrome.put(focus, "plain")
            try:
                driver.press(key)
                said = f"{driver.ms:.0f} ms"
            except Exception as error:  # noqa: BLE001
                said = f"ERROR {str(error)[:200]!r}"
            after, _ = chrome.settled()
            fact("Q1", f"focus={focus}", f"key={key}:", changes(before, after), f"({said}; active {after['active']})")
            if focus == "select":
                ImageGrab.grab().save(driver.out / f"select-{key}.png")
                with contextlib.suppress(Exception):
                    driver.press("escape")
                chrome.reload()


def turn(chrome: Chrome, driver: Driver, front, words: str, direction: str, pages: float, before: dict, spot=(0.5, 0.5), other=False) -> None:
    width, height = driver.shot()
    read_ms, mouse, was = driver.ms, pointer_at(), front()
    said = driver.scroll(direction, (int(width * spot[0]), int(height * spot[1])), pages)
    after, moving = chrome.settled()
    now, mouse_after = front(), pointer_at()
    fact("Q2", words, f"{direction} {pages}:", changes(before, after), f"| {said}, read {read_ms:.0f} ms, scroll {driver.ms:.0f} ms, still moving {moving * 1000:.0f} ms after",
         f"| pointer {'stays' if mouse == mouse_after else f'{mouse}->{mouse_after}'}, page mousemoves {after['moves']}",
         f"| front {'same' if was == now else f'{was}->{now}'}, page has focus {before['focused']}->{after['focused']}",
         f"| wheel {after['turns']} {after['wheels']}" if after["turns"] else "", f"| behind {chrome.js('look()', 'Behind')['focused']}" if other else "")


def wheel(chrome: Chrome, driver: Driver, front) -> None:
    """Questions 2 and 3."""
    fact("image size", driver.shot(say=True), "page", chrome.js("JSON.stringify([innerWidth, innerHeight, outerWidth, outerHeight, devicePixelRatio])"))
    for focus in ("none", *FOCUS):
        turn(chrome, driver, front, f"plain focus={focus}", "down", 1, chrome.put(focus, "plain"))
        if focus != "none":
            for listens in (False, True) if focus == "number" else (False,):
                turn(chrome, driver, front, f"OVER focus={focus} listener={listens}", "down", 1, chrome.put(focus, "over", listens))
    for spot in ((0.985, 0.6), (0.02, 0.9)):
        turn(chrome, driver, front, f"EDGE point {spot}, focus=number over the middle", "down", 1, chrome.put("number", "over", True), spot)
        turn(chrome, driver, front, f"EDGE point {spot}, inner area", "down", 1, chrome.put("none", "inner", True), spot)
    for pages in (0.1, 0.25, 0.5, 1, 3):
        turn(chrome, driver, front, "amount", "down", pages, chrome.put("none", "plain", True))
    turn(chrome, driver, front, "amount", "up", 1, chrome.put("none", "plain", True))
    for direction in ("up", "down"):
        turn(chrome, driver, front, "to the end", direction, FAR, chrome.put("none", "plain"))
    for direction, pages in (("down", 1), ("down", 0.25), ("down", FAR), ("up", FAR)):
        turn(chrome, driver, front, "INNER", direction, pages, chrome.put("none", "inner"))
    ImageGrab.grab().save(driver.out / "inner.png")
    chrome.front("Behind")
    turn(chrome, driver, front, "window behind", "down", 1, chrome.put("none", "plain"), other=True)
    chrome.front("Probe")


def again(chrome: Chrome, driver: Driver) -> None:
    """One picture for many turns, with and without what the driver reads afterwards. Issue 767."""
    from computer_use.client import computer as client

    view = getattr(client, "POSTWRITE_VIEW", None)
    for unseen in (False, True) if view is not None else (False,):
        chrome.put("none", "plain", y=500)
        width, height = driver.shot()
        token = view.set("none") if unseen else None
        took, said = [], ""
        for _ in range(8):
            said = driver.scroll("down", (width // 2, height // 2), 0.3)
            took.append(round(driver.ms))
            if said != "sent":
                break
        if token is not None:
            view.reset(token)
        fact("767 one picture, 8 turns of 0.3, without the read after it" if unseen else "767 one picture, 8 turns of 0.3", took, said, changes({"y": 500, "inner": 1500}, chrome.settled()[0]))


def who(chrome: Chrome, driver: Driver | None) -> None:
    """Question 4."""
    for focus in ("none", *FOCUS):
        chrome.put(focus, "plain")
        fact("Q4", "before the driver" if driver is None else "with the driver", f"focus={focus}:", focused(chrome.process.pid), "| again:", focused(chrome.process.pid))
        if driver is not None:
            text = driver.quiet("read tree", lambda: driver.app.read(view="tree", window=driver.window), say=False).text
            (driver.out / f"tree-{focus}.txt").write_text(text, encoding="utf-8")
            fact("Q4", f"driver tree focus={focus}: {driver.ms:.0f} ms;", [x.strip()[:140] for x in text.splitlines() if "focus" in x.lower()][:4])


def element(chrome: Chrome, driver: Driver) -> None:
    before = chrome.put("number", "over", True)
    text = driver.quiet("tree for element", lambda: driver.app.read(view="tree", window=driver.window)).text
    rows = [m for m in re.finditer(r"^\s*(?:Region: )?(\d+) (.*)$", text, re.M) if re.search(r"(?:web area|html content|document)\b", m[2], re.I)]
    if not rows:
        return fact("element: no document in the tree")
    fact("element row", rows[0][0].strip()[:120])
    try:
        driver.quiet("element.scroll", lambda: driver.app.element(int(rows[0][1]), window=driver.window).scroll("down", pages=1))
        said = "sent"
    except Exception as error:  # noqa: BLE001
        said = f"ERROR {str(error)[:300]!r}"
    fact("element.scroll on the document, number over the middle:", changes(before, chrome.settled()[0]), said)


def bridge(chrome: Chrome, out: Path) -> None:
    """Question 1 with the words themselves, through the bridge as the app starts it."""
    model = ScriptedModel([])
    os.environ.update(model.env)
    talks, last = Bridge(out, TASK), None

    log = (out / "bridge-events.jsonl").open("w", encoding="utf-8")

    def say(words: str) -> str:
        nonlocal last
        asked = len(model.requests)
        lines = ([{"type": "start", "task": TASK, "text": words, "mode": "act"}] if last is None else
                 [{"type": "follow_up", "task": TASK, "text": words, "previous_request": last[0], "previous_summary": last[1]}])
        for line in lines:
            talks.send(line)
        ended, deadline = ("nothing in time", ""), time.monotonic() + 40
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = talks.q.get(timeout=left)[1]
                log.write(line)
                log.flush()
                event = json.loads(line)
            except queue.Empty:
                break
            if (found := ending_in(event, False)) is not None:
                ended = found
                break
            if (reply := reply_to(event, False)) is not None:
                talks.send(reply)
        last = words, ended[1]
        return f"{ended[0]} {ended[1]!r}, model calls {len(model.requests) - asked}"

    try:
        for _ in range(3):
            fact("bridge warm-up", said := say("reset zoom"))
            if said.startswith("done") and said.endswith(" 0"):
                break
        for focus in ("none", *FOCUS):
            for words in ("scroll down", "scroll down a little", "scroll to the top", "scroll to the bottom"):
                before = chrome.put(focus, "plain")
                said = say(words)
                fact("BRIDGE", f"focus={focus}", repr(words) + ":", changes(before, chrome.settled()[0]), "|", said, "| focus reader:", focused(chrome.process.pid))
                if focus == "select":
                    chrome.reload()
    finally:
        talks.close()
        model.close()


class Known(Chrome):
    """The browser of the live test, which the bridge is known to find, with this probe's page in it."""

    def __init__(self, flags: list[str]) -> None:
        instant_pages.page = lambda name: PAGE.replace("NAME", name)
        self.browser = instant_pages.Browser(tuple(flags), Clock(time.monotonic, time.sleep))
        self.tools, self.process = self.browser._devtools, self.browser._process

    def target(self, title: str) -> dict | None:
        return super().target({"Probe": "One", "Behind": "Other"}.get(title, title))


def third(chrome: Chrome, computer: Computer, log: io.TextIOBase, out: Path, front) -> None:
    """What the first two runs left open."""
    pid = chrome.process.pid
    chrome.put("number", "plain")
    fact("3a focus before any driver call:", focused(pid))
    driver = Driver(computer, log, out)
    fact("3a after list_windows:", focused(pid))
    for _ in range(2):
        driver.press("pagedown")
        time.sleep(1)
        fact("3a after a key:", focused(pid))
    driver.shot()
    time.sleep(1)
    fact("3a after an image:", focused(pid))
    for fresh in (True, False):
        for key in (("cmd+up", "cmd+down", "home", "end") if MAC else ("home", "end")):
            if fresh:
                chrome.reload()
                chrome.js("scrollTo(0, 3000), look()")
                time.sleep(0.3)
                before = chrome.js("look()")
            else:
                before = chrome.put("none", "plain")
            driver.press(key)
            fact("3b", "fresh page" if fresh else "after blur", key + ":", changes(before, chrome.settled()[0]))
    for key in ("pagedown", "end"):
        before = chrome.put("none", "app")
        driver.press(key)
        fact("3c only an area scrolls,", key + ":", changes(before, chrome.settled()[0]))
    for spot in ((0.5, 0.5), (0.985, 0.6), (0.02, 0.9)):
        turn(chrome, driver, front, f"3c only an area scrolls, point {spot}", "down", 1, chrome.put("none", "app"), spot)
    ImageGrab.grab().save(out / "app.png")
    for gap in (0.0, 0.3):
        chrome.put("none", "plain", y=500)
        width, height = driver.shot()
        places = []
        for _ in range(6):
            driver.scroll("down", (int(width * 0.985), int(height * 0.6)), 0.3)
            time.sleep(gap)
            places.append((chrome.js("look()")["y"], round(driver.ms)))
        fact(f"3e turns of 0.3 with {gap} s between, (y, ms):", places, "then", chrome.settled()[0]["y"])
    for _ in range(3):
        chrome.put("none", "plain", y=500)
        width, height = driver.shot()
        shown = driver.ms
        began = time.perf_counter()
        said = driver.scroll("up", (int(width * 0.985), int(height * 0.6)), 1)
        fact("3f read and turn:", f"{shown:.0f} + {(time.perf_counter() - began) * 1000:.0f} ms", said, chrome.settled()[0]["y"])
    chrome.reload()
    before = chrome.put("none", "plain")
    said = driver.scroll("down", (int(width * 0.985), int(height * 0.6)), 1)
    fact("3g a picture from before the page was loaded again:", said, changes(before, chrome.settled()[0]))
    chrome.put("none", "plain", y=8400)
    width, height = driver.shot()
    began, seen = time.perf_counter(), []
    pull = threading.Thread(target=lambda: driver.scroll("up", (int(width * 0.985), int(height * 0.6)), 18))
    pull.start()
    while pull.is_alive():
        seen.append((round(time.perf_counter() - began, 1), chrome.js("look()")["y"]))
        time.sleep(0.4)
    fact("3h 18 pages up, (s, y):", seen, "end", chrome.settled()[0]["y"], f"{driver.ms:.0f} ms")


def third_run(flags: list[str], out: Path) -> None:
    chrome = Known(flags)
    read = desktop_target_reader()

    def front() -> str:
        target = read() if read else None
        return "none" if target is None else f"{target.app}:{target.window}"

    code = "import time; from openskydive_bridge.instant import desktop_target_reader as d; r = d(); [print(round((lambda t: (r(), time.perf_counter() - t)[1])(time.perf_counter()), 3), r()) for _ in range(3)]"
    said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    fact("reader in a process of its own:", repr(said.stdout), said.stderr[-200:])
    if MAC:
        bridge(chrome, out)
        chrome.front("Probe")
    with (out / "driver.txt").open("w", encoding="utf-8") as log, Computer() as computer:
        third(chrome, computer, log, out, front)
    chrome.process.kill()
    os._exit(0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--third", action="store_true")
    parser.add_argument("--only-cold", action="store_true")
    parser.add_argument("--chrome-flag", action="append", default=[])
    chosen = parser.parse_args()
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("this sends real input: only on GitHub's machines")
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    limit = threading.Timer(15 * 60, lambda: (fact("the time is up"), os._exit(3)))
    limit.daemon = True
    limit.start()
    if chosen.third:
        try:
            third_run(chosen.chrome_flag, out)
        except Exception:  # noqa: BLE001 - the browser's threads must not keep the job
            traceback.print_exc()
            os._exit(1)
    failed = 0
    chrome = Chrome(chosen.chrome_flag)
    read = desktop_target_reader()

    def front() -> str:
        target = read() if read else None
        return "none" if target is None else f"{target.app}:{target.window}"

    fact("front", front(), "pointer", pointer_at(), "chrome", chrome.tools.ask(chrome.target("Probe"), "Browser.getVersion", {}).get("product"))
    who(chrome, None)
    if chosen.only_cold:
        os._exit(0)
    if MAC or WIN:
        bridge(chrome, out)
        chrome.front("Probe")
    if MAC:
        fact("Q4 accessibility switched on:", switch_on(chrome.process.pid))
        for _ in range(8):
            chrome.put("number", "plain")
            fact("Q4 after switching on, focus=number:", focused(chrome.process.pid))
            time.sleep(0.25)
    with (out / "driver.txt").open("w", encoding="utf-8") as log, Computer() as computer:
        driver = Driver(computer, log, out)
        for part in (lambda: keys(chrome, driver), lambda: wheel(chrome, driver, front), lambda: again(chrome, driver),
                     lambda: element(chrome, driver), lambda: who(chrome, driver)):
            try:
                part()
            except Exception as error:  # noqa: BLE001 - the other questions are still asked
                failed += 1
                fact("PART FAILED", repr(error)[:600])
                chrome.reload()
    chrome.process.kill()
    fact("parts failed", failed)
    os._exit(min(failed, 1))


if __name__ == "__main__":
    main()
