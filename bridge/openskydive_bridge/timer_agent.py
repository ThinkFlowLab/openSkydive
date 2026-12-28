"""Schedule local reminders without including their contents in task messages."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from threading import Event

from . import timer_file
from .agent_port import Authorize, OnEvent
from .commands.timers import Request
from .local_agent import CommandPreview, PreviewAgent, _in_time
from .messages import Message
from .openjiuwen_shapes import AgentFailed

_CHINESE = {
    "step.scheduleTimer": "设置 {seconds} 秒的计时器",
    "step.scheduleReminder": "设置 {seconds} 秒后的提醒",
    "step.scheduleAlarm": "设置 {clock} 的闹钟",
    "step.scheduleList": "查看计时器、闹钟和提醒",
    "step.scheduleRemaining": "查看计时器还剩多久",
    "step.scheduleStop": "停止计时器",
    "step.scheduleSnoozeTimer": "计时器九分钟后再次响铃",
    "step.scheduleSnooze": "九分钟后再次响铃",
    "done.scheduleTimer": "已设置计时器。",
    "done.scheduleReminder": "已设置提醒。",
    "done.scheduleAlarm": "已设置闹钟。",
    "done.scheduleDetails": "共 {count} 项。\n计时器 {timers}。\n闹钟 {alarms}。\n提醒 {reminders}。",
    "done.scheduleList": "共有 {count} 项计时、闹钟或提醒。",
    "done.scheduleRemaining": "还剩 {seconds} 秒。",
    "done.scheduleStop": "计时器已停止。",
    "done.scheduleSnoozeTimer": "计时器将在九分钟后再次响起。",
    "done.scheduleSnooze": "闹钟将在九分钟后再次响起。",
    "failed.scheduleMissing": "没有匹配的计时器或闹钟。",
    "failed.scheduleAmbiguous": "有多个匹配的计时器或闹钟。",
    "failed.scheduleFull": "已经有 20 个计时、闹钟或提醒。",
    "failed.scheduleNotRinging": "按当前时间，没有到期的计时器或闹钟。如果屏幕上已有提醒，请选择稍后再响。",
    "failed.scheduleUnavailable": "无法访问本机的计时安排。",
    "failed.scheduleInvalid": "请用一个不超过七天的时长设置提醒。",
}


class TimerAgent(PreviewAgent):
    def __init__(self, path: Path | None, request: Request | None, chinese: bool, preview: CommandPreview, epoch: Callable[[], int | None],
                 confirm: Callable[[Message], Awaitable[bool]]) -> None:
        self._path, self._request, self._chinese = path, request, chinese
        self._preview, self._epoch, self._confirm = preview, epoch, confirm

    def _label(self, group: str, kind: str, **values: int | str) -> Message:
        code = group + ".schedule" + "".join(word.capitalize() for word in kind.split("_"))
        label = Message(code, **values)
        return label.worded(_CHINESE[code].format(**values)) if self._chinese else label

    def title(self) -> Message:
        request = self._request
        if request is None:
            return self._label("failed", "invalid")
        if request.at is not None:
            return self._label("step", request.kind, clock=request.at.strftime("%H:%M"))
        if request.seconds is not None:
            return self._label("step", request.kind, seconds=request.seconds)
        return self._label("step", request.kind)

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self.title()
        if self._path is None:
            raise AgentFailed(self._label("failed", "unavailable"))
        if self._request is None:
            raise AgentFailed(title)
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._epoch()
        if epoch is None:
            return Message("done.interrupted")
        if self._request.kind not in ("list", "remaining"):
            if not await self._confirm(title) or self._epoch() != epoch:
                return Message("done.interrupted")
            on_event("acted", {})
        result = await self._execute(self._path, self._request, epoch)
        return self._result(result, self._request.kind)

    def _result(self, result: timer_file.Result, kind: str) -> Message:
        if result.status != "ok":
            raise AgentFailed(self._label("failed", result.status))
        if result.seconds is not None:
            return self._label("done", "remaining", seconds=result.seconds)
        if result.deadlines:
            def group(name: str) -> str:
                return ", ".join(row.local for row in result.deadlines if row.kind == name) or "0"

            return self._label("done", "details", count=result.count, timers=group("timer"), alarms=group("alarm"), reminders=group("reminder"))
        if kind == "list":
            return self._label("done", "list", count=result.count)
        return self._label("done", kind)

    async def _execute(self, path: Path, request: Request, epoch: int) -> timer_file.Result:
        expired = Event()
        try:
            return await _in_time(timer_file.execute, path, request, datetime.now(),
                                  lambda: not expired.is_set() and self._epoch() == epoch)
        except (timer_file.Unreadable, OSError):
            raise AgentFailed(self._label("failed", "unavailable")) from None
        finally:
            expired.set()
