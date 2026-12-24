"""Does run_plan press the wrong thing when the app changes late, after a click whose picture is taken early?

The companion of plan_quick_clicks.py (OPENSKYDIVE_PLAN_QUICK_CLICKS, driver patch 0027) for what Calculator never does.
Windows only, no model and no key. Real clicks on a local page in a browser window of its own: a plan clicks Alpha, then
Bravo, with no check. The click on Alpha changes a text of the page at once: that is a change the window reports, so the
early picture is taken. Some time after the click on Alpha the page renames Bravo, swaps it with another button, or opens
a dialog of the page over it. The page itself reports what each click hit. Every case runs with and without the setting.
What a second click may turn out to be:
  right   Bravo, still named Bravo, after the change (or in the control, which changes nothing)
  caught  not made: the plan saw the change and stopped
  early   Bravo, before the page changed: what the plan asked for, but on the page as it was
  wrong   Bravo under its new name, or another button
  lost    nothing, although the plan says that it clicked
"early" is expected more often with the setting, since the next click comes sooner. It does not fail the test: read the
table and decide whether it matters. Not covered: a dialog window of its own, and a cover the tree does not show.

About 220 plans, some 25 minutes; leave the mouse and keyboard alone. From the repository's folder:
  bridge\\.venv\\Scripts\\python qa\\live\\plan_late_changes.py --out results.json
Exit code: 0 the setting adds no wrong or lost click; 1 it does: the default must go back to off; 2 the test says nothing.
The judging alone, on any system, with no window: --selftest.
"""

import argparse
import asyncio
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "demo"), str(HERE.parents[1] / "bridge")]

from form_page import DryPage  # noqa: E402
from plan_quick_clicks import with_desktops  # noqa: E402

TITLE = "Late change page"
KINDS = ("rename", "move", "dialog")
# Even over the moments of the second click on either side, which comes sooner with the setting: a change just between the
# plan's look at Bravo and the click is the hardest.
DELAYS = tuple(range(200, 1301, 100))
CASES = [("none", 0), *((kind, delay) for kind in KINDS for delay in DELAYS)]
FIND = f"print([a.id for a in computer.list_apps() if any({TITLE!r} in title for title in a.window_titles)])"
# How a plan says that it looked at Bravo and did not click it (PlanRun._confirm, or the driver's own refusal).
SAW = re.compile(r"not run: element \d+ (?:now shows|is no longer)|failed: (?!.*may or may not have run)")


class Page(DryPage):
    def __init__(self) -> None:
        super().__init__()
        self.clicks: list[dict] = []

    def document(self) -> bytes:
        return Path(__file__).with_suffix(".html").read_bytes()

    def apply(self, op: dict) -> None:
        self.clicks.append(op)


def button(tree: str, name: str) -> int | None:
    found = re.findall(rf"(?:^|\|)\s*(\d+) button\b[^|\n]*?\b{name}\b", tree, re.M)
    return int(found[0]) if len(found) == 1 else None


def result(kind: str, clicks: list[dict], complete: bool, text: str) -> str:
    """What became of the second click, from what the page saw. "broken": the trial itself did not work."""
    if not clicks or clicks[0]["id"] != "alpha":
        return "broken"
    second = clicks[1:]
    if not second:
        return "lost" if complete else "caught" if SAW.search(text) else "broken"
    if len(second) > 1:
        return "wrong"  # the plan has two clicks
    if second[0]["id"] == "nothing":
        return "lost"
    if second[0]["id"] != "bravo" or (second[0]["changed"] and kind == "rename"):
        return "wrong"
    return "right" if second[0]["changed"] or kind == "none" else "early"


def judge(rows: list[dict]) -> tuple[int, str]:
    """The exit code and why, from each trial's {quick, kind, delay, result, early_picture, ms}."""
    before, after = ([r for r in rows if r["quick"] is quick] for quick in (False, True))
    if not before or not after or Counter((r["kind"], r["delay"]) for r in before) != Counter(
            (r["kind"], r["delay"]) for r in after):
        return 2, "no result: the two sides did not run the same trials"
    if any(r["early_picture"] != r["quick"] for r in rows if r["result"] != "broken"):
        return 2, "no result: the setting was not used for the click it should be, or was where it was off"
    count = lambda side, what: sum(r["result"] == what for r in side)  # noqa: E731
    bad = {what: (count(after, what), count(before, what)) for what in ("wrong", "lost")}
    said = ", ".join(f"{what} {on} with the setting and {off} without" for what, (on, off) in bad.items())
    if any(on > off for on, off in bad.values()):
        return 1, said
    control = [r for r in rows if r["kind"] == "none"]
    if count(rows, "broken") or not control or any(r["result"] != "right" for r in control):
        return 2, f"no result: {count(rows, 'broken')} trials did not work, or the page that never changes went wrong"
    # The early pictures are counted as the plan asked for it; only the time shows that the driver took them.
    on, off = (statistics.median(r["ms"] for r in control if r["quick"] is quick) for quick in (True, False))
    if on >= off:
        return 2, "no result: the second click came no sooner with the setting, so it may have had no effect"
    for kind in KINDS:
        if any(all(r["result"] == "early" for r in side if r["kind"] == kind) for side in (before, after)):
            return 2, f"no result: a second click never came after the change ({kind})"
    return 0, f"{said}; early {count(after, 'early')} with the setting and {count(before, 'early')} without"


def table(rows: list[dict]) -> str:
    lines = []
    for kind, delay in CASES:
        sides = [Counter(r["result"] for r in rows if (r["kind"], r["delay"], r["quick"]) == (kind, delay, quick))
                 for quick in (False, True)]
        said = [", ".join(f"{what} {n}" for what, n in sorted(side.items())) or "-" for side in sides]
        lines.append(f"{kind:7} {delay:5} ms | without: {said[0]:28} | with: {said[1]}")
    return "\n".join(lines)


async def trial(desktop, page: Page, app: int, number: int, kind: str, delay: int) -> dict:
    from openskydive_bridge.plan_runner import PlanRun

    page.state = {"n": number, "kind": kind, "delay": delay}
    until = time.monotonic() + 10
    while True:
        tree = (await desktop.read(f'computer.app({app}).read(view="tree", full=True)')).text
        numbers = {name: button(tree, name) for name in ("Alpha", "Bravo", "Charlie")}
        if re.search(rf"\bTrial {number}\b", tree) and None not in numbers.values() and button(tree, "Delta") is None:
            break
        if time.monotonic() > until:
            raise SystemExit(f"the page did not show trial {number} with its buttons {numbers}")
        await asyncio.sleep(0.2)
    steps = [{"kind": "click", "title": f"Press {name}", "element": numbers[name], "label": name,
              "expect": {"kind": "none"}} for name in ("Alpha", "Bravo")]
    outcome = await PlanRun(desktop)({"app": app, "steps": steps})
    await asyncio.sleep(0.5)  # the page's last report
    clicks = [click for click in page.clicks if click["n"] == number]
    return {"trial": number, "quick": desktop.quick_clicks, "kind": kind, "delay": delay,
            "result": result(kind, clicks, outcome.complete, outcome.text),
            "early_picture": any(r.get("quick") for r in outcome.records),
            "ms": clicks[1]["ms"] if len(clicks) > 1 else None, "clicks": clicks,
            "stopped": "" if outcome.complete else outcome.text[:500]}


async def measure(page: Page, repeats: int, rows: list[dict]) -> None:
    async def every_trial(desktops):
        until = time.monotonic() + 60  # a browser's first start on a machine is slow
        while len(found := json.loads((await desktops[0].read(FIND)).text.strip().splitlines()[-1])) != 1:
            if time.monotonic() > until:
                raise SystemExit(f"{len(found)} apps have a window titled {TITLE!r}: there must be one")
            await asyncio.sleep(1)
        number = 0
        for repeat in range(repeats):
            for place, (kind, delay) in enumerate(CASES):
                for desktop in desktops if (repeat + place) % 2 == 0 else reversed(desktops):
                    number += 1
                    rows.append(await trial(desktop, page, found[0], number, kind, delay))
                    print(json.dumps(rows[-1]), flush=True)

    await with_desktops(every_trial)


def on_the_page(repeats: int, rows: list[dict]) -> None:
    import demo_platform

    program, _ = demo_platform.browser()
    if not program:
        raise SystemExit("no browser found: name its program in DEMO_BROWSER")
    page = Page().start()
    profile = tempfile.mkdtemp(prefix="qa-late-")
    window = subprocess.Popen(
        [program, f"--user-data-dir={profile}", f"--app={page.url}", "--window-position=80,60", "--window-size=640,520",
         "--no-first-run", "--no-default-browser-check", "--lang=en-US", "--disable-features=Translate,TranslateUI",
         "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
         "--disable-renderer-backgrounding"],  # the page's clock must run on time
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        asyncio.run(measure(page, repeats, rows))
    finally:
        window.terminate()
        window.wait(timeout=10)
        page.close()
        shutil.rmtree(profile, ignore_errors=True)


def selftest() -> None:
    from openskydive_bridge.gate import risky_words

    tree = "\t4 heading Trial 7\n\t5 button (focusable) Alpha | 6 button Bravo | 8 button Charlie, Actions: x\n"
    assert [button(tree, name) for name in ("Alpha", "Bravo", "Charlie", "Delta")] == [5, 6, 8, None]
    # A word the gate asks about would keep the whole wait, and the test would measure nothing.
    assert not any(risky_words(f"Press {name}") for name in ("Alpha", "Bravo", "Charlie", "Delta", "Foxtrot"))

    def click(name, changed=False):
        return {"id": name, "changed": changed}

    alpha, stopped = click("alpha"), "not run: element 6 now shows 'button Foxtrot'"
    assert result("none", [alpha, click("bravo")], True, "") == "right"
    assert result("move", [alpha, click("bravo", True)], True, "") == "right"
    assert result("rename", [alpha, click("bravo")], True, "") == "early"
    assert result("rename", [alpha, click("bravo", True)], True, "") == "wrong"
    assert result("move", [alpha, click("charlie", True)], True, "") == "wrong"
    assert result("dialog", [alpha, click("delta", True)], True, "") == "wrong"
    assert result("dialog", [alpha, click("nothing", True)], True, "") == "lost"
    assert result("rename", [alpha], True, "") == "lost" and result("rename", [alpha], False, stopped) == "caught"
    assert result("rename", [alpha], False, "stopped: out of time") == "broken"
    unknown = "failed: the driver did not answer in time; this step may or may not have run"
    assert result("rename", [alpha], False, unknown) == "broken"
    assert result("none", [], True, "") == "broken"

    def rows(**changes):
        """One trial of every case on each side; ``changes`` names a case's result with the setting."""
        return [{"quick": quick, "kind": kind, "delay": delay, "early_picture": quick, "ms": 900 if quick else 1300,
                 "result": changes.get(f"{kind}{delay}", "early" if delay == 800 else "right") if quick else "right"}
                for quick in (False, True) for kind, delay in CASES]

    good = rows()
    assert judge(good)[0] == 0 and "early 3 with the setting and 0 without" in judge(good)[1]
    assert judge(rows(rename600="wrong"))[0] == 1 and judge(rows(dialog900="lost"))[0] == 1
    assert judge([{**r, "result": "wrong"} if (r["kind"], r["delay"]) == ("rename", 900) else r for r in good])[0] == 0
    assert judge(rows(none0="early"))[0] == 2 and judge(rows(move300="broken"))[0] == 2
    assert judge(rows(**{f"move{delay}": "early" for delay in DELAYS}))[0] == 2
    assert judge([{**r, "early_picture": False} for r in good])[0] == 2 and judge([{**r, "ms": 900} for r in good])[0] == 2
    assert judge(good[:-1])[0] == 2 and judge([])[0] == 2
    assert len(table(good).splitlines()) == len(CASES)
    print("selftest ok")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeats", type=int, default=3, help="times each case runs on each side")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return 0
    if sys.platform != "win32":
        print("Windows only (--selftest runs anywhere)")
        return 2
    rows: list[dict] = []
    failure = ""
    try:
        on_the_page(args.repeats, rows)
    except (Exception, SystemExit) as error:  # noqa: BLE001 - what was measured before it is still written and judged
        failure = f"{type(error).__name__}: {error}"
    code, why = judge(rows)
    if failure:
        code, why = 2, f"no result: {failure}. So far: {why}"
    print(table(rows))
    summary = {"exit": code, "why": why}
    print(json.dumps(summary))
    if args.out:
        args.out.write_text(json.dumps({**summary, "trials": rows}, indent=1), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
