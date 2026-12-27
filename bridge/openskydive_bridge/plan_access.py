"""The token that lets a model call use the person's ChatGPT plan. The app keeps the sign-in; this asks it for an hour's token."""

import asyncio
from collections.abc import Callable
from itertools import count

from .messages import Message
from .protocol import Command, Event

FRESH_S = 300  # the app renews from here (chatgpt.rs), and gives the old token while OpenAI cannot be reached
SLOW_S = 2.0  # from here a person is told: macOS may be asking them about the keychain, or OpenAI is slow to renew
WAIT_S = 130.0  # longer than a renewal in the app may take (chatgpt.rs); a stop ends the wait at once, a pause does not


class PlanProblem(RuntimeError):
    """Why there is no token, in words for the person."""


class PlanAccess:
    def __init__(self, emit: Callable[[Event], None], now: Callable[[], float]) -> None:
        self._emit = emit
        self._now = now
        self._held: Command | None = None  # the app's last answer, while its token is of use
        self._refused = 0  # the end of the token that OpenAI refused, which names it to the app
        self._numbers = count(1)
        self._question = ""
        self._answer: asyncio.Future[Command] | None = None  # shared by the calls that wait
        self.on_wait: Callable[[bool], None] = lambda _: None  # a wait that lasts: True, and False once it has its answer

    async def token(self) -> str:
        if self._held is not None and self._held.expires_at - self._now() > FRESH_S:
            return self._held.token
        answer = self._answer or self._ask()
        try:
            async with asyncio.timeout(WAIT_S):
                given = await asyncio.shield(answer)
        except TimeoutError:
            if self._answer is answer:
                self._answer = None
            raise PlanProblem(Message("chatgpt.noAnswer")) from None
        if not given.token:
            raise PlanProblem(given.said("problem"))
        return given.token

    def refused(self, token: str) -> None:
        """OpenAI did not take this token: the next call asks the app for another."""
        if self._held is not None and token == self._held.token:
            self._held, self._refused = None, self._held.expires_at

    def given(self, command: Command) -> None:
        """The app's answer, as it arrives: other commands before it may still be at work."""
        if self._answer is None or command.id != self._question:
            return
        self._held, self._refused = command if command.token else None, 0
        answer, self._answer = self._answer, None
        answer.set_result(command)

    def _ask(self) -> asyncio.Future[Command]:
        loop = asyncio.get_running_loop()
        answer = self._answer = loop.create_future()
        loop.call_later(SLOW_S, self._slow, answer)
        self._question = f"a{next(self._numbers)}"
        self._emit(Event("model_access_wanted", {"id": self._question, "refused": self._refused}))
        return answer  # which may have come already

    def _slow(self, answer: asyncio.Future[Command]) -> None:
        if not answer.done():
            self.on_wait(True)
            answer.add_done_callback(lambda _: self.on_wait(False))
