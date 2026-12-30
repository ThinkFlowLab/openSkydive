"""The person's voice in MiniCPM's session (``LiveBackend``), which the brain uses too: the server takes one at a time.

MiniCPM hears the sentence. This computer's recognizer writes it down, and those words are what a task is given. The
model is asked what the sentence was only once it is over. An action it calls in answer never runs: it is asked once more,
and a second one makes the sentence unclear.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping

from .brain_port import Reply
from .chat_wire import BROKE_OFF, ConnectionClosedByModel
from .live_asr_chat import CONTEXT_HEAD, _default_asr, _on_asr_thread
from .live_brain import BRAIN_PROMPT, BRAIN_TOOLS
from .live_port import INTENT, INTENT_TOOL, ONE_HEARING, REPLACED, LiveEvent, OnEvent
from .live_qwen import TaskRules, kinds_of
from .local_words import Spotter
from .messages import sentence_of
from .minicpm_session import NOBODY_SPOKE, OPEN_S, STILL_SPEAKING, MiniCpmSession

__all__ = ["NOBODY_SPOKE", "STILL_SPEAKING", "SharedMiniCpm"]

log = logging.getLogger(__name__)
Rules = tuple[str, tuple[dict, ...]]

JUDGE_S = 20.0
FORGET_LOOK_S = 0.3
MARK = "[THE PERSON SPOKE]"
VOICE = f"""

THE PERSON'S VOICE
You also hear the person. While they speak, call no tool. After they finish, a text that starts with {MARK} gives you \
their words. Answer it with one call of {INTENT}, never with an action. When they talk to somebody else, or say not to do \
something, its kind is chat. Every other text is about the desktop task: answer that with the other tools, never with {INTENT}."""
FINISHED = MARK + ' "{words}". {task} Call ' + INTENT + ' now, once, and no other tool. Copy evidence from these words exactly. Kinds that apply: {kinds}.'
TASK = {"idle": "No desktop task runs.", "running": "A desktop task runs.", "paused": "The person paused the desktop task."}
ASK_AGAIN = MARK + ' "{words}". Nothing was done for these words yet. Call ' + INTENT + ' now with their kind, and no other tool.'
NOT_RUN = f"Not run. Call {INTENT} first."
STATUS = "[Status note, not a request] "


class SharedMiniCpm:
    """The session that the two sides share. Once a task is over, the voice gets a new one: the next request must not be
    answered from memory of the last. A session with a task under way is never replaced for the voice's sake."""

    voice_provider = "asr-chat"  # the app's name for the voice that stays on this computer

    def __init__(self, env: Mapping[str, str], asr_factory: Callable[[], Spotter] = _default_asr) -> None:
        self.wire = MiniCpmSession(env)
        self.asr_factory = asr_factory
        self._ear: MiniCpmVoice | None = None
        self.spoken: tuple[dict, ...] = ()  # the voice's tools, kept once it was on: a task's session can then take it back
        self._hands: MiniCpmBrain | None = None  # the brain whose task has the session
        self._acting: Rules = (BRAIN_PROMPT, BRAIN_TOOLS)
        self._opened: Rules | None = None  # the open session's, until a task uses it: it is then nobody else's
        self._opening = asyncio.Lock()
        self._forgetting: asyncio.Task[None] | None = None

    def voice(self) -> MiniCpmVoice:
        return MiniCpmVoice(self)

    def brain(self) -> MiniCpmBrain:
        return MiniCpmBrain(self)

    async def _fresh(self) -> None:
        """Opens the session, unless the one that is open has these rules and no task behind it."""
        async with self._opening:
            prompt, tools = self._acting
            rules = (prompt + VOICE, (*tools, *self.spoken)) if self.spoken else self._acting
            if self._opened == rules and self.wire.alive:
                return
            self._opened = None
            await self.wire.open(*rules)
            self._opened = rules

    async def ready(self) -> None:
        """Before a sentence is judged. With a task under way, a lost session is the task's to open again."""
        if self._hands is None:
            await self._fresh()
        async with self._opening:
            if not self.wire.alive:
                raise ConnectionClosedByModel(BROKE_OFF)

    async def join_voice(self, voice: MiniCpmVoice) -> None:
        if voice.idle():
            self._hands = None
        await self.ready()
        self._ear = voice
        if self._forgetting is None or self._forgetting.done():
            self._forgetting = asyncio.create_task(self._forget())

    async def leave_voice(self, voice: MiniCpmVoice) -> None:
        if self._ear not in (None, voice):  # one that closes late, after the next has joined
            return
        self.wire.hush()
        self._ear = None
        forgetting, self._forgetting = self._forgetting, None
        if forgetting is not None:  # it may be opening a session that nobody needs now
            forgetting.cancel()
            await asyncio.wait({forgetting})
        if voice.idle():
            self._hands = None
            async with self._opening:
                await self.wire.close()

    async def join_brain(self, brain: MiniCpmBrain, rules: Rules) -> None:
        self._hands, self._acting = brain, rules
        try:
            await self._fresh()
        except BaseException:  # stopped or failed: the next sentence opens one
            if self._hands is brain:
                self._hands = None
            raise

    def works(self, brain: MiniCpmBrain) -> None:
        """The brain is about to use its session, when it still has one."""
        if self._hands is not brain:
            raise ConnectionClosedByModel(BROKE_OFF)
        self._opened = None

    async def leave_brain(self, brain: MiniCpmBrain) -> None:
        """Its task may go on in a session of its next brain's, so the voice's is made only once the task is over."""
        if self._hands is brain and self._ear is None:
            await self.wire.close()

    async def _forget(self) -> None:
        """Gives the voice a new session after each task: the agent does not say when one is over."""
        while (ear := self._ear) is not None:
            await asyncio.sleep(FORGET_LOOK_S)
            if not all((self._hands, self._opened is None, not self._opening.locked(), not ear.busy, ear.idle())):
                continue
            self._hands = None
            try:
                await self._fresh()
            except (OSError, RuntimeError) as error:  # the next sentence tries again, and says why it failed
                log.warning("No new MiniCPM session: %s", type(error).__name__)


class MiniCpmBrain:
    """The brain side (``BrainWire``). Once its session went to somebody else, it hears that at its next question, and
    ``LiveBrain`` opens another from its record."""

    model = MiniCpmSession.model
    reopen_at = MiniCpmSession.reopen_at
    pictures_at = MiniCpmSession.pictures_at

    def __init__(self, shared: SharedMiniCpm) -> None:
        self._shared, self._wire = shared, shared.wire

    async def open(self, instructions: str, tools: tuple[dict, ...]) -> None:
        await self._shared.join_brain(self, (instructions, tuple(tools)))

    async def text(self, text: str) -> None:
        self._shared.works(self)
        await self._wire.text(text)

    async def output(self, call_id: str, text: str) -> None:
        self._shared.works(self)
        await self._wire.output(call_id, text)

    async def picture(self, b64: str) -> None:
        self._shared.works(self)
        await self._wire.picture(b64)

    async def reply(self, timeout: float) -> Reply:
        self._shared.works(self)
        return await self._wire.reply(timeout)

    async def close(self) -> None:
        await self._shared.leave_brain(self)


class MiniCpmVoice(TaskRules):
    """The voice side."""

    name, transcribes_committed_audio_only = "minicpm", True
    reply_wait_s = 2 * JUDGE_S + 25  # both questions, and a session that is still being opened

    def __init__(self, shared: SharedMiniCpm) -> None:
        self.tools: tuple[dict, ...] = (INTENT_TOOL,)
        self._shared, self._wire = shared, shared.wire
        self._sentences: asyncio.Queue[asyncio.Task[str | None]] = asyncio.Queue()
        self._writing: asyncio.Task[str | None] | None = None  # the latest of the recognizer's work: it waits for all before it
        self._answering: asyncio.Task[None] | None = None
        self._judging = asyncio.Lock()

    async def open(self, instructions: str, tools: tuple[dict, ...], on_event: OnEvent) -> None:
        self.tools, self._emit = tuple(tools), on_event
        self._shared.spoken = self.tools  # first: a task that opens the session meanwhile offers them too
        self._asr = await _on_asr_thread(self._shared.asr_factory)
        async with asyncio.timeout(OPEN_S):
            await self._shared.join_voice(self)
        self._answering = asyncio.create_task(self._answer_all())

    async def close(self) -> None:
        answering, self._answering = self._answering, None
        # A lost connection closes this from the task itself, which sees it once this returns.
        for task in {answering, self._writing} - {None, asyncio.current_task()}:
            task.cancel()
            await asyncio.wait({task})
        await self._shared.leave_voice(self)

    async def context(self, summary: str) -> None:
        if summary:
            await self._wire.text(f"{CONTEXT_HEAD}\n{summary}")

    async def note(self, text: str) -> None:
        await self._wire.text(STATUS + text)

    def accepts_frame(self) -> bool:
        return False

    async def frame(self, jpeg: bytes) -> None:
        """The session has the picture of the task's own window."""

    async def tool_result(self, call_id: str, name: str, result: str) -> None:
        if call_id:  # none: this computer's own "unclear"
            await self._wire.output(call_id, result)

    # --- a sentence ---
    async def speech_start(self) -> None:
        self._wire.speech_start()
        self._write_down(self._asr.begin)

    async def audio(self, pcm16_16k: bytes) -> None:
        self._wire.hear(pcm16_16k)
        self._write_down(self._asr.accept, pcm16_16k)

    async def speech_end(self) -> None:
        self._wire.speech_end()
        self._sentences.put_nowait(self._write_down(self._asr.finish))

    def _write_down(self, work: Callable[..., str | None], *given: bytes) -> asyncio.Task[str | None]:
        """The recognizer's work, in order, for nobody to wait for: LiveVoice drops a sentence when it is kept waiting for a second."""
        self._writing = asyncio.create_task(self._written(self._writing, work, *given))
        return self._writing

    @staticmethod
    async def _written(before: asyncio.Task[str | None] | None, work: Callable[..., str | None], *given: bytes) -> str | None:
        if before is not None:
            await before
        return await _on_asr_thread(work, *given)

    async def _answer_all(self) -> None:
        while self._answering is not None:
            written = await self._sentences.get()
            try:
                async with self._judging:
                    for event in await self._answer(await written or ""):
                        await self._emit(event)
            except Exception as error:  # noqa: BLE001 - only its kind and the bridge's own sentence are told
                log.warning("MiniCPM did not judge a sentence: %s", type(error).__name__)
                self._wire.hush()
                await self._emit(LiveEvent("closed", text=sentence_of(error) or BROKE_OFF, reason=type(error).__name__))

    async def _answer(self, words: str) -> list[LiveEvent]:
        await self._shared.ready()
        if not words:
            await self._wire.judge("", JUDGE_S)
            return [LiveEvent("progress", text="no_speech"), LiveEvent("usage"), LiveEvent("turn_done")]
        await self._emit(LiveEvent("heard", text=words, reason=ONE_HEARING))
        calls = await self._judged(words)
        end = LiveEvent("turn_done", reason=REPLACED if calls is None else "")
        return [*(LiveEvent("call", call_id=c["id"], name=INTENT, args=c["args"]) for c in calls or ()), LiveEvent("usage"), end]

    async def _judged(self, words: str) -> list[dict] | None:
        """The model's calls of the voice's tool; None when the person speaks again. It may answer with an action, or not at
        all, and is then asked once more."""
        for told in (self._finished(words), ASK_AGAIN.format(words=words)):
            reply = await self._wire.judge(told, JUDGE_S)
            if reply is None:
                return None
            said = [c for c in reply.calls if c["name"] == INTENT]
            for call in reply.calls:
                if call not in said:
                    await self._wire.output(call["id"], NOT_RUN)
            if said:
                return said
        return [] if not reply.calls else [{"id": "", "args": {"kind": "unclear", "evidence": words, "complete": True, "grave": True}}]

    @property
    def busy(self) -> bool:
        """Whether a sentence is spoken or judged."""
        return self._wire.speaking or self._judging.locked()

    def idle(self) -> bool:
        """Whether no task runs."""
        return self._now().startswith("idle")

    def _now(self) -> str:
        return self._state() or "idle"

    def _finished(self, words: str) -> str:
        state, *more = self._now().split("+")
        number = "number" in more
        kinds = kinds_of(not self.idle(), number or "confirm" in more, number)
        return FINISHED.format(words=words, task=TASK[state], kinds=", ".join(kinds))
