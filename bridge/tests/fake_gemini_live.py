"""A Gemini Live server on this machine, with the rules measured on gemini-4-live, for tests of ordering.

Speech here is its own words (``speech``): the server transcribes exactly the audio it was sent, so a lost, doubled or
misplaced piece of a sentence shows in the transcript. What breaks the protocol is put in ``wrong``.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

USAGE = {"promptTokenCount": 1000, "responseTokenCount": 10}


def speech(words: str) -> bytes:
    return words.encode("utf-16-le")


NOISE = b"\0\0" * 320  # audio with no speech in it


@dataclass
class Call:
    name: str
    args: dict = field(default_factory=dict)
    id: str = ""


@dataclass
class Say:
    text: str


@dataclass
class Turn:
    """One activity, or the generation a tool result asked for (``after`` names its call)."""

    audio: bytes = b""
    texts: list[str] = field(default_factory=list)
    pictures: list[dict] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    after: str = ""

    @property
    def heard(self) -> str:
        return self.audio.decode("utf-16-le").replace("\0", "")

    @property
    def text(self) -> str:
        return "\n".join(self.texts)


Step = Call | Say | asyncio.Event  # an event: the model takes that long
Script = Callable[[Turn], list[Step]]


class FakeGemini:
    def __init__(self, script: Script, blocking: bool = False, words_delay: float = 0.0) -> None:
        self.script, self.blocking, self.words_delay = script, blocking, words_delay
        self.at_words = False
        self.transcribe: Callable[[str], str] = lambda words: words  # "": no transcript comes
        self.url = ""
        self.usage: dict = USAGE
        self.sessions: list[Session] = []
        self.wrong: list[str] = []
        self.keys: list[str | None] = []

    @property
    def last(self) -> Session:
        return self.sessions[-1]

    async def _serve(self, ws: ServerConnection) -> None:
        self.keys.append(ws.request.headers.get("x-goog-api-key") if ws.request else None)
        session = Session(self, ws)
        self.sessions.append(session)
        await session.run()


@asynccontextmanager
async def gemini(script: Script, blocking: bool = False, words_delay: float = 0.0) -> AsyncIterator[FakeGemini]:
    """The server while the test runs. ``blocking``: a reply waits for its calls' results before it ends."""
    fake = FakeGemini(script, blocking, words_delay)
    server: Server = await serve(fake._serve, "127.0.0.1", 0, max_size=None)
    fake.url = f"ws://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}"
    try:
        yield fake
    finally:
        server.close(close_connections=True)
        await server.wait_closed()


class Session:
    def __init__(self, fake: FakeGemini, ws: ServerConnection) -> None:
        self.fake, self.ws = fake, ws
        self.setup: dict = {}
        self.updates: list[dict] = []
        self.context: list[str] = []
        self.turns: list[Turn] = []
        self.answers: dict[str, dict] = {}
        self.cancelled: set[str] = set()
        self.cuts = 0
        self.open_calls_at_start: list[set[str]] = []  # for each activity, the calls with no answer as it began
        self.closed = asyncio.Event()
        self.reading = asyncio.Event()  # cleared: what the client sends is still on its way
        self.reading.set()
        self._activity: Turn | None = None
        self._told: Turn | None = None
        self._found_speech = False
        self._calls: dict[str, Call] = {}
        self._repeat: list[Step] = []  # calls cut off by speech: the model makes them again
        self._split = False  # the last speech ended with a text turn's words in it
        self._hearing: set[asyncio.Task[None]] = set()
        self._reply: asyncio.Task[None] | None = None
        self._begun = False  # something of the reply under way was sent
        self._waiting: list[Turn] = []
        self._answered = asyncio.Event()

    async def run(self) -> None:
        try:
            self.setup = json.loads(await self.ws.recv())["setup"]
            await self.send({"setupComplete": {}})
            async for raw in self.ws:
                await self.reading.wait()
                await self.receive(json.loads(raw))
        except ConnectionClosed:
            pass
        finally:
            if self._reply is not None:
                self._reply.cancel()
            self.closed.set()

    async def send(self, message: dict) -> None:
        try:
            await self.ws.send(json.dumps(message))
        except ConnectionClosed:
            pass

    async def receive(self, message: dict) -> None:
        match message:
            case {"realtimeInput": what}:
                await self._realtime(what)
            case {"contextUpdate": update}:
                self.updates.append(update)
            case {"clientContent": content}:
                if content.get("turnComplete"):
                    self.fake.wrong.append("clientContent asked for a reply")
                self.context += [p["text"] for t in content["turns"] for p in t["parts"]]
                await self._cut()
            case {"toolResponse": response}:
                for answer in response["functionResponses"]:
                    await self._answer(answer)
            case _:
                self.fake.wrong.append(f"unknown message {list(message)}")

    async def _realtime(self, what: dict) -> None:
        if "activityStart" in what:
            if self._activity is not None:
                self.fake.wrong.append("activityStart in an open activity")
            self.open_calls_at_start.append(self.open_calls())
            await self._cut()
            self._activity, self._found_speech = Turn(), False
        elif self._activity is None:
            self.fake.wrong.append(f"{list(what)} outside an activity")
        elif "activityEnd" in what:
            turn, self._activity = self._activity, None
            if turn is not self._told:
                await self._ended(turn)
        elif "audio" in what:
            self._activity.audio += base64.b64decode(what["audio"]["data"])
            if self._activity.heard and not self._found_speech:
                self._found_speech = True
                await self.send({"voiceActivity": {"type": "ACTIVITY_START"}})
        elif "text" in what:
            self._activity.texts.append(what["text"])
            self._activity.order.append("text")
            if self.fake.at_words and not self._activity.heard:
                self._told = self._activity
                await self._ended(self._told)
        elif "video" in what:
            self._activity.pictures.append(what["video"])
            self._activity.order.append("picture")

    async def _ended(self, turn: Turn) -> None:
        if not turn.heard and not turn.texts:
            return  # no speech found: nothing comes back at all
        self.turns.append(turn)
        if turn.heard:
            await self.send({"voiceActivity": {"type": "ACTIVITY_END"}})
        self._start(turn)

    def _start(self, turn: Turn) -> None:
        if self._reply is not None and not self._reply.done():
            self._waiting.append(turn)
        else:
            self._reply = asyncio.create_task(self._generate(turn))

    async def _generate(self, turn: Turn) -> None:
        if turn.heard:
            hearing = asyncio.create_task(self._hear(turn))
            self._hearing.add(hearing)
            await asyncio.shield(hearing)
        self._begun = False
        mine: set[str] = set()
        for step in self._steps(turn):
            match step:
                case Call():
                    call_id = step.id or f"c{len(self._calls)}"
                    self._calls[call_id] = step
                    mine.add(call_id)
                    self._begun = True
                    await self.send({"toolCall": {"functionCalls": [
                        {"id": call_id, "name": step.name, "args": step.args}]}})
                case Say():
                    self._begun = True
                    await self.send({"serverContent": {
                        "modelTurn": {"parts": [{"inlineData": {"data": base64.b64encode(b"ab").decode()}}]},
                        "outputTranscription": {"text": step.text}}})
                case _:
                    await step.wait()
        while self.fake.blocking and mine & self.open_calls():
            self._answered.clear()
            await self._answered.wait()
        await self.send({"serverContent": {"turnComplete": True}, "usageMetadata": self.fake.usage})
        self._reply = None
        if self._waiting:
            self._start(self._waiting.pop(0))

    async def _hear(self, turn: Turn) -> None:
        """A sentence's transcript comes whole after its end, also when its reply is cut."""
        await asyncio.sleep(self.fake.words_delay)
        if words := self.fake.transcribe(turn.heard):
            await self.send({"serverContent": {"inputTranscription": {"text": words}}})

    def _steps(self, turn: Turn) -> list[Step]:
        repeated, self._repeat = self._repeat, []
        lost = self._split and turn.heard and not turn.texts  # measured: audio alone after a split was mostly not acted on
        if turn.heard:
            self._split = bool(turn.texts) and not self._split
        return repeated + ([] if lost else self.fake.script(turn))

    async def _cut(self) -> None:
        """New speech ends the reply under way, and with blocking tools the calls it still waits for. Of a reply not yet
        begun nothing comes, no end either (live, 2026-12-22, 3 of 3)."""
        reply, self._reply = self._reply, None
        if reply is None or reply.done():
            return
        reply.cancel()
        self.cuts += 1
        begun, self._begun = self._begun, False
        if not begun:
            return
        if self.fake.blocking and (stopped := self.open_calls()):
            self.cancelled |= stopped
            self._repeat = [Call(self._calls[i].name, self._calls[i].args) for i in sorted(stopped)]
            await self.send({"toolCallCancellation": {"ids": sorted(stopped)}})
        await self.send({"serverContent": {"interrupted": True}})
        await self.send({"serverContent": {"turnComplete": True}, "usageMetadata": self.fake.usage})

    def open_calls(self) -> set[str]:
        return set(self._calls) - set(self.answers) - self.cancelled

    async def _answer(self, answer: dict) -> None:
        call_id = answer["id"]
        if call_id not in self._calls:
            self.fake.wrong.append("an answer to no call")
        elif call_id in self.cancelled:
            self.fake.wrong.append("an answer to a cancelled call")
        elif call_id in self.answers:
            self.fake.wrong.append("a second answer to one call")
        elif answer["name"] != self._calls[call_id].name:
            self.fake.wrong.append("an answer under another tool's name")
        self.answers[call_id] = answer
        self._answered.set()
        if answer.get("scheduling") != "SILENT":
            self._start(Turn(after=call_id))
