"""Runs a command for a control: looks at the window, finds the control by the name that was said, and clicks it as any instant step."""

import asyncio
import json
import os
import re
from dataclasses import replace

from .agent_port import OnEvent
from .authorizer import MENU_CLOSES, WRITE_THE_NUMBER, Authorizer
from .code_loop import Cut, limited
from .commands.aimed import Aimed
from .controls import Control, controls, is_whole
from .driver_options import unseen_click
from .element_check import LOOK_TITLE
from .element_labels import result_text
from .instant import APP_PREFIX, MARKER_PRESSED, MARKER_SENT, InstantStep, not_done
from .instant_agent import InstantAgent, WindowNotFound
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .plan_steps import element_read_code

# The driver assigns element numbers within one running app.
_READ_FROM = re.compile(rf"(?m)^(?:{APP_PREFIX}(.+)|Window \d+.*; computer\.app\('([^'\n]+)'\)\.read\(window=\d+\)\.)$")


class AimedAgent(InstantAgent):
    """The Authorizer checks the name that the app reports for the selected control."""

    async def _run_step(self, on_event: OnEvent, authorize: Authorizer) -> str:
        try:
            said = await super()._run_step(on_event, authorize)
        except AgentFailed as error:  # in the driver's words, which are for a model
            if self._control is None:
                raise
            raise AgentFailed(Message("failed.pressUnsure", name=self._control.name)) from error
        authorize.outcome = None  # it checks what a model says it did; this looked at the control itself
        return said

    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        command, heard = step.aim
        self._authorize, self._control = authorize, None
        if await authorize.is_command_line(step.target.app, step.target.program or step.target.app):
            raise WindowNotFound("unsure")
        seen = await self._look(step.code)
        found = command.find(seen, heard["name"], command.kind(heard))
        if os.environ.get("GITHUB_ACTIONS") and os.environ.get("OPENSKYDIVE_TEST_NAMED") == "true":
            self._run_log.mark("fixture_match", whole=is_whole(seen), size=len(seen), counts=[
                [c.number, c.kind, c.enabled, c.on] for c in controls(seen) if c.name in {"Count up","Gift wrap","Rush order"}],
                partial="partial" in seen, unavailable="unavailable" in seen,
                outside="Only the window root's parent was not read." in seen,
                budget="Related objects remain unread" in seen, gaps=sum(1 for line in seen.splitlines() if not line.lstrip().startswith(tuple("0123456789")) and "unavailable" in line))
        read_from = _READ_FROM.search(seen)
        self._run_log.mark("instant_looked", found=found is not None)
        if found is None or read_from is None:
            raise WindowNotFound("unsure")
        authorize.saw(seen)  # the words by which the gate judges the click
        self._app = read_from[1] or read_from[2]
        self._control = found
        self._still_in_front, self._recheck_target = self._recheck_target, self._still_there
        self._command = command
        if command.satisfied is not None and command.satisfied(found):
            return self._worded(f"done.{command.already}", command.already_zh, step.cjk)
        return self._click(step, command, found)

    def _refused(self, step: InstantStep, why: str) -> str:
        message = super()._refused(step, why)
        if self._mode == "act" and (why in (MENU_CLOSES, WRITE_THE_NUMBER) or self._authorize.not_done() is not None):
            raise WindowNotFound("unsure")
        return message

    def _worded(self, code: str, chinese: str, zh: bool) -> Message:
        message = Message(code, name=self._control.name)
        return message.worded(chinese.format(name=self._control.name)) if zh else message

    def _click(self, step: InstantStep, command: Aimed, control: Control) -> InstantStep:
        title = self._worded(f"step.{command.step}", command.step_zh, step.cjk)
        done = self._worded(f"done.{command.done}", command.done_zh, step.cjk)
        sent = done if command.satisfied is None else self._worded("done.notSeen", "已按下“{name}”，但 openSkydive 没能看到它发生变化。", step.cjk)
        dry, skipped = not_done(title, step.cjk)
        quick = "" if control.jumps else unseen_click()
        press = 'perform_action("jump")' if control.jumps else f"click({quick})"
        app = json.dumps(self._app)
        return replace(
            step, title=title, guide_summary=title, verified_summary=done, sent_summary=sent, dry_summary=dry, skipped_summary=skipped,
            code=f"computer.app({app}).element({control.number}).{press}\nprint({json.dumps(MARKER_PRESSED)})\nprint({json.dumps(MARKER_SENT)})",
            skip_postwrite_observe=bool(quick))

    async def _still_there(self) -> str | None:
        """Just before the click, which may have waited for an answer: the window and the control are those that were judged."""
        if (why := await self._still_in_front()) is not None:
            return why
        now = await self._now()
        target = self._step.target
        if now != self._control or await self._authorize.is_command_line(target.app, target.program or target.app):
            return Message("done.controlChanged", name=self._control.name)
        return await self._still_in_front()

    async def _proved(self) -> bool:
        expected = self._command.satisfied
        if expected is None:
            return False
        for pause in (0.0, 0.1, 0.2, 0.3, 0.4):
            await asyncio.sleep(pause)
            now = await self._now()
            if now is None or (now.kind, now.name) != (self._control.kind, self._control.name):
                return False
            if expected(now):
                return True
        return False

    async def _now(self) -> Control | None:
        """The control as the app shows it now; None when it is gone or could not be read."""
        seen = await self._look(element_read_code(self._app, self._control.number))
        if os.environ.get("GITHUB_ACTIONS") and os.environ.get("OPENSKYDIVE_TEST_NAMED") == "true":
            self._run_log.mark("fixture_element", number=self._control.number, size=len(seen),
                counts=[[c.number, c.kind, c.name == self._control.name, c.on] for c in controls(seen)][:6])
        return next((one for one in controls(seen) if one.number == self._control.number), None)

    async def _look(self, code: str) -> str:
        """Repeat a read interrupted by pause once the user resumes."""
        while await self._authorize.may_look(code) is None:
            holds = self._authorize.holds
            result = await limited(lambda: self._desktop.call(LOOK_TITLE, code), code, self._authorize.held, worker=self._worker)
            if not isinstance(result, Cut):
                return "" if result.get("isError") is True else result_text(result)
            if self._authorize.holds == holds:
                break  # it took too long
        return ""


def agent_for(step: InstantStep) -> type[InstantAgent]:
    return InstantAgent if step.aim is None else AimedAgent
