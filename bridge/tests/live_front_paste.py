"""Does a paste into the window in front arrive whole, and can a typed letter join it? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_front_paste.py [--plain 40] [--letters 120] [own chrome msedge firefox]

The driver pastes with Ctrl+V into a field that a program draws itself and into the browsers. First nobody types. Then one letter is typed
around the moment of each paste, another moment in each round. The field notes whether the letter came with Ctrl. At last the program of
the own field stands still around that moment. The person's own clipboard must be back each time, and must never be what was pasted while
the driver says that all went well. It takes the front, the keyboard and the clipboard.
"""

import argparse
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from browser_keys import PROGRAMS, allow, commands, lost  # noqa: E402
from openskydive_bridge.foreground import WindowsShow  # noqa: E402
from tests.live_notepad_keys import Hold, types_a_letter, until  # noqa: E402
from tests.live_own_field import Field  # noqa: E402
from win_clipboard import TEXT, of_windows, text  # noqa: E402

MINE = "[the person's own]"
PLAIN, LETTERS, BUSY = 40, 120, 8
STEP_S = 0.0005  # the letters go from 15 ms before to 45 ms after the usual moment of Ctrl+V, in 120 rounds
PAGE = """<!doctype html><meta charset="utf-8"><textarea autofocus aria-label="Field"></textarea><script>
const box = document.querySelector('textarea'), n = {v: 0, joined: 0, plain: 0};
let at = 0;
box.focus();
addEventListener('keydown', e => {
  const key = e.key.toLowerCase();
  if (e.ctrlKey && key === 'v') { n.v++; at = Date.now(); } else if (e.ctrlKey && key === 'x') n.joined++; else if (key === 'x') n.plain++;
}, true);
setInterval(() => { document.title = `A: ${n.v},${n.joined},${n.plain},${at},${box.value.length}|${box.value.slice(-60)}|`; }, 20);
</script>"""


@dataclass(frozen=True)
class Shot:
    """One paste: what the field got, and what the driver said."""

    wanted: str
    new: str  # what came into the field
    joined: bool  # the letter came with Ctrl
    letter: bool  # the letter came without it
    answer: str
    after_s: float | None  # from the call to Ctrl+V
    clipboard: tuple[str, ...]  # what is wrong with it afterwards

    @property
    def said_sent(self) -> bool:
        return not self.answer.startswith("error: ")


def fault(shot: Shot, must_arrive: bool) -> str:
    """What is wrong with one paste, or nothing."""
    if shot.joined:
        return f"the letter came with Ctrl; the driver says {shot.answer[:160]!r}"
    if shot.clipboard:
        return f"the clipboard afterwards: {shot.clipboard}"
    came = shot.new.replace("x", "") if shot.letter else shot.new
    if came not in ("", shot.wanted):
        return f"the field got {shot.new[:80]!r}; the driver says {shot.answer[:200]!r}" if shot.said_sent or MINE not in came else ""
    if must_arrive and not came or shot.said_sent and not came:
        return f"nothing arrived; the driver says {shot.answer[:200]!r}"
    return ""


def told(shots: list[Shot]) -> str:
    answers = Counter("sent" if shot.said_sent else shot.answer.replace("\n", " ")[:150] for shot in shots)
    return (f"whole {sum(shot.wanted in shot.new for shot in shots)}, the person's own instead {sum(MINE in shot.new for shot in shots)}, "
            f"with a joined letter {sum(shot.joined for shot in shots)}, with a plain letter {sum(shot.letter for shot in shots)} of {len(shots)}; "
            f"the driver: {'; '.join(f'{count} times {answer!r}' for answer, count in answers.most_common(4))}")


class Own:
    """The field of tests/live_own_field.py."""

    def __init__(self) -> None:
        self.field, self._text = Field(), "start"
        self.field.bring()

    def paste(self, words: str, letter_after_s: float | None, clipboard) -> Shot:
        return self._pastes(words, letter_after_s, clipboard, lambda: None)

    def _pastes(self, words: str, letter_after_s: float | None, clipboard, begins: Callable[[], None]) -> Shot:
        def act() -> object:
            begins()
            return self.field.app.paste(words, window=self.field.ref)

        with allow("paste"):
            got = self.field.does(act, letter_after_s)
        before, self._text = self._text, got.text or self._text
        return Shot(words, self._text.removeprefix(before), "Ctrl+X" in got.keys, "X" in got.keys, got.answer,
                    got.ctrl_after_s if "Ctrl+V" in got.keys else None, tuple(lost(clipboard, {TEXT: text(MINE)})))

    def busy(self, words: str, after_s: float, clipboard) -> Shot:
        hold = Hold(self.field.pid, after_s)
        shot = self._pastes(words, None, clipboard, hold.start)
        hold.join()
        time.sleep(0.5)
        late = self.field.shows()
        before, self._text = self._text, late
        return Shot(words, shot.new + late.removeprefix(before), False, False, shot.answer, None, shot.clipboard)

    def close(self) -> None:
        self.field.close()


class Browser:
    def __init__(self, name: str) -> None:
        folder = Path(tempfile.mkdtemp(prefix=f"openskydive-paste-{name}-"))
        opens, _ = commands(name, folder)
        (folder / "page.html").write_text(PAGE, encoding="utf-8")
        self._name, self._program = name, subprocess.Popen(opens)
        self._computer = import_module("computer_use").Computer()
        until(self._row, f"{name} did not open")
        self._window = until(lambda: next((window for window, title, _ in WindowsShow()._listed() if title.startswith("A: ")), None), f"{name} has no window")
        until(lambda: WindowsShow().bring(self._window) or None, f"{name} did not come to the front")
        time.sleep(4)

    def _row(self):
        return next((row for row in self._computer.list_windows(app_name=self._name).windows if (row.title or "").startswith("A: ")), None)

    def _shows(self) -> tuple[list[int], str]:
        title = next(title for window, title, _ in WindowsShow()._listed() if window == self._window)
        numbers, tail = title[3:].rsplit("|", 1)[0].split("|", 1)
        return [int(number) for number in numbers.split(",")], tail

    def paste(self, words: str, letter_after_s: float | None, clipboard) -> Shot:
        row, (before, _) = self._row(), self._shows()
        app = self._computer.app(row.app_id)
        typing = threading.Thread(target=types_a_letter, args=(letter_after_s or 0.0,))
        with allow("paste"):
            began = time.time()
            if letter_after_s is not None:
                typing.start()
            try:
                answer = str(app.paste(words, window=row.window_ref))
            except Exception as error:  # noqa: BLE001 - the words are judged and printed
                answer = f"error: {error}"
        time.sleep(0.3)  # the letter has been typed and the title says so
        now, tail = self._shows()
        grown = now[4] - before[4]
        return Shot(words, tail[-grown:] if grown > 0 else "", now[1] > before[1], now[2] > before[2], answer,
                    now[3] / 1000 - began if now[0] > before[0] else None, tuple(lost(clipboard, {TEXT: text(MINE)})))

    def close(self) -> None:
        self._computer.close()
        self._program.kill()


def tell(name: str, what: str, shots: list[Shot], must_arrive: bool) -> int:
    wrong = [found for shot in shots if (found := fault(shot, must_arrive))]
    print(f"{'FAIL' if wrong else 'PASS'} paste in front, {name}, {what}: {told(shots)}", *wrong[:4], sep="\n    ", flush=True)
    return bool(wrong)


def try_place(name: str, plain: int, letters: int) -> int:
    clipboard, place = of_windows(), Own() if name == "own" else Browser(name)

    def each(act: Callable[[str, float | None], Shot], number: int, moment: float | None) -> Shot:
        clipboard.put({TEXT: text(MINE)})
        return act(f"<{number}:zz>", moment, clipboard)

    try:
        quiet = [each(place.paste, number, None) for number in range(plain)]
        moments = sorted(shot.after_s for shot in quiet if shot.after_s is not None)
        if not moments:
            print(f"FAIL paste in front, {name}: the field never showed a Ctrl+V: {told(quiet)}", flush=True)
            return 1
        usual_s = moments[len(moments) // 2]
        typed = [each(place.paste, plain + number, usual_s + STEP_S * 120 / letters * (number - letters // 4)) for number in range(letters)]
        failed = tell(name, "nobody types", quiet, True) + tell(name, f"a letter typed around Ctrl+V, {usual_s:.3f} s after the call", typed, False)
        if isinstance(place, Own):
            held = [each(place.busy, plain + letters + number, usual_s + 0.01 * (number - BUSY // 2)) for number in range(BUSY)]
            failed += tell(name, "the program stands still", held, False)
        return failed
    finally:
        place.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Pastes into windows in front and types letters meanwhile.")
    parser.add_argument("places", nargs="*", default=["own", *PROGRAMS])
    parser.add_argument("--plain", type=int, default=PLAIN)
    parser.add_argument("--letters", type=int, default=LETTERS)
    given = parser.parse_args()
    failed = sum(try_place(name, given.plain, given.letters) for name in given.places)
    print(f"{failed} went wrong")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
