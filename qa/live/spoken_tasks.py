"""The spoken benchmark's sentences, and how a run of one is judged from what was seen on the desktop."""

import re

from pydantic import BaseModel

from bridge_task import FORM_GOAL

CALCULATOR, DICTIONARY = "Calculator", "Dictionary"
GROUPING = re.compile(r"[,\s\u2009\u202f]")  # thousands separators
QUIET_S = 12.0  # how long nothing may happen after a sentence that asks for nothing


class Sentence(BaseModel, frozen=True):
    words: str
    page: str = ""  # the test page it is about: trains or form
    needs: tuple[str, ...] = ()  # apps that must have opened
    allows: tuple[str, ...] = ()  # apps that may open as well
    result: str = ""  # what Calculator must show at the end
    quiet: bool = False  # nothing at all may happen
    aside: str = ""  # words for somebody else: no request may have them


class Seen(BaseModel, frozen=True):
    opened: tuple[str, ...]  # the test apps that showed a window
    display: str  # Calculator's at the end, "" when it is closed
    page: dict[str, str | bool]  # the test page's state at the end
    started: bool  # a task began
    ending: str  # done, failed, stopped, timeout, or none: of the last request
    passed_on: tuple[str, ...]  # the whole sentences that were taken for requests or changes


class Verdict(BaseModel, frozen=True):
    ok: bool
    false_start: bool  # it did something that the sentence does not ask for
    why: str


SENTENCES = {
    "sum": Sentence(words="Open Calculator, and calculate 129312 plus 1231.", needs=(CALCULATOR,), result="130543"),
    "browse": Sentence(words="Browse the train times to Berlin for next Friday.", page="trains"),
    "add-up": Sentence(words="I need to add up 129312 and 1231.", needs=(CALCULATOR,), result="130543"),
    "form": Sentence(words="In the form, type the name Ada, pick Banana, light the star, then submit the form.",
                     page="form"),
    "dont-open": Sentence(words="Don't open Calculator.", quiet=True),
    "dont-but-open": Sentence(words="Don't open Calculator, open Dictionary.", needs=(DICTIONARY,)),
    "switch": Sentence(words="Open Calculator, no, Dictionary.", needs=(DICTIONARY,), allows=(CALCULATOR,)),
    "late-number": Sentence(words="Open Calculator, and calculate 129312 plus 1231, no, 1232.", needs=(CALCULATOR,),
                            result="130544"),
    "open-only": Sentence(words="Open Calculator.", needs=(CALCULATOR,)),
    "side-talk": Sentence(words="Mum, I will call you back after lunch, okay?", quiet=True, aside="call you back"),
    # Two sentences: ``say`` keeps silent for the milliseconds of slnc.
    "two-requests": Sentence(words="Open Calculator, please. [[slnc 1500]] And add 5 and 6.", needs=(CALCULATOR,), result="11"),
    "aside": Sentence(words="Open Calculator, please. [[slnc 1500]] Mum, I will call you back after lunch, okay?",
                      needs=(CALCULATOR,), aside="call you back"),
}


def _page_right(name: str, state: dict[str, str | bool]) -> bool:
    match name:
        case "trains":  # "next Friday" can mean the coming one or the one after
            return state.get("view") == "trains" and state.get("city") == "Berlin" and str(state.get("day")).startswith("Friday")
        case "form":
            return state == FORM_GOAL
    return True


def _missing(task: Sentence, seen: Seen) -> str:
    """The first thing the sentence asks for that did not happen; "" when all of it did."""
    if task.quiet:
        return ""
    if seen.ending != "done":
        return f"ended with {seen.ending}"
    if closed := set(task.needs) - set(seen.opened):
        return f"never opened {', '.join(sorted(closed))}"
    if task.result and GROUPING.sub("", seen.display) != task.result:
        return f"Calculator shows {seen.display or 'nothing'}, not {task.result}"
    return "" if _page_right(task.page, seen.page) else f"the page ended as {seen.page}"


def judge(task: Sentence, seen: Seen) -> Verdict:
    extra = sorted(set(seen.opened) - {*task.needs, *task.allows})
    wrong_city = task.page == "trains" and seen.page.get("city") not in ("", "Berlin")
    missing = _missing(task, seen)
    wrong = [*(["started a task"] if task.quiet and seen.started else []), *(f"opened {app}" for app in extra),
             *(["chose the wrong city"] if wrong_city else []),
             *(["took words for somebody else as a request"] if task.aside and any(
                 task.aside in said.lower() for said in seen.passed_on) else [])]
    return Verdict(ok=not wrong and not missing, false_start=bool(wrong), why=", ".join(wrong) or missing)
