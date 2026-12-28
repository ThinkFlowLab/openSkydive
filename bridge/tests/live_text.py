"""Says the text commands to the bridge with a real text editor in front, and one with a terminal in front. Needs a disposable desktop.

  bridge/.venv/bin/python bridge/tests/live_text.py --out DIR

The bridge runs as the app starts it. A stand-in takes the model's place and counts requests. What counts is the clipboard and the
file on disk after each command, in TextEdit, Notepad or Mousepad. The terminal runs a program that Ctrl+C would end.
"""

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from PIL import ImageGrab  # noqa: E402

from bridge_task import Bridge  # noqa: E402
from instant_live import ENDS_WITHIN_S, TASK, ending_in, reply_to  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

BEFORE, WORD = "before", "one"
SENT = {"en": "Shortcut sent.", "zh": "已发送快捷键。"}
SETTLES_WITHIN_S = 6.0
OPENS_IN_S = 4.0
PAUSE_S = 1.0  # as a person would: Mousepad marks a changed text in its title, which the driver hears of a moment later
TERMINAL_WORDS = {"en": "copy that", "zh": "复制"}


@dataclass(frozen=True)
class Step:
    en: str
    zh: str
    clipboard: str  # after it
    file: str
    asks: bool = False  # on every system; Windows asks before each shortcut with Ctrl

    def words(self, language: str) -> str:
        return self.en if language == "en" else self.zh


TWO = f"{WORD}\n{WORD}"


def steps_for(platform: str) -> tuple[Step, ...]:
    """Ctrl+Y does nothing in the Notepad of Windows Server, which has no Redo."""
    again = WORD if platform == "win32" else WORD * 2
    return (
        Step("select all", "全选", BEFORE, WORD),
        Step("copy that", "复制", WORD, WORD),
        Step("paste", "粘贴", WORD, WORD),
        Step("paste", "粘贴", WORD, WORD),
        Step("save", "保存", WORD, WORD * 2, asks=True),
        Step("undo", "撤销", WORD, WORD * 2),
        Step("save the file", "保存文件", WORD, WORD, asks=True),
        Step("redo", "重做", WORD, WORD),
        Step("save", "保存", WORD, again, asks=True),
        Step("select all", "全选", WORD, again),
        Step("paste", "粘贴", WORD, again),
        Step("new line", "换行", WORD, again),
        Step("paste", "粘贴", WORD, again),
        Step("save", "保存", WORD, TWO, asks=True),
        Step("select all", "全选", WORD, TWO),
        Step("cut that", "剪切", TWO, TWO),
        Step("save", "保存", TWO, "", asks=True),
    )


def questions_due(step: Step, platform: str) -> int:
    return int(step.asks or platform == "win32" and step.en != "new line")


@dataclass(frozen=True)
class Came:
    ending: str
    said: str
    asked: int
    model_calls: int


def faults(step: Step, language: str, platform: str, came: Came, clipboard: str, file: str) -> list[str]:
    found = []
    if came.ending != "done" or came.said != SENT[language]:
        found.append(f"it ended with {came.ending}: {came.said}")
    if came.model_calls:
        found.append(f"{came.model_calls} model calls")
    if came.asked != questions_due(step, platform):
        found.append(f"{came.asked} questions")
    if clipboard != step.clipboard:
        found.append(f"the clipboard has {clipboard!r}")
    if file != step.file:
        found.append(f"the file has {file!r}")
    return found


def lines(text: str) -> str:
    return text.replace("\r\n", "\n").rstrip("\n")


class Desk:
    """The programs of this system."""

    def __init__(self, platform: str) -> None:
        self._platform = platform
        self._opened: list[subprocess.Popen] = []
        if platform == "win32":
            from win_clipboard import TEXT, of_windows

            self._text, self._windows_clipboard = TEXT, of_windows()

    @property
    def clipboard(self) -> str:
        if self._platform == "win32":
            return lines(self._windows_clipboard.take((self._text,)).get(self._text, b"").decode("utf-16-le").partition("\0")[0])
        command = ["pbpaste"] if self._platform == "darwin" else ["xclip", "-selection", "clipboard", "-o"]
        return lines(subprocess.run(command, capture_output=True, text=True, timeout=5, check=True).stdout)

    def put(self, words: str) -> None:
        if self._platform == "win32":
            self._windows_clipboard.put({self._text: (words + "\0").encode("utf-16-le")})
            return
        command = ["pbcopy"] if self._platform == "darwin" else ["xclip", "-selection", "clipboard", "-i"]
        subprocess.run(command, input=words, text=True, timeout=5, check=True, stdout=subprocess.DEVNULL)

    def edit(self, file: Path, text: str) -> None:
        file.write_text(text, encoding="utf-8")
        match self._platform:
            case "darwin":
                subprocess.run(["open", "-a", "TextEdit", str(file)], check=True, timeout=20)
            case "win32":
                self._opened.append(subprocess.Popen(["notepad.exe", str(file)]))
            case _:
                self._opened.append(subprocess.Popen(["mousepad", "--disable-server", str(file)]))
        time.sleep(OPENS_IN_S)

    def terminal(self, folder: Path) -> subprocess.Popen | None:
        """A terminal whose program ends with Ctrl+C."""
        match self._platform:
            case "darwin":
                script = folder / "waits.command"
                script.write_text("#!/bin/sh\nexec sleep 654\n")
                script.chmod(0o755)
                subprocess.run(["open", str(script)], check=True, timeout=20)
            case "win32":
                self._opened.append(subprocess.Popen(["ping", "-t", "127.0.0.1"], creationflags=subprocess.CREATE_NEW_CONSOLE))
            case _:
                self._opened.append(subprocess.Popen(["xterm", "-e", "sleep", "654"]))
        time.sleep(OPENS_IN_S)

    @property
    def terminal_runs(self) -> bool:
        if self._platform == "win32":
            return self._opened[-1].poll() is None
        return subprocess.run(["pgrep", "-f", "sleep 654"], capture_output=True, check=False).returncode == 0

    def close(self) -> None:
        for each in self._opened:
            each.kill()
            each.wait(timeout=10)
        self._opened.clear()
        if self._platform == "darwin":
            subprocess.run(["pkill", "-x", "TextEdit"], check=False)
            time.sleep(1)


class Talk:
    def __init__(self, bridge: Bridge, model: ScriptedModel, log: Callable[[str], object]) -> None:
        self._bridge, self._model, self._log, self._calls = bridge, model, log, 0

    def say(self, words: str) -> Came:
        """A request of its own each time, so that no word can mean an answer before it."""
        self.start(words)
        return self.came()

    def start(self, words: str) -> None:
        self._calls = len(self._model.requests)
        self._bridge.send({"type": "start", "task": TASK, "text": words, "mode": "act"})

    def came(self) -> Came:
        asked, calls = 0, self._calls
        deadline = time.monotonic() + ENDS_WITHIN_S
        while (left := deadline - time.monotonic()) > 0:
            try:
                event = json.loads(self._bridge.q.get(timeout=left)[1])
            except queue.Empty:
                break
            self._log(json.dumps(event, ensure_ascii=False) + "\n")
            asked += event.get("type") == "confirm"
            if (ended := ending_in(event, True)) is not None:
                ending = ended[0].partition(",")[0]
                return Came(ending, ended[1], asked, len(self._model.requests) - calls)
            if (reply := reply_to(event, True)) is not None:
                self._bridge.send(reply)
        return Came("nothing within the time", "", asked, len(self._model.requests) - calls)


def judged(step: Step, language: str, came: Came, desk: Desk, file: Path) -> list[str]:
    deadline = time.monotonic() + SETTLES_WITHIN_S
    while True:
        found = faults(step, language, sys.platform, came, desk.clipboard, lines(file.read_text(encoding="utf-8-sig")))
        if not found or time.monotonic() >= deadline:
            return found
        time.sleep(0.2)


def in_the_editor(talk: Talk, desk: Desk, language: str, folder: Path, out: Path) -> int:
    failed, file = 0, folder / f"letter-{language}.txt"
    desk.edit(file, WORD)
    desk.put(BEFORE)
    for number, step in enumerate(steps_for(sys.platform), 1):
        began = time.monotonic()
        came = talk.say(step.words(language))
        took = time.monotonic() - began
        found = judged(step, language, came, desk, file)
        ImageGrab.grab().convert("RGB").save(out / f"{language}-{number:02}.png")
        failed += bool(found)
        time.sleep(PAUSE_S)
        print(f"{'FAIL' if found else 'PASS'} {step.words(language)!r} {took:.2f} s: {'; '.join(found) or came.said}", flush=True)
    desk.close()
    return failed


def in_the_terminal(talk: Talk, desk: Desk, language: str, folder: Path, out: Path) -> int:
    desk.terminal(folder)
    came = talk.say(TERMINAL_WORDS[language])
    time.sleep(1)
    ImageGrab.grab().convert("RGB").save(out / f"{language}-terminal.png")
    good = came.ending == "done" and (came.model_calls, came.asked) == (1, 0) and desk.terminal_runs
    print(f"{'PASS' if good else 'FAIL'} {TERMINAL_WORDS[language]!r} in a terminal: {came}, its program runs: {desk.terminal_runs}", flush=True)
    return int(not good)


def run(out: Path) -> int:
    model, desk = ScriptedModel([]), Desk(sys.platform)
    with patch.dict(os.environ, model.env):
        bridge = Bridge(out, TASK)
    try:
        with (out / "events.jsonl").open("w", encoding="utf-8") as log, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            talk = Talk(bridge, model, log.write)
            desk.edit(Path(folder) / "warm-up.txt", WORD)
            print("warm-up:", [talk.say("select all") for _ in range(3)][-1], flush=True)
            desk.close()
            failed = sum(in_the_editor(talk, desk, language, Path(folder), out) for language in SENT)
            return failed + sum(in_the_terminal(talk, desk, language, Path(folder), out) for language in SENT)
    finally:
        desk.close()
        bridge.close()
        model.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Says the text commands with a text editor in front.")
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    failed = run(out)
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
