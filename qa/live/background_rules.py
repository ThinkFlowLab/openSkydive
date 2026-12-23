"""What counts as Background mode working, decided from what a run recorded. Pure: no window, no driver, no clock."""
import json
from dataclasses import dataclass
from enum import Enum

from bridge_task import FORM_GOAL

ALONE = ("darwin", "win32")  # where the driver acts on an app without the real mouse and keyboard; elsewhere the bridge asks first
ACT_SHOWS = ("darwin", "win32")  # where Act mode can bring the task's app forward (foreground.py's app_shower)


FIRST_LETTER = "a"  # typed into the front window before every case, as by a person who was just using it


class Verdict(Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INVALID = "INVALID"


@dataclass(frozen=True)
class Evidence:
    case: str
    system: str
    front_pid: int
    target_pid: int
    ready: bool  # the target, then the front window, were each seen in front before the task began
    ending: str
    form: dict
    fronts: tuple[int | None, ...]  # the app in front, sampled during the task; None: could not be read
    focus_losses: int  # counted by the front window itself, so one shorter than a sample is seen too
    pointer_moves: int
    typed: str
    received: str
    takeovers: int
    paused: str | None


def judge(e: Evidence) -> tuple[Verdict, tuple[str, ...]]:
    if missing := _missing(e):
        return Verdict.INVALID, (missing,)
    found = _act_problems(e) if e.case == "act" else _task_problems(e) + _background_problems(e)
    return (Verdict.FAIL if found else Verdict.PASS), tuple(found)


def goal_of(system: str) -> dict:
    """Where every input step is asked about, the suite answers Skip: whatever is filled in was done without asking."""
    return FORM_GOAL if system in ALONE else dict.fromkeys(FORM_GOAL)


def _missing(e: Evidence) -> str | None:
    if not e.ready:
        return "the windows were not in place"
    if e.fronts.count(None) * 2 > len(e.fronts) or not e.fronts:
        return "the app in front could not be read"
    if e.case == "typing" and len(e.typed) <= len(FIRST_LETTER):
        return "the script typed nothing"
    return None


def _task_problems(e: Evidence) -> list[str]:
    goal = goal_of(e.system)
    found = [] if e.ending == "done" else [f"the task ended with {e.ending}"]
    found += [f"form {name} is {e.form.get(name)!r}, expected {want!r}"
              for name, want in goal.items() if e.form.get(name) != want]
    return found + ([f"the task paused: {e.paused}"] if e.paused else [])


def _act_problems(e: Evidence) -> list[str]:
    """The control: only whether the app comes forward. Chrome answers that with a new tab's window when all it has is
    an --app window, so the form says nothing here."""
    return [] if e.target_pid in e.fronts else ["Act did not bring the target to the front"]


def _background_problems(e: Evidence) -> list[str]:
    seen, total = [pid for pid in e.fronts if pid is not None], len(e.fronts)
    target = seen.count(e.target_pid)
    other = len(seen) - target - seen.count(e.front_pid)
    checks = (
        (target, f"the target came to the front ({target} of {total} samples)"),
        (other, f"another app came to the front ({other} of {total} samples)"),
        (e.focus_losses, f"the front window lost the keyboard focus {e.focus_losses} time(s)"),
        (e.pointer_moves, f"the mouse pointer moved {e.pointer_moves} time(s)"),
        (not e.takeovers and e.system not in ALONE, "it never asked to take over the mouse and keyboard"),
        (e.takeovers and e.system in ALONE, f"it asked {e.takeovers} time(s) to take over the mouse and keyboard"),
        (e.typed != e.received, f"the front window got {e.received!r}, the script typed {e.typed!r}"),
    )
    return [text for failed, text in checks if failed]


def scripted_code(app: str, star: tuple[int, int], system: str) -> list[tuple[str, str]]:
    """(title, code) of each step that fills in the form, with App and Element input only. ``star``: its place in the
    window's image, as it is drawn on a canvas and is in no tree. ``window=0``: the page's own window, without the
    system's small one that macOS adds to a window being captured (an image of both maps no plain point)."""
    bind = f"app = computer.app({json.dumps(app)})\n"
    read = bind + "app.read()\n"
    # Each system's name for the field; its label has the same name. On Windows a list item is named Banana too.
    field = {"role": "edit" if system == "win32" else "text field", "name": "Name"}
    fruit = [{"role": "button", "name": "Banana"}] if system == "win32" else "Banana"
    return [
        ("Type the name", read + f"app.element({[field]!r}).type_text('Ada')"),
        ("Pick Banana", read + f"app.element({fruit!r}).click()"),
        ("Look at the page", read + "app.read(view='image', window=0)"),  # a point counts only in an image a past step gave
        ("Light the star", bind + f"app.click(at={star!r}, window=0)"),
        ("Submit the form", read + "app.element('Submit').click()"),
    ]
