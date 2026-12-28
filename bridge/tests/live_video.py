"""Says the video commands to the bridge with a page and a video of its own in a real Chrome, on a disposable hosted desktop."""

import argparse
import contextlib
import http.server
import json
import lzma
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

BRIDGE = Path(__file__).resolve().parents[1]
QA = BRIDGE.parent / "qa" / "live"
sys.path[:0] = [str(QA), str(BRIDGE)]
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from PIL import ImageGrab  # noqa: E402
from websockets.exceptions import WebSocketException  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_bench import _activate_pid_macos, _find_chrome  # noqa: E402
from instant_live import ENDS_WITHIN_S, TASK, ending_in, reply_to, small  # noqa: E402
from instant_pages import FLAGS, DevTools, _Server, port_in  # noqa: E402
from video_steps import Look, Step, faults, steps_for  # noqa: E402
from openskydive_bridge.run_log import VARIABLE  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

STAYS_FOR_S = 1.5
HINT_S = 9.0  # Chrome's own words on how to leave full screen lie over the page this long
CLIP = '<video src="/video.webm" controls autoplay width="480"></video>'
FIELD = "<textarea>abc</textarea>"
AD = """<a href="#ad" onclick="ads++">Big sale</a><p>Sponsored</p>"""
PLAYER = """<div id="player" style="background:#fff"><video src="/video.webm" autoplay width="480"></video>
<button aria-label="Full screen keyboard shortcut f" onclick="full(this)">full</button>
<button aria-label="Pause keyboard shortcut k">pause</button>%s</div>
<script>function full(button) {
  if (document.fullscreenElement) document.exitFullscreen(); else document.getElementById('player').requestFullscreen();
}
document.onfullscreenchange = () => document.querySelector('button').ariaLabel = (document.fullscreenElement ? 'Exit full' : 'Full') + ' screen keyboard shortcut f';
</script>"""
STUCK = CLIP + "<script>navigator.mediaSession.setActionHandler('seekto', () => {})</script>"  # the page takes the request and does nothing
FAST = "<script>document.querySelector('video').defaultPlaybackRate = document.querySelector('video').playbackRate = 2</script>"
LESSON = """<p>Sponsored</p><a href="#ads" onclick="ads++">Ads</a><button onclick="skipped++">Skip</button><button>Next lesson</button>"""
MAP = """<button aria-label="Full screen" onclick="document.documentElement.requestFullscreen()">full</button><button>Zoom in</button>"""
KEYS = """<div id="player"><video src="/video.webm" autoplay width="480"></video>
<div role="slider" tabindex="0" aria-label="Seek slider" aria-valuemin="0" aria-valuemax="300">slider</div></div><textarea>abc</textarea>
<script>const video = document.querySelector('video'), slider = document.querySelector('[role=slider]');
const words = seconds => `${Math.floor(seconds / 60)} minutes ${seconds % 60} seconds`;
video.ontimeupdate = video.onseeked = () => {
  slider.ariaValueNow = Math.floor(video.currentTime);
  slider.ariaValueText = `${words(Math.floor(video.currentTime))} of ${words(300)}`;
};
addEventListener('keydown', event => {
  if (event.target.matches('textarea')) return;
  if (event.key === 'l') video.currentTime += 10; else if (event.key === 'j') video.currentTime -= 10; else if (event.key === '0') video.currentTime = 0;
});</script>"""
PAGES = {
    "Clip": CLIP + FIELD, "Pair": CLIP + CLIP, "Idle": CLIP + CLIP.replace(" autoplay", ""), "Text": FIELD,
    "Player": PLAYER % '<button onclick="skipped++">Skip Ad</button>' + AD, "No skip": PLAYER % "" + AD,
    "Stuck": STUCK, "Stuck fast": STUCK + FAST, "Lesson": LESSON, "Map": MAP, "Keys": KEYS,
}
WATCH = "<script>let keys = 0, ads = 0, skipped = 0; addEventListener('keydown', () => keys++, true)</script>"
LOOK = """JSON.stringify({time: document.querySelector('video')?.currentTime ?? 0, playing: !(document.querySelector('video')?.paused ?? true),
 full: !!document.fullscreenElement, keys, ads, skipped, text: document.querySelector('textarea')?.value ?? '',
 rate: document.querySelector('video')?.playbackRate ?? 1, covers: outerHeight >= screen.height})"""
SITE = "www.youtube.com"  # Chrome takes this name to the test's own server, and every other name to nowhere
TIME = "document.querySelector('video')?.currentTime ?? null"


class Pages(http.server.BaseHTTPRequestHandler):
    # 300 seconds of one colour and silence, made with ffmpeg.
    video = lzma.decompress((QA / "video.webm.xz").read_bytes())

    def do_GET(self) -> None:
        name = "Keys" if self.path.startswith("/watch?") else self.path.strip("/").replace("%20", " ")
        if name == "video.webm":
            self._send_video(re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")))
        else:
            page = f'<!doctype html><meta charset="utf-8"><title>{name} page</title>{WATCH}{PAGES.get(name, "")}'
            self._send(200 if name in PAGES else 404, "text/html", page.encode(), {})

    def _send_video(self, part: re.Match[str] | None) -> None:
        first, last = (int(part[1]), int(part[2] or len(self.video) - 1)) if part else (0, len(self.video) - 1)
        self._send(206 if part else 200, "video/webm", self.video[first:last + 1],
                   {"Accept-Ranges": "bytes"} | ({"Content-Range": f"bytes {first}-{last}/{len(self.video)}"} if part else {}))

    def _send(self, status: int, kind: str, body: bytes, more: dict[str, str]) -> None:
        self.send_response(status)
        for name, value in ({"Content-Type": kind, "Content-Length": str(len(body))} | more).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def handle(self) -> None:
        with contextlib.suppress(ConnectionError):  # the browser needs no more of the video
            super().handle()

    def log_message(self, format: str, *args: object) -> None:
        return


def secure(server: _Server, folder: Path) -> None:
    """Gives the server a certificate of its own, which Chrome is told not to check."""
    key = ec.generate_private_key(ec.SECP256R1())
    name, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SITE)]), datetime.now(timezone.utc)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
    path = folder / "test.pem"
    path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) + made.public_bytes(Encoding.PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path)
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)


def until(found: Callable[[], object], what: str) -> None:
    deadline = time.monotonic() + 25
    while not found():
        if time.monotonic() > deadline:
            raise SystemExit(f"{what} within 25 s")
        time.sleep(0.125)


def edge() -> str:
    """The other browser, which every hosted system has."""
    if sys.platform == "darwin":
        return "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    if sys.platform == "win32":
        return str(Path(os.environ["ProgramFiles(x86)"]) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    return shutil.which("microsoft-edge") or "microsoft-edge"


class Program:
    """A browser with a profile of its own. ``front``: the page that a command is for."""

    def __init__(self, program: str, folder: Path, address: Callable[[str], str], page: str, flags: tuple[str, ...]) -> None:
        self._address = address
        self._command = [program, f"--user-data-dir={folder}", *FLAGS, "--autoplay-policy=no-user-gesture-required", "--disable-sync",
                         "--window-position=100,80", "--window-size=1000,700", *flags]
        self._process = self._start(page, ())
        until(lambda: port_in(folder), f"{program} opened no debugging port")
        port = port_in(folder)
        assert port is not None
        self._tools = DevTools(port)
        self._front = ""
        until(lambda: self._started(page), f"{program} did not open {page}")

    def _start(self, page: str, how: tuple[str, ...]) -> subprocess.Popen[bytes]:
        return subprocess.Popen([*self._command, *how, self._address(page)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _started(self, page: str) -> bool:
        try:
            return self._came(page, set())
        except TimeoutError:  # a browser that starts can leave its first question open for long
            return False

    def _came(self, page: str, before: set[str]) -> bool:
        new = [target["id"] for target in self._tools.targets() if target["title"] == f"{page} page" and target["id"] not in before]
        self._front = new[0] if new else ""
        return bool(new)

    def open(self, page: str, *how: str) -> None:
        before = {target["id"] for target in self._tools.targets()}
        self._start(page, how)
        until(lambda: self._came(page, before), f"{page} did not open")
        self.has_the_keys()

    def has_the_keys(self) -> None:
        _activate_pid_macos(self._process.pid)
        until(lambda: self.run("document.hasFocus() && document.readyState === 'complete'"), "the page did not come to the front")

    def _ask(self, target: dict, expression: str) -> object:
        given = {"expression": expression, "returnByValue": True, "awaitPromise": True, "userGesture": True}
        return self._tools.ask(target, "Runtime.evaluate", given).get("result", {}).get("value")

    def run(self, expression: str) -> object:
        return self._ask(next(target for target in self._tools.targets() if target["id"] == self._front), expression)

    def behind(self) -> list[dict]:
        return [target for target in self._tools.targets() if target["id"] != self._front]

    def times_behind(self) -> list[float]:
        return [float(str(place)) for target in self.behind() if (place := self._ask(target, TIME)) is not None]

    def close_behind(self) -> None:
        for target in self.behind():
            with contextlib.suppress(WebSocketException, OSError):  # it can be gone before it answers
                self._tools.ask(target, "Page.close", {})
        until(lambda: not self.behind(), "the pages behind did not close")

    def plays(self) -> None:
        until(lambda: float(str(self.run(TIME))) > 1, "the video did not play")

    def close(self) -> None:
        self._process.kill()
        self._process.wait()


class Desk:
    """Chrome with the page in front, and what plays beside it."""

    def __init__(self, folder: Path, flags: tuple[str, ...]) -> None:
        self._server, self._site, self._folder = _Server(("127.0.0.1", 0), Pages), _Server(("127.0.0.1", 0), Pages), folder
        secure(self._site, folder)
        for server in (self._server, self._site):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self._flags = (*flags, "--ignore-certificate-errors",
                       f"--host-resolver-rules=MAP {SITE} 127.0.0.1:{self._site.server_port}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1")
        self._chrome = Program(_find_chrome(), folder / "chrome", self._url, "Text", self._flags)
        self._chrome.has_the_keys()
        self._other: Program | None = None

    def _url(self, page: str) -> str:
        if page == "Keys":
            return f"https://{SITE}/watch?v=test"
        return f"http://127.0.0.1:{self._server.server_port}/{page.replace(' ', '%20')}"

    def look(self) -> Look:
        others = self._chrome.times_behind() + ([float(str(self._other.run(TIME)))] if self._other else [])
        return Look(**json.loads(str(self._chrome.run(LOOK))), others=tuple(others))

    def show(self, step: Step) -> None:
        if step.beside == "app" and self._other is None:
            # Ubuntu 24.04 blocks the sandbox of Edge, and without a keyring in the session it waits for one.
            hosted = ("--no-sandbox", "--test-type", "--password-store=basic") if sys.platform == "linux" else ()
            self._other = Program(edge(), self._folder / "edge", self._url, "Clip", (*self._flags, *hosted))
            self._other.plays()
        chrome = self._chrome
        if step.beside in ("tab", "window"):
            chrome.open("Idle")
            chrome.plays()
        chrome.open(step.page, *(["--new-window"] if step.beside == "window" else []))
        if not step.beside or step.beside == "app":
            chrome.close_behind()
        if "<video" in PAGES[step.page]:
            chrome.plays()
            chrome.run("document.querySelectorAll('video').forEach(one => { if (!one.paused) one.currentTime = 40 })")
            if step.paused:
                chrome.run("document.querySelector('video').pause()")
        if step.typing:
            chrome.run("document.querySelector('textarea').focus()")
        if step.filled:
            chrome.run("document.querySelector('video').requestFullscreen()")
            time.sleep(HINT_S)
        time.sleep(1.5)  # the browser tells the system of its page and its video a little later

    def close(self) -> None:
        for program in filter(None, (self._other, self._chrome)):
            program.close()
        self._server.shutdown()
        self._site.shutdown()


def ending(bridge: Bridge, log: Callable[[str], object]) -> tuple[str, str]:
    deadline = time.monotonic() + ENDS_WITHIN_S
    while (left := deadline - time.monotonic()) > 0:
        try:
            event = json.loads(bridge.q.get(timeout=left)[1])
        except queue.Empty:
            break
        log(json.dumps(event, ensure_ascii=False) + "\n")
        if (ended := ending_in(event, False)) is not None:
            return ended
        if (reply := reply_to(event, False)) is not None:
            bridge.send(reply)
    return "nothing within the time", ""


def say(step: Step, desk: Desk, bridge: Bridge, model: ScriptedModel, log: Callable[[str], object]) -> tuple[list[str], str]:
    turns, beside = len(model.requests), len(model.beside)
    before, began = desk.look(), time.monotonic()
    bridge.send({"type": "start", "task": TASK, "text": step.words, "mode": step.mode})
    ended, said = ending(bridge, log)
    if ended != "done":
        bridge.send({"type": "stop", "task": TASK})
    took = time.monotonic() - began
    time.sleep(STAYS_FOR_S)
    after = desk.look()
    asked = len(model.requests) - turns + (0 if step.model else len(model.beside) - beside)
    found = faults(step, before, after, time.monotonic() - began, ended, said, asked)
    return found, f"{before.time:.2f} -> {after.time:.2f}, {took:.2f} s: {said}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Tries the video commands in a real browser.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chrome-flag", action="append", default=[])
    chosen = parser.parse_args()
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("This sends real input: it runs on a hosted runner only")
    out, flags = chosen.out.resolve(), tuple(chosen.chrome_flag)
    out.mkdir(parents=True, exist_ok=True)
    model, failed = ScriptedModel([]), 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, (out / "events.jsonl").open("w", encoding="utf-8") as log:
        desk = Desk(Path(folder), flags)
        with patch.dict(os.environ, model.env | {VARIABLE: str(out / "logs")}):
            bridge = Bridge(out, TASK)
        try:
            steps = steps_for(sys.platform, flags)
            for number, step in enumerate(steps, 1):
                if step.starts_full:
                    time.sleep(HINT_S)
                else:
                    desk.show(step)
                found, told = say(step, desk, bridge, model, log.write)
                small(ImageGrab.grab()).save(out / f"{number:02}.png")
                print(f"{'FAIL' if found else 'PASS'} {number:2} {step.page}{' beside a video in another ' + step.beside if step.beside else ''}: {step.words!r} {told} {'; '.join(found)}", flush=True)
                failed += bool(found)
        finally:
            bridge.close()
            desk.close()
            model.close()
    print(f"{len(steps) - failed} of {len(steps)} video commands did what they say")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
