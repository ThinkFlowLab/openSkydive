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
            print("FACT", label, line[:2500], flush=True)


def main() -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("this sends real input: only on GitHub's machines")
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    bridge_task.subprocess = SimpleNamespace(Popen=start, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)
    for label, before in (("first-1", False), ("first-2", False), ("after-import", True)):
        if before:
            had = dict(os.environ)
            import computer_use  # noqa: F401 - what it changes in the environment that the bridge gets
            from computer_use import Computer  # noqa: F401

            print("FACT environment after the import", {k: v for k, v in os.environ.items() if had.get(k) != v}, flush=True)
        browser = Browser((), Clock(time.monotonic, time.sleep))
        tried(browser, out, label, None, True, ("reset zoom", "scroll down", "scroll down", "tab 2", "scroll down", "scroll up"))
        browser.close()
    os._exit(0)


if __name__ == "__main__":
    main()
