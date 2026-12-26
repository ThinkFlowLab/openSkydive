"""Windows: what the bridge's reader says of a button of Chrome's own, and of the page, and what "scroll to the top" does then."""

import ctypes
import json
import os
import queue
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "qa/live"), str(HERE.parents[1] / "bridge")]
from bridge_task import Bridge  # noqa: E402
from instant_live import TASK, Clock, ending_in, reply_to  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.page_focus import desktop_focus  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def press(*keys: int) -> None:
    for key in keys:
        ctypes.windll.user32.keybd_event(key, 0, 0, 0)
    for key in reversed(keys):
        ctypes.windll.user32.keybd_event(key, 0, 2, 0)
    time.sleep(1)


def main() -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("this sends real input: only on GitHub's machines")
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    browser, model, read = Browser((), Clock(time.monotonic, time.sleep)), ScriptedModel([]), desktop_focus().read
    os.environ.update(model.env)
    bridge, last = Bridge(out, TASK), None

    def said() -> str:
        began = time.perf_counter()
        return f"{read()} in {(time.perf_counter() - began) * 1000:.1f} ms"

    def say(words: str) -> None:
        nonlocal last
        before, asked, began = browser.window().front.scroll, len(model.requests), time.monotonic()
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
        time.sleep(1)
        last = words
        print("FACT", repr(words), ended, f"model calls {len(model.requests) - asked}, scroll {before} -> {browser.window().front.scroll}", flush=True)

    say("tab 2")
    for control in ("page", "button", "link", "a page to write in", "slider"):
        browser.give_the_keyboard(control)
        time.sleep(0.5)
        print("FACT keyboard in", control, "->", said(), "| again", said(), flush=True)
    browser.give_the_keyboard("page")
    press(0x12, 0x10, 0x54)  # Alt+Shift+T: the first button of the toolbar
    print("FACT keyboard in the toolbar ->", said(), "| again", said(), flush=True)
    say("scroll to the top")
    bridge.close()
    model.close()
    browser.close()
    os._exit(0)


if __name__ == "__main__":
    main()
