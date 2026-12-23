"""What the app does before the first model call of a task that starts on the first words of a sentence.

It reads the window in front, then waits for more of the words. Both are the agent's own calls: the read is asked about
like any other. The words may be meant for somebody else, so the window's text stays on this computer until the person
has finished and the sentence proved to be a request. A model that wants it sooner has to read the window itself.
"""

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from .early_speech import FINISHED, LISTEN, SpokenSoFar
from .id_ledger import shows_window

FEWEST_CALLS = """## As few calls as possible

- A click that opens a page, a label, a tab or a dialog: end the same code with app.read(view="tree", full=True). You then
  have the numbers of what it opened, and need no call only to read.
- The result of any other click lists only what changed. A control it does not mention is still there under the number you
  have: use that number.
- When one control picks exactly the items the task needs, such as Select all, click it and never the rows one by one: each
  ticked row draws the list anew, and the numbers of the other rows are gone. Then click the next button in the same call.
- When there is nothing to do yet, call listen alone. Never make a computer_use call that does nothing.
- When you have the numbers for your next steps, do these steps in one computer_use call, such as Select all and then
  Archive. A step that sends, submits, deletes or pays stays in a call of its own.
- To press a key such as 7, use the number written before it in the tree, not 7. Before you click the same control a
  second time in one call, put app.read(view="tree") between the two clicks.
- One call for one piece of work: never a second call in the same reply that does the first one again.
- Do not read a window only to confirm a step whose result already shows it.

"""
HELD = ("The window in front, {app}, was read. Its text stays on this computer while the person is still speaking. If their words "
        "so far ask for something in this app, read it yourself with app.read(view=\"tree\", full=True). Otherwise call listen.")
UNREAD = "The window in front, {app}, was not read. If you need it, read it yourself with app.read(view=\"tree\", full=True)."
SHOWN = "The window in front, {app}, was read for you with app = computer.app({name}). Its numbers are yours to use:\n{text}"
TITLE = "Look at the window"
T = TypeVar("T")
LATE_S = 3.0  # an answer that has not come by then is asked for a second time, and the first to come is taken: half of
# v2 cloud's come within 1 s, nine of ten within 2 s, and a few never do
_UNCONFIRMED = re.compile(r"^OUTCOME: unconfirmed\b.*$", re.M)  # openJiuwen's advice to read the window after every click
# A number that the app drew anew, as the driver refuses it, and a click at a point after which nothing had changed.
_RETIRED = re.compile(r"^ComputerUseError: [^\n]*(?:element reference expired|the original reference was retired|"
                      r"element reference was not observed)", re.M)
_UNCHANGED = re.compile(r"^Tree: unchanged\b", re.M)
_AT_A_POINT = re.compile(r"\.(?:double_)?click\([^\n]*\bat=")
_APP = re.compile(r"computer\.app\(\s*(\"[^\"\n]*\"|'[^'\n]*')\s*\)")
LOOK_AGAIN = "Look at the window again"
READ_AGAIN = "The window was read again for you, because the app drew a control anew. Use only these numbers:\n{text}"
MISSED = ("Not finished yet: your last click was at a point and changed nothing in the window, so what it was for is not done. "
          "Read the window, do it with an element's number, and answer only when the window shows it. If the task was done "
          "before that click, give your answer again.")
SENT = "Sent. What changed is listed below. Do not repeat it only to see whether it landed."


class ModelClient(Protocol):
    async def invoke(self, messages: list, **options: object) -> object: ...

    def stream(self, messages: list, **options: object) -> AsyncIterator[object]: ...


def look_code(app: str) -> str:
    """The app's window with its numbered controls."""
    return f"app = computer.app({json.dumps(app, ensure_ascii=False)})\napp.read(view=\"tree\", full=True)"


@dataclass
class _Look:
    """The opening's read of the window in front."""
    app: str
    ran: bool = False  # it gave the window, which ``show`` makes the model's
    shown: bool = False
    closed: bool = False  # nothing about it changes any more
    show: Callable[[], None] = lambda: None

    def says(self, text: str, shown: bool) -> str:
        template = SHOWN if shown else HELD if self.ran else UNREAD
        return template.format(app=self.app, name=json.dumps(self.app, ensure_ascii=False), text=text)


class Opening:
    """The opening of the next run. ``look_first`` is said before the run, and it ends with ``over``."""

    def __init__(self, speaking: Callable[[], bool]) -> None:
        self._speaking = speaking
        self._look: _Look | None = None  # the read of this run
        self._made: dict[str, _Look | None] = {}  # every call an opening made, by id, in this run or an earlier one
        self._again: set[str] = set()  # the reads that ``look_again`` made, by id
        self.over()

    def over(self) -> None:
        if self._look is not None:
            self._look.closed = True  # what was kept back stays so: the next run is another sentence's
        self.early = False  # this run started on a sentence's first words
        self.app: str | None = None  # in front as the run started, when it may see it
        self.title: str | None = None  # the front window's title, where its app's name cannot be read
        self._due = False
        self._look = None

    def look_first(self, app: str | None, title: str | None = None) -> None:
        """The next run starts on a sentence's first words, with this app in front (None: none it may see). ``title``: the
        front window's, where the app's name cannot be read; it is only compared with the list of apps the run may see."""
        self.over()
        self.early, self.app, self._due = True, app, True
        self.title = title

    def take(self) -> list[tuple[str, str, dict]]:
        """The calls to make before the first model call, once: each one's id, tool and arguments."""
        if not self._due:
            return []
        self._due = False
        calls: list[tuple[str, str, dict]] = []
        if self.app is not None:
            self._look = _Look(self.app)
            calls.append((_call_id(), "computer_use", {"title": TITLE, "code": look_code(self.app)}))
            self._made[calls[-1][0]] = self._look
        if self._speaking():
            calls.append((_call_id(), LISTEN, {}))
            self._made[calls[-1][0]] = None
        return calls

    def owns(self, code: str) -> bool:
        """Whether this code is the opening's own read of the window, not yet run."""
        look = self._look
        return look is not None and not look.closed and not look.ran and code == look_code(look.app)

    def keeps(self, code: str, text: str, show: Callable[[], None]) -> bool:
        """Whether this result is the opening's own read of a window. ``show`` is called when the model gets its text."""
        look = self._look
        if look is None or look.closed or look.ran or code != look_code(look.app) or not shows_window(text):
            return False
        look.ran, look.show = True, show
        return True

    def look_again(self, app: str) -> tuple[str, str, dict]:
        """A whole read of the app, given as the code writes its name, that no model asked for."""
        call_id = _call_id()
        self._again.add(call_id)
        return call_id, "computer_use", {"title": LOOK_AGAIN, "code": f"app = computer.app({app})\napp.read(view=\"tree\", full=True)"}

    def told(self, messages: list) -> list:
        """The conversation as the model may see it now. The opening's calls are the app's, and no provider gets calls
        that its model never made (Google refuses them unsigned): what they returned goes with the request instead."""
        self._decide(messages)
        return self._written(messages, over=False)

    def told_ahead(self, messages: list, words: str) -> list:
        """What the model will be told now that the person has asked all this, if its answer under way only listens."""
        out = self._written(messages, over=True)
        _add(out, FINISHED.format(words=words))
        return out

    def _written(self, messages: list, over: bool) -> list:
        """The messages with the app's own calls as text. ``over``: as if the end of the sentence had been decided on."""
        out: list = []
        for message in messages:
            if self._is_own(getattr(message, "tool_call_id", None)):
                _add(out, self._said(message.tool_call_id, str(message.content), over))
            elif not any(self._is_own(call.id) for call in getattr(message, "tool_calls", None) or ()):
                out.append(message)
        return out

    def _is_own(self, call_id: str | None) -> bool:
        return call_id in self._made or call_id in self._again

    def _said(self, call_id: str, text: str, over: bool) -> str:
        if call_id in self._again:
            return READ_AGAIN.format(text=text)
        look = self._made[call_id]
        return text if look is None else look.says(text, look.shown or (over and look.ran and not look.closed))

    def _decide(self, messages: list) -> None:
        """Shows the text once the person has finished, unless the model went on without: its own reads are newer then."""
        look = self._look
        if look is None or look.closed:
            return
        look.closed = not look.ran  # the call has ended: refused, cut or failed
        if self._acted(messages):
            look.closed = True
        elif look.ran and not self._speaking():
            look.shown = look.closed = True
            look.show()

    def _acted(self, messages: list) -> bool:
        """Whether the model has made a call of its own, other than listen, since the opening."""
        ids = [i for i, m in enumerate(messages) if getattr(m, "tool_call_id", None) in self._made]
        later = messages[ids[-1] + 1:] if ids else []
        return any(call.name != LISTEN for m in later for call in getattr(m, "tool_calls", None) or ())


def _add(messages: list, text: str) -> None:
    """Puts the text at the end of the user's message that comes last, or in one of its own."""
    from openjiuwen.core.foundation.llm.schema.message import UserMessage

    last = messages[-1] if messages else None
    if getattr(last, "role", "") == "user" and isinstance(last.content, str):
        messages[-1] = last.model_copy(update={"content": f"{last.content}\n\n{text}"})
    else:
        messages.append(UserMessage(content=text))


def _call_id() -> str:
    return uuid.uuid4().hex[:9]


class OpeningClient:
    """A model's client whose first reply of a task that started early is the opening, with no model asked. Any other task
    is asked as without it: ``listen`` is offered only to a task that started early.

    When the person finishes while the model still answers, it is asked at once with the whole sentence too: a first
    answer that only listens on is then followed by one that is under way already."""

    def __init__(self, client: ModelClient, opening: Opening, speech: Callable[[], SpokenSoFar | None],
                 answered: Callable[[str], None], twice: bool) -> None:
        self._client = client
        self._opening = opening
        self._speech = speech
        self._answered = answered  # told the provider's id of each answer
        self._twice = twice  # a late answer is asked for a second time: only where another host may give it sooner
        self._ahead: tuple[str, asyncio.Task] | None = None
        self._app = ""  # the app the agent's code named last, as the code writes it
        self._sent_back = False  # an answer of this task was not taken once

    def __getattr__(self, name: str) -> object:
        return getattr(self._client, name)

    def _asked(self, messages: list, options: dict[str, Any]) -> tuple[list, dict[str, Any]]:  # Any: the framework's own options
        messages = self._opening.told(messages)
        if self._opening.early:
            return messages, options
        tools = [tool for tool in options.get("tools") or () if _name(tool) != LISTEN]
        return messages, {**options, "tools": tools or None}

    def _own_calls(self, messages: list) -> list[tuple[str, str, dict]]:
        """The calls to make with no model asked: the opening, or a whole read when the app had drawn a control anew,
        since the model would only ask for the same."""
        if calls := self._opening.take():
            self._app, self._sent_back = "", False
            self.drop_ahead()
            return calls
        if not self._opening.early:
            return []
        code, result = _last_step(messages)
        if named := _APP.findall(code):
            self._app = named[-1]
        app = self._app or (json.dumps(self._opening.app, ensure_ascii=False) if self._opening.app else "")
        return [self._opening.look_again(app)] if app and _RETIRED.search(result) and "Tree: full" not in result else []

    async def invoke(self, messages: list, **options: Any) -> object:  # Any: passed on unread
        from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, UserMessage

        if calls := self._own_calls(messages):
            return _reply(AssistantMessage, calls)
        said, options = self._asked(messages, options)
        if not self._opening.early:
            return await self._client.invoke(said, **options)

        async def ask(what: list) -> object:
            return await self._soonest(lambda: self._client.invoke(what, **options))

        reply = await self._ask(ask, messages, said)
        if not getattr(reply, "tool_calls", None) and not self._sent_back and _missed(messages):
            self._sent_back = True
            reply = await ask([*_shorter(said), reply, UserMessage(content=MISSED)])
        self._answered(getattr(reply, "response_id", None) or "")
        return reply

    async def stream(self, messages: list, **options: Any) -> AsyncIterator[object]:  # Any: passed on unread
        from openjiuwen.core.foundation.llm.schema.message_chunk import AssistantMessageChunk

        if calls := self._own_calls(messages):
            yield _reply(AssistantMessageChunk, calls)
            return
        said, options = self._asked(messages, options)
        if self._speech() is None and self._ahead is None:
            async for part in self._client.stream(said, **options):
                yield part
            return

        async def parts(what: list) -> list[object]:
            return [part async for part in self._client.stream(what, **options)]

        for part in await self._ask(lambda what: self._soonest(lambda: parts(what)), messages, said):
            yield part

    async def _ask(self, ask: Callable[[list], Awaitable[T]], messages: list, said: list) -> T:
        """The answer to ``said``, which is ``messages`` as the model may see them: the one asked for ahead, when the
        model's last answer only listened."""
        ahead, self._ahead = self._ahead, None
        if ahead is not None:
            if _only_listened(messages, ahead[0]):
                return await ahead[1]
            ahead[1].cancel()
        speech = self._speech()
        if speech is None:
            return await ask(_shorter(said))
        first, over = asyncio.ensure_future(ask(_shorter(said))), asyncio.ensure_future(speech.over())
        try:
            await asyncio.wait((first, over), return_when=asyncio.FIRST_COMPLETED)
            if not first.done():
                words = over.result()
                self._ahead = words, asyncio.ensure_future(ask(_shorter(self._opening.told_ahead(messages, words))))
            return await first
        except BaseException:
            first.cancel()
            self.drop_ahead()
            raise
        finally:
            over.cancel()

    async def _soonest(self, ask: Callable[[], Awaitable[T]]) -> T:
        return await (_first_of_two(ask) if self._twice else ask())

    def drop_ahead(self) -> None:
        """Ends the request made ahead, if one is: the run it was for is over."""
        ahead, self._ahead = self._ahead, None
        if ahead is not None:
            ahead[1].cancel()


async def _first_of_two(ask: Callable[[], Awaitable[T]]) -> T:
    """The answer, or that of a second request made when the first is late, whichever comes first."""
    asked = [asyncio.ensure_future(ask())]
    try:
        done, _ = await asyncio.wait(asked, timeout=LATE_S)
        if not done:
            asked.append(asyncio.ensure_future(ask()))
        waiting = set(asked)
        while True:
            done, waiting = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            good = next((one for one in done if one.exception() is None), None)
            if good is not None or not waiting:
                return (good or done.pop()).result()
    finally:
        for one in asked:
            one.cancel()


def _shorter(messages: list) -> list:
    """The messages with only the newest of the answers that did nothing but listen: each repeats the words before it, and
    a model that reads itself listening again and again goes on so. A click's result says plainly what it lists."""
    listens = [i for i, message in enumerate(messages) if _listens_only(message)]
    old = {call.id for i in listens[:-1] for call in messages[i].tool_calls}
    kept = [message for i, message in enumerate(messages)
            if i not in listens[:-1] and getattr(message, "tool_call_id", None) not in old]
    return [_plain_result(message) for message in kept]


def _last_step(messages: list) -> tuple[str, str]:
    """The newest computer_use call's code and its result, when nothing but results came after it."""
    results: list[str] = []
    for message in reversed(messages):
        role = getattr(message, "role", "")
        if role == "assistant":
            calls = [call for call in getattr(message, "tool_calls", None) or () if call.name == "computer_use"]
            return (_code(calls[-1].arguments), "\n".join(results)) if calls else ("", "")
        if role == "tool":
            results.append(str(message.content))
    return "", ""


def _code(arguments: str) -> str:
    try:
        given = json.loads(arguments)
    except ValueError:
        return ""  # the model's own broken JSON: the framework tells it so
    return str(given.get("code") or "") if isinstance(given, dict) else ""


def _missed(messages: list) -> bool:
    code, result = _last_step(messages)
    return _AT_A_POINT.search(code) is not None and _UNCHANGED.search(result) is not None


def _listens_only(message: object) -> bool:
    return getattr(message, "role", "") == "assistant" and [c.name for c in getattr(message, "tool_calls", None) or ()] == [LISTEN]


def _plain_result(message: Any) -> object:  # Any: one of the framework's messages
    content = getattr(message, "content", None)
    if getattr(message, "role", "") != "tool" or not isinstance(content, str) or not _UNCONFIRMED.search(content):
        return message
    return message.model_copy(update={"content": _UNCONFIRMED.sub(SENT, content)})


def _only_listened(messages: list, words: str) -> bool:
    """Whether the newest answer in ``messages`` was a listen call alone, and what followed it is the whole sentence."""
    news: list[str] = []
    for message in reversed(messages):
        if getattr(message, "role", "") == "assistant":
            return _listens_only(message) and words in "\n".join(news)
        news.append(str(getattr(message, "content", "")))
    return False


def _name(tool: object) -> str:
    return str(tool.get("function", tool).get("name", "")) if isinstance(tool, dict) else str(getattr(tool, "name", ""))


def _reply(kind: Callable[..., object], calls: list[tuple[str, str, dict]]) -> object:
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall

    made = [ToolCall(id=call_id, type="function", name=name, arguments=json.dumps(arguments), index=i)
            for i, (call_id, name, arguments) in enumerate(calls)]
    return kind(content="", tool_calls=made, finish_reason="tool_calls")
