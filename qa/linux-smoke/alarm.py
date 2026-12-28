"""Start the built app with an overdue reminder on an isolated X server."""

import argparse
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import ImageGrab

from isolated_x11 import require_test_display
from openskydive_bridge.timer_file import Entry, Schedule, load
from second_start import Desk, STARTS_S, ring, wait_for


def alarm_window(x: ring.X) -> int | None:
    for window in x.subtree(x.root):
        if x.name(window) == "openSkydive alarm" and x.attrs(window)[0]:
            return window
    return None


def buttons(x: ring.X) -> tuple[int, int, int] | None:
    window = alarm_window(x)
    if window is None:
        return None
    _, width, height, left, top = x.attrs(window)
    if width != 340 or height < 150:
        return None
    # The white Stop button sits to the left of Snooze. Wait for the page to paint it.
    y = top + height - 29
    strip = ImageGrab.grab((left, y, left + width, y + 1), xdisplay="").convert("L")
    bright = [i for i in range(width) if strip.getpixel((i, 0)) > 200]
    if len(bright) < 20:
        return None
    return window, left + bright[0] + 8, y


def press(x: ring.X, snooze: bool) -> None:
    target = wait_for(lambda: buttons(x), STARTS_S)
    assert target, "the alarm window did not show its buttons"
    window, stop_x, y = target
    _, width, _, left, _ = x.attrs(window)
    x.move(left + width - 45 if snooze else stop_x, y)
    assert window in x.subtree(x.pointer()[0]), "another window covered the alarm"
    subprocess.run(["xdotool", "click", "1"], check=True, timeout=5)
    assert wait_for(lambda: not alarm_window(x), STARTS_S), "the answered alarm stayed on screen"


def check(desk: Desk, home: Path) -> None:
    path = home / "timers.json"
    overdue = Entry(id="one", kind="reminder", text="test reminder", due=int(time.time()) - 120)
    schedule = Schedule(version=1, timers=[overdue])
    path.write_text(schedule.model_dump_json(exclude_none=True), encoding="utf-8")
    desk.start(home)
    before = time.time()
    press(desk.x, True)
    row, = load(path).timers
    assert row.id == overdue.id and row.text == overdue.text
    assert row.due is not None and before + 540 <= row.due <= time.time() + 541
    print("PASS  Snooze delayed the missed reminder by nine minutes")
    staged = path.with_suffix(".tmp")
    staged.write_text(schedule.model_dump_json(exclude_none=True), encoding="utf-8")
    staged.replace(path)
    press(desk.x, False)
    assert not path.exists(), "Stop left a saved reminder"
    print("PASS  Stop removed the last reminder")


def main() -> None:
    require_test_display()
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    desk = Desk([args.app], args.out, ring.X())
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        (home / "settings.json").write_text('{"lastVersion":"999.0.0"}', encoding="utf-8")
        try:
            check(desk, home)
        finally:
            desk.kill()


if __name__ == "__main__":
    main()
