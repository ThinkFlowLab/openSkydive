"""Counts the reads that come too early: an action, a read right after it, and does the read show the result?

The recorded demos cannot tell. They compare what the model is sent word for word, so their pages must show a result at
once. This opens the form page (qa/live/form_page.html) twice, as it is and with each result 200 ms late (?late=200),
and drives it with the desktop driver as the code a model writes does: click, and read on the next line. No model, no
key. It calls the driver directly, without the bridge.

It reports and does not judge: on Linux the driver does not wait for a page to change after an action, so the late page
is EXPECTED to give early reads today, and their number does not change the exit code. Once the driver waits, up to a
limit, zero early reads becomes the rule for every delay within that limit, and this file should fail on any. It does
fail when it could not measure: a click that did not reach the page, or a result that never showed.

"seen after" is when a read of the whole tree first showed the result. It is as coarse as one such read takes, and is
not the moment the page showed it.

  xvfb-run -a -s "-screen 0 1920x1080x24 +extension Composite" dbus-run-session -- sh -ec "
    openbox & sleep 1; bridge/.venv/bin/python qa/demo/late_reads.py --rounds 20"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live"))
from form_page import DryPage  # noqa: E402

TITLE = "Planner test page"
BROWSER = "Google Chrome for Testing"
STATUS = re.compile(r"name: \S+   fruit: \S+   starred: \w+   submitted: \w+")
START = "name: -   fruit: -   starred: no   submitted: no"
STAR = (70, 265)  # in the image of a 900x900 window, where the recorded form demo clicks it
SHOWN_WITHIN = 5.0


def shows(tree: str, line: str) -> bool:
    """Every copy of the status line in the tree (the container's value and the text in it) is this one."""
    return set(STATUS.findall(tree)) == {line}


def reference(tree: str, control: str) -> int:
    found = re.search(rf"^\W*(\d+) {control}\b", tree, re.M)
    if not found:
        raise RuntimeError(f"no {control!r} in the page's tree")
    return int(found.group(1))


def click(control):
    def ready(app):
        element = app.element(reference(app.read(view="tree", full=True).text, control))
        return element.click
    return ready


def click_star(app):
    app.read(view="image", window=0)
    point = app.point(STAR, window=0)
    return lambda: app.click(at=point)


# What is done, how it is prepared (it returns the call that acts), and the status line it must lead to.
ACTIONS = (
    ("choose Banana", click(r"toggle button \([^)]*\) Banana"), "name: -   fruit: Banana   starred: no   submitted: no"),
    ("click the star", click_star, "name: -   fruit: Banana   starred: yes   submitted: no"),
    ("submit", click(r"button (?:\([^)]*\) )?Submit"), "name: -   fruit: Banana   starred: yes   submitted: yes"),
)
WANT = {"fruit": "Banana", "starred": True, "submitted": True}


def wait_shown(app, line: str) -> None:
    deadline = time.monotonic() + SHOWN_WITHIN
    while not shows(app.read(view="tree", full=True).text, line):
        if time.monotonic() > deadline:
            raise RuntimeError(f"the page's tree never showed {line!r}")


def measure(app, page, rounds: int) -> list[dict]:
    """One row an action: whether the first read after it was early, and when a read had shown the result."""
    rows = []
    for n in range(rounds):
        page.apply({"op": "reset"})
        wait_shown(app, START)
        for name, ready, line in ACTIONS:
            act = ready(app)
            act()
            began = time.monotonic()
            early = not shows(app.read(view="tree", full=True).text, line)
            if early:
                wait_shown(app, line)
            rows.append({"round": n, "action": name, "early": early,
                         "seen_ms": round((time.monotonic() - began) * 1000)})
        if page.state != WANT:
            raise RuntimeError(f"the page's server has {page.state}, not {WANT}")
    return rows


def report(late: int, rows: list[dict]) -> str:
    def line(name, some):
        early = [r for r in some if r["early"]]
        after = f", seen after {statistics.median(r['seen_ms'] for r in early):.0f} ms (median)" if early else ""
        return f"late={late} {name}: {len(early)} of {len(some)} reads were early{after}"
    return "\n".join([line("all", rows), *(line(name, [r for r in rows if r["action"] == name]) for name, _, _ in ACTIONS)])


def run(late: int, rounds: int) -> list[dict]:
    import demo_platform
    import run_demo
    from computer_use import Computer

    run_demo.WINDOW = (900, 900)
    page = DryPage().start()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        chrome, _ = run_demo.open_chrome(f"{page.url}?late={late}", scratch, f"late-{late}")
        try:
            time.sleep(4.0)
            with Computer() as c:
                demo_platform.wait_for_apps(c.list_apps, TITLE)
                return measure(c.app(BROWSER), page, rounds)
        finally:
            chrome.terminate()
            chrome.wait(timeout=15)
            page.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, default=10, help="three actions each")
    parser.add_argument("--late", default="0,200", help="milliseconds, one page each")
    parser.add_argument("--out", type=Path, help="write a JSON line an action to this file")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from isolated_x11 import require_test_display
    require_test_display()
    import demo_platform
    import run as live_run
    os.environ.update(live_run.driver_env({}))
    demo_platform.prepare_portal()
    for late in [int(ms) for ms in args.late.split(",")]:
        rows = run(late, args.rounds)
        print(report(late, rows), flush=True)
        if args.out:
            with args.out.open("a", encoding="utf-8") as f:
                f.writelines(json.dumps({"late": late, **row}) + "\n" for row in rows)
    print("NOTE: early reads are counted, not judged; they do not fail this run yet", flush=True)


if __name__ == "__main__":
    main()
