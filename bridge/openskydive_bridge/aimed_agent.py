"""Runs a command for a control: looks at the window, finds the control by the name that was said, and clicks it as any instant step."""

import asyncio
import json
import re
import time
from dataclasses import replace

from .agent_port import OnEvent
from .authorizer import MENU_CLOSES, WRITE_THE_NUMBER, Authorizer
from .code_loop import Cut, limited
from .commands.aimed import Aimed
from .controls import Control, controls
from .driver_options import unseen_click
from .element_check import LOOK_TITLE
from .element_labels import result_text
from .instant import APP_PREFIX, MARKER_SENT, InstantStep, not_done
from .instant_agent import InstantAgent, WindowNotFound
from .messages import Message
from .plan_runner import Reply
from .plan_steps import element_read_code

# The app of the window that was read: what the look says (Linux), else the driver's own name for the running program. No
# other app has that name, and the Authorizer knows from the same line which app it is.
_READ_FROM = re.compile(rf"(?m)^(?:{APP_PREFIX}(.+)|Window \d+.*; computer\.app\('([^'\n]+)'\)\.read\(window=\d+\)\.)$")
SHOWS_WITHIN_S = 1.0  # after a click: how long its effect may take to show


class AimedAgent(InstantAgent):
    """The first step it is given only looks. ``_ready`` makes the click from what the look shows, and the Authorizer judges that
    click by what the app itself writes on the control."""

    async def _run_step(self, on_event: OnEvent, authorize: Authorizer) -> str:
        said = await super()._run_step(on_event, authorize)
        authorize.outcome = None  # it checks what a model says it did; this looked at the control itself
        return said

    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        command, heard = step.aim
        started = time.perf_counter()
        self._authorize, self._control = authorize, None
        if await authorize.is_command_line(step.target.app, step.target.program or step.target.app):
            raise WindowNotFound("unsure")
        seen = await self._look(step.code)
        found = command.find(seen.text, heard["name"], command.kind(heard)) if seen.ok else None
        read_from = _READ_FROM.search(seen.text)
        self._run_log.mark("instant_looked", found=found is not None, ms=round((time.perf_counter() - started) * 1000, 1))
        if found is None or read_from is None:
            raise WindowNotFound("unsure")
        authorize.saw(seen.text)  # the words by which the gate judges the click
        self._app = read_from[1] or read_from[2]
        self._command, self._control = command, found
        self._still_in_front, self._recheck_target = self._recheck_target, self._still_there
        if command.so is not None and command.so(found):
            return self._worded(f"done.{command.already}", command.already_zh, step.cjk)
        return self._click(step, command, found)

    def _is_for_the_agent(self, why: str) -> bool:
        return why in (MENU_CLOSES, WRITE_THE_NUMBER) or self._authorize.not_done() is not None

    def _worded(self, code: str, chinese: str, zh: bool) -> Message:
        message = Message(code, name=self._control.name)
        return message.worded(chinese.format(name=self._control.name)) if zh else message

    def _click(self, step: InstantStep, command: Aimed, control: Control) -> InstantStep:
        title = self._worded(f"step.{command.step}", command.step_zh, step.cjk)
        done = self._worded(f"done.{command.done}", command.done_zh, step.cjk)
        sent = done if command.so is None else self._worded("done.notSeen", "已按下“{name}”，但 openSkydive 没能看到它发生变化。", step.cjk)
        dry, skipped = not_done(title, step.cjk)
        quick = unseen_click()
        app = json.dumps(self._app, ensure_ascii=False)
        return replace(
            step, title=title, verified_summary=done, sent_summary=sent, dry_summary=dry, skipped_summary=skipped,
            code=f"computer.app({app}).element({control.number}).click({quick})\nprint({json.dumps(MARKER_SENT)})",
            skip_postwrite_observe=bool(quick))

    async def _still_there(self) -> str | None:
        """Just before the click, which may have waited for an answer: the window and the control are those that were judged."""
        if (why := await self._still_in_front()) is not None:
            return why
        now = await self._now()
        same = now is not None and (now.kind, now.name, now.enabled, now.on) == (
            self._control.kind, self._control.name, True, self._control.on)
        return None if same else Message("done.controlChanged", name=self._control.name)

    async def _proved(self) -> bool:
        """Whether the control is as asked for, which an app may show a little after the click."""
        until = time.monotonic() + SHOWS_WITHIN_S
        while self._command.so is not None:
            now = await self._now()
            if now is not None and self._command.so(now):
                return True
            if time.monotonic() >= until:
                break
            await asyncio.sleep(0.1)
        return False

    async def _now(self) -> Control | None:
        """The control as the app shows it now; None when it is gone or could not be read."""
        seen = await self._look(element_read_code(self._app, self._control.number))
        return next((one for one in controls(seen.text) if one.number == self._control.number), None) if seen.ok else None

    async def _look(self, code: str) -> Reply:
        """What a read of the bridge's own shows. It waits while the run is paused, and one that a pause cut is made again."""
        while True:
            if (why := await self._authorize.may_look(code)) is not None:
                return Reply(False, why)
            holds = self._authorize.holds
            result = await limited(lambda: self._desktop.call(LOOK_TITLE, code), code, self._authorize.held, worker=self._worker)
            if not isinstance(result, Cut):
                return Reply(result.get("isError") is not True, result_text(result))
            if self._authorize.holds == holds:
                return Reply(False, result.note)  # it took too long


def agent_for(step: InstantStep) -> type[InstantAgent]:
    return InstantAgent if step.aim is None else AimedAgent
