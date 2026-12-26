"""An ``AgentPort`` that puts back what the last request typed over (undo_log.py), without a model.

It has a driver process of its own, where the element numbers of the agent's mean nothing. So it finds each field again by
app, role, name and text, and types only while the field still says what the agent left there. That is compared in the same
driver call as the typing: a change made while a question was open is seen. Each step goes through ``driver.run_step``, as
an instant command's does.
"""

import asyncio
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import reduce
from typing import Awaitable, Callable, Iterable, TypeVar

from .agent_port import OnEvent
from .authorizer import Authorizer
from .code_loop import begin_run, reset_when_held
from .driver import Driving, StepExecution, run_step
from .element_labels import identity, tree_labels
from .first_look import running_apps
from .gate import _role_and_name
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .plan_steps import app_handle
from .restart import OPENING_LIST
from .undo_log import MAX_READ, Field, UndoLog, Why, may_be_secret, own_lines, texts

AGAIN, AGAIN_S = 5, 0.15  # reads of a field after the typing, as an app may show the new text late, and the first time between
MAX_WINDOWS = 5  # windows of an app that are looked through
MAX_OLDS = 3  # times that new numbers without a pause make it look again
MAX_NAMES, MAX_NAME = 3, 60  # fields or steps named in one sentence, and characters of each

_OLD = "Not run: the driver gave new numbers since the window was read."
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
_NOT_KEPT = {Why.PASSWORD: "password", Why.CUT: "cut"}  # else "notKept"


@dataclass(frozen=True)
class _Found:
    number: int
    window: str | None  # its window's title; None when the driver does not say it, or there are more windows than were read
    text: str | None  # None: longer than what is kept


class _NotDone(Exception):
    """A step did not run to its end. ``ending``: what that says of the field, unless a pause was the reason. ``old``: it
    was not sent, as its numbers were old ones."""

    def __init__(self, ending: Ending = Ending.UNREAD, old: bool = False):
        super().__init__(ending)
        self.ending, self.old = ending, old


@dataclass
class UndoAgent:
    undo: UndoLog
    driving: Driving
    one_app: bool  # only one app is shared, and the driver may not list the others

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
        worker, steps = self.driving.worker, _Steps(self.driving, on_event, authorize)
        worker.set_reset(steps.reset if getattr(self.driving.desktop, "reset", None) is not None else None)
        begin_run(authorize, worker)
        watching = asyncio.ensure_future(reset_when_held(authorize, worker))
        try:
            right, said = await self._undo(steps)
            said = worker.told(said)
            if not right:
                raise AgentFailed(said)
            return said
        except asyncio.CancelledError:
            worker.clear_soon()
            raise
        except AgentFailed:
            raise
        except Exception:
            await worker.clear()
            raise
        finally:
            watching.cancel()
            self.undo = UndoLog()  # only the session has the texts now, and forgets them in time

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
        seen: set[tuple[int, int]] = set()
        async with self.driving.desktop.turn():
            running = None if self.one_app else await steps.running()
            for field in reversed(self.undo.fields[:]):
                if field.key in seen:  # typed into again after it changed: the text it had then is the one to put back
                    if field not in self.undo.fields:
                        ended.setdefault(Ending.EARLIER, []).append(_shown(field.identities[0]))
                    continue
                seen.add(field.key)
                there = running is None or field.app.casefold() in running
                ending = await steps.put_back(field) if there else Ending.MISSING
                ended.setdefault(ending, []).append(_shown(field.identities[0]))
                if ending in _RIGHT:
                    self.undo.fields = [other for other in self.undo.fields if other.key != field.key]
        return ended


@dataclass
class _Steps:
    """The steps of one undo in the driver, each asked about and shown as any step."""

    driving: Driving
    on_event: OnEvent
    authorize: Authorizer
    resets: int = 0
    _typed: bool = False  # into the field that is put back now, also before a pause

    async def reset(self) -> object:
        self.resets += 1
        return await self.driving.desktop.reset()

    @property
    def _moment(self) -> tuple[int, int]:
        """The same while the driver's numbers are: after a reset, as at each pause, it gives them to other elements."""
        return self.resets, self.authorize.holds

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
        olds = 0  # a driver that confirms no reset is reset before each call
        while True:
            holds = self.authorize.holds
            try:
                return await attempt()
            except _NotDone as step:
                olds += step.old
                if self.authorize.holds == holds and (not step.old or olds > MAX_OLDS):
                    raise

    async def _try(self, field: Field) -> Ending:
        read_at = self._moment
        found = await self._find(field, read_at)
        fits = [each for each in found if each.text == field.after]
        if len(fits) != 1:
            return _why_none(field, found, fits, self._typed)
        ran = await self._type(field, fits[0], read_at)
        if ran.outcome == "not_run":
            raise _NotDone(Ending.LEFT)
        if not ran.is_error and _TYPED not in _text(ran).splitlines():
            return Ending.CHANGED
        self._typed = True
        return await self._after(field, fits[0].number, read_at)

    async def _find(self, field: Field, read_at: tuple[int, int]) -> list[_Found]:
        """The app's fields with the role and name of this one, in its windows, and what each says."""
        app = app_handle(field.app)
        first = await self._look(Message("step.look"), f'{app}.read(view="tree", full=True)', read_at)
        others = _OTHER_WINDOW.findall(first)
        views = [first] + [await self._look(Message("step.look"), f'{app}.read(view="tree", full=True, window={ref})', read_at)
                           for ref in others[:MAX_WINDOWS]]
        windows = {number: _title(view) if len(others) <= MAX_WINDOWS else None
                   for view in views for number, words in tree_labels(view).items()
                   if not may_be_secret(words) and {*map(identity, own_lines(words))} & {*field.identities}}
        said = await self._texts(field.app, windows, read_at) if windows else {}
        found = [_Found(number, windows[number], text) for number, text in said.items() if number in windows]
        if len(found) < len(windows) and field.after not in said.values():
            raise _NotDone
        return found

    async def _type(self, field: Field, found: _Found, read_at: tuple[int, int]) -> StepExecution:
        name, element = _shown(field.identities[0]), f"{app_handle(field.app)}.element({found.number})"
        code = (f"if (lambda page: page.next is None and page.text == {field.after!r})({element}.read_text(length={MAX_READ})):\n"
                f"    {element}.type_text({field.before!r}, replace=True)\n"
                f'    print("\\n{_TYPED}")')
        same = found.window is not None and found.window == field.window
        title = Message("undo.title", field=name) if same or found.window is None else Message(
            "undo.question", field=name, window=_cut(found.window))
        return await self._run(title, code, read_at, always_ask=not same)

    async def _after(self, field: Field, number: int, read_at: tuple[int, int]) -> Ending:
        """What the typing came to, by the field's own text."""
        for again in range(AGAIN):
            if again:
                await asyncio.sleep(AGAIN_S * 2 ** (again - 1))
            if (await self._texts(field.app, [number], read_at)).get(number) == field.before:
                return Ending.PUT_BACK
        return Ending.UNSURE

    async def _texts(self, app: str, numbers: Iterable[int], read_at: tuple[int, int]) -> dict[int, str | None]:
        """What each field says; None for a longer text. One that cannot be read is left out."""
        return texts(await self._look(Message("step.look"), "\n".join(
            "try:\n"
            f'    print("OSD_FIELD", {number}, (lambda page: repr(page.text) if page.next is None else "LONG")('
            f"{app_handle(app)}.element({number}).read_text(length={MAX_READ})))\n"
            "except Exception:\n    pass" for number in numbers), read_at))

    async def _look(self, title: str, code: str, read_at: tuple[int, int] | None = None) -> str:
        """What a read printed."""
        ran = await self._run(title, code, read_at)
        if ran.outcome == "not_run" or ran.is_error:
            raise _NotDone
        return _text(ran)

    async def _run(self, title: str, code: str, read_at: tuple[int, int] | None, always_ask: bool = False) -> StepExecution:
        """One step. It is not sent if the numbers in it are from before ``read_at`` ended (checked after any question)."""
        ran = await run_step(self.driving.desktop, self.driving.worker, title, code, self.on_event, self.authorize,
                             always_ask=always_ask, recheck_target=lambda: _OLD if read_at not in (None, self._moment) else None)
        if ran.note == _OLD:
            raise _NotDone(old=True)
        return ran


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


def _some(names: Iterable[str]) -> str:
    """The first few names, and how many more there are."""
    names = list(names)
    first = ", ".join(names[:MAX_NAMES])
    return first if len(names) <= MAX_NAMES else Message("undo.more", names=first, count=len(names) - MAX_NAMES)
