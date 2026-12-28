"""Moves the video of the browser window in front, or gives the request to the model while nothing was sent."""

import asyncio
from collections.abc import Callable
from threading import Event

from .agent_port import Authorize, OnEvent
from .commands.media import MediaError
from .commands.video import Seek, clock
from .computer_video import Player
from .instant import Target, is_browser, target_matches
from .local_agent import ANSWERS_WITHIN_S, CommandPreview, LocalAccess, PermissionAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .scope import Scope

WINDOW_WITHIN_S = 0.3


class VideoAgent(PermissionAgent):
    def __init__(self, wish: Seek, player: Player, window: Callable[[], Target | None], scope: Scope, access: LocalAccess, preview: CommandPreview) -> None:
        super().__init__(access, preview)
        self._wish, self._player, self._window, self._scope = wish, player, window, scope
        self._changed: Message | None = None

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._wish.title
        if (preview := await self._preview.before(title, self._wish.chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._initial
        if epoch is None or self._epoch() != epoch:
            return Message("done.interrupted")
        place = await self._moved(epoch, on_event)
        if place is None:
            return await self._not_sent(epoch, conversation_id, on_event, authorize)
        done = Message("done.videoAt", time=clock(place))
        return done.worded(f"视频现在在 {clock(place)}。") if self._wish.chinese else done

    async def _not_sent(self, epoch: int, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if self._epoch() != epoch:
            return Message("done.interrupted")
        if self._changed is not None:
            return self._changed
        self._handed_over = True
        return await self._hand_over(conversation_id, on_event, authorize)

    async def _moved(self, epoch: int, on_event: OnEvent) -> float | None:
        """Where the video is now; None when nothing was sent."""
        target = await self._in_front()
        if target is None or not is_browser(target.app):
            return None
        loop, sent = asyncio.get_running_loop(), Event()

        def allowed() -> bool:
            current = asyncio.run_coroutine_threadsafe(self._in_front(), loop).result(ANSWERS_WITHIN_S)
            self._changed = target_matches(target, current, self._scope)
            if self._changed is not None or self._epoch() != epoch:
                return False
            sent.set()
            loop.call_soon_threadsafe(on_event, "acted", {})
            return True

        try:
            return await asyncio.to_thread(self._player.seek, target, self._wish, allowed)
        except MediaError as error:
            if sent.is_set():
                raise AgentFailed(Message("failed.instantUnsure", title=self._wish.title)) from error
            return None

    async def _in_front(self) -> Target | None:
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._window), WINDOW_WITHIN_S)
        except OSError:  # a TimeoutError is one
            return None
