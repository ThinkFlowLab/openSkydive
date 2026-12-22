"""What the app does before the first model call of a task that starts on the first words of a sentence.

It looks at the window in front, then waits for more of the words, so that the model's first decision has the app's
controls and an instruction to act on. Both are the agent's own calls: the look is asked about like any other.
"""

import json
import uuid
from collections.abc import Callable
from typing import Any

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
    """A model's client whose first reply of such a task is the opening, with no model asked."""

    def __init__(self, client: Any, opening: Opening) -> None:
        self._client = client
        self._opening = opening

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
        return opening if opening is not None else await self._client.invoke(messages, **kwargs)

    async def stream(self, messages: Any, **kwargs: Any) -> Any:
        opening = self._reply(chunk=True)
        if opening is not None:
            yield opening
            return
        async for part in self._client.stream(messages, **kwargs):
            yield part
