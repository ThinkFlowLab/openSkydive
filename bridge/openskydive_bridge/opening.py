"""What the app does before the first model call of a task that starts on the first words of a sentence.

It looks at the window in front, then waits for more of the words, so that the model's first decision has the app's
controls and an instruction to act on. Both are the agent's own calls: the look is asked about like any other.
"""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from .early_speech import FINISHED, SpokenSoFar

# Behind the driver's own rules, which ask for a read before and after a step.
FEWEST_CALLS = """

## As few calls as possible

- A click that opens a page, a label, a tab or a dialog: end the same code with app.read(view="tree", full=True). You then
  have the numbers of what it opened, and need no call only to read.
- The result of any other click lists only what changed. A control it does not mention is still there under the number you
  have: use that number.
- When you have the numbers for your next steps, do these steps in one computer_use call, such as Select all and then
  Archive. A step that sends, submits, deletes or pays stays in a call of its own.
- To press a key such as 7, use the number written before it in the tree, not 7. Before you click the same control a
  second time in one call, put app.read(view="tree") between the two clicks.
- One call for one piece of work: never a second call in the same reply that does the first one again.
- Do not read a window only to confirm a step whose result already shows it.
"""
LISTEN = "listen"
TITLE = "Look at the window"


def look_code(app: str) -> str:
    """The app's window with its numbered controls."""
    return f"app = computer.app({json.dumps(app, ensure_ascii=False)})\napp.read(view=\"tree\", full=True)"


class Opening:
    """The opening of the next run. ``look_first`` is said before the run and ends with it."""

    def __init__(self, speaking: Callable[[], bool]) -> None:
        self._speaking = speaking
        self.app: str | None = None
        self._due = False

    def look_first(self, app: str | None) -> None:
        """The next run starts on a sentence's first words, with this app in front (None: none it may see)."""
        self.app, self._due = app, True

    def over(self) -> None:
        self.app, self._due = None, False

    def take(self) -> list[tuple[str, dict]]:
        """The calls to make before the first model call, once."""
        if not self._due:
            return []
        self._due = False
        calls = [] if self.app is None else [("computer_use", {"title": TITLE, "code": look_code(self.app)})]
        return [*calls, *([(LISTEN, {})] if self._speaking() else [])]


class OpeningClient:
    """A model's client whose first reply of such a task is the opening, with no model asked.

    When the person finishes while the model still answers, it is asked at once with the whole sentence too: a first
    answer that only listens on is then followed by one that is under way already."""

    def __init__(self, client: Any, opening: Opening, speech: Callable[[], SpokenSoFar | None],
                 answered: Callable[[str], None]) -> None:
        self._client = client
        self._opening = opening
        self._speech = speech
        self._answered = answered  # told the provider's id of each answer
        self._ahead: tuple[str, asyncio.Task] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def _reply(self, chunk: bool) -> Any:
        calls = self._opening.take()
        if not calls:
            return None
        from openjiuwen.core.foundation.llm.schema.message import AssistantMessage
        from openjiuwen.core.foundation.llm.schema.message_chunk import AssistantMessageChunk
        from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

        made = [ToolCall(id=uuid.uuid4().hex[:9], type="function", name=name, arguments=json.dumps(args), index=i)
                for i, (name, args) in enumerate(calls)]  # nine characters: the strictest providers' rule for an id
        return (AssistantMessageChunk if chunk else AssistantMessage)(content="", tool_calls=made, finish_reason="tool_calls")

    async def invoke(self, messages: Any, **kwargs: Any) -> Any:
        opening = self._reply(chunk=False)
        if opening is not None:
            return opening

        async def ask(said: Any) -> Any:
            return await self._client.invoke(said, **kwargs)
        reply = await self._ask(ask, messages)
        self._answered(getattr(reply, "response_id", None) or "")
        return reply

    async def stream(self, messages: Any, **kwargs: Any) -> Any:
        opening = self._reply(chunk=True)
        if opening is not None:
            yield opening
            return
        if self._speech() is None and self._ahead is None:
            async for part in self._client.stream(messages, **kwargs):
                yield part
            return

        async def ask(said: Any) -> list:
            return [part async for part in self._client.stream(said, **kwargs)]
        for part in await self._ask(ask, messages):
            yield part

    async def _ask(self, ask: Callable[[Any], Awaitable[Any]], messages: Any) -> Any:
        ahead, self._ahead = self._ahead, None
        if ahead is not None:
            if _only_listened(messages, ahead[0]):
                return await ahead[1]
            ahead[1].cancel()
        speech = self._speech()
        if speech is None or not isinstance(messages, list):
            return await ask(messages)
        first, over = asyncio.ensure_future(ask(messages)), asyncio.ensure_future(speech.over())
        try:
            await asyncio.wait((first, over), return_when=asyncio.FIRST_COMPLETED)
            if not first.done():
                words = over.result()
                self._ahead = words, asyncio.ensure_future(ask([*messages, *_listened(words)]))
            return await first
        except BaseException:
            first.cancel()
            self.drop_ahead()
            raise
        finally:
            over.cancel()

    def drop_ahead(self) -> None:
        ahead, self._ahead = self._ahead, None
        if ahead is not None:
            ahead[1].cancel()


def _listened(words: str) -> list:
    """A listen call and its answer, the whole sentence, as the framework writes them."""
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, ToolMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    call = ToolCall(id=uuid.uuid4().hex[:9], type="function", name=LISTEN, arguments="{}", index=0)
    return [AssistantMessage(content="", tool_calls=[call]),
            ToolMessage(content=FINISHED.format(words=words), tool_call_id=call.id)]


def _only_listened(messages: Any, words: str) -> bool:
    """Whether the newest answer in ``messages`` was a listen call alone, and what followed it is the whole sentence."""
    news = []
    for message in reversed(messages if isinstance(messages, list) else []):
        if getattr(message, "role", "") == "assistant":
            calls = getattr(message, "tool_calls", None) or []
            return [call.name for call in calls] == [LISTEN] and words in "\n".join(news)
        news.append(str(getattr(message, "content", "")))
    return False
