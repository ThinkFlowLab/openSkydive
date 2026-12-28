"""Firefox for instant_browser.py, asked over WebDriver BiDi. It answers the few DevTools questions that instant_pages.Browser asks."""

import contextlib
import json
import os
import sqlite3
import subprocess
from pathlib import Path

from websockets.sync.client import connect

from browser_keys import PREFERENCES
from instant_pages import ANSWERS_WITHIN_S, LOOK, OPENS_WITHIN_S, Browser

# Firefox's own settings for a remote run would let two windows have the keyboard at once and lengthen a turn of the wheel.
SETTINGS = PREFERENCES | {"remote.prefs.recommended": False}


class Bidi:
    def __init__(self, address: str) -> None:
        self._line = connect(address, open_timeout=ANSWERS_WITHIN_S, max_size=None)
        self._last = 0
        self.send("session.new", {"capabilities": {}})

    def send(self, method: str, params: dict) -> dict:
        self._last += 1
        self._line.send(json.dumps({"id": self._last, "method": method, "params": params}))
        while (answer := json.loads(self._line.recv(timeout=OPENS_WITHIN_S))).get("id") != self._last:
            pass
        if answer["type"] == "error":
            raise ValueError(f"{method}: {answer['error']}: {answer['message']}")
        return answer["result"]

    def targets(self) -> list[dict]:
        found = []
        for tab in self.send("browsingContext.getTree", {"maxDepth": 0})["contexts"]:
            try:
                title = self._evaluate(tab["context"], "document.title")
            except (KeyError, ValueError):  # it loads or closes
                title = ""
            found.append({"id": tab["context"], "url": tab["url"], "title": title, "window": tab["clientWindow"]})
        return found

    def looks(self) -> list[dict]:
        found = []
        for target in self.targets():
            try:
                found.append({**json.loads(str(self._evaluate(target["id"], LOOK))), "id": target["id"], "window": target["window"]})
            except (KeyError, ValueError):
                continue
        return found

    def _evaluate(self, context: str, expression: str) -> object:
        return self.send("script.evaluate", {"expression": expression, "target": {"context": context}, "awaitPromise": True})["result"]["value"]

    def ask(self, target: dict, method: str, params: dict) -> dict:
        tab = {"context": target["id"]}
        match method:
            case "Runtime.evaluate":
                return {"result": {"value": self._evaluate(target["id"], params["expression"])}}
            case "Browser.getWindowForTarget":
                return {"windowId": target["window"]}
            case "Page.navigate":
                return self.send("browsingContext.navigate", {**tab, "url": params["url"], "wait": "none"})
            case "Page.bringToFront":
                return self.send("browsingContext.activate", tab)
            case "Page.close":
                return self.send("browsingContext.close", tab)
            case "Browser.close":
                return self.send("browser.close", {})
            case "Input.dispatchMouseEvent":
                button = {"mousePressed": "pointerDown", "mouseReleased": "pointerUp"}[params["type"]]
                return self.send("input.performActions", {**tab, "actions": [{"type": "pointer", "id": "mouse", "actions": [
                    {"type": "pointerMove", "x": params["x"], "y": params["y"]}, {"type": button, "button": 0}]}]})
        raise ValueError(method)

    def open_window(self, first: str, *others: str) -> None:
        tab = self.send("browsingContext.create", {"type": "window"})["context"]
        self.ask({"id": tab}, "Page.navigate", {"url": first})
        for url in others:
            tab = self.send("browsingContext.create", {"type": "tab", "referenceContext": tab, "background": True})["context"]
            self.ask({"id": tab}, "Page.navigate", {"url": url})


class Firefox(Browser):
    def _command(self, program: str, flags: tuple[str, ...]) -> list[str]:
        lines = (f"user_pref({json.dumps(name)}, {json.dumps(value)});\n" for name, value in SETTINGS.items())
        (self._profile / "user.js").write_text("".join(lines), encoding="utf-8")
        return [program, "-profile", str(self._profile), "-remote-debugging-port=0", "-wait-for-browser", *flags]

    def _open(self, *rest: str) -> subprocess.Popen[bytes]:
        looks_into_new_tabs = {"MOZ_REMOTE_ALLOW_SYSTEM_ACCESS": "1"}
        return subprocess.Popen([*self._program, *rest], env=os.environ | looks_into_new_tabs, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _reader(self) -> Bidi | None:
        path = self._profile / "WebDriverBiDiServer.json"
        if not path.exists() or not (text := path.read_text(encoding="utf-8")):
            return None
        at = json.loads(text)
        firefox = Bidi(f"ws://{at['ws_host']}:{at['ws_port']}/session")
        firefox.ask(firefox.targets()[0], "Page.navigate", {"url": self._url("Other", "localhost")})
        return firefox

    def _open_first(self, url: str) -> subprocess.Popen[bytes]:
        return self._open()  # with an address it opens an empty page all the same

    def _open_tested(self, *urls: str) -> None:
        self._devtools.open_window(*urls)

    def _bookmarks(self) -> int:
        return bookmarks_in(self._profile / "places.sqlite")


def bookmarks_in(places: Path) -> int:
    with contextlib.closing(sqlite3.connect(places)) as kept:
        return kept.execute("SELECT count(*) FROM moz_bookmarks JOIN moz_places ON fk = moz_places.id WHERE url LIKE 'http://127.0.0.1:%'").fetchone()[0]
