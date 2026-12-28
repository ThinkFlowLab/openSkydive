"""Has the selected text of a real editor read aloud, and stops it. Needs a disposable desktop with a voice. No model, no key.

  bridge/.venv/bin/python bridge/tests/live_read_aloud.py --out DIR

The bridge gets the requests as from the app. This script looks which speech program runs, and reads the selection the same way itself, to
compare it with the file: nobody else is told the text. GitHub's Windows machines have a voice and no sound device. PowerShell waits some
15 seconds for one, once, and then fails: there it is stopped before that, and no text is read to its end.
"""

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from bridge_task import Bridge  # noqa: E402
from instant_live import TASK  # noqa: E402
from openskydive_bridge.computer_voice import speech_for  # noqa: E402
from openskydive_bridge.instant import desktop_target_reader  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402
from tests.live_text import Desk, Talk  # noqa: E402

LONG = " ".join(f"garden {number}" for number in range(1, 400))
SHORT = "The garden is lovely."
WORDS = {"en": "read this to me", "zh": "读给我听"}
PROGRAMS = {"darwin": "say", "win32": "powershell.exe", "linux": "spd-say"}
STARTS_WITHIN_S, ENDS_WITHIN_S = 20.0, 3.0


def running(platform: str) -> int:
    """How many programs speak now."""
    name = PROGRAMS[platform]
    if platform == "win32":
        return subprocess.run(["tasklist", "/fi", f"imagename eq {name}"], capture_output=True, text=True, check=False).stdout.count(name)
    return len(subprocess.run(["pgrep", "-x", name], capture_output=True, text=True, check=False).stdout.split())


def until(count: int, within_s: float) -> float | None:
    """How long it took until this many spoke."""
    began = time.monotonic()
    while time.monotonic() - began < within_s:
        if running(sys.platform) == count:
            return round(time.monotonic() - began, 2)
        time.sleep(0.05)
    return None


def selected() -> str | None:
    speech, read = speech_for(sys.platform), desktop_target_reader()
    target = read() if read else None
    return asyncio.run(speech.selected(target)) if speech and target else None


def check(what: str, good: bool, told: object) -> int:
    print(f"{'PASS' if good else 'FAIL'} {what}: {told}", flush=True)
    return int(not good)


def stops(bridge: Bridge, talk: Talk, language: str) -> int:
    talk.start(WORDS[language])
    started = until(1, STARTS_WITHIN_S)
    failed = check(f"{WORDS[language]!r} starts the voice", started is not None, f"after {started} s")
    bridge.send({"type": "stop", "task": TASK})
    ended = until(0, ENDS_WITHIN_S)
    return failed + check("Stop ends it", ended is not None, f"after {ended} s; {talk.came()}")


def run(out: Path) -> int:
    model, desk = ScriptedModel([]), Desk(sys.platform)
    with patch.dict(os.environ, model.env):
        bridge = Bridge(out, TASK)
    try:
        with (out / "events.jsonl").open("w", encoding="utf-8") as log, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            talk, failed = Talk(bridge, model, log.write), 0
            for text, name in ((LONG, "long"), (SHORT, "short")):
                desk.edit(Path(folder) / f"{name}.txt", text)
                desk.put("before")
                nothing = talk.say(WORDS["en"])
                failed += check("with nothing selected it says so", (nothing.said, nothing.model_calls) == ("No selected text found. Select the text to read first.", 0), nothing)
                for _ in range(3):
                    chosen = talk.say("select all")
                    if chosen.said == "Shortcut sent.":
                        break
                time.sleep(1)
                found = selected()
                failed += check(f"the selection of the {name} text", found is not None and found.strip() == text, f"{len(found or '')} characters")
                if name == "long":
                    failed += sum(stops(bridge, talk, language) for language in (("en",) if sys.platform == "win32" else WORDS))
                elif sys.platform != "win32":
                    read = talk.say(WORDS["en"])
                    failed += check("a short text is read to its end", (read.said, read.model_calls) == ("Read the selected text aloud.", 0), read)
                failed += check("the clipboard is as it was", desk.clipboard == "before", desk.clipboard[:40])
                desk.close()
            failed += check("no request reached the model", not model.requests, len(model.requests))
        logs = (out / "events.jsonl").read_text(encoding="utf-8") + (out / f"{TASK}.bridge.stderr.log").read_text(encoding="utf-8", errors="replace")
        return failed + check("no event and no log of the bridge has the text", "garden" not in logs, f"{len(logs)} characters looked through")
    finally:
        desk.close()
        bridge.close()
        model.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Has the selected text of a real editor read aloud.")
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    failed = run(out)
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
