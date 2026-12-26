"""An ``AgentPort`` that puts back what the last request typed over (undo_log.py), without a model.

It has a driver process of its own, where the element numbers of the agent's mean nothing. So it finds each field again by
app, role, name and text, and types only while the field still says what the agent left there. That is compared in the same
driver call as the typing: a change made while a question was open is seen. Each step goes through ``driver.run_step``, as
an instant command's does.
"""

import asyncio
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import reduce
from typing import Iterable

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

AGAIN, AGAIN_S = 4, 0.15  # reads of a field after the typing, as an app may show the new text late, and the time between
MAX_WINDOWS = 5  # windows of an app that are looked through
MAX_NAMES, MAX_NAME = 3, 60  # fields or steps named in one sentence, and characters of each

_OTHER_WINDOW = re.compile(r"^Window (\d+): .*; window=\1$", re.MULTILINE)
_WINDOW_ROLE = re.compile(r"^(?:standard |floating |system )?(?:window|dialog|frame|sheet) ")


class Ending(StrEnum):
    """How it went with a field; each is a sentence of messages.json (undo.*)."""

    PUT_BACK = "putBack"
    ALREADY = "already"
    CHANGED = "changed"
    SEVERAL = "several"
    MISSING = "missing"
    LEFT = "left"
    UNSURE = "unsure"


_RIGHT = (Ending.PUT_BACK, Ending.ALREADY)
_NOT_KEPT = {Why.PASSWORD: "password", Why.CUT: "cut"}  # else "notKept"


@dataclass(frozen=True)
class _Found:
    number: int
    window: str
    text: str | None


@dataclass
class UndoAgent:
    undo: UndoLog
    driving: Driving

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
        worker = self.driving.worker
        worker.set_reset(getattr(self.driving.desktop, "reset", None))
        begin_run(authorize, worker)
        watching = asyncio.ensure_future(reset_when_held(authorize, worker))
        try:
            return worker.told(await self._undo(_Steps(self.driving, on_event, authorize)))
        except asyncio.CancelledError:
            worker.clear_soon()
            raise
        finally:
            watching.cancel()

    async def close(self) -> None:
        await self.driving.worker.clear()

    async def _undo(self, steps: "_Steps") -> str:
        if not self.undo.fields and not self.undo.not_kept:
            return Message("undo.nothing")
        ended = await self._put_back(steps) if self.undo.fields else {}
        for left in self.undo.not_kept:
            ended.setdefault(_NOT_KEPT.get(left.why, "notKept"), []).append(_shown(left.identity))
        said = _said(ended, self.undo)
        self.undo.answered()
        if not any(ending in ended for ending in _RIGHT):
            raise AgentFailed(said)
        return said

    async def _put_back(self, steps: "_Steps") -> dict[str, list[str]]:
        """The names of the fields by how it went with them. One that is right leaves the record at once, so that after a
        stop the others can still be put back."""
        ended: dict[str, list[str]] = {}
        async with self.driving.desktop.turn():
            running = await steps.running()
            for field in reversed(self.undo.fields[:]):
                there = running is None or field.app.casefold() in running
                ending = await steps.put_back(field) if there else Ending.MISSING
                ended.setdefault(ending, []).append(_shown(field.identities[0]))
                if ending in _RIGHT:
                    self.undo.fields.remove(field)
        return ended


@dataclass
class _Steps:
    """The steps of one undo in the driver, each asked about and shown as any step."""

    driving: Driving
    on_event: OnEvent
    authorize: Authorizer

    async def running(self) -> set[str] | None:
        """Every name of the running apps, as a read by name starts an app that is not. None when only one app is shared.

        # ponytail: a shared app that has quit is started by the read; ask the system when that is seen to matter."""
        listed = await self._run(Message("step.listApps"), OPENING_LIST)
        if listed.outcome == "not_run":
            return None
        return {each.casefold() for name, _, others in running_apps(_text(listed)) for each in (name, *others)}

    async def put_back(self, field: Field) -> Ending:
        typed = False
        while True:
            holds = self.authorize.holds
            found = await self._find(field)
            if self.authorize.holds != holds:
                continue  # a pause has the driver begin anew, with other numbers
            fits = [each for each in found if each.text == field.after]
            if len(fits) != 1:
                return _why_none(field, found, fits, typed)
            ran = await self._type(field, fits[0])
            typed = typed or ran.outcome == "ran"
            if self.authorize.holds != holds:
                continue
            if ran.outcome == "not_run":
                return Ending.LEFT
            return await self._after(field, fits[0].number)

    async def _find(self, field: Field) -> list[_Found]:
        """The app's fields with the role and name of this one, in its windows, and what each says: None for a longer text.
        One that cannot be read is not among them."""
        app = app_handle(field.app)
        first = await self._read(app)
        views = [first, *[await self._read(app, f", window={ref}") for ref in _OTHER_WINDOW.findall(first)[:MAX_WINDOWS]]]
        found: dict[int, str] = {}
        for labels in map(tree_labels, views):
            for number, words in labels.items():
                if not may_be_secret(words) and {*map(identity, own_lines(words))} & {*field.identities}:
                    found[number] = _title(next(iter(labels.values()))[0])
        said = await self._texts(field.app, found) if found else {}
        return [_Found(number, found[number], text) for number, text in said.items() if number in found]

    async def _type(self, field: Field, found: _Found) -> StepExecution:
        name, element = _shown(field.identities[0]), f"{app_handle(field.app)}.element({found.number})"
        code = (f"if (lambda page: page.next is None and page.text == {field.after!r})({element}.read_text(length={MAX_READ})):\n"
                f"    {element}.type_text({field.before!r}, replace=True)")
        if field.window is not None and " ".join(field.window.split()) == found.window:
            return await self._run(Message("undo.title", field=name), code)
        return await self._run(Message("undo.question", field=name, window=_cut(found.window)), code, always_ask=True)

    async def _after(self, field: Field, number: int) -> Ending:
        """What the typing came to, by the field's own text."""
        for again in range(AGAIN):
            if again:
                await asyncio.sleep(AGAIN_S)
            now = (await self._texts(field.app, [number])).get(number)
            if now == field.before:
                return Ending.PUT_BACK
            if now not in (None, field.after):
                return Ending.CHANGED
        return Ending.UNSURE

    async def _read(self, app: str, window: str = "") -> str:
        return _text(await self._run(Message("step.look"), f'{app}.read(view="tree", full=True{window})'))

    async def _texts(self, app: str, numbers: Iterable[int]) -> dict[int, str | None]:
        return texts(_text(await self._run(Message("step.look"), "\n".join(
            f'print("OSD_FIELD", {number}, (lambda page: repr(page.text) if page.next is None else "LONG")('
            f"{app_handle(app)}.element({number}).read_text(length={MAX_READ})))" for number in numbers))))

    async def _run(self, title: str, code: str, always_ask: bool = False) -> StepExecution:
        return await run_step(self.driving.desktop, self.driving.worker, title, code, self.on_event, self.authorize,
                              always_ask=always_ask)


def _said(ended: dict[str, list[str]], undo: UndoLog) -> str:
    said = [Message(f"undo.{ending}", fields=_some(names)) for ending, names in ended.items()]
    if undo.others:
        said.append(Message("undo.others", steps=_some(map(_cut, undo.others))))
    if undo.dropped:
        said.append(Message("undo.dropped"))
    return reduce(lambda before, more: Message("done.and", summary=before, note=more), said)


def _why_none(field: Field, found: list[_Found], fits: list[_Found], typed: bool) -> Ending:
    """Why nothing is typed now. ``typed``: a pause came during the typing, so the field may have its old text by it."""
    if typed:
        return Ending.PUT_BACK if [each.text for each in found] == [field.before] else Ending.UNSURE
    if fits:
        return Ending.SEVERAL
    if any(each.text == field.before for each in found):
        return Ending.ALREADY
    return Ending.CHANGED if found else Ending.MISSING


def _text(ran: StepExecution) -> str:
    return "" if ran.is_error else "\n".join(str(block.get("text", "")) for block in ran.content)


def _title(root: str) -> str:
    """A window's title, by its first element's words."""
    return _WINDOW_ROLE.sub("", identity(root))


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
