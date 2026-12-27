"""Does the agent click twice when an app answers its first click late? Real browser, real clicks, no paid model.

A page of its own adds a mug on each click and turns green once it shows one. The first click shows at once (``now``), late
(``slow``) or gets lost (``lost``). Late is 0.7 s after the agent's first look at the page would have ended, as measured in the
trial before on this computer. The task is to add exactly one mug. The realtime brain runs as in the app, against a
stand-in for its model on this computer, which goes by the latest picture, as the brain's instructions say: it clicks
while that shows no mug. So a second mug means that it was given a look that was too early. The page counts, not the agent.
The button looks different under the pointer when it is clicked by its number. A place that is clicked by a point does not: there
a change under the pointer counts as the answer, as on a canvas. Only the macOS driver moves the pointer for a click by number.

  bridge/.venv/bin/python qa/live/slow_click.py --out DIR

It sends real clicks: hands off while it runs, about two minutes. On Linux run it in Xvfb, as the slow-click workflow does.
Exit code: 0 every trial ended with one mug; 1 one did not; 2 the page or a trial did not work, so the run says nothing.
"""

import argparse
import base64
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
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import takewhile
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "demo"), str(HERE.parents[1] / "bridge")]

from PIL import Image  # noqa: E402

import demo_platform  # noqa: E402
from bridge_task import ENDINGS, Bridge, answer_for, belongs  # noqa: E402
from form_page import DryPage  # noqa: E402
from instant_bench import _activate_pid_macos, _find_chrome  # noqa: E402

TITLE = "Slow mug shop"
BUTTON = "Add a mug"
TASK = f"In the window {TITLE}, add exactly one mug."
KINDS = ("now", "slow", "lost")
AIMS = ("element", "point")
CLICKS_MOST = 4
LATE_S = 0.7
TRIAL_S = 60.0
OPENS_WITHIN_S = 120.0  # Chrome's first start on a new computer has taken more than 20
COMES_FORWARD_S = 1.0
FLAGS = ("--window-position=80,60", "--window-size=640,520", "--no-first-run", "--no-default-browser-check", "--lang=en-US",
         "--disable-features=Translate,TranslateUI", "--disable-search-engine-choice-screen", "--disable-background-timer-throttling",
         "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding")


def _parts(messages: list[dict]) -> list[dict]:
    """What the model was given, in order, without its instructions."""
    contents = [m.get("content") for m in messages if m["role"] != "system"]
    return [part for content in contents for part in (content if isinstance(content, list) else [{"type": "text", "text": content or ""}])]


def _last(pattern: str, text: str) -> int | None:
    found = re.findall(pattern, text)
    return int(found[-1]) if found else None


def _clicks(messages: list[dict]) -> int:
    return sum(call["function"]["name"] == "click" for m in messages for call in m.get("tool_calls") or [])


def shows_a_mug(picture: str) -> bool:
    """Whether the page is green in this picture (a data URL), below its button."""
    image = Image.open(io.BytesIO(base64.b64decode(picture.partition(",")[2]))).convert("RGB")
    red, green, blue = image.getpixel((image.width // 2, image.height * 8 // 10))
    return green > red + 60 and green > blue + 60


def _newest_picture(messages: list[dict]) -> str | None:
    """None when none came since the last click: the driver could not take one."""
    since = takewhile(lambda message: not _clicks([message]), reversed(messages))
    return next((part["image_url"]["url"] for message in since for part in reversed(_parts([message])) if part["type"] == "image_url"), None)


def decide(messages: list[dict], at: list[int] | None) -> tuple[str, dict]:
    """The next action: click while no mug shows, then finish. ``at``: click there, not on the button's number."""
    text = "\n".join(part["text"] for part in _parts(messages) if part["type"] == "text")
    app, button = _last(rf"app=(\d+) [^\n]*{TITLE}", text), _last(rf"(\d+) button\b[^|\n]*?\b{BUTTON}\b", text)
    picture = _newest_picture(messages)
    if app is None:
        return "apps", {}
    if button is None or picture is None:
        return "look", {"app": app}
    if shows_a_mug(picture) or _clicks(messages) >= CLICKS_MOST:
        return "finish", {"answer": "The mug is added."}
    # Named like no control, or the brain would click the control of that name instead of the point.
    return "click", {"app": app, **({"title": BUTTON, "element": button} if at is None else {"title": "Press here", "at": at})}


def _reply(name: str, args: dict, number: int) -> str:
    """An answer as a chat-completions stream, with what the brain reads of it."""
    call = {"index": number, "id": f"call_{number}", "function": {"name": name, "arguments": json.dumps(args)}}
    answer = {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}]}
    return f"data: {json.dumps(answer)}\n\ndata: [DONE]\n\n"


class Shopper(ThreadingHTTPServer):
    """A chat-completions server on this computer that answers with ``decide``."""

    def __init__(self) -> None:
        self.at: list[int] | None = None
        self.asked: list[float] = []  # when
        super().__init__(("127.0.0.1", 0), _Answer)
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()

    @property
    def env(self) -> dict[str, str]:
        return {"OPENSKYDIVE_BRAIN": "qwen4-local", "OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "stand-in",
                "OPENSKYDIVE_API_BASE": f"http://127.0.0.1:{self.server_port}/v1", "OPENSKYDIVE_LOCATE": "off"}

    def close(self) -> None:
        self.shutdown()
        self.server_close()


class _Answer(BaseHTTPRequestHandler):
    server: Shopper

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.asked.append(time.monotonic())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(_reply(*decide(body["messages"], self.server.at), len(self.server.asked)).encode())

    def log_message(self, format: str, *args: object) -> None:
        return


class Shop(DryPage):
    def __init__(self) -> None:
        super().__init__()
        self.ready: dict[int, list[int]] = {}
        self.shown = threading.Condition()

    def document(self) -> bytes:
        return Path(__file__).with_suffix(".html").read_bytes()

    def apply(self, op: dict) -> None:
        if op["op"] == "ready":
            with self.shown:
                self.ready[op["n"]] = op["at"]
                self.shown.notify_all()
        else:
            self.ops.append({**op, "at": time.monotonic()})

    def begin(self, number: int, counts: bool, after_s: float, reacts: bool) -> list[int]:
        """Shows this trial. Returns the button's middle on the grid that the model points on."""
        self.state = {"n": number, "counts": counts, "after": round(after_s * 1000), "reacts": reacts}
        with self.shown:
            if not self.shown.wait_for(lambda: number in self.ready, OPENS_WITHIN_S):
                print(f"the page did not show trial {number}", file=sys.stderr)
                raise SystemExit(2)
        return self.ready[number]

    def clicks(self, number: int) -> list[dict]:
        return [op for op in self.ops if op["n"] == number]


def result(ending: str, clicks: list[dict]) -> str:
    mugs = sum(click["counted"] for click in clicks)
    if ending != "done" or not clicks:
        return "broken"
    return {0: "none", 1: "right"}.get(mugs, "too many")


def first_look_s(clicks: list[dict], asked: list[float]) -> float:
    """How long after the first click the model was asked again."""
    return next(at for at in asked if at > clicks[0]["at"]) - clicks[0]["at"]


def judge(rows: list[dict]) -> int:
    results = {row["result"] for row in rows}
    if not rows or "broken" in results:
        return 2
    return 0 if results == {"right"} else 1


def ending(bridge: Bridge, tag: str, log) -> str:
    """Runs the task to its end and says how it ended."""
    bridge.send({"type": "start", "task": tag, "text": TASK, "mode": "act"})
    until = time.monotonic() + TRIAL_S
    while (left := until - time.monotonic()) > 0:
        try:
            event = json.loads(bridge.q.get(timeout=left)[1])
        except queue.Empty:
            break
        log.write(json.dumps({key: value for key, value in event.items() if key != "preview"}) + "\n")
        if not belongs(event, tag):
            continue
        if event["type"] == "keys" and event.get("active"):
            bridge.send({"type": "keys_ready", "task": tag})
        if (answer := answer_for(event, "allow", tag)) is not None:
            bridge.send(answer)
        if event["type"] in (*ENDINGS, "paused"):
            return event["type"]
    bridge.send({"type": "stop", "task": tag})
    return "no end"


def open_page(url: str, profile: str) -> subprocess.Popen:
    linux = sys.platform.startswith("linux")
    program = demo_platform.browser()[0] if linux else _find_chrome()
    flags = demo_platform.browser_flags() if linux else []
    # A Mac's Chrome opens a second window, a new tab, when it comes to the front with only a window without tabs.
    shows = ["--new-window", url] if sys.platform == "darwin" else [f"--app={url}"]
    return subprocess.Popen([program, f"--user-data-dir={profile}", *FLAGS, *flags, *shows],
                            env=demo_platform.browser_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def trials(bridge: Bridge, shop: Shop, shopper: Shopper, repeats: int, log, schedule: dict[int, float]) -> Iterator[dict]:
    late: dict[str, float] = {}
    kinds = ["now", *KINDS * repeats]  # the first clicks on a computer are slow: "now" once more, to measure the look
    # The button changes sides each time, and the aims change places, so that each aim meets both sides.
    order = [(kind, aim) for n, kind in enumerate(kinds) for aim in AIMS[::(-1) ** n]]
    for number, (kind, aim) in enumerate(order, 1):
        delay = schedule[number] if schedule and kind == "slow" else late.get(aim, 0.0)
        at = shop.begin(number, kind != "lost", delay if kind == "slow" else 0.0, aim == "element")
        shopper.at = at if aim == "point" else None
        began = time.monotonic()
        ended = ending(bridge, f"slow{number}", log)
        clicks = shop.clicks(number)
        came = result(ended, clicks)
        if came == "broken":
            late.setdefault(aim, LATE_S)
        elif kind == "now":
            late[aim] = first_look_s(clicks, shopper.asked) + LATE_S
        yield {"trial": number, "kind": kind, "aim": aim, "ending": ended, "result": came, "late_s": round(delay if kind == "slow" else late[aim], 3),
               "seconds": round(time.monotonic() - began, 2), "clicks": clicks}


def within_budget(baseline: list[dict], rows: list[dict]) -> bool:
    def warm(batch: list[dict]) -> list[float]:
        return [r["seconds"] for r in batch if r["trial"] > 2 and r["kind"] == "now"]

    for old, new in zip(baseline, rows, strict=True):
        if (old["trial"], old["kind"], old["aim"]) != (new["trial"], new["kind"], new["aim"]):
            raise ValueError("Mismatched trials")
        if old["kind"] == "lost" and new["clicks"][1]["ms"] > old["clicks"][1]["ms"] + 1000:
            return False
    return not warm(rows) or median(warm(rows)) <= median(warm(baseline))


def run(out: Path, repeats: int, schedule: dict[int, float]) -> list[dict]:
    rows: list[dict] = []
    shopper, shop = Shopper(), Shop()
    shop.start()
    os.environ.update(shopper.env, OPENSKYDIVE_BRAIN_TRACE=str(out / "trace.jsonl"))
    with tempfile.TemporaryDirectory(prefix="qa-slow-", ignore_cleanup_errors=True) as profile, \
            (out / "events.jsonl").open("w", encoding="utf-8") as log:
        browser, bridge = open_page(shop.url, profile), Bridge(out, "slow-click")
        try:
            shop.begin(0, True, 0.0, False)
            _activate_pid_macos(browser.pid)
            time.sleep(COMES_FORWARD_S)
            for row in trials(bridge, shop, shopper, repeats, log, schedule):
                rows.append(row)
                print(json.dumps(row))
        finally:
            bridge.close()
            browser.kill()
            browser.wait()
            shop.close()
            shopper.close()
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Tries clicks that an app answers late, in a real browser.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=2, help="times each kind runs with each aim")
    parser.add_argument("--baseline", type=Path, help="Reuse the page delays recorded in this trials.json")
    chosen = parser.parse_args()
    out = chosen.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    baseline = json.loads(chosen.baseline.read_text(encoding="utf-8")) if chosen.baseline else []
    schedule = {row["trial"]: row["late_s"] for row in baseline if row["kind"] == "slow"}
    rows = run(out, chosen.repeats, schedule)
    (out / "trials.json").write_text(json.dumps(rows), encoding="utf-8")
    code = judge(rows)
    if baseline and not code and not within_budget(baseline, rows):
        print("Timing outside the baseline budget", file=sys.stderr)
        return 3
    return code


if __name__ == "__main__":
    raise SystemExit(main())
