"""Does leaving out the picture after a click (OPENSKYDIVE_PLAN_QUICK_CLICKS, driver patch 0027) lose or misplace clicks?

Windows only, no model and no key. Real clicks on Calculator: 20 a pass in a fixed order, as run_plan carries them out
(its checks of each element included), 10 passes with every picture and 10 without, taken in turn. The display after
each half of a pass must hold exactly the digits clicked. Repeated digits are in the order on purpose: two clicks on one
key are where a click is most easily lost. The bridge's questions are left out: they only add time between two clicks.
Not covered: an app whose buttons change, move or open a dialog after a click. Calculator's never do, so exit code 0
means that no click is lost, not that a plan notices a change that comes late: plan_late_changes.py tests that.

First open Calculator (English, Standard mode, one window; the classic win32calc.exe of Windows Server works too), then
leave the mouse and keyboard alone. About 10 minutes, from the repository's folder (the agent writes logs there):
  bridge\\.venv\\Scripts\\python qa\\live\\plan_quick_clicks.py --out results.json
Exit code: 0 no click lost or wrong; 1 one was without the pictures: the default must go back to off; 2 the test says
nothing (it could not run, clicks were lost without them too, or no picture was left out).
The judging alone, on any system, with no window: --selftest.
"""

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bridge"))

HALVES = ("7785009123", "4416620538")  # 20 clicks; two halves, since the display holds 16 digits
KEYS = dict(zip("0123456789", ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")))
# "Display is" in the new Calculator, "Result" in the classic one: "57 " in quotes while a number is typed, 57 after "=".
DISPLAY = re.compile(r"""(?:Display is |Result, Value: "?)([-\d,. \u00a0\u202a-\u202f]*\d)""")
FIND = ("print([i for i, a in enumerate(computer.list_apps()) "
        "if any(name in repr(a) for name in (\"'Calculator' (running)\", \"'win32calc' (running)\"))])")


def shown(tree: str) -> str | None:
    """The number on Calculator's display, without its separators; None when the tree shows no display."""
    found = DISPLAY.findall(tree)
    return re.sub(r"[^-\d]", "", found[-1]) if found else None


def button(tree: str, name: str) -> int | None:
    """The element number of the one button with exactly this name. The driver writes a row of buttons on one line."""
    found = re.findall(rf"(?:^|\|)\s*(\d+) button {name}\s*(?=[|,(]|$)", tree, re.M)
    return int(found[0]) if len(found) == 1 else None


def key_buttons(tree: str) -> dict[str, tuple[int, str]]:
    """Each digit's element number and name in the tree: the classic Calculator names its keys 7, not Seven."""
    keys = {digit: next(((number, name) for name in (word, digit) if (number := button(tree, name)) is not None), None)
            for digit, word in KEYS.items()}
    if missing := [KEYS[digit] for digit, found in keys.items() if found is None]:
        raise SystemExit(f"Calculator shows no button {', '.join(missing)}: is it in English and in Standard mode?")
    return keys


def early_pictures(digits: str) -> int:
    """How many clicks of a half may have one: all but the last, and but one whose key is clicked again next."""
    return sum(a != b for a, b in zip(digits, digits[1:]))


def judge(halves: list[dict]) -> tuple[int, str]:
    """The exit code and why, from each half's {quick, wanted, shown, complete, early, seconds}."""
    before = [h for h in halves if not h["quick"]]
    after = [h for h in halves if h["quick"]]
    if not before or not after:
        return 2, "no result: a side did not run"
    bad = lambda rows: sum(h["shown"] != h["wanted"] or not h["complete"] for h in rows)  # noqa: E731
    if any(h["early"] for h in before) or any(h["complete"] and h["early"] != early_pictures(h["wanted"])
                                               for h in after):
        return 2, "no result: the setting was not used for the clicks it should be, or was where it was off"
    if bad(after):
        return 1, f"{bad(after)} of {len(after)} halves wrong with the setting, {bad(before)} of {len(before)} without"
    if bad(before):
        return 2, f"no result: {bad(before)} of {len(before)} halves were wrong without the setting"
    # The clicks with no picture are counted as the plan asked for them; only the time shows that none was taken.
    if statistics.median(h["seconds"] for h in after) >= statistics.median(h["seconds"] for h in before):
        return 2, "no result: the clicks were no faster with the setting, so it may have had no effect"
    return 0, f"no click lost or wrong in {sum(len(h['wanted']) for h in after)} clicks with the setting"


async def half(desktop, app: int, digits: str) -> dict:
    from openskydive_bridge.plan_runner import PlanRun

    # Read first, and click Clear rather than press Escape: the driver takes no key for an app it has not read yet.
    clear = button((await desktop.read(f'computer.app({app}).read(view="tree", full=True)')).text, "Clear")
    if clear is None:
        raise SystemExit("Calculator shows no button Clear: is it in English and in Standard mode?")
    cleared = await desktop.act("Clear", f"computer.app({app}).element({clear}).click()")
    tree = (await desktop.read(f'computer.app({app}).read(view="tree", full=True)')).text
    if not cleared.ok or shown(tree) != "0":
        raise SystemExit(f"Calculator did not clear: it shows {shown(tree)}. {cleared.text[:300]}")
    keys = key_buttons(tree)
    steps = [{"kind": "click", "title": f"Press {d}", "element": keys[d][0], "label": keys[d][1],
              "expect": {"kind": "none"}} for d in digits]
    started = time.monotonic()
    outcome = await PlanRun(desktop)({"app": app, "steps": steps})
    seconds = round(time.monotonic() - started, 2)
    tree = (await desktop.read(f'computer.app({app}).read(view="tree", full=True)')).text
    return {"quick": bool(desktop.quick_clicks), "wanted": digits, "shown": shown(tree), "complete": outcome.complete,
            "early": sum(bool(r.get("quick")) for r in outcome.records), "seconds": seconds,
            "stopped": "" if outcome.complete else outcome.text[:500]}


async def with_desktops(work) -> None:
    """``work``, given run_plan's desktop without the setting and with it, on one connection to the driver."""
    from computer_use_agent.toolkit import ComputerUseToolkit
    from openskydive_bridge import driver_options
    from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop

    env = {**os.environ, driver_options.PLAN_QUICK_CLICKS: "1"}
    option = driver_options.plan_quick_clicks(env)
    if not option:
        raise SystemExit("The installed driver does not have the patch for quick clicks: run the setup again first.")

    async def allowed(title, code, **options):
        return None

    agent = JiuwenAgent(env)
    toolkit = ComputerUseToolkit(agent._config())
    try:
        await toolkit.connection.start()
        async with toolkit.connection.activity_turn() as turn:
            await turn.run(work([ToolkitDesktop(toolkit, allowed, judges=agent._marks(), quick_clicks=quick)
                                 for quick in ("", option)]))
    finally:
        await toolkit.close()


async def measure(passes: int, halves: list[dict]) -> None:
    async def every_pass(desktops):
        found = json.loads((await desktops[0].read(FIND)).text.strip().splitlines()[-1])
        if len(found) != 1:
            raise SystemExit(f"{len(found)} running Calculators: open exactly one")
        for number in range(passes):
            for desktop in desktops if number % 2 == 0 else reversed(desktops):
                for digits in HALVES:
                    row = {"pass": number + 1, **await half(desktop, found[0], digits)}
                    halves.append(row)
                    print(json.dumps(row), flush=True)

    await with_desktops(every_pass)


def selftest() -> None:
    tree = "3 text Display is \u202d7,785,009,123\u202c\n" + "".join(
        f"\t{20 + int(d)} button {name}\n" for d, name in KEYS.items())
    assert shown(tree) == HALVES[0] and shown("nothing") is None
    assert key_buttons(tree)["7"] == (27, "Seven")
    classic = ('\t6 text (read-only) Result, Value: "0 "\n\t9 button Memory clear | 15 button Memory recall\n'
               "\t10 button Backspace | 16 button Clear entry | 21 button Clear | 27 button Negate     | \n"
               "\t11 button 7 | 17 button 8 | 22 button 9\n\t12 button 4 | 18 button 5 | 23 button 6 |\n"
               "\t13 button 1 | 19 button 2 | 24 button 3 | 30 button Subtract   | \n\t14 button 0 | 31 button Add\n")
    assert shown(classic) == "0" and button(classic, "Clear") == 21 and button(classic, "Memory") is None
    # Copied from what the driver gave for the classic Calculator on Windows Server (2026-12-23): typing, then after "=".
    typed = '\t\t\t6 text (read-only, reports focus) Result, Value: "84 "\n\t\t\t7 text 84\n'
    summed = "\t\t\t10 text (read-only, reports focus) Result, Value: 43\n\t\t\t11 text 43\n\t\t12 dialog\n"
    assert shown(typed) == "84" and shown(summed) == "43" and shown(typed + summed) == "43"
    assert key_buttons(classic)["8"] == (17, "8") and key_buttons(classic)["0"] == (14, "0")

    def row(quick, **changes):
        return {"quick": quick, "wanted": "778", "shown": "778", "complete": True, "early": 1 * quick,
                "seconds": 2 - quick, **changes}

    good = [row(False), row(True)]
    assert judge(good)[0] == 0
    assert judge([*good, row(True, shown="78")])[0] == 1  # a click lost
    assert judge([*good, row(True, shown="788")])[0] == 1  # a click on the wrong key
    assert judge([*good, row(True, complete=False, early=0)])[0] == 1  # the plan stopped
    assert judge([*good, row(False, shown="78")])[0] == 2
    assert judge([row(False), row(True, early=0)])[0] == 2
    assert judge([row(False), row(True, seconds=2)])[0] == 2
    assert judge([row(False)])[0] == 2 and judge([])[0] == 2
    print("selftest ok")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--passes", type=int, default=10, help="passes of 20 clicks on each side")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return 0
    if sys.platform != "win32":
        print("Windows only (--selftest runs anywhere)")
        return 2
    halves: list[dict] = []
    failure = ""
    try:
        asyncio.run(measure(args.passes, halves))
    except (Exception, SystemExit) as error:  # noqa: BLE001 - what was measured before it is still written and judged
        failure = f"{type(error).__name__}: {error}"
    code, why = judge(halves)
    if failure and code != 1:
        code, why = 2, f"no result: {failure}"
    times = {name: round(statistics.median(rows), 2) for name, quick in (("before", False), ("after", True))
             if (rows := [h["seconds"] for h in halves if h["quick"] is quick])}
    summary = {"exit": code, "why": why, "failure": failure, "median_seconds_per_10_clicks": times}
    print(json.dumps(summary))
    if args.out:
        args.out.write_text(json.dumps({**summary, "halves": halves}, indent=1), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
