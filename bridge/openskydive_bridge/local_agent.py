"""Run local answers, volume changes and browser requests through the agent interface."""

import asyncio
import re
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from threading import Event
from typing import ParamSpec, TypeVar

from . import mac_automation as mac, mac_player
from .agent_port import Authorize, OnEvent
from .commands.media import Media, MediaError, Request
from .commands.sound import NEAR, Change, Level, NoSound, Sound, stayed
from .commands.websites import Page
from .computer_appearance import Appearance
from .computer_capture import Capture, save_mac_screen
from .screen_stream import ScreenRecordingPermission, ScreenStreamError, ScreenStreamUnavailable
from .computer_lock import LockScreen
from .driver import plain_failure
from .messages import Message
from .openjiuwen_shapes import AgentFailed

ANSWERS_WITHIN_S = 3.0  # Core Audio has no limit of its own
_Given, _Got = ParamSpec("_Given"), TypeVar("_Got")


async def _in_time(does: Callable[_Given, _Got], *given: _Given.args) -> _Got:
    return await asyncio.wait_for(asyncio.to_thread(does, *given), ANSWERS_WITHIN_S)


class LocalAgent:
    def __init__(self, answer: Callable[[], Awaitable[Message]]) -> None:
        self._answer = answer

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        return await self._answer()

    def aloud(self, answer: str, failure: str) -> str:
        return failure

    async def close(self) -> None:
        return


class SoundAgent(LocalAgent):
    """Read the output again after a pause because the user may have changed it."""

    def __init__(self, change: Change, heard: re.Match[str], sound: Sound, epoch: Callable[[], int],
                 admit: Callable[[], Awaitable[None]], *, mode: str, chinese: bool) -> None:
        self._change, self._heard, self._sound = change, heard, sound
        self._mode, self._chinese, self._epoch = mode, chinese, epoch
        self._admit = admit
        self._heard_anyway = ""  # the answer that cloud voice does not say

    def aloud(self, answer: str, failure: str) -> str:
        return failure or ("" if answer == self._heard_anyway else answer)

    def _said(self, code: str, chinese: str) -> Message:
        """The sentence with this code about the change, or its words for a request in Chinese."""
        title, keys = self._change.title.spoken(self._chinese), self._change.key.spoken(self._chinese)
        said = Message(code, title=title, keys=keys) if code == "done.guide" else Message(code, title=title)
        return said.worded(chinese.format(title=title, keys=keys)) if self._chinese else said

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        await self._admit()
        match self._mode:
            case "dry":
                return self._said("done.dryRun", "预览完成：{title}（未执行）。")
            case "guide":
                return self._said("done.guide", "按 {keys} 可{title}。")
        try:
            return await self._changed(on_event, authorize)
        except TimeoutError as error:  # the call goes on in its thread
            raise AgentFailed(self._said("failed.instantUnsure", "此命令可能已执行，也可能没有：{title}。")) from error
        except Exception as error:
            raise plain_failure(error, self._said("failed.instantFailed", "openSkydive 未能完成此命令：{title}。")) from error

    async def _changed(self, on_event: OnEvent, authorize: Authorize) -> str:
        title = str(self._change.title.message)
        for _ in range(2):
            epoch = self._epoch()
            before = await _in_time(self._sound.level)
            if (note := await authorize(title, "")) is not None:
                return note
            if epoch == self._epoch():
                break
        else:
            raise NoSound("output interrupted twice")
        if (wanted := self._change.wants(self._heard, before)) is None:
            raise NoSound("no such level")
        on_event("acted", {})
        if (note := await self._set_level(before, wanted, epoch, authorize)) is not None:
            return note
        if wanted.muted != before.muted:
            await _in_time(self._sound.set_muted, wanted.muted)
        now = await _in_time(self._sound.level)
        if stayed(before, wanted, now):
            raise NoSound(f"the sound is {now}, not {wanted}")
        done = self._change.done(now).spoken(self._chinese)
        self._heard_anyway = done
        return done

    async def _set_level(self, before: Level, wanted: Level, epoch: int, authorize: Authorize) -> str | None:
        if wanted.percent == before.percent:
            return None
        await _in_time(self._sound.set_percent, wanted.percent, before.percent)
        if wanted.muted == before.muted:
            return None
        actual = await _in_time(self._sound.level)
        if (note := await authorize(str(self._change.title.message), "")) is not None:
            return note
        if epoch != self._epoch() or abs(actual.percent - wanted.percent) > NEAR:
            raise NoSound("output changed before unmuting")
        return None


@dataclass(frozen=True)
class CommandPreview:
    mode: str
    admit: Callable[[], Awaitable[None]]

    async def before(self, title: Message, chinese: bool) -> Message | None:
        await self.admit()
        match self.mode:
            case "guide":
                return title
            case "dry":
                dry = Message("done.dryRun", title=title)
                return dry.worded(f"预览完成：{title}（未执行）。") if chinese else dry
            case "act":
                return None
            case _:
                return Message("done.interrupted")


class BrowserAgent(LocalAgent):
    def __init__(self, page: Page, opener: Callable[[str], bool], allowed: Callable[[], bool], preview: CommandPreview) -> None:
        self._page, self._open, self._allowed, self._preview = page, opener, allowed, preview

    def aloud(self, answer: str, failure: str) -> str:
        return failure or ("" if answer == self._page.result else answer)

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        page = self._page
        if (preview := await self._preview.before(page.title, page.chinese)) is not None:
            return preview
        if (note := await authorize(str(page.title), "")) is not None:
            return note
        if not self._allowed():
            return Message("done.interrupted")
        on_event("acted", {})
        try:
            if await _in_time(self._open, page.address):
                return page.result
        except TimeoutError as error:
            raise AgentFailed(Message("failed.instantUnsure", title=page.title)) from error
        except OSError as error:
            raise AgentFailed(Message("failed.instantFailed", title=page.title)) from error
        raise AgentFailed(Message("failed.instantFailed", title=page.title))


class AskingAgent(BrowserAgent):
    """Asks before the change, whatever the person has allowed before."""

    def __init__(self, question: Message, confirm: Callable[[Message], Awaitable[bool]], page: Page, opener: Callable[[str], bool],
                 allowed: Callable[[], bool], preview: CommandPreview) -> None:
        super().__init__(page, opener, allowed, preview)
        self._question, self._confirm = question, confirm

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        async def asked(title: str, code: str) -> str | None:
            if (note := await authorize(title, code)) is not None:
                return note
            return None if await self._confirm(self._question) else Message("done.skipped", title=self._page.title)

        return await super().run(query, conversation_id, on_event, asked)


class PreviewAgent(LocalAgent):
    _preview: CommandPreview

    def aloud(self, answer: str, failure: str) -> str:
        return failure or (answer if self._preview.mode in ("guide", "dry") else "")


class MediaAgent(PreviewAgent):
    def __init__(self, request: Request, player: Media, epoch: Callable[[], int | None], preview: CommandPreview) -> None:
        self._request, self._player, self._epoch, self._preview = request, player, epoch, preview

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        request = self._request
        if (preview := await self._preview.before(request.title, request.chinese)) is not None:
            return preview
        if (note := await authorize(str(request.title), "")) is not None:
            return note
        epoch = self._epoch()
        if epoch is None:
            return Message("done.interrupted")
        on_event("acted", {})
        return await self._send(epoch)

    async def _send(self, epoch: int) -> str:
        try:
            confirmed = await asyncio.to_thread(self._player.ask, self._request.wish, lambda: self._epoch() == epoch)
        except MediaError as error:
            raise AgentFailed(Message("failed.instantUnsure", title=self._request.title)) from error
        if not confirmed:
            raise AgentFailed(Message("failed.instantFailed", title=self._request.title))
        return self._request.result


@dataclass(frozen=True)
class LocalAccess:
    epoch: Callable[[], int | None]
    hand_over: Callable[[str, OnEvent, Authorize], Awaitable[str]]
    steer: Callable[[str], bool] | None
    hold_changed: Callable[[str, str], None] | None


class PermissionAgent(PreviewAgent):
    def __init__(self, access: LocalAccess, preview: CommandPreview) -> None:
        self._preview, self._epoch, self._hand_over = preview, access.epoch, access.hand_over
        self._steer, self._tell_hold = access.steer, access.hold_changed
        self._initial: int | None = None
        self._handed_over = False

    def bind(self, epoch: int) -> None:
        self._initial = epoch

    def steer(self, text: str) -> bool:
        return self._handed_over and self._steer is not None and self._steer(text)

    def hold_changed(self, event: str, by: str) -> None:
        if self._handed_over and self._tell_hold is not None:
            self._tell_hold(event, by)

    def aloud(self, answer: str, failure: str) -> str:
        return answer if self._handed_over else super().aloud(answer, failure)

    async def _denied(self, epoch: int, conversation_id: str, on_event: OnEvent, authorize: Authorize, note: Message) -> str:
        if self._epoch() != epoch:
            return Message("done.interrupted")
        self._handed_over = True
        summary = await self._hand_over(conversation_id, on_event, authorize)
        return Message("done.and", summary=summary, note=note)


@dataclass(frozen=True)
class MusicDialog:
    confirm: Callable[[Message], Awaitable[bool]]
    after: Callable[[int], Awaitable[int]]


class MacMusicAgent(PermissionAgent):
    def __init__(self, request: Request, access: LocalAccess, preview: CommandPreview, dialog: MusicDialog) -> None:
        super().__init__(access, preview)
        self._request, self._dialog = request, dialog

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._request.title
        if (preview := await self._preview.before(title, self._request.chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._initial
        if epoch is None or self._epoch() != epoch:
            return Message("done.interrupted")
        try:
            player = await _in_time(mac_player.running)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            player = None
        if player is None:
            return await self._denied(epoch, conversation_id, on_event, authorize, Message("done.noMacPlayer"))
        return await self._play(player, epoch, conversation_id, on_event, authorize)

    async def _access(self, player: mac_player.Player, epoch: int) -> tuple[mac.Consent | None, int]:
        try:
            status = await _in_time(mac.permission, player.bundle, False)
            if status is not mac.Consent.PROMPT:
                return status, epoch
            question = Message("step.macMusic", app=player.name, title=self._request.title)
            if self._epoch() != epoch or not await self._dialog.confirm(question):
                return None, epoch
            status = await asyncio.to_thread(self._prompt, player, epoch)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return mac.Consent.UNAVAILABLE, epoch
        return status, await self._dialog.after(epoch)

    async def _play(self, player: mac_player.Player, epoch: int, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        status, epoch = await self._access(player, epoch)
        if status is None or self._epoch() != epoch:
            return Message("done.interrupted")
        try:
            if status is not mac.Consent.GRANTED:
                raise mac.AccessDenied
            on_event("acted", {})
            return await self._apply(player, epoch)
        except mac.AccessDenied:
            return await self._denied(epoch, conversation_id, on_event, authorize, Message("done.noMusicAccess", app=player.name))

    def _prompt(self, player: mac_player.Player, epoch: int) -> mac.Consent | None:
        if self._epoch() != epoch or mac_player.running() != player or self._epoch() != epoch:
            return None
        return mac.permission(player.bundle, True)

    async def _apply(self, player: mac_player.Player, epoch: int) -> Message:
        expired = Event()
        try:
            if await _in_time(mac_player.apply, player, self._request.wish, lambda: self._epoch() == epoch and not expired.is_set()):
                return self._request.result
        except (OSError, subprocess.SubprocessError, UnicodeError) as error:
            raise AgentFailed(Message("failed.instantUnsure", title=self._request.title)) from error
        finally:
            expired.set()
        raise AgentFailed(Message("failed.instantFailed", title=self._request.title))


class ThemeAgent(PermissionAgent):
    def __init__(self, dark: bool, chinese: bool, change: Appearance, access: LocalAccess, preview: CommandPreview,
                 confirm: Callable[[Message], Awaitable[bool]], after_dialog: Callable[[int], Awaitable[int]]) -> None:
        super().__init__(access, preview)
        self._confirm, self._after_dialog = confirm, after_dialog
        self._dark, self._chinese, self._change = dark, chinese, change

    def _label(self, kind: str, on: str, off: str) -> Message:
        action = "darkOn" if self._dark else "darkOff"
        message = Message(f"{kind}.{action}")
        return message.worded(on if self._dark else off) if self._chinese else message

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._label("step", "打开深色模式", "关闭深色模式")
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._initial
        if epoch is None or self._epoch() != epoch:
            return Message("done.interrupted")
        return await self._with_permission(title, epoch, conversation_id, on_event, authorize)

    async def _with_permission(self, title: Message, epoch: int, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        consent, epoch = await self._permission(title, epoch)
        if self._epoch() != epoch or consent is None:
            return Message("done.interrupted")
        try:
            if consent is not mac.Consent.GRANTED:
                raise mac.AccessDenied
            return await self._apply(title, on_event, epoch)
        except mac.AccessDenied:
            return await self._denied(epoch, conversation_id, on_event, authorize, Message("done.noThemeAccess"))

    async def _apply(self, title: Message, on_event: OnEvent, epoch: int) -> Message:
        on_event("acted", {})
        expired = Event()
        try:
            if await _in_time(self._change, self._dark, lambda: self._epoch() == epoch and not expired.is_set()):
                return self._label("done", "深色模式已打开。", "深色模式已关闭。")
        except (OSError, subprocess.SubprocessError) as error:
            raise AgentFailed(Message("failed.instantUnsure", title=title)) from error
        finally:
            expired.set()
        raise AgentFailed(Message("failed.instantFailed", title=title))

    def _prompt(self, epoch: int) -> mac.Consent | None:
        if self._epoch() != epoch:
            return None
        return mac.permission(mac.SYSTEM_EVENTS, True)

    async def _permission(self, title: Message, epoch: int) -> tuple[mac.Consent | None, int]:
        if self._change is not mac.change_theme:
            return mac.Consent.GRANTED, epoch
        try:
            expired = Event()
            try:
                status = await _in_time(mac.theme_permission, lambda: self._epoch() == epoch and not expired.is_set())
            finally:
                expired.set()
            if status is not mac.Consent.PROMPT:
                return status, epoch
            if self._epoch() != epoch or not await self._confirm(Message("step.macTheme", title=title)):
                return None, epoch
            if self._epoch() != epoch:
                return None, epoch
            status = await asyncio.to_thread(self._prompt, epoch)
        except (OSError, subprocess.SubprocessError):
            return mac.Consent.UNAVAILABLE, epoch
        return status, await self._after_dialog(epoch)


class CaptureAgent(PermissionAgent):
    def __init__(self, save: Capture, access: LocalAccess, preview: CommandPreview, chinese: bool) -> None:
        super().__init__(access, preview)
        self._save, self._chinese = save, chinese

    def _title(self) -> Message:
        main = self._save is save_mac_screen
        title = Message("step.macScreenshot" if main else "step.screenshot")
        if self._chinese:
            return title.worded("截取主屏幕" if main else "截取所有屏幕")
        return title

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._title()
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._initial
        if epoch is None or self._epoch() != epoch:
            return Message("done.interrupted")
        try:
            return await self._save_picture(title, on_event, epoch)
        except (ScreenRecordingPermission, ScreenStreamUnavailable):
            return await self._denied(epoch, conversation_id, on_event, authorize, Message("done.noCaptureAccess"))

    async def _save_picture(self, title: Message, on_event: OnEvent, epoch: int) -> str:
        on_event("acted", {})
        expired = Event()
        try:
            saved = await _in_time(self._save, lambda: self._epoch() == epoch and not expired.is_set())
        except TimeoutError as error:
            raise AgentFailed(Message("failed.instantUnsure", title=title)) from error
        except (ScreenRecordingPermission, ScreenStreamUnavailable):
            raise
        except (OSError, subprocess.SubprocessError, ScreenStreamError) as error:
            raise AgentFailed(Message("failed.instantFailed", title=title)) from error
        finally:
            expired.set()
        result = Message("done.screenshot", file=saved.name, folder=saved.parent.name)
        return result.worded(f"已将 {saved.name} 保存到 {saved.parent.name}。") if self._chinese else result


class LockAgent(PreviewAgent):
    def __init__(self, lock: LockScreen, epoch: Callable[[], int | None], preview: CommandPreview, chinese: bool) -> None:
        self._lock, self._epoch, self._preview, self._chinese = lock, epoch, preview, chinese

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = Message("step.lock")
        if self._chinese:
            title = title.worded("锁定屏幕")
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._epoch()
        if epoch is None:
            return Message("done.interrupted")
        on_event("acted", {})
        await self._confirmed(epoch, title)
        result = Message("done.lock")
        return result.worded("屏幕已锁定。") if self._chinese else result

    async def _confirmed(self, epoch: int, title: Message) -> None:
        expired = Event()
        unsure = Message("failed.instantUnsure", title=title)
        try:
            if not await _in_time(self._lock, lambda: self._epoch() == epoch and not expired.is_set()):
                raise AgentFailed(unsure)
        except (OSError, subprocess.SubprocessError) as error:
            raise AgentFailed(unsure) from error
        finally:
            expired.set()
