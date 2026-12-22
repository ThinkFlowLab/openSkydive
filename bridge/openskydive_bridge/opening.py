"""What the app does before the first model call of a task that starts on the first words of a sentence.

It reads the window in front, then waits for more of the words. Both are the agent's own calls: the read is asked about
like any other. The words may be meant for somebody else, so the window's text stays on this computer until the person
has finished and the sentence proved to be a request. A model that wants it sooner has to read the window itself.
"""

import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from .early_speech import LISTEN

FEWEST_CALLS = """## As few calls as possible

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
HELD = ("This window was read, and its text stays on this computer while the person is still speaking. If their words so far ask "
        "for something in this app, read it yourself with the same code. Otherwise call listen.")
TITLE = "Look at the window"


class ModelClient(Protocol):
    async def invoke(self, messages: list, **options: object) -> object: ...

    def stream(self, messages: list, **options: object) -> AsyncIterator[object]: ...


def look_code(app: str) -> str:
    """The app's window with its numbered controls."""
    return f"app = computer.app({json.dumps(app, ensure_ascii=False)})\napp.read(view=\"tree\", full=True)"


class Opening:
    """The opening of the next run. ``look_first`` is said before the run, and it ends with ``over``."""

    def __init__(self, speaking: Callable[[], bool]) -> None:
        self._speaking = speaking
        self._hidden: set[str] = set()  # reads whose text the model never gets, in this run or a later one
        self.over()

    def over(self) -> None:
        self.early = False  # this run started on a sentence's first words
        self._app: str | None = None
        self._due = False
        self._look = ""  # the id of the read whose text may still be shown
        self._show: Callable[[], None] = lambda: None

    def look_first(self, app: str | None) -> None:
        """The next run starts on a sentence's first words, with this app in front (None: none it may see)."""
        self.over()
        self.early, self._app, self._due = True, app, True

    def take(self) -> list[tuple[str, str, dict]]:
        """The calls to make before the first model call, once: each one's id, tool and arguments."""
        if not self._due:
            return []
        self._due = False
        calls: list[tuple[str, str, dict]] = []
        if self._app is not None:
            self._look = _call_id()
            self._hidden.add(self._look)
            calls.append((self._look, "computer_use", {"title": TITLE, "code": look_code(self._app)}))
        if self._speaking():
            calls.append((_call_id(), LISTEN, {}))
        return calls

    def keeps(self, code: str, show: Callable[[], None]) -> bool:
        """Whether this result is the opening's own read, once. ``show`` is called when the model gets its text."""
        if self._app is None or self._due or code != look_code(self._app):
            return False
        self._app, self._show = None, show
        return True

    def told(self, messages: list) -> list:
        """The conversation as the model may see it now."""
        self._decide(messages)
        return [m.model_copy(update={"content": HELD}) if getattr(m, "tool_call_id", None) in self._hidden else m
                for m in messages]

    def _decide(self, messages: list) -> None:
        """Shows the text once the person has finished, unless the model went on without: its own reads are newer then."""
        at = next((i for i, m in enumerate(messages) if self._look and getattr(m, "tool_call_id", None) == self._look), None)
        if at is None:
            return
        if _acted(messages[at + 1:]):
            self._look = ""
        elif not self._speaking():
            self._hidden.discard(self._look)
            self._look = ""
            self._show()


def _call_id() -> str:
    return uuid.uuid4().hex[:9]  # nine characters: the strictest providers' rule for an id


def _acted(messages: list) -> bool:
    return any(call.name != LISTEN for message in messages for call in getattr(message, "tool_calls", None) or ())


class OpeningClient:
    """A model's client whose first reply of such a task is the opening, with no model asked. Any other task is asked as
    without it: ``listen`` is offered only to a task that started early."""

    def __init__(self, client: ModelClient, opening: Opening) -> None:
        self._client = client
        self._opening = opening

    def __getattr__(self, name: str) -> object:
        return getattr(self._client, name)

    def _asked(self, messages: list, options: dict[str, Any]) -> tuple[list, dict[str, Any]]:  # Any: the framework's own options
        messages = self._opening.told(messages)
        if self._opening.early:
            return messages, options
        tools = [tool for tool in options.get("tools") or () if _name(tool) != LISTEN]
        return messages, {**options, "tools": tools or None}

    async def invoke(self, messages: list, **options: Any) -> object:  # Any: passed on unread
        from openjiuwen.core.foundation.llm.schema.message import AssistantMessage

        if calls := self._opening.take():
            return _reply(AssistantMessage, calls)
        messages, options = self._asked(messages, options)
        return await self._client.invoke(messages, **options)

    async def stream(self, messages: list, **options: Any) -> AsyncIterator[object]:  # Any: passed on unread
        from openjiuwen.core.foundation.llm.schema.message_chunk import AssistantMessageChunk

        if calls := self._opening.take():
            yield _reply(AssistantMessageChunk, calls)
            return
        messages, options = self._asked(messages, options)
        async for part in self._client.stream(messages, **options):
            yield part


def _name(tool: object) -> str:
    return str(tool.get("function", tool).get("name", "")) if isinstance(tool, dict) else str(getattr(tool, "name", ""))


def _reply(kind: Callable[..., object], calls: list[tuple[str, str, dict]]) -> object:
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    made = [ToolCall(id=call_id, type="function", name=name, arguments=json.dumps(arguments), index=i)
            for i, (call_id, name, arguments) in enumerate(calls)]
    return kind(content="", tool_calls=made, finish_reason="tool_calls")
