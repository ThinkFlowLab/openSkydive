"""Private mode with two browser windows, live on macOS: does each instant command reach the window in front, and only that one?

  bridge/.venv/bin/python -u qa/probe/private_probe.py DIR"""

import json
import os
import queue
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "qa/live"), str(HERE.parents[1] / "bridge")]
from bridge_task import Bridge  # noqa: E402
from instant_bench import _activate_pid_macos  # noqa: E402
from instant_live import TASK, Clock, ending_in, reply_to  # noqa: E402
from instant_pages import Browser  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def shown(browser: Browser) -> dict:
    return {look["title"]: (look["width"], look["scroll"]) for look in browser._devtools.looks() if look["shown"]}


def front(browser: Browser, title: str) -> None:
    browser._devtools.ask(next(t for t in browser._devtools.targets() if t["title"] == title), "Page.bringToFront", {})
    _activate_pid_macos(browser._process.pid)
    time.sleep(1)


def main() -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("this sends real input: only on GitHub's machines")
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    clock = Clock(time.monotonic, time.sleep)
    Browser((), clock).close()  # macOS asks about notifications over the first Chrome of a new machine
    browser, model = Browser((), clock), ScriptedModel([])
    os.environ.update(model.env)
    bridge, last = Bridge(out, TASK, private_app="Google Chrome"), None

    def say(words: str) -> None:
        nonlocal last
        before, asked, began = shown(browser), len(model.requests), time.monotonic()
        kind = {"type": "start", "mode": "act"} if last is None else {"type": "follow_up", "previous_request": last, "previous_summary": ""}
        bridge.send({**kind, "task": TASK, "text": words})
        ended = None
        while ended is None and time.monotonic() - began < 40:
            try:
                event = json.loads(bridge.q.get(timeout=1)[1])
            except queue.Empty:
                continue
            ended = ending_in(event, False)
            if (reply := reply_to(event, False)) is not None:
                bridge.send(reply)
        took = time.monotonic() - began
        time.sleep(1)
        last = words
        print("FACT", repr(words), ended, f"{took:.2f} s, model calls {len(model.requests) - asked}, {before} -> {shown(browser)}", flush=True)

    for title in ("One", "Other", "One"):
        front(browser, title)
        print("FACT in front:", title, flush=True)
        for words in ("zoom in", "reset zoom", "scroll down", "scroll to the top"):
            say(words)
    say("tab 2")
    say("地址栏")
    say("zoom in")
    say("tab one")
    bridge.close()
    model.close()
    browser.close()
    os._exit(0)


if __name__ == "__main__":
    main()
