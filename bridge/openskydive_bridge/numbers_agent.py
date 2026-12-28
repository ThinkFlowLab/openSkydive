"""Shows a number on each control of the window in front that can be pressed."""

import re
from dataclasses import dataclass

from .aimed_agent import AimedAgent, source_of
from .authorizer import Authorizer
from .commands.aimed import Aimed
from .commands.numbers import SHOW
from .controls import Control, named
from .instant import InstantStep, Intent, intent_of
from .instant_agent import InstantAgent, WindowNotFound
from .messages import Message
from .numbered import arranged, look_lines, number_them
from .numbers_board import NumbersBoard, Shown


@dataclass(frozen=True, kw_only=True)
class ShowNumbers(Aimed):
    board: NumbersBoard

    def titled(self, heard: re.Match[str], zh: bool) -> Message:
        title = Message(f"step.{self.step}")
        return title.worded(self.step_zh) if zh else title

    def look(self, app: str, window: str) -> list[str]:
        return look_lines(app, window)

    def heard_from(self, printed: str) -> str:
        return arranged(printed)

    def locate(self, tree: str, heard: re.Match[str]) -> Control | None:
        return None


def show_numbers(board: NumbersBoard) -> ShowNumbers:
    return ShowNumbers("show_numbers", SHOW, named, step="showNumbers", step_zh="显示控件编号", done="numbersShown",
                       done_zh="控件上已显示编号，最大为 {last}。按 Esc 可隐藏编号。", board=board)


def asked(text: str, board: NumbersBoard) -> Intent | None:
    """The request to show the numbers."""
    return intent_of(show_numbers(board), text)


class ShowNumbersAgent(AimedAgent):
    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        command = step.aim[0]
        assert isinstance(command, ShowNumbers)
        self._authorize = authorize
        target = step.target
        if self._mode != "act":
            return step.shown_summary(self._mode)
        if await authorize.is_command_line(target.app, target.program or target.app):
            raise WindowNotFound("unsure")
        self._lookup = step
        seen, _, read_from, _ = await self._match()
        controls, left = number_them(seen)
        self._run_log.mark("numbers_found", controls=len(controls), left=left)
        if read_from is None or not controls:
            raise WindowNotFound("unsure")
        if (why := await self._target_refused()) is not None:
            return why
        last = await command.board.show(Shown(source_of(seen), target, controls))
        if not last:
            raise WindowNotFound("unsure")
        return self._told(command, last, left, step.cjk)

    def _told(self, command: ShowNumbers, last: int, left: int, zh: bool) -> Message:
        if left:
            message, chinese = Message("done.someNumbersShown", last=last, left=left), f"前 {last} 个控件已显示编号，另有 {left} 个没有。按 Esc 可隐藏编号。"
        else:
            message, chinese = Message(f"done.{command.done}", last=last), command.done_zh.format(last=last)
        return message.worded(chinese) if zh else message


def agent_for(step: InstantStep) -> type[InstantAgent]:
    match step.aim:
        case None:
            return InstantAgent
        case (ShowNumbers(), _):
            return ShowNumbersAgent
    return AimedAgent
