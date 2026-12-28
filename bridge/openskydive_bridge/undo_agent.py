"""An ``AgentPort`` that puts back what the last request typed over (undo_log.py), without a model.

It has a driver process of its own, where the element numbers of the agent's mean nothing. So it finds each field again by
app, role, name and text, and types only while the field still says what the agent left there. That is compared in the same
driver call as the typing: a change made while a question was open is seen. So is a driver that began anew since the field
was found, after a pause or because its worker died: its numbers then stand for other elements. The search leaves a mark in
the worker, and each later step of it runs only where that mark is. Each step goes through ``driver.run_step``, as an
instant command's does.
"""

import asyncio
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import reduce
from typing import Awaitable, Callable, Iterable, TypeVar
from uuid import uuid4

from .agent_port import OnEvent
from .authorizer import Authorizer
from .code_loop import begin_run, reset_when_held
from .driver import Driving, StepExecution, plain_failure, run_step
from .element_labels import NOT_READ, identity, tree_labels
from .first_look import running_apps
from .gate import _role_and_name
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .plan_steps import app_handle
from .read_ahead import aside
from .restart import OPENING_LIST
from .undo_log import MAX_READ, Field, UndoLog, Why, may_be_secret, own_lines, texts

AGAIN, AGAIN_S = 5, 0.15  # reads of a field after the typing, as an app may show the new text late, and the first time between
MAX_WINDOWS = 5  # windows of an app that are looked through
MAX_NAMES, MAX_NAME = 3, 60  # fields or steps named in one sentence, and characters of each

_NEW_WORKER = "name 'osd_undo' is not defined"  # Python's own words where ``_only_at`` finds no mark
_TYPED = "OSD_UNDO_TYPED"  # printed once the field had the agent's text and was typed into
_T = TypeVar("_T")
_OTHER_WINDOW = re.compile(r"^Window (\d+): .*; window=\1$", re.MULTILINE)
# A read of one window (the driver's headers.py): its title is in the header or else the name of its first element.
_ONE_WINDOW = re.compile(r'^Window \d+(?:: ("(?:[^"\\]|\\.)*"))?, App: ', re.MULTILINE)
_ROOT = re.compile(
    r"^\d+ (?:(?:standard|floating|system) (?:window|dialog)|\S+) "
    r"(?:\((?:(?:focusable|reports focus|modal|disabled|reported disabled|hidden|read-only)(?:, )?)+\) )?"
    r'(?:("(?:[^"\\]|\\.)*")|([^"].*?))(?=, |$)', re.MULTILINE)


class Ending(StrEnum):
    """How it went with a field; each is a sentence of messages.json (undo.*)."""

    PUT_BACK = "putBack"
    ALREADY = "already"
    CHANGED = "changed"
    SEVERAL = "several"
    MISSING = "missing"
    EARLIER = "earlier"
    UNREAD = "unread"
    LEFT = "left"
    UNSURE = "unsure"


_RIGHT = (Ending.PUT_BACK, Ending.ALREADY)
_BROKEN = Message("failed.undoFailed")
_NOT_KEPT = {Why.PASSWORD: "password", Why.CUT: "cut"}  # else "notKept"


@dataclass(frozen=True)
class _Found:
    number: int
    window: str | None  # its window's title; None when the driver does not say it, or there are more windows than were read
    text: str | None  # None: longer than what is kept


class _NotDone(Exception):
    """A step did not run to its end. ``ending``: what that says of the field, unless a pause was the reason."""

    def __init__(self, ending: Ending = Ending.UNREAD):
        super().__init__(ending)
        self.ending = ending


@dataclass
class UndoAgent:
    undo: UndoLog
    driving: Driving
    one_app: bool  # only one app is shared, and the driver may not list the others

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
        worker = self.driving.worker
        worker.set_reset(getattr(self.driving.desktop, "reset", None))
        begin_run(authorize, worker)
        watching = asyncio.ensure_future(reset_when_held(authorize, worker))
        try:
            right, said = await self._undo(_Steps(self.driving, on_event, authorize))
            said = worker.told(said)
        except asyncio.CancelledError:
            worker.clear_soon()
            raise
        except Exception as error:
            await worker.clear()
            raise plain_failure(error, _BROKEN)
        finally:
            watching.cancel()
            self.undo = UndoLog()  # only the session has the texts now, and forgets them in time
        if not right:
            raise AgentFailed(said)
        return said

    async def close(self) -> None:
        await self.driving.worker.clear()

    async def _undo(self, steps: "_Steps") -> tuple[bool, str]:
        """Whether something is as it was before, and what to tell."""
        if not self.undo.fields and not self.undo.not_kept:
            return True, Message("undo.nothing")
        ended: dict[str, list[str]] = {}
        if self.undo.fields:
            try:
                ended = await self._put_back(steps)
            except _NotDone:  # the list of the running apps: without it a read could start an app
                ended[Ending.UNREAD] = [_shown(field.identities[0]) for field in reversed(self.undo.fields)]
            await self.driving.worker.clear()  # else another agent's next task is shown only what changed since these reads
        for left in self.undo.not_kept:
            ended.setdefault(_NOT_KEPT.get(left.why, "notKept"), []).append(_shown(left.identity))
        said = _said(ended, self.undo)
        self.undo.answered()
        return any(ending in ended for ending in _RIGHT), said

    async def _put_back(self, steps: "_Steps") -> dict[str, list[str]]:
        """The names of the fields by how it went with them. One that is right leaves the record at once, so that after a
        stop the others can still be put back.

        # ponytail: a shared app that has quit is started by the read; ask the system when that is seen to matter."""
        ended: dict[str, list[str]] = {}
        endings: dict[tuple[int, int], Ending] = {}
        async with self.driving.desktop.turn():
            running = None if self.one_app else await steps.running()
            for field in reversed(self.undo.fields[:]):
                if field.key in endings:  # typed into again after it changed: the text it had then is the one to put back
                    if field not in self.undo.fields:
                        ended.setdefault(Ending.EARLIER, []).append(_shown(field.identities[0]))
                    continue
                there = running is None or field.app.casefold() in running
                ending = await steps.put_back(field) if there else Ending.MISSING
                endings[field.key] = ending
                ended.setdefault(ending, []).append(_shown(field.identities[0]))
                if ending in _RIGHT:
                    self.undo.fields = [other for other in self.undo.fields if other.key != field.key]
        self.undo.unfound = _unfound(endings)
        return ended


@dataclass
class _Steps:
    """The steps of one undo in the driver, each asked about as any step. Those that put a text back are shown."""

    driving: Driving
    on_event: OnEvent
    authorize: Authorizer
    _typed: bool = False  # into the field that is put back now, also before a pause

    async def running(self) -> set[str]:
        """Every name of the running apps, as a read by name starts an app that is not."""
        listed = await self._again_after_a_pause(lambda: self._look(Message("step.listApps"), OPENING_LIST))
        return {each.casefold() for name, _, others in running_apps(listed) for each in (name, *others)}

    async def put_back(self, field: Field) -> Ending:
        self._typed = False
        try:
            return await self._again_after_a_pause(lambda: self._try(field))
        except _NotDone as step:
            return Ending.UNSURE if self._typed else step.ending

    async def _again_after_a_pause(self, attempt: Callable[[], Awaitable[_T]]) -> _T:
        while True:
            holds = self.authorize.holds
            try:
                return await attempt()
            except _NotDone:
                if self.authorize.holds == holds:
                    raise

    async def _try(self, field: Field) -> Ending:
        mark = uuid4().hex
        found = await self._find(field, mark)
        fits = [each for each in found if each.text == field.after]
        if len(fits) != 1:
            return _why_none(field, found, fits, self._typed)
        ran = await self._type(field, fits[0], mark)
        if ran.outcome == "not_run":
            raise _NotDone(Ending.LEFT)
        if ran.is_error and _NEW_WORKER in _text(ran):
            raise _NotDone
        if not ran.is_error and f"{_TYPED}_{mark}" not in _text(ran).splitlines():
            return Ending.CHANGED
        self._typed = True
        return await self._after(field, fits[0].number, mark)

    async def _find(self, field: Field, mark: str) -> list[_Found]:
        """The app's fields with the role and name of this one, in its windows, and what each says."""
        app = app_handle(field.app)
        first = await self._look(Message("step.look"), f'osd_undo = "{mark}"\n{app}.read(view="tree", full=True)')
        others = _OTHER_WINDOW.findall(first)
        views = [first] + [await self._look(Message("step.look"), _only_at(mark) + f'{app}.read(view="tree", full=True, window={ref})')
                           for ref in others[:MAX_WINDOWS]]
        shown = [(view, await aside(tree_labels, view)) for view in views]
        if any(labels is NOT_READ for _, labels in shown):  # another field may be like this one
            raise _NotDone
        windows = {number: _title(view) if len(others) <= MAX_WINDOWS else None
                   for view, labels in shown for number, words in labels.items()
                   if not may_be_secret(words) and {*map(identity, own_lines(words))} & {*field.identities}}
        said = await self._texts(field.app, windows, mark) if windows else {}
        found = [_Found(number, windows[number], text) for number, text in said.items() if number in windows]
        if len(found) < len(windows) and field.after not in said.values():
            raise _NotDone
        return found

    async def _type(self, field: Field, found: _Found, mark: str) -> StepExecution:
        name, element = _shown(field.identities[0]), f"{app_handle(field.app)}.element({found.number})"
        code = (_only_at(mark) +
                f"if (lambda page: page.next is None and page.text == {field.after!r})({element}.read_text(length={MAX_READ})):\n"
                f"    {element}.type_text({field.before!r}, replace=True)\n"
                f'    print("\\n{_TYPED}_{mark}")')
        same = found.window is not None and found.window == field.window
        title = Message("undo.title", field=name) if same or found.window is None else Message(
            "undo.question", field=name, window=_cut(found.window))
        return await self._run(title, code, self.on_event, always_ask=not same, as_said=True)

    async def _after(self, field: Field, number: int, mark: str) -> Ending:
        """What the typing came to, by the field's own text."""
        for again in range(AGAIN):
            if again:
                await asyncio.sleep(AGAIN_S * 2 ** (again - 1))
            if (await self._texts(field.app, [number], mark)).get(number) == field.before:
                return Ending.PUT_BACK
        return Ending.UNSURE

    async def _texts(self, app: str, numbers: Iterable[int], mark: str) -> dict[int, str | None]:
        """What each field says; None for a longer text. One that cannot be read is left out."""
        return texts(await self._look(Message("step.look"), _only_at(mark) + "\n".join(
            "try:\n"
            f'    print("OSD_FIELD_{mark}", {number}, (lambda page: repr(page.text) if page.next is None else "LONG")('
            f"{app_handle(app)}.element({number}).read_text(length={MAX_READ})))\n"
            "except Exception:\n    pass" for number in numbers)), f"OSD_FIELD_{mark}")

    async def _look(self, title: str, code: str) -> str:
        """What a read printed. It is no step that the person is shown."""
        ran = await self._run(title, code, lambda kind, data: None if kind == "tool_call" else self.on_event(kind, data))
        if ran.outcome == "not_run" or ran.is_error:
            raise _NotDone
        return _text(ran)

    async def _run(self, title: str, code: str, on_event: OnEvent, **asks: bool) -> StepExecution:
        return await run_step(self.driving.desktop, self.driving.worker, title, code, on_event, self.authorize, failed=_BROKEN, **asks)


def _only_at(mark: str) -> str:
    """Code that ends the call unless it runs in the worker where the search began (a new one does not know the name)."""
    return f'if osd_undo != "{mark}":\n    raise LookupError("the driver began anew")\n'


def _said(ended: dict[str, list[str]], undo: UndoLog) -> str:
    said = [Message(f"undo.{ending}", fields=_some(names)) for ending, names in ended.items()]
    if undo.others:
        said.append(Message("undo.others", steps=_some(map(_cut, undo.others))))
    if undo.dropped:
        said.append(Message("undo.dropped"))
    return reduce(lambda before, more: Message("done.and", summary=before, note=more), said)


def _why_none(field: Field, found: list[_Found], fits: list[_Found], typed: bool) -> Ending:
    """Why nothing is typed now. With more than one such field, the old text in another says nothing of this one."""
    has_old_text = [each.text for each in found] == [field.before]
    if typed:
        return Ending.PUT_BACK if has_old_text else Ending.UNSURE
    if fits:
        return Ending.SEVERAL
    if has_old_text:
        return Ending.ALREADY
    return Ending.CHANGED if found else Ending.MISSING


def _text(ran: StepExecution) -> str:
    return "\n".join(str(block.get("text", "")) for block in ran.content)


def _title(view: str) -> str | None:
    """The title of the window that a read shows; None when it shows several, a window and its sheet say."""
    window = _ONE_WINDOW.search(view)
    if window is None:
        return None
    if window[1] is not None:
        return json.loads(window[1])
    root = _ROOT.search(view, window.end())
    if root is None:
        return None
    return root[2] if root[1] is None else json.loads(root[1])


def _shown(name: str) -> str:
    """A field's name in quotes, without its role unless it has nothing else."""
    return f'"{_cut(_role_and_name(name.replace("text entry area", "edit", 1))[1] or name)}"'


def _cut(text: str) -> str:
    return text if len(text) <= MAX_NAME else text[:MAX_NAME - 1].rstrip() + "…"


def _unfound(endings: dict[tuple[int, int], Ending]) -> frozenset[tuple[int, int]]:
    return frozenset(key for key, ending in endings.items() if ending is Ending.MISSING)


def _some(names: Iterable[str]) -> str:
    """The first few names, and how many more there are."""
    names = list(names)
    first = ", ".join(names[:MAX_NAMES])
    return first if len(names) <= MAX_NAMES else Message("undo.more", names=first, count=len(names) - MAX_NAMES)
