"""Close the window of the app that the user names, the one used last when it has several. Normal mode does not ask; where the
gate would ask, as in Safe mode, the request goes to the task's model and its step is asked about as ever."""

import re
from collections.abc import Awaitable, Callable

from . import close_app
from .agent_port import Authorize, OnEvent
from .local_agent import CommandPreview, LocalAccess, PermissionAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed

DriverCall = Callable[[str, str, float, Callable[[], bool]], Awaitable[dict | None]]


def requested(words: str) -> str | None:
    match = re.fullmatch(r"(?:close |关闭 *)([\w][\w .+&'()-]*)", words.strip(), re.I)
    if not match or not close_app.asked(words):
        return None
    name = match[1]
    if re.search(r"\b(?:and|then|if|unless|after|before)\b|然后|接着|并且|如果", name, re.I):
        return None
    return name


class TypedClose(PermissionAgent):
    def __init__(self, name: str, chinese: bool, access: LocalAccess, preview: CommandPreview, call: DriverCall,
                 gate: Callable[[close_app.Found], bool]) -> None:
        super().__init__(access, preview)
        self._name, self._chinese = name, chinese
        self._call, self._gate = call, gate

    def _active(self) -> bool:
        return self._initial is not None and self._epoch() == self._initial

    async def _target(self) -> close_app.Found | None:
        code = close_app.find_code((close_app.plain(self._name),))
        result = await self._call(close_app.FIND_TITLE, code, close_app.FIND_TIMEOUT_S, self._active)
        if result is None:
            return None
        found = close_app.found_in(result)
        if found.what != close_app.ONE or found.app.casefold() != self._name.casefold():
            return None
        return found if self._gate(found) else None

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = Message("step.closeAppWindow", app=self._name)
        if self._chinese:
            title = title.worded(f"关闭“{self._name}”的窗口")
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        try:
            return await self._close(title, conversation_id, on_event, authorize)
        finally:
            self._initial = None

    async def _close(self, title: Message, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        target = await self._target()
        if not self._active():
            return Message("done.interrupted")
        if target is None:
            self._handed_over = True
            return await self._hand_over(conversation_id, on_event, authorize)
        if (note := await authorize(str(title), "")) is not None:
            return note
        if not self._active():
            return Message("done.skipped", title=title)
        if not self._active() or await self._target() != target:
            return Message("done.interrupted")
        return await self._send(target, title, on_event)

    async def _send(self, target: close_app.Found, title: Message, on_event: OnEvent) -> str:
        def allowed() -> bool:
            if not self._active() or not self._gate(target):
                return False
            on_event("acted", {})
            return True

        result = await self._call(close_app.CLOSE_TITLE, close_app.close_code(target), close_app.CLOSE_TIMEOUT_S, allowed)
        if result is None or close_app.came_of(result) != close_app.CLOSED:
            raise AgentFailed(Message("voiceSaid.windowStillOpen", name=target.app))
        message = close_app.closed_message(target)
        if not self._chinese:
            return message
        return message.worded(f"已关闭最近用的{target.name}窗口，还剩 {target.left} 个窗口" if target.left and not target.folder
                              else f"已关闭{target.app}")
