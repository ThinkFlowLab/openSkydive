"""Make, show and delete routines without a model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import commands, routine_file
from .agent_port import AgentPort, Authorize, OnEvent
from .commands.routines import Request
from .commands.scroll import CONTINUOUS
from .instant import Intent
from .kept_file import Unreadable
from .local_agent import CommandPreview, PreviewAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .protocol import Command
from .routine_file import Routine

_CHINESE = {
    "step.routineMake": "保存例程“{name}”",
    "step.routineRun": "运行例程“{name}”",
    "step.routineShow": "显示例程",
    "step.routineDelete": "删除例程“{name}”",
    "done.routineMake": "已保存例程“{name}”，共 {count} 步。",
    "done.routineRun": "已运行例程“{name}”。",
    "done.routineShow": "你有 {count} 个例程。\n{routines}",
    "done.routineNone": "你还没有例程。",
    "done.routineDelete": "已删除例程“{name}”。",
    "failed.routineSteps": "例程的名称后面需要 1 到 {most} 个步骤，例如“新建名为早晨的例程：音量30，下一首”。",
    "failed.routineStep": "“{step}”不能作为例程的步骤。每一步必须是 openSkydive 不用模型就能执行的单个命令。",
    "failed.routineExists": "已经有名为“{name}”的例程，请先删除它。",
    "failed.routineFull": "已经有 {most} 个例程，请先删除一个。",
    "failed.routineUnavailable": "无法读取或保存本机的例程。",
    "failed.routineEnded": "例程“{name}”在第 {number} 步“{step}”结束。{why}",
    "failed.routineEndedEarly": "例程“{name}”在第 {number} 步“{step}”结束。{why} 未执行的步骤：{left}。",
    "failed.routineNeedsModel": "这个命令现在需要模型才能执行。",
    "failed.routineNotHere": "在后台模式、隐私模式、只共享一个应用或每一步都先询问时，不能新建或运行例程。",
}


def worded(chinese: bool, code: str, **values: int | str) -> Message:
    message = Message(code, **values)
    return message.worded(_CHINESE[code].format(**values)) if chinese else message


def presses_once(intent: Intent, platform: str) -> bool:
    """Whether the command is one input to the window in front of this system, and not one that goes on until it is stopped."""
    shortcut = commands.ALL.get(intent.action)
    return shortcut is None or (shortcut not in CONTINUOUS and platform in shortcut.keys)


@dataclass(frozen=True)
class RoutineStep(Command):
    """One command of a routine, matched as if said alone. Its agent goes to ``agents`` and no run begins.
    On ``trial`` only the words are matched: nothing is looked up on this computer."""

    trial: bool = field(kw_only=True)
    agents: list[AgentPort] = field(kw_only=True)


@dataclass(frozen=True)
class Asks:
    """What an agent needs from its session: whether the run goes on as it was, and a question to the person."""

    epoch: Callable[[], int | None]
    confirm: Callable[[Message], Awaitable[bool]]


class RoutineAgent(PreviewAgent):
    def __init__(self, path: Path, request: Request, refused: Message | None, chinese: bool, preview: CommandPreview, asks: Asks) -> None:
        self._path, self._request, self._refused, self._chinese = path, request, refused, chinese
        self._preview, self._asks = preview, asks

    def aloud(self, answer: str, failure: str) -> str:
        """Nothing: what a routine has stays on this computer."""
        return ""

    def title(self) -> Message:
        name = {} if self._request.kind == "show" else {"name": self._request.name}
        return worded(self._chinese, f"step.routine{self._request.kind.capitalize()}", **name)

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if self._refused is not None:
            raise AgentFailed(self._refused)
        title = self.title()
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        try:
            return await self._answer(title, routine_file.load(self._path), on_event)
        except InterruptedError:
            return Message("done.interrupted")
        except (Unreadable, OSError):
            raise AgentFailed(worded(self._chinese, "failed.routineUnavailable")) from None

    async def _answer(self, title: Message, routines: list[Routine], on_event: OnEvent) -> Message:
        match self._request.kind:
            case "make":
                return self._make(routines, on_event)
            case "delete":
                return await self._delete(title, routines, on_event)
            case _:
                return self._show(routines)

    def _show(self, routines: list[Routine]) -> Message:
        if not routines:
            return worded(self._chinese, "done.routineNone")
        lines = "\n".join(f"{routine.name}: {', '.join(routine.steps)}" for routine in routines)
        return worded(self._chinese, "done.routineShow", count=len(routines), routines=lines)

    def _make(self, routines: list[Routine], on_event: OnEvent) -> Message:
        name, steps = self._request.name, list(self._request.steps)
        if routine_file.named(routines, name) is not None:
            raise AgentFailed(worded(self._chinese, "failed.routineExists", name=name))
        if len(routines) >= routine_file.MOST_ROUTINES:
            raise AgentFailed(worded(self._chinese, "failed.routineFull", most=routine_file.MOST_ROUTINES))
        self._save([*routines, Routine(name=name, steps=steps)], self._asks.epoch(), on_event)
        return worded(self._chinese, "done.routineMake", name=name, count=len(steps))

    async def _delete(self, title: Message, routines: list[Routine], on_event: OnEvent) -> Message:
        epoch = self._asks.epoch()
        if not await self._asks.confirm(title):
            return Message("done.skipped", title=title)
        gone = routine_file.named(routines, self._request.name)
        self._save([routine for routine in routines if routine is not gone], epoch, on_event)
        return worded(self._chinese, "done.routineDelete", name=self._request.name)

    def _save(self, routines: list[Routine], epoch: int | None, on_event: OnEvent) -> None:
        def check() -> None:
            if epoch is None or self._asks.epoch() != epoch:
                raise InterruptedError

        routine_file.save(self._path, routines, check)
        on_event("acted", {})
