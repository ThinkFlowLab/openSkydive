"""Trial: opens this machine's calculator, types 12*7= through the driver and reads 84. No bridge, no model, no key.

    bridge/.venv/bin/python qa/release/trial_calculator.py

It prints what the driver reads before and after, and whether it gets a picture. It sends real input: for a test machine only.
"""

import re
import subprocess
import sys
import time

from computer_use import Computer

OPEN = {"darwin": ["open", "-a", "Calculator"], "win32": ["calc.exe"], "linux": ["gnome-calculator"]}
NAMES = ("Calculator", "win32calc", "gnome-calculator")


def main() -> int:
    subprocess.Popen(OPEN[sys.platform])
    time.sleep(5.0)
    with Computer() as computer:
        apps = computer.list_apps()
        place, name = next((at, app.display_name) for at, app in enumerate(apps)
                           if any(f"'{known}' (running)" in repr(app) for known in NAMES))
        app = computer.app(place)
        before = app.read(view="tree").text
        print(f"BEFORE {name}\n{before}", flush=True)
        for button in ("1", "2", "Multiply", "7", "Equals"):
            found = re.search(rf"(\d+) button {button}\b", before)
            if found is None:
                raise SystemExit(f"FAIL no button {button!r}")
            app.element(int(found[1])).click()
        time.sleep(1.0)
        after = app.read(view="tree").text
        print(f"AFTER {name}\n{after}", flush=True)
        seen = app.read(view="image", window=0)
        print(f"PICTURE {'yes' if seen.screenshot else 'NO'}: {seen.text}", flush=True)
    good = re.search(r"(?<!\d)84(?!\d)", after) is not None
    print(f"{'PASS' if good else 'FAIL'} calculator on {sys.platform} ({name})", flush=True)
    return 0 if good and seen.screenshot else 1


if __name__ == "__main__":
    raise SystemExit(main())
