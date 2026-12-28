"""Shows a number on each control of the window in front that can be pressed, and presses the one whose number is said."""

import re
from dataclasses import dataclass, replace

from .agent_port import OnEvent
from .aimed_agent import AimedAgent, source_of
from .authorizer import Authorizer
from .commands.aimed import Aimed
from .commands.numbers import SHOW, Way, clicked
from .controls import Control, named
from .instant import InstantStep, Intent, intent_of, whole_command
from .instant_agent import InstantAgent, WindowNotFound
from .messages import Message
from .numbered import Numbered, arranged, look_lines, number_them, pressable
from .numbers_board import NumbersBoard, Shown


@dataclass(frozen=True, kw_only=True)
class ShowNumbers(Aimed):
    board: NumbersBoard

    def titled(self, heard: re.Match[str], zh: bool) -> Message:
        title = Message(f"step.{self.step}")
        return title.worded(self.step_zh) if zh else title

    def look(self, app: str, window: str) -> list[str]:
        return look_lines(app, window, None)

    def heard_from(self, printed: str) -> str:
        return arranged(printed)

    def locate(self, tree: str, heard: re.Match[str]) -> Control | None:
        return None


def show_numbers(board: NumbersBoard) -> ShowNumbers:
    return ShowNumbers("show_numbers", SHOW, named, step="showNumbers", step_zh="显示控件编号", done="numbersShown",
                       done_zh="控件上已显示编号，最大为 {last}。说或输入“点击”加编号即可按下；按 Esc 可隐藏编号。", board=board)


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
            message, chinese = Message("done.someNumbersShown", last=last, left=left), f"前 {last} 个控件已显示编号，另有 {left} 个没有。说或输入“点击”加编号即可按下；按 Esc 可隐藏编号。"
        else:
            message, chinese = Message(f"done.{command.done}", last=last), command.done_zh.format(last=last)
        return message.worded(chinese) if zh else message


@dataclass(frozen=True, kw_only=True)
class PressNumber(Aimed):
    board: NumbersBoard
    number: int
    source: str
    item: Numbered

    def called(self, zh: bool) -> str:
        """The name of the control; one without a name goes by its number, which is on it while the question is open."""
        if self.item.control.name:
            return self.item.control.name
        unnamed = Message("step.unnamedControl", number=self.number)
        return unnamed.worded(f"没有名称的控件 {self.number}") if zh else unnamed

    def titled(self, heard: re.Match[str], zh: bool) -> Message:
        name = self.called(zh)
        title = Message(f"step.{self.step}", name=name)
        return title.worded(self.step_zh.format(name=name)) if zh else title

    def look(self, app: str, window: str) -> list[str]:
        return look_lines(app, window, self.item.control.number)

    def heard_from(self, printed: str) -> str:
        return arranged(printed)

    def locate(self, tree: str, heard: re.Match[str]) -> Control | None:
        now = pressable(tree).get(self.item.control.number)
        return now.control if now is not None and self.item.is_still(now) else None


def press_number(board: NumbersBoard, way: Way, number: int) -> PressNumber | None:
    """The press of the control that has this number on it now."""
    shown = board.shown
    if shown is None or number not in shown.controls:
        return None
    return PressNumber("press_number", way.words, named, way.step, way.step_zh, way.done, way.done_zh, option=way.option,
                       board=board, number=number, source=shown.source, item=shown.controls[number])


def asked(text: str, board: NumbersBoard) -> Intent | None:
    """The request to show the numbers, or to press the control that has the number in it."""
    heard = clicked((whole_command(text) or "").casefold())
    command = show_numbers(board) if heard is None else press_number(board, *heard)
    return None if command is None else intent_of(command, text)


def gone_number(text: str, board: NumbersBoard) -> int | None:
    """The number that is asked to be clicked, when it went just now."""
    heard = clicked((whole_command(text) or "").casefold())
    return heard[1] if heard is not None and board.just_gone(heard[1]) else None


def number_gone(number: int, zh: bool) -> Message:
    message = Message("done.numberGone", number=number)
    return message.worded(f"未执行：编号 {number} 所在的控件已不在原处，或现在不能按下。请再说一次“显示数字”。") if zh else message


class PressNumberAgent(AimedAgent):
    """Never leaves the number to a model, which cannot see it."""

    @property
    def _number(self) -> PressNumber:
        command = self._step.aim[0]
        assert isinstance(command, PressNumber)
        return command

    async def _run_steps(self, on_event: OnEvent, authorize: Authorizer) -> str:
        if self._mode == "act":
            self._number.board.point_at(self._number.number)
        try:
            return await super()._run_steps(on_event, authorize)
        except WindowNotFound:
            return self._worker.told(number_gone(self._number.number, self._step.cjk))
        finally:
            self._number.board.hide()

    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        if authorize.ask_first is not None:
            authorize.ask_first.by_its_control()
        return await super()._ready(step, authorize)

    def _called(self, zh: bool) -> str:
        return self._number.called(zh)

    def _click(self, step: InstantStep, command: Aimed, control: Control) -> InstantStep:
        return replace(super()._click(step, command, control), always_ask=not control.name)

    async def _match(self) -> tuple[str, Control | None, re.Match[str] | None, list[str]]:
        seen, found, read_from, words = await super()._match()
        return seen, found if source_of(seen) == self._number.source else None, read_from, words

    async def _still_there(self) -> str | None:
        self._number.board.hide()
        return await super()._still_there()


def agent_for(step: InstantStep) -> type[InstantAgent]:
    match step.aim:
        case None:
            return InstantAgent
        case (ShowNumbers(), _):
            return ShowNumbersAgent
        case (PressNumber(), _):
            return PressNumberAgent
    return AimedAgent
