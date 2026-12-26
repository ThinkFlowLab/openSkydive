"""Two questions about the bridge on macOS: why the probe's commands went to the model, and does Private mode scroll."""

import json
import os
import queue
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "qa/live"), str(HERE.parents[1] / "bridge")]
import bridge_task  # noqa: E402
from instant_live import TASK, Clock, ending_in, reply_to  # noqa: E402
from instant_pages import Browser  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def start(command: list[str], **given: object) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(HERE / "told_bridge.py"), *command[3:]], **given)


def tried(browser: Browser, out: Path, label: str, private: str | None, prints_nothing: bool, words: tuple[str, ...]) -> None:
    model = ScriptedModel([])
    os.environ.update(model.env)
    if prints_nothing:
        os.environ["OPENSKYDIVE_RUN_LOGS"] = str(out / f"{label}-logs")
    else:
        os.environ.pop("OPENSKYDIVE_RUN_LOGS", None)
    bridge, last = bridge_task.Bridge(out, label, private_app=private), None
    for text in words:
        time.sleep(1)
        before, asked = browser.window().front.scroll, len(model.requests)
        kind = {"type": "start", "mode": "act"} if last is None else {"type": "follow_up", "previous_request": last, "previous_summary": ""}
        bridge.send({**kind, "task": TASK, "text": text})
        ended, deadline = None, time.monotonic() + 40
        while ended is None and time.monotonic() < deadline:
            try:
                event = json.loads(bridge.q.get(timeout=1)[1])
            except queue.Empty:
                continue
            ended = ending_in(event, False)
            if (reply := reply_to(event, False)) is not None:
                bridge.send(reply)
        time.sleep(1)
        last = text
        print("FACT", label, repr(text), ended, f"scroll {before}->{browser.window().front.scroll}", "model calls", len(model.requests) - asked, flush=True)
    bridge.close()
    model.close()
    for line in (out / f"{label}.bridge.stderr.log").read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("TOLD"):
            print("FACT", label, line[:2600], flush=True)


def main() -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("this sends real input: only on GitHub's machines")
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    bridge_task.subprocess = SimpleNamespace(Popen=start, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)
    for label, words in (
        ("prompt", ("reset zoom",)),
        ("no-wheel", ("reset zoom", "tab one", "zoom in", "地址栏", "tab two", "find on this page")),
        ("wheel", ("reset zoom", "scroll down", "tab one", "地址栏", "tab two", "find on this page")),
        ("wheel-then-keys", ("reset zoom", "scroll down", "tab 2", "zoom in", "tab one", "地址栏", "tab two")),
    ):
        browser = Browser((), Clock(time.monotonic, time.sleep))
        tried(browser, out, label, None, True, words)
        browser.close()
    os._exit(0)


if __name__ == "__main__":
    main()
