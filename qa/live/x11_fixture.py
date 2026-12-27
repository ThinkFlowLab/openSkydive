"""Read the hosted Chrome fixture's window directory with and without a sibling."""

import os
import sys
import time
from contextlib import closing

from computer_use import Computer, ComputerUseError
from instant_live import Clock
from instant_pages import Browser
from openskydive_bridge.instant import desktop_target_reader

if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
    raise SystemExit("Requires a hosted Linux desktop")

read = desktop_target_reader()
with closing(Browser(tuple(sys.argv[1:]), Clock(time.monotonic, time.sleep))) as browser:
    computer = Computer()
    for single in (False, True):
        if single:
            browser.close_others()
        browser._until(lambda: browser.window().front.focused, "No focused test page")
        pressed = False
        target = read()
        if target is None or not target.title.startswith("One"):
            raise SystemExit("The test page is not in front")
        print(target)
        for app in [computer.app(target.program), computer.app("Google Chrome"), computer.app(window_title=target.title)]:
            for n in range(2):
                try:
                    tree = app.read(view="tree", full=True).text
                except ComputerUseError as error:
                    print(error.code, error.target, error.effect)
                    break
                print("Read", n, tree[:1100])
                print("Headers", [line[:180] for line in tree.splitlines() if line.startswith(("Window ", "Reported input window:", "Directory partial:"))][:8])
                if not pressed and browser.window().front.name == "One" and read() == target:
                    number = next((int(line.split()[1].rstrip(":")) for line in tree.splitlines() if line.startswith("Window ") and ": \"One - Google Chrome\"" in line), None)
                    if number is not None:
                        app.press_key("ctrl+0", window=number)
                        pressed = True
    browser.quit()
