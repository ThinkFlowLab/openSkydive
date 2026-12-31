"""Stand-ins for the jiuwen agent's tests: a scripted model server and a driver connection that records calls."""

import asyncio
import json
import sys
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from openskydive_bridge.ask_first import DELETES, PAYS, task_question

sys.path.append(str(Path(__file__).resolve().parents[2] / "qa" / "live"))

from local_server import LocalServer  # noqa: E402


CONTEXT_FULL = "This model's maximum context length is 128000 tokens. However, your messages resulted in 131072 tokens."


def tool_reply(*calls: tuple[str, dict]) -> dict:
    """A model reply that calls these tools in order."""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            for i, (name, args) in enumerate(calls)
        ],
    }


def text_reply(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _completion(message: dict, finish: str, tokens: int = 1) -> dict:
    return {"id": "scripted", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": tokens, "completion_tokens": 1, "total_tokens": tokens + 1}}


class ScriptedModel:
    """An OpenAI-compatible endpoint that answers each request with the next reply of its script.

    ``delay`` holds every answer that long, for stops in the middle of a model call. ``window`` is the longest
    request, in bytes, that it reads: a longer one is refused as a provider refuses a conversation past its limit.
    The questions beside the work (ask_first.py) are no turn of the script: ``beside`` has them, and each is answered
    that a step may, and that this one does not, delete for good or pay.
    """

    def __init__(self, replies: list[dict | Callable[[dict], dict]], delay: float = 0.0, *, max_bytes: int | None = None,
                 window: int | None = None):
        self.replies = list(replies)
        self.delay = delay
        self.requests: list[dict] = []
        self.beside: list[str] = []
        self.sizes: list[int] = []
        self.tokens = lambda: 1
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                return

            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(size))
                if answer := owner._beside(request):
                    self._answer(200, _completion(text_reply(answer), "stop"))
                    return
                owner.sizes.append(size)
                owner.requests.append(request)
                if max_bytes is not None and size > max_bytes:
                    self.send_error(413, "REQUEST ENTITY TOO LARGE")
                    return
                if window is not None and size > window:
                    self._answer(400, {"error": {"code": "context_length_exceeded", "message": CONTEXT_FULL}})
                    return
                time.sleep(owner.delay)
                message = owner.replies.pop(0) if owner.replies else text_reply("Done.")
                if callable(message):
                    message = message(request)
                finish = "tool_calls" if message.get("tool_calls") else "stop"
                self._answer(200, _completion(message, finish, owner.tokens()))

            def _answer(self, status: int, reply: dict) -> None:
                body = json.dumps(reply).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    return  # the client hung up: a stopped run

        self._server = LocalServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _beside(self, request: dict) -> str:
        """The answer to a question beside the work, "" to a turn of it."""
        said = [message.get("content") for message in request.get("messages", [])]
        question = said[-1] if said and isinstance(said[-1], str) and not request.get("tools") else ""
        answer = ("might" if question.startswith(task_question([]).split("\n")[0])
                  else '{"step": "no"}' if DELETES in question and PAYS in question else "")
        if answer:
            self.beside.append(question)
        return answer

    @property
    def env(self) -> dict[str, str]:
        base = f"http://127.0.0.1:{self._server.server_port}/v1"
        # No run logs in the user's folder from tests; a test that wants them names a folder.
        # No local model either, whatever this machine has: a test that wants one puts in a stand-in.
        return {"OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_API_BASE": base, "OPENSKYDIVE_MODEL": "m",
                "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off"}

    def close(self) -> None:
        self._server.shutdown()


class Turn:
    async def run(self, awaitable):
        return await awaitable


class Connection:
    """In place of the MCP connection to the driver: records each call and answers from ``answer``; the bridge's
    own resets of the worker (computer_use_reset at a task's end, a pause or a stop) are counted in ``resets``."""

    def __init__(self, answer=None, delay: float = 0.0):
        self.calls: list[tuple[str, dict]] = []
        self.resets = 0
        self.forgot: list = []  # what each task's end had the worker forget
        self.answer = answer or (lambda name, inputs: "ok")
        self.delay = delay
        self.session = None

        # Apply the SDK's final dispatch check before any simulated driver (including overrides) acts.
        respond = self.call

        async def dispatch(name, inputs, *, before_dispatch=None):
            if before_dispatch is not None and not before_dispatch():
                from mcp.types import CallToolResult
                return CallToolResult(isError=True, content=[], _meta={"computer-use": {"scriptDispatched": False}})
            return await respond(name, inputs)

        self.call = dispatch

    async def call(self, name: str, inputs: dict):
        from mcp.types import CallToolResult, TextContent

        if name == "computer_use_reset" and not inputs:
            self.resets += 1
            return CallToolResult(isError=False, content=[TextContent(type="text", text="Execution session reset.")])
        if "_forget" in inputs:
            self.forgot.append(inputs["_forget"])
            return CallToolResult(isError=False, content=[])
        self.calls.append((name, dict(inputs)))
        await asyncio.sleep(self.delay)
        reply = self.answer(name, inputs)
        error = isinstance(reply, Exception)
        texts = reply if isinstance(reply, list) else [str(reply)]  # a list: the reply's text blocks
        return CallToolResult(isError=error, content=[TextContent(type="text", text=text) for text in texts])

    @asynccontextmanager
    async def activity_turn(self):
        yield Turn()

    async def start(self) -> None:
        self.started = getattr(self, "started", 0) + 1

    async def cancel_current(self) -> None:
        return

    async def close(self) -> None:
        return
