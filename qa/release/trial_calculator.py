"""Trial: opens this machine's calculator, types 12*7= through the driver and reads 84. No bridge, no model, no key.

    bridge/.venv/bin/python qa/release/trial_calculator.py

It sends real input: for a test machine only.
"""

import sys
import tempfile
import time
from pathlib import Path

from computer_use import Computer

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "qa" / "live"), str(ROOT / "qa" / "demo")]

import bridge_task  # noqa: E402
import demo_platform  # noqa: E402

WANT = "84"


def type_sum() -> None:
    with Computer() as computer:
        app = computer.app("Calculator" if sys.platform == "darwin" else demo_platform._calc_ref(computer))
        app.read(view="tree")  # the driver types only into an app it has just read
        app.type_text("12*7")
        app.press_key("Return")
        time.sleep(1.0)


def main() -> int:
    if sys.platform != "darwin":
        demo_platform.install_calc(bridge_task)
    with tempfile.TemporaryDirectory() as scratch:
        before, _, _ = bridge_task.prepare("calc", scratch)
    print(f"cleared: {before['reset_ok']}", flush=True)
    type_sum()
    tree = bridge_task.calc_tree()
    shown = bridge_task.calc_display(tree)
    good = before["reset_ok"] and shown == WANT
    print(f"{'PASS' if good else 'FAIL'} calculator on {sys.platform}: shows {shown!r}, wanted {WANT!r}")
    if not good:
        print(tree)
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
