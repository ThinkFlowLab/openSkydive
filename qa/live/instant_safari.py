"""Safari for instant_browser.py. It has no debugging port, so its pages say themselves what they show and are asked for more.

It has one profile, the person's own, and gets real keys to open its windows: only for a hosted Mac."""

import json
import os
import queue
import select
import socket
import subprocess
import time

from instant_pages import ANSWERS_WITHIN_S, LOOK, Browser, _Pages

# The server answers late, so that a page behind another, whose timers Safari slows down, still reports often.
REPORT = """<script>
sessionStorage.tab ??= Math.random().toString(36).slice(2);  // stays with the tab
const born = Date.now() + Math.random();  // Safari's own time of the load drifts
let answer = null;
async function report() {
  const said = JSON.stringify({tab: sessionStorage.tab, url: location.href, look: {...JSON.parse(%s), loaded: born}, answer});
  answer = null;
  const asked = await (await fetch('/report', {method: 'POST', body: said})).json();
  if (asked) answer = {number: asked.number, value: eval(asked.expression)};
}
async function keepReporting() {
  for (;;) try { await report() } catch { await new Promise(done => setTimeout(done, 200)) }  // cut off while it was away
}
addEventListener('visibilitychange', () => report().catch(() => {}));
addEventListener('pagehide', () => navigator.sendBeacon('/gone', JSON.stringify({tab: sessionStorage.tab, loaded: born})));
keepReporting();
</script>""" % LOOK
TESTED, OTHER = 2, 1  # the windows
START_PAGE = {"id": "start page", "window": TESTED, "title": "Start Page", "shown": True, "ready": True, "focused": False, "width": 0, "view": 0, "side": 0,
              "scroll": 0, "bottom": 0, "loaded": 0.0, "values": "", "text": "", "pressed": [], "ticked": []}


def press(*lines: str) -> None:
    """Opens windows and tabs as a person would. System Events may press keys on GitHub's Macs, and scripts may not ask Safari."""
    script = ('tell application "System Events" to tell process "Safari"', "set frontmost to true", "delay 1", *lines, "end tell")
    subprocess.run(["osascript", *(word for line in script for word in ("-e", line))], check=True, timeout=30)


def with_cmd(key: str) -> str:
    return f'keystroke "{key}" using command down'


class Reports:
    """What each tab said last, and what it is asked next."""

    def __init__(self) -> None:
        self._tabs: dict[str, dict] = {}
        self._asked: dict[str, dict] = {}
        self._answers: queue.Queue[dict] = queue.Queue()
        self._number = self._heard = 0

    def heard(self, report: dict) -> dict | None:
        self._heard += 1
        self._tabs[report["tab"]] = {**report, "heard": self._heard}
        if report["answer"]:
            self._answers.put(report["answer"])
        return self._asked.pop(report["tab"], None)

    def gone(self, page: dict) -> None:
        """A page that took its place in the same tab may have reported before."""
        last = self._tabs.get(page["tab"])
        if last and last["look"]["loaded"] == page["loaded"]:
            del self._tabs[page["tab"]]

    def targets(self) -> list[dict]:
        return [{"id": tab, "url": last["url"], "title": last["look"]["title"], "window": OTHER if "//localhost" in last["url"] else TESTED}
                for tab, last in list(self._tabs.items())]

    def looks(self) -> list[dict]:
        """The start page cannot report. It is in front where no page of the window is."""
        tabs = {tab["id"]: (tab, last) for tab in self.targets() if (last := self._tabs.get(tab["id"]))}
        mine = [last for tab, last in tabs.values() if tab["window"] == TESTED]
        # A page that Safari puts to sleep as it hides may never say so. The one in front reports all the time.
        front = max((last for last in mine if last["look"]["shown"]), key=lambda last: last["heard"], default=None)
        found = [{**last["look"], "id": tab["id"], "window": tab["window"], "shown": last["look"]["shown"] and (last is front or tab["window"] == OTHER)}
                 for tab, last in tabs.values()]
        return [*found, START_PAGE] if mine and front is None else found

    def ask(self, target: dict, method: str, params: dict) -> dict:
        match method:
            case "Runtime.evaluate":
                self._number += 1
                self._asked[target["id"]] = {"number": self._number, "expression": params["expression"]}
                while (answer := self._answers.get(timeout=ANSWERS_WITHIN_S))["number"] != self._number:
                    pass
                return {"result": {"value": answer["value"]}}
            case "Page.navigate":  # typed: Safari's Back and Forward skip a page that a script opened
                press(with_cmd("1"), with_cmd("l"), "delay 1", f'keystroke {json.dumps(params["url"])}', "delay 1", "key code 36")
            case "Page.bringToFront":
                press(with_cmd("1"))
            case "Browser.close":
                press(with_cmd("q"))
        return {}


class Safari(Browser):
    def _command(self, program: str, flags: tuple[str, ...]) -> list[str]:
        if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
            raise SystemExit("Safari has one profile, the person's own: only on GitHub's Macs")
        self._devtools = reports = Reports()

        class Reported(_Pages):
            def body(self, name: str) -> str:
                return super().body(name) + REPORT

            def do_POST(self) -> None:
                said = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asked = reports.heard(said) if self.path == "/report" else reports.gone(said)
                if asked is None:
                    time.sleep(0.05)
                    if self.path == "/report" and self._hung_up():
                        reports.gone({"tab": said["tab"], "loaded": said["look"]["loaded"]})
                        return
                body = json.dumps(asked).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _hung_up(self) -> bool:
                """A page always waits for an answer, so one that waits no more has closed or left."""
                return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)

        self._server.RequestHandlerClass = Reported
        return ["open", "-W", "-a", program.partition("/Contents/")[0]]

    def _reader(self) -> Reports | None:
        return self._devtools if self._devtools.targets() else None

    def _open_first(self, url: str) -> subprocess.Popen[bytes]:
        return self._open(url)

    def _open_tested(self, *urls: str) -> None:
        press(with_cmd("n"))
        for url in urls:
            self._clock.sleep(1)
            self._open(url)
            self._until(lambda: any(page["url"] == url for page in self._devtools.targets()), f"{url} did not open")
        press(with_cmd("1"), "delay 1", with_cmd("w"))  # the empty tab that the window opened with

    def extra_rows(self) -> tuple[bool, ...]:
        return ()

    def back_to_the_page(self, before: tuple[bool, ...]) -> None:
        """Safari shows no small window after these commands."""

    def _bookmarks(self) -> int:
        return 0  # the model gets that request
