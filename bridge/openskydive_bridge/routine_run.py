"""Run the steps of a routine in order, without a model, until one is not done."""

from collections.abc import Awaitable, Callable
from functools import reduce

from .agent_port import Authorize, OnEvent
from .failure import reason_for
from .local_agent import CommandPreview, PreviewAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .routine_agent import worded
from .routine_file import Routine

Perform = Callable[[str, str, OnEvent, Authorize], Awaitable[str]]
# Sentences of messages.json under "done" that say a command was not done, or that nobody knows what else was.
NOT_DONE = frozenset((
    "skipped windowUnread windowChanged titleChanged windowsChanged otherApp incomplete missing notInFront ambiguous unsure privateNow interrupted "
    "notSent lateCheck controlChanged noForecast timeUnavailable noThemeAccess noCaptureAccess noMacPlayer noMusicAccess clickedUnasked notCleared withheld"
).split())


def done(result: str) -> bool:
    if not isinstance(result, Message):
        return False  # a refusal in the words that a model gets
    if result.code == "done.and":
        return all(done(part) for part in result.values.values() if isinstance(part, str))
    group, _, name = result.code.partition(".")
    return result.code == "voiceSaid.windowClosed" or group == "done" and name not in NOT_DONE


def _after(summary: Message, note: str) -> Message:
    return Message("done.and", summary=summary, note=note)


class RoutineRun(PreviewAgent):
    def __init__(self, routine: Routine, refused: Message | None, chinese: bool, preview: CommandPreview, perform: Perform) -> None:
        self._routine, self._refused, self._chinese = routine, refused, chinese
        self._preview, self._perform = preview, perform

    def title(self) -> Message:
        return worded(self._chinese, "step.routineRun", name=self._routine.name)

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if self._refused is not None:
            raise AgentFailed(self._refused)
        results = []
        for number, words in enumerate(self._routine.steps, 1):
            try:
                result = await self._perform(words, conversation_id, on_event, authorize)
            except Exception as error:  # noqa: BLE001 - whatever a step raises ends the routine, which says so
                raise self._ended_at(number, reason_for(error)) from error
            if self._preview.mode == "act" and not done(result):
                raise self._ended_at(number, result if isinstance(result, Message) else Message("done.notSent", title=words))
            results.append(result)
        ran = worded(self._chinese, "done.routineRun", name=self._routine.name) if self._preview.mode == "act" else self.title()
        return reduce(_after, results, ran)

    def _ended_at(self, number: int, why: str) -> AgentFailed:
        step, left = self._routine.steps[number - 1], ", ".join(f"“{words}”" for words in self._routine.steps[number:])
        ended = {"name": self._routine.name, "number": number, "step": step, "why": why}
        if left:
            return AgentFailed(worded(self._chinese, "failed.routineEndedEarly", left=left, **ended))
        return AgentFailed(worded(self._chinese, "failed.routineEnded", **ended))
