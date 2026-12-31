"""What the overlay hears about one run of the agent."""

from typing import Any, Callable, Mapping

from .failure import reason_for
from .gate import is_input
from .hands import READY_TIMEOUT as HANDS_TIMEOUT, HandsHold
from .hands_off import may_drag
from .keys import READY_TIMEOUT, KeyHold
from .mapping import MAY_HAVE_CHANGED, EventMapper
from .messages import Message
from .openjiuwen_shapes import NothingSent
from .pointer import Box, Pointer, point_in
from .protocol import Event
from .redact import scrub_tree
from .request_language import LATIN, language_of

NOTHING_CHANGED = Message("after.nothingChanged")
# The agent's events that say a tool call is over, whichever way it went.
CALL_ENDED = ("tool_result", "tool_error", "tool_cancelled")

# After the title of a guide step whose spot is on a display that shows no circle.
_OTHER_SCREEN = {language: Message("step.onOtherScreen", title="").worded(note) for language, note in (
    (LATIN, " (on your other screen)"), ("Chinese", "（在另一块屏幕上）"), ("Japanese", "（別の画面）"), ("Korean", " (다른 화면)"))}


class Run:
    """One run for one task. It goes silent the moment it ends."""

    def __init__(
        self,
        task: str,
        emit: Callable[[Event], None],
        keys_timeout: float = READY_TIMEOUT,
        screen: tuple[float, float] | None = None,
        hands_timeout: float = HANDS_TIMEOUT,
        desktop: Callable[[], Box | None] = lambda: None,
    ):
        self.task = task
        self.hides: Callable[[str], str] | None = None  # takes out what was typed as a password: the Authorizer's
        self._emit = lambda event: emit(self._hidden(event))
        self.keys = KeyHold("keys", self.say, keys_timeout)
        self.bar = KeyHold("pointer", self.say, keys_timeout)
        self.hands = HandsHold(task, lambda event: self._emit(event), lambda: not self.ended, hands_timeout)
        self._mapper = EventMapper(task)
        self._acted = False
        self._model_asked = False  # an agent's own model had the request (the event of RealAgent.run)
        self.counts_as_input: Callable[[str], bool] = is_input  # the Authorizer's, which knows what earlier steps left
        self.counts_as_drag: Callable[[str], bool] = may_drag  # the same, for a step that may drag
        self._pointer = Pointer(screen, desktop)
        self._last_code = ""
        self.last_step: tuple[int, str] | None = None  # the newest step shown: its number and title (cloud voice's progress)
        self._last_spot: tuple[float, float] | None = None
        self.ended = False
        self.failure = ""  # why it failed, as the person was told
        self.note: Message | None = None  # what the person is to know at the end besides the result
        self.asked_for = ""  # the user's own words; "" for a task another agent drives

    def hidden(self, text: str) -> str:
        return text if self.hides is None else self.hides(text)

    def _hidden(self, event: Event) -> Event:
        """The event as it is shown and logged; its ids are the bridge's own."""
        if self.hides is None:
            return event
        return Event(event.type, {
            name: value if name in ("task", "id", "preview") else scrub_tree(value, self.hides)
            for name, value in event.fields.items()})

    def say(self, kind: str, **fields: Any) -> None:
        if not self.ended:
            if kind == "steer" and fields.get("state") == "taken":
                self._last_spot = None  # the overlay drops the old guide: the same spot is a new step again
            self._emit(Event(kind, {"task": self.task, **fields}))

    def planned(self, title: str) -> None:
        """Show a step that is not being carried out."""
        if not self.ended:
            self._emit(self._mapper.dry_step(title))

    def waits(self, title: Message) -> None:
        """Show a step that is openSkydive's own, and not the agent's."""
        if not self.ended:
            self._emit(self._mapper.own_step(title))

    def guided(self, title: str, code: str = "") -> None:
        """Show a step for the user to do themselves, circled on screen where the agent can say where."""
        if self.ended:
            return
        spot = self._pointer.place(code)
        elsewhere = self._pointer.on_another_screen(code)
        named = point_in(code) if elsewhere else spot
        if named is not None and named == self._last_spot:
            return
        self._last_spot = named
        note = _OTHER_SCREEN.get(language_of(self.asked_for), _OTHER_SCREEN[LATIN]) if elsewhere else ""
        self._emit(self._mapper.guide_step(title, at=spot, note=note))

    def pointed(self, title: str, code: str) -> None:
        """A call that runs but names a spot, such as a preview: in Guide mode, circle it as a step."""
        if self._pointer.place(code) is not None or self._pointer.on_another_screen(code):
            self.guided(title, code)

    def sends_input(self, data: Mapping[str, Any]) -> bool:
        """Whether this ``tool_call`` may send input."""
        return self.counts_as_input(_code(data))

    def may_drag(self, data: Mapping[str, Any]) -> bool:
        """Whether this ``tool_call`` may move the pointer bit by bit, as a hand does."""
        return self.counts_as_drag(_code(data))

    def heard(self, kind: str, data: Mapping[str, Any]) -> None:
        """Pass on one of the agent's own events; a failure among them ends the run."""
        if self.ended:
            return
        if kind == "steer_read":  # the agent's model has the new instruction (Steering.on_read)
            self.say("steer", state="read")
            return
        if kind == "model_asked":
            self._model_asked = True
            return
        self._acted = self._acted or self._acts(kind, data)
        if kind == "tool_call":
            self._last_code = _code(data)
        if kind == "tool_result":
            self._pointer.saw(self._last_code, data.get("result"))
        if kind in CALL_ENDED:
            self.step_over()
        for event in self._mapper.map(kind, data):
            if event.type == "step":
                self.last_step = (event.fields.get("n", 0), self.hidden(event.fields.get("title", "")))
            self._emit(event)
            if event.type == "failed":
                self.ended, self.failure = True, event.fields["reason"]
                return

    def _acts(self, kind: str, data: Mapping[str, object]) -> bool:
        """Whether this event may change something: "acted" is that of an agent without tool calls (``SoundAgent``)."""
        return kind == "acted" or (kind == "tool_call" and self.sends_input(data))

    def done(self, summary: str, *, acts: bool = False) -> None:
        """``acts``: whether the run could act on the user's apps. One that took no step then, and whose model replied, only
        answered. What a model did not end (the program did it by itself) is done."""
        steps = self._mapper.steps
        only_answered = {"result": "answered"} if acts and self._model_asked and steps == 0 else {}
        self._end("done", summary=self.noted(summary), steps=steps, **only_answered)

    def noted(self, text: str) -> str:
        """With what the person is to know of this run besides its result, where there is something."""
        return text if self.note is None else Message("done.and", summary=text, note=self.note)

    def failed(self, error: BaseException) -> None:
        self._acted = self._acted and not isinstance(error, NothingSent)
        self.incomplete(reason_for(error))

    def incomplete(self, reason: str) -> None:
        detail = MAY_HAVE_CHANGED if self._acted else NOTHING_CHANGED
        self._end("failed", reason=reason, detail=self.noted(detail))

    def stopped(self) -> None:
        self._end("stopped")

    def step_over(self) -> None:
        """Nothing of the step is left to run: the app may take back Esc and the bar."""
        self.keys.release()
        self.bar.release()

    def _end(self, kind: str, **fields: Any) -> None:
        self.step_over()
        self.say(kind, **fields)
        if not self.ended:
            self.ended, self.failure = True, fields.get("reason", "")


def _code(data: Mapping[str, Any]) -> str:
    arguments = data.get("arguments")
    code = arguments.get("code") if isinstance(arguments, Mapping) else None
    return code if isinstance(code, str) else ""


