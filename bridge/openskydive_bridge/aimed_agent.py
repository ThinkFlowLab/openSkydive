import asyncio
import json
import re
import sys
from dataclasses import replace

from .agent_port import OnEvent
from .authorizer import MENU_CLOSES, WRITE_THE_NUMBER, Authorizer
from .code_loop import Cut, limited
from .commands.aimed import Aimed
from .controls import Control, controls, scoped_tree
from .driver_options import unseen_click
from .element_check import LOOK_TITLE
from .element_labels import result_text, tree_labels
from .instant import ABORT_PREFIX, APP_PREFIX, MARKER_PRESSED, MARKER_SENT, InstantStep, linux_window_root, not_done
from .instant_agent import InstantAgent, WindowNotFound
from .menus import FURTHER, label_of
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .plan_steps import element_read_code

# The driver assigns element numbers within one running app.
_READ_FROM = re.compile(r"(?m)^Window \d+.*; computer\.app\('([^'\n]+)'\)\.read\(window=(\d+)\)\.$")
_LINUX_FROM = re.compile(rf"(?m)^{APP_PREFIX}(.+) window=([0-9]+)$")


def _linux_read(seen: str, title: str) -> tuple[str, re.Match[str] | None]:
    markers = list(_LINUX_FROM.finditer(seen))
    if len(markers) != 1:
        return "", None
    marker = markers[0]
    tree = scoped_tree(seen[marker.end():])
    ref = marker[2]
    if not tree.startswith((f"Window {ref}, App: ", f"Window {ref}: {json.dumps(title, ensure_ascii=False)}, App: ")):
        return "", None
    reports = [line.partition(": ")[2] for line in tree.splitlines() if line.startswith("Reported input window:")]
    if reports not in ([ref], ["unknown"]) or "\nDetailed observation:" in tree:
        return "", None
    if tree.startswith(f"Window {ref},"):
        root = re.search(r"(?m)^[0-9]+ .*", tree)
        if not root or not re.match(linux_window_root(title), root[0]):
            return "", None
    return tree, marker


def source_of(seen: str) -> str:
    """The app and the window as the driver names them, for as long as its session lasts."""
    header = _READ_FROM.search(seen)
    return "" if header is None else header[0]


class AimedAgent(InstantAgent):

    async def _run_step(self, on_event: OnEvent, authorize: Authorizer) -> str:
        self._control: Control | None = None
        try:
            said = await super()._run_step(on_event, authorize)
        except AgentFailed as error:  # in the driver's words, which are for a model
            if self._control is None:
                raise
            raise AgentFailed(Message("failed.pressUnsure", name=self._called(False))) from error
        authorize.outcome = None  # it checks what a model says it did; this looked at the control itself
        return said

    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        command = step.aim[0]
        self._authorize = authorize
        if await authorize.is_command_line(step.target.app, step.target.program or step.target.app):
            raise WindowNotFound("unsure")
        self._lookup = step
        seen, found, read_from, words = await self._match()
        self._run_log.mark("instant_looked", found=found is not None)
        if found is None or read_from is None or not words:
            raise WindowNotFound("unsure")
        authorize.saw(seen)
        self._app, self._window_ref = read_from[1], int(read_from[2])
        self._window, self._words = (read_from[0], seen.partition("\n")[0]), words
        self._control = found
        self._still_in_front, self._recheck_target = self._recheck_target, self._still_there
        self._command = command
        return self._said(step, command, found) or self._click(step, command, found)

    def _said(self, step: InstantStep, command: Aimed, found: Control) -> Message | None:
        """The end of a command that has nothing to press."""
        if command.answers:
            return self._worded(f"done.{command.done}", command.done_zh, step.cjk)
        if not found.enabled:
            return self._aborted("greyed", step)
        if command.satisfied is not None and command.satisfied(found):
            return self._worded(f"done.{command.already}", command.already_zh, step.cjk)
        return None

    def _refused(self, step: InstantStep, why: str) -> str:
        if step.aim[0].answers:
            return why
        message = super()._refused(step, why)
        if self._mode == "act" and (why in (MENU_CLOSES, WRITE_THE_NUMBER) or self._authorize.not_done() is not None):
            raise WindowNotFound("unsure")
        return message

    def _aborted(self, code: str, step: InstantStep) -> str:
        if code != "greyed":
            return super()._aborted(code, step)
        return self._worded("done.menuOff", "菜单中的“{name}”现在不可用，没有选择任何菜单项。", step.cjk)

    def _called(self, zh: bool) -> str:
        return self._control.name

    def _worded(self, code: str, chinese: str, zh: bool) -> Message:
        name = self._called(zh)
        message = Message(code, name=name)
        return message.worded(chinese.format(name=name)) if zh else message

    def _click(self, step: InstantStep, command: Aimed, control: Control) -> InstantStep:
        title = self._worded(f"step.{command.step}", command.step_zh, step.cjk)
        done = self._worded(f"done.{command.done}", command.done_zh, step.cjk)
        sent = done if command.satisfied is None else self._worded("done.notSeen", "已按下“{name}”，但 openSkydive 没能看到它发生变化。", step.cjk)
        dry, skipped = not_done(title, step.cjk)
        press, quick = self._press(command, control)
        app = json.dumps(self._app)
        return replace(
            step, title=title, guide_summary=title, verified_summary=done, sent_summary=sent, dry_summary=dry, skipped_summary=skipped,
            risky=any(map(command.can_lose, self._words)),
            harmless=command.known_names or all(command.harmless(words, control.name) for words in self._words),
            code=f"computer.app({app}).element({control.number}).{press}\nprint({json.dumps(MARKER_PRESSED)})\nprint({json.dumps(MARKER_SENT)})"
            if command.press is None else command.press(control, self._app, self._window_ref, (MARKER_PRESSED, MARKER_SENT, ABORT_PREFIX)),
            skip_postwrite_observe=bool(quick))

    @staticmethod
    def _press(command: Aimed, control: Control) -> tuple[str, str]:
        """The driver's call, and what makes it a click that the driver does not look at afterwards."""
        if control.jumps and not command.option:
            return 'perform_action("jump")', ""
        if control.kind == "menu" or sys.platform == "darwin" and control.kind == "checkbox" and not command.option:
            return 'perform_action("AXPress")', ""
        quick = unseen_click()
        return f"click({', '.join(filter(None, (command.option, quick)))})", quick

    async def _still_there(self) -> str | None:
        if (why := await self._still_in_front()) is not None:
            return why
        seen, now, read_from, words = await self._match()
        if read_from is None or (read_from[0], seen.partition("\n")[0]) != self._window or words != self._words:
            return Message("done.controlChanged", name=self._called(False))
        target = self._step.target
        if now != self._control or await self._authorize.is_command_line(target.app, target.program or target.app):
            return Message("done.controlChanged", name=self._called(False))
        return await self._still_in_front()

    async def _match(self) -> tuple[str, Control | None, re.Match[str] | None, list[str]]:
        command, heard = self._lookup.aim
        seen = command.heard_from(await self._look(self._lookup.code))
        if self._lookup.linux_lookup:
            seen, read_from = _linux_read(seen, self._lookup.target.clean_title)
        else:
            read_from = _READ_FROM.search(seen)
        for look in command.looks if read_from else ():
            if code := look(seen, read_from[1], int(read_from[2])):
                seen = f"{seen}{FURTHER}{await self._look(code)}"
        if command.read_here is not None:
            seen = f"{seen}{FURTHER}{await asyncio.to_thread(command.read_here, self._lookup.target.window)}"
        found = command.locate(seen, heard)
        return seen, found, read_from, self._words_on(found, seen)

    def _words_on(self, found: Control | None, seen: str) -> list[str]:
        if found is None:
            return []
        if self._lookup.aim[0].read_here is not None:  # the driver gave it no number
            return [label_of(found, seen)]
        return tree_labels(seen).get(found.number, [])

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
        seen = await self._look(element_read_code(self._app, self._control.number))
        return next((one for one in controls(seen) if one.number == self._control.number), None)

    async def _look(self, code: str) -> str:
        while await self._authorize.may_look(code) is None:
            holds = self._authorize.holds
            result = await limited(lambda: self._desktop.call(LOOK_TITLE, code), code, self._authorize.held, worker=self._worker)
            if not isinstance(result, Cut):
                return "" if result.get("isError") is True else result_text(result)
            if self._authorize.holds == holds:
                break  # it took too long
        return ""
