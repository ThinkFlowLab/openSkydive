"""A MiniCPM-o 5.5 realtime server on this machine: one reply per one-second unit, in the order of its protocol (semantic v5)."""

from __future__ import annotations

import asyncio
import base64
import json
from array import array
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

UNIT_SAMPLES = 16000


@dataclass
class Second:
    """What the model does in one unit. ``begins`` starts a call that a later unit ends."""

    calls: list[tuple[str, str, object]] = field(default_factory=list)  # (id, tool, arguments)
    says: str = ""
    begins: str = ""
    broken: str = ""  # the id of a call whose arguments the server could not read
    tokens: int | None = None
    after: asyncio.Event | None = None  # the unit ends only once this is set
    instead: dict | None = None  # a message sent in place of the whole unit
    hangs_up: bool = False


@dataclass
class Server:
    script: list[Second]
    refuses: dict | None = None  # sent in place of session.created
    still_held: int = 0  # connections turned away first, as while it ends the session before
    held_says: dict | None = None  # sent to those; None: it only hangs up
    slow: asyncio.Event | None = None  # sessions are created only once this is set
    left: int = 0  # connections that the client closed before it had a session
    url: str = ""
    setup: dict = field(default_factory=dict)
    units: list[dict] = field(default_factory=list)
    told: list[tuple[int, dict]] = field(default_factory=list)  # (units begun before it, message)
    wrong: list[str] = field(default_factory=list)
    connections: int = 0
    done: int = 0

    async def serve_one(self, ws: ServerConnection) -> None:
        self.connections += 1
        await ws.send(json.dumps({"type": "session.queue_done"}))
        first = json.loads(await ws.recv())
        if first["type"] != "session.init":
            self.wrong.append(f"{first['type']} before session.init")
        if self.connections <= self.still_held:
            if self.held_says:
                await ws.send(json.dumps(self.held_says))
            return
        self.setup = first["payload"]
        if self.slow is not None and not self.slow.is_set():
            opening, gone = asyncio.ensure_future(self.slow.wait()), asyncio.ensure_future(ws.wait_closed())
            await asyncio.wait({opening, gone}, return_when=asyncio.FIRST_COMPLETED)
            opening.cancel()
            if gone.done():
                self.left += 1
                return
            gone.cancel()
        await ws.send(json.dumps(self.refuses or {"type": "session.created", "session_id": "s1"}))
        waiting: asyncio.Queue[dict] = asyncio.Queue()
        answering = asyncio.create_task(self._answer(ws, waiting))
        try:
            async for raw in ws:
                message = json.loads(raw)
                if message["type"] == "input.append":
                    if len(self.units) > self.done:
                        self.wrong.append("a unit before the last one was committed")
                    self._check(message["input"])
                    self.units.append(message["input"])
                    waiting.put_nowait(message["input"])
                else:
                    self.told.append((len(self.units), message))
        finally:
            answering.cancel()

    def _check(self, unit: dict) -> None:
        if len(base64.b64decode(unit["audio_base64"])) != UNIT_SAMPLES * 4:
            self.wrong.append("not one second of 16 kHz float sound")
        if len(unit.get("video_frames") or []) != 1:
            self.wrong.append("not one picture")

    async def _answer(self, ws: ServerConnection, waiting: asyncio.Queue[dict]) -> None:
        try:
            while True:
                unit, n = await waiting.get(), self.done
                second = self.script.pop(0) if self.script else Second()
                if second.hangs_up:
                    await ws.close()
                    return
                for message in [second.instead] if second.instead else self._messages(second, unit, n):
                    if message["type"] == "response.unit.committed":
                        if second.after is not None:
                            await second.after.wait()
                        self.done += 1
                    await ws.send(json.dumps(message))
        except ConnectionClosed:
            pass

    @staticmethod
    def _messages(second: Second, unit: dict, n: int) -> list[dict]:
        out: list[dict] = [{"type": "response.unit.started", "input_id": unit["input_id"], "unit_index": n}]
        if second.says:
            out.append({"type": "response.spoken.delta", "steps": [{"kind": "text", "text": second.says}], "unit_index": n})
        if second.begins:
            out.append({"type": "response.tool_call.begin", "tool_call_id": second.begins, "unit_index": n})
        for call_id, name, arguments in second.calls:
            out.append({"type": "response.tool_call.done", "tool_call_id": call_id, "call": {"name": name, "arguments": arguments}})
        if second.broken:
            out.append({"type": "response.tool_call.done", "tool_call_id": second.broken, "error": "bad arguments"})
        usage = {} if second.tokens is None else {"context_usage": {"llm_position": second.tokens}}
        return [*out, {"type": "response.unit.committed", "unit_index": n, **usage}]


@asynccontextmanager
async def minicpm(*script: Second, refuses: dict | None = None, still_held: int = 0,
                  held_says: dict | None = None) -> AsyncIterator[Server]:
    server = Server(list(script), refuses, still_held, held_says)
    async with serve(server.serve_one, "127.0.0.1", 0, max_size=16 << 20) as listening:
        port = listening.sockets[0].getsockname()[1]
        server.url = f"ws://127.0.0.1:{port}/v1/realtime"
        yield server
    assert server.wrong == []


def loudness(unit: dict) -> float:
    samples = array("f", base64.b64decode(unit["audio_base64"]))
    return max(abs(s) for s in samples)
