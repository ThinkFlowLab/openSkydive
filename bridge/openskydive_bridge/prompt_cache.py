"""Warm the provider's prompt cache before a likely task once it may have expired.

Every step's request starts with the same head: the system message and the tools (about 20 thousand tokens). The
provider keeps it cached for a few minutes (Anthropic: 5); a task after a longer pause reads it anew, which on
2026-12-22 took about 1.2 s longer to the first token for a 30 thousand-token head (Haiku 5.5 through OpenRouter,
3 cold/warm pairs, scratchpad cachetest). When the user starts speaking with no task running, and the last call was
long enough ago that the cache may be gone, ``CacheKeeper.prime`` sends that head once more, as it was last sent,
with "." and one output token: the task the sentence may start then reads it from the cache.

What it sends is only what every task sends first, through the same model and provider: no request, no screen,
nothing of an earlier task. Nothing is sent before the first task (there is no head yet), during a task, or twice
at once; a failed warming is logged and changes nothing.
"""

import asyncio
import logging
import time

_LOG = logging.getLogger(__name__)

# Prime once the cache may have expired: providers keep it about 5 minutes after its last use.
PRIME_AFTER_S = 240.0


def _role(message) -> str | None:
    return message.get("role") if isinstance(message, dict) else getattr(message, "role", None)


class CacheKeeper:
    """Remembers the head of the last request a model sent, and sends it again when asked and the cache may be gone."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._model = None
        self._head = None  # (system message, tools) as last sent
        self._last: float | None = None
        self._priming: asyncio.Task | None = None

    def install(self, model) -> None:
        """Watch every request of ``model`` (both openJiuwen client paths)."""
        self._model = model
        client = model._client
        invoke, stream = client.invoke, client.stream

        async def seen_invoke(messages, **kwargs):
            self._seen(messages, kwargs)
            return await invoke(messages=messages, **kwargs)

        async def seen_stream(messages, **kwargs):
            self._seen(messages, kwargs)
            async for chunk in stream(messages=messages, **kwargs):
                yield chunk

        client.invoke, client.stream = seen_invoke, seen_stream

    def _seen(self, messages, kwargs) -> None:
        self._last = self._clock()
        # A task's request: one with the tools (a compaction call has another system message and none).
        if messages and _role(messages[0]) == "system" and kwargs.get("tools"):
            self._head = (messages[0], kwargs.get("tools"))

    def prime(self) -> asyncio.Task | None:
        """Send the head again, if there is one, the cache may have expired, and no warming is under way; the task
        doing it, or None."""
        if self._model is None or self._head is None or (self._priming is not None and not self._priming.done()):
            return None
        if self._last is not None and self._clock() - self._last < PRIME_AFTER_S:
            return None
        self._last = self._clock()
        self._priming = asyncio.ensure_future(self._send())
        return self._priming

    async def _send(self) -> None:
        from openjiuwen.core.foundation.llm import UserMessage

        system, tools = self._head
        started = time.monotonic()
        try:
            await self._model.invoke([system, UserMessage(content=".")], tools=tools, max_tokens=1)
        except Exception as error:  # noqa: BLE001 - a warming that fails changes nothing
            _LOG.info("Warming the prompt cache failed: %s", type(error).__name__)
            return
        _LOG.info("Warmed the prompt cache in %d ms", (time.monotonic() - started) * 1000)
