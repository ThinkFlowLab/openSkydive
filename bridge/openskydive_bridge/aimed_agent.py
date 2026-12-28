import asyncio
import json
import re
import sys
from dataclasses import replace
from time import monotonic

from .agent_port import OnEvent
from .authorizer import MENU_CLOSES, WRITE_THE_NUMBER, Authorizer
from .code_loop import Cut, limited
from .commands.aimed import Aimed
from .commands.site_keys import NEAR_S, SiteKeys, can_have_played, keys_for, progress
from .commands.video import clock, moved
from .controls import Control, controls, scoped_tree
from .driver_options import unseen_click
from .element_check import LOOK_TITLE
from .element_labels import result_text, tree_labels
from .instant import APP_PREFIX, MARKER_PRESSED, MARKER_SENT, InstantStep, linux_window_root, not_done, supports_press_key_observe_none
from .instant_agent import InstantAgent, WindowNotFound
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .plan_steps import element_read_code

# The driver assigns element numbers within one running app.
_READ_FROM = re.compile(r"(?m)^Window \d+.*; computer\.app\('([^'\n]+)'\)\.read\(window=\d+\)\.$")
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


class AimedAgent(InstantAgent):

    async def _run_step(self, on_event: OnEvent, authorize: Authorizer) -> str:
        self._control: Control | None = None
        try:
            said = await super()._run_step(on_event, authorize)
        except AgentFailed as error:  # in the driver's words, which are for a model
            if self._control is None:
                raise
            raise AgentFailed(Message("failed.pressUnsure", name=self._control.name)) from error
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
        self._app = read_from[1]
        self._window, self._words = (read_from[0], seen.partition("\n")[0]), words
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
        quick = ""
        if control.jumps:
            press = 'perform_action("jump")'
        elif sys.platform == "darwin" and control.kind == "checkbox":
            press = 'perform_action("AXPress")'
        else:
            quick = unseen_click()
            press = f"click({quick})"
        app = json.dumps(self._app)
        return replace(
            step, title=title, guide_summary=title, verified_summary=done, sent_summary=sent, dry_summary=dry, skipped_summary=skipped,
            code=f"computer.app({app}).element({control.number}).{press}\nprint({json.dumps(MARKER_PRESSED)})\nprint({json.dumps(MARKER_SENT)})",
            skip_postwrite_observe=bool(quick))

    async def _still_there(self) -> str | None:
        if (why := await self._still_in_front()) is not None:
            return why
        seen, now, read_from, words = await self._match()
        if read_from is None or (read_from[0], seen.partition("\n")[0]) != self._window or words != self._words:
            return Message("done.controlChanged", name=self._control.name)
        target = self._step.target
        if now != self._control or await self._authorize.is_command_line(target.app, target.program or target.app):
            return Message("done.controlChanged", name=self._control.name)
        return await self._still_in_front()

    async def _match(self) -> tuple[str, Control | None, re.Match[str] | None, list[str]]:
        command, heard = self._lookup.aim
        seen = await self._look(self._lookup.code)
        if self._lookup.linux_lookup:
            seen, read_from = _linux_read(seen, self._lookup.target.clean_title)
        else:
            read_from = _READ_FROM.search(seen)
        found = command.locate(seen, heard)
        words = tree_labels(seen).get(found.number, []) if found else []
        return seen, found, read_from, words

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


class SiteKeysAgent(AimedAgent):
    """Presses a site's own keys for its video, and reads the place from the slider of its player."""

    async def _match(self) -> tuple[str, Control | None, re.Match[str] | None, list[str]]:
        seen, found, read_from, rows = await super()._match()
        self._progress, self._looked_at = next(filter(None, map(progress, rows)), None), monotonic()
        return seen, found, read_from, [found.name] if found else []  # the rest of its row moves on as the video plays

    def _click(self, step: InstantStep, command: SiteKeys, control: Control) -> InstantStep:
        seek = command.seek(step.aim[1], step.cjk)
        keys, window = keys_for(seek), re.match(r"Window (\d+)", self._window[0])
        assert keys is not None
        assert window is not None
        assert self._progress is not None
        self._place = seek.place(self._progress.now, self._progress.end)
        if self._place is None:
            raise WindowNotFound("unsure")
        quiet = supports_press_key_observe_none()
        no_read = ', observe="none"' if quiet else ""
        press = f"computer.app({json.dumps(self._app)}).press_key({json.dumps(keys[0])}, window={window[1]}{no_read})"
        lines = [press, f"print({json.dumps(MARKER_PRESSED)})", *[press] * (len(keys) - 1), f"print({json.dumps(MARKER_SENT)})"]
        sent = Message("done.shortcutSent")
        return replace(step, code="\n".join(lines), sent_summary=sent.worded("已发送快捷键。") if step.cjk else sent, skip_postwrite_observe=quiet)

    async def _proved(self) -> bool:
        for pause in (0.1, 0.3, 0.5):
            await asyncio.sleep(pause)
            seen = await self._look(element_read_code(self._app, self._control.number))
            now = next(filter(None, map(progress, tree_labels(seen).get(self._control.number, []))), None)
            assert self._progress is not None
            if now is not None and moved(self._progress.now, now.now, self._place, can_have_played(monotonic() - self._looked_at), NEAR_S):
                done = Message("done.videoAt", time=clock(now.now))
                self._step = replace(self._step, verified_summary=done.worded(f"视频现在在 {clock(now.now)}。") if self._step.cjk else done)
                return True
        return False


def agent_for(step: InstantStep) -> type[InstantAgent]:
    if step.aim is None:
        return InstantAgent
    return SiteKeysAgent if isinstance(step.aim[0], SiteKeys) else AimedAgent
