"""MiniCPM-o 5.5 on this computer as the brain (``BrainWire``): one session whose clock runs a second at a time.

Each unit is one second of sound and one picture; the model may call a tool in any of them. The clock runs on the
microphone's sound while that is on, and else only while the brain waits for an action. The protocol is the one that
CPM-o Desktop's local server speaks (semantic v5): https://github.com/OpenBMB/CPM-o-Desktop/blob/main/docs/local-o55.md
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import re
import struct
import zlib
from array import array
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from .brain_port import Reply
from .chat_wire import BROKE_OFF, ConnectionClosedByModel, ModelNotRunning, ModelRefused
from .messages import Message
from .model_config import ConfigError

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection

log = logging.getLogger(__name__)

MODEL = "MiniCPM-o 5.5"
URL_VARIABLE = "OPENSKYDIVE_MINICPM_URL"
DEFAULT_URL = "ws://127.0.0.1:8066/v1/realtime"  # where CPM-o Desktop starts its local model
OPEN_S = 120.0  # reading long instructions takes over 30 s on a Mac (CPM-o Desktop's guide)
CLOSE_S = 2.0
RELEASE_S = 10.0  # the server ends a session in about a second and turns the next one away until then
RELEASE_LOOK_S = 0.3
RATE = 16000
UNIT_BYTES = RATE * 2  # one second of 16-bit sound
BACKLOG_S = 5  # sound kept for a model that is slower than the person; older sound is dropped
QUIET_UNITS = 6  # units with no call begun after which the brain is given the words, or none, as the answer
# Unmeasured: about 60 for the picture, the rest for the sound and the marks around both.
UNIT_TOKENS = 100
OUTDATED = ("Not run, so it has not happened: {call}. It was decided before the latest result. If it is still the right next step, "
            "make this same call again before any other.")
UNREADABLE = "Your last tool call could not be read and was not run. Make it again."
_CODE = re.compile(r"[\w.-]{1,60}")
# What a look shows of a window (the driver's text). A control keeps its number for as long as it exists.
_CONTROL = re.compile(r"(?:^[~+ ]?\s*|\| )(\d+) ([^|\n]+)", re.M)
_TREE = re.compile(r"^Tree: (unchanged|diff|full)\b", re.M)
_REMOVED = re.compile(r"^Removed element IDs: ([\d, ]+)", re.M)
_UNSURE = re.compile(r"\bNot run\b|Error\b|\bfailed\b|\brefused\b|^[~+]\s*(?:Region: )?\d+ (?:\w+ )?(?:dialog|sheet|alert|window)\b", re.I | re.M)
_HARMLESS = frozenset({"look", "wait"})  # they change nothing, and show what is there when they run


def _blank_picture() -> str:
    """A grey PNG: the server wants a picture with every unit, also before the brain has given one."""
    side = 64
    rows = (b"\0" + b"\x80" * side) * side

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows))
                            + chunk(b"IEND", b"")).decode()


BLANK = _blank_picture()


@dataclass
class _Unit:
    """What the model did in one second."""

    calls: list[dict] = field(default_factory=list)
    said: str = ""


@dataclass
class _Asked:
    """The brain's open question: calls begun before unit ``since`` do not know the latest results."""

    since: int
    before: int  # ``since`` of the question before
    answer: asyncio.Future[Reply]
    quiet: int = 0
    said: str = ""


class MiniCpmSession:
    model = MODEL
    reopen_at = 12_000  # of 16,384 tokens: the rest is for one more look and reply
    pictures_at = 40  # a picture has about 60 tokens

    def __init__(self, env: Mapping[str, str]) -> None:
        self._url = _address((env.get(URL_VARIABLE) or "").strip() or DEFAULT_URL)
        self._ws: ClientConnection | None = None
        self._running: asyncio.Task[None] | None = None
        self._moved = asyncio.Event()
        self._sound = bytearray()
        self._dropped = 0
        self._listening = False
        self._start_anew()

    def _start_anew(self) -> None:
        self._picture = BLANK
        self._units = 0
        self._tokens = 0
        self._began: dict[str, int] = {}  # a call under way -> the unit it began in
        self._asked: _Asked | None = None
        self._last_asked = 0
        self._shown: dict[int, str] = {}  # the controls of the window that was looked at last
        self._app: object = None  # the app of the latest action
        self._same: set[int] = set()  # those that the results since the last question left as they were
        self._compared_at = -1  # the unit before which ``_same`` was made
        self._failure: Exception | None = None

    # --- the brain's side ---
    async def open(self, instructions: str, tools: tuple[dict, ...]) -> None:
        await self.close()
        self._start_anew()
        setup = {"protocol_version": "5", "mode": "full_duplex", "input_mode": "omni", "fc_duplex": True, "generate_audio": False,
                 "system": {"segments": [{"kind": "text", "text": instructions}],
                            "tools": [{"type": "function", "function": tool} for tool in tools]},
                 "config": {"decoding_policy": "constrained_decoding"}}
        self._count(json.dumps(setup, ensure_ascii=False))
        begun = False
        try:
            async with asyncio.timeout(OPEN_S):
                await self._begin(setup)
            begun = True
        except (ConnectionClosedByModel, TimeoutError):
            raise
        except OSError:
            raise ModelNotRunning(Message("failed.localNotRunning", place=urlsplit(self._url).netloc, variable=URL_VARIABLE)) from None
        finally:
            if not begun:  # the server would keep its only place for it
                await self.close()
        self._running = asyncio.create_task(self._run())

    async def _begin(self, setup: dict) -> None:
        """Starts the session, once the server has let go of the one before."""
        import websockets  # the live extra has it

        until = asyncio.get_running_loop().time() + RELEASE_S
        while True:
            ws = self._ws = await websockets.connect(f"{self._url}?mode=omni", proxy=None, max_size=16 << 20)
            try:
                await self._until("session.queue_done")
                await self._send("session.init", payload=setup)
                return await self._until("session.created")
            except (ConnectionClosedByModel, ModelRefused):
                await ws.close()
                if asyncio.get_running_loop().time() >= until:
                    raise
            await asyncio.sleep(RELEASE_LOOK_S)

    async def text(self, text: str) -> None:
        self._look(text)
        await self._say(text)

    async def output(self, call_id: str, text: str) -> None:
        self._look(text)
        await self._answer(call_id, text)

    def _look(self, text: str) -> None:
        """Keeps which controls ``text`` leaves as they were: none when it shows no window, as the person's words do. Several
        texts may come before the next question, and a control must be the same after each."""
        shown = _after(self._shown, text)
        sure = _TREE.search(text) and not _UNSURE.search(text)
        same = {number for number, words in shown.items() if self._shown.get(number) == words} if sure else set()
        self._same = same if self._compared_at != self._units else self._same & same
        self._shown, self._compared_at = shown, self._units

    async def _say(self, text: str) -> None:
        self._count(text)
        await self._send("input.standalone_event", content=text)

    async def _answer(self, call_id: str, text: str) -> None:
        self._count(text)
        await self._send("input.tool_result", tool_call_id=call_id, content=text)

    async def picture(self, b64: str) -> None:
        self._picture = b64

    async def reply(self, timeout: float) -> Reply:
        if self._failure is not None:
            raise self._failure
        asked = self._asked = _Asked(self._units, self._last_asked, asyncio.get_running_loop().create_future())
        self._last_asked = self._units
        self._moved.set()
        try:
            async with asyncio.timeout(timeout):
                return await asked.answer
        finally:
            self._asked = None

    async def close(self) -> None:
        running, self._running = self._running, None
        if running is not None:
            running.cancel()
            await asyncio.wait({running})
        ws, self._ws = self._ws, None
        if ws is not None:
            with suppress(Exception):  # it may have ended already
                async with asyncio.timeout(CLOSE_S):
                    await ws.send(json.dumps({"type": "session.close"}))
                    await ws.close()
        if self._dropped:
            log.warning("MiniCPM was too slow: %.1f s of sound was dropped", self._dropped / UNIT_BYTES)
            self._dropped = 0

    # --- the person's side ---
    def listen(self, on: bool) -> None:
        """Whether the microphone's sound drives the clock."""
        self._listening = on
        self._moved.set()

    def hear(self, pcm16_16k: bytes) -> None:
        if not self._listening:
            return
        self._sound += pcm16_16k
        extra = len(self._sound) - BACKLOG_S * UNIT_BYTES
        if extra > 0:
            del self._sound[:extra]
            self._dropped += extra
        self._moved.set()

    # --- the clock ---
    async def _run(self) -> None:
        try:
            while True:
                while not self._due():
                    self._moved.clear()
                    await self._moved.wait()
                await self._settle(await self._unit())
        except Exception as error:  # noqa: BLE001 - the brain is told at its next question
            self._failure = error
            if self._asked is not None and not self._asked.answer.done():
                self._asked.answer.set_exception(error)

    def _due(self) -> bool:
        if self._listening:
            return len(self._sound) >= UNIT_BYTES
        return self._asked is not None and not self._asked.answer.done()

    async def _unit(self) -> _Unit:
        """Sends one second and reads what the model does in it."""
        sound = bytes(self._sound[:UNIT_BYTES]).ljust(UNIT_BYTES, b"\0")
        del self._sound[:UNIT_BYTES]
        number = self._units
        self._units += 1
        self._tokens += UNIT_TOKENS
        await self._send("input.append", input={"input_id": f"u{number}", "audio_base64": _as_floats(sound), "sample_rate": RATE,
                                                "video_frames": [self._picture]})
        unit = _Unit()
        while (message := await self._receive())["type"] != "response.unit.committed":
            await self._take(message, unit, number)
        reported = (message.get("context_usage") or {}).get("llm_position")
        self._tokens = reported if isinstance(reported, int) else self._tokens
        return unit

    async def _take(self, message: dict, unit: _Unit, number: int) -> None:
        match message["type"]:
            case "response.spoken.delta":
                unit.said += "".join(str(step.get("text") or "") for step in message.get("steps") or [] if step.get("kind") == "text")
            case "response.tool_call.begin":
                self._began[str(message["tool_call_id"])] = number
            case "response.tool_call.abort":
                self._began.pop(str(message.get("tool_call_id")), None)
            case "response.tool_call.done":
                await self._called(message, unit, number)

    async def _called(self, message: dict, unit: _Unit, number: int) -> None:
        call_id = str(message["tool_call_id"])
        began, call = self._began.pop(call_id, number), message.get("call")
        if not isinstance(call, dict):
            await self._say(UNREADABLE)
            return
        named = {"id": call_id, "name": str(call.get("name") or ""), "args": _arguments(call.get("arguments"))}
        if self._holds(named, began):
            unit.calls.append(named)
        else:
            await self._refuse(named)

    async def _refuse(self, call: dict) -> None:
        await self._answer(call["id"], OUTDATED.format(call=f"{call['name']} {json.dumps(call['args'], ensure_ascii=False)}"))

    def _holds(self, call: dict, began: int) -> bool:
        """Whether a call may run: it knows the latest results, or it clicks a control that they left as it was."""
        asked = self._asked
        if asked is None or began < asked.before:
            return False
        args = call["args"]
        if call["name"] in _HARMLESS:
            return True
        return began >= asked.since or (call["name"] == "click" and args.get("app") == self._app and args.get("element") in self._same)

    async def _settle(self, unit: _Unit) -> None:
        """Answers the brain once the model has called something, or has been quiet for long enough."""
        asked = self._asked
        if asked is None or asked.answer.done():
            for call in unit.calls:
                await self._refuse(call)
            return
        asked.said += unit.said
        asked.quiet = 0 if self._began else asked.quiet + 1
        if unit.calls:
            self._app = unit.calls[-1]["args"].get("app")
        if unit.calls or asked.quiet >= QUIET_UNITS:
            asked.answer.set_result(Reply(text=asked.said.strip(), calls=unit.calls, input_tokens=self._tokens))

    # --- the socket ---
    def _count(self, text: str) -> None:
        plain = sum(map(str.isascii, text))
        self._tokens += plain // 4 + len(text) - plain

    async def _send(self, kind: str, **fields: object) -> None:
        from websockets.exceptions import ConnectionClosed

        if self._ws is None:
            raise ConnectionClosedByModel(BROKE_OFF)
        try:
            await self._ws.send(json.dumps({"type": kind, **fields}, ensure_ascii=False))
        except ConnectionClosed:
            raise ConnectionClosedByModel(BROKE_OFF) from None

    async def _receive(self) -> dict:
        from websockets.exceptions import ConnectionClosed

        if self._ws is None:
            raise ConnectionClosedByModel(BROKE_OFF)
        try:
            message = json.loads(await self._ws.recv())
        except ConnectionClosed:
            raise ConnectionClosedByModel(BROKE_OFF) from None
        if message.get("type") in ("error", "session.closed"):
            raise ModelRefused(Message("failed.localRefused", status=_code(message)))
        return message

    async def _until(self, kind: str) -> None:
        while (await self._receive()).get("type") != kind:
            pass


def _address(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = "127.0.0.1" if parts.hostname == "localhost" else parts.hostname or ""
        port = parts.port or 80
        if parts.scheme == "ws" and "@" not in parts.netloc and ipaddress.ip_address(host).is_loopback:
            return urlunsplit(("ws", f"[{host}]:{port}" if ":" in host else f"{host}:{port}", parts.path, "", ""))
    except ValueError:
        pass
    raise ConfigError(Message("failed.localOnly", variable=URL_VARIABLE))


def _as_floats(pcm16: bytes) -> str:
    return base64.b64encode(array("f", (sample / 32768 for sample in array("h", pcm16))).tobytes()).decode()


def _after(shown: dict[int, str], text: str) -> dict[int, str]:
    """The window's controls once ``text`` is known: a whole list takes the place of the last one, a list of changes adds to it."""
    kind = _TREE.search(text)
    if kind is None or kind[1] == "unchanged":
        return shown
    listed = {int(number): words.strip() for number, words in _CONTROL.findall(text)}
    if kind[1] == "full":
        return listed
    gone = {int(number) for numbers in _REMOVED.findall(text) for number in re.findall(r"\d+", numbers)}
    return {number: words for number, words in {**shown, **listed}.items() if number not in gone}


def _arguments(given: object) -> dict:
    """The server gives an object, or its JSON text. Anything else is no arguments, which the brain sends back."""
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            return {}
    return given if isinstance(given, dict) else {}


def _code(message: Mapping[str, object]) -> str:
    """An error's code. Its sentence may repeat the conversation, so it goes nowhere."""
    error = message.get("error")
    named = error if isinstance(error, dict) else message
    code = str(named.get("code") or named.get("reason") or "")
    return code if _CODE.fullmatch(code) else "error"
