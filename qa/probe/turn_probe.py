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
import subprocess  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import bridge_task  # noqa: E402
from bridge_task import Bridge  # noqa: E402
from instant_live import TASK, Clock, ending_in, reply_to  # noqa: E402
from instant_pages import Browser  # noqa: E402
from openskydive_bridge.page_focus import desktop_focus  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def start(command: list[str], **given: object) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(HERE / "told_bridge.py"), *command[3:]], **given)


bridge_task.subprocess = SimpleNamespace(Popen=start, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)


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
        time.sleep(0.2)
        last = words
        print("FACT", repr(words), ended, f"model calls {len(model.requests) - asked}, scroll {before} -> {browser.window().front.scroll}", flush=True)

    for _ in range(2):
        for words in ("zoom in", "zoom out", "reset zoom", "scroll down", "scroll down", "tab 2", "scroll down", "tab 1", "scroll up"):
            say(words)
    bridge.close()
    model.close()
    for line in (out / f"{TASK}.bridge.stderr.log").read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("TOLD"):
            print("FACT", line[:1800], flush=True)
    browser.close()
    os._exit(0)


if __name__ == "__main__":
    main()
