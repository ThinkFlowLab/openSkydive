"""The JSON events of a streamed answer (server-sent events)."""

import json
from collections.abc import AsyncIterator

import httpx


async def events(response: httpx.Response) -> AsyncIterator[dict]:
    """The stream's JSON events. Lines end at a newline only: httpx's own reader also cuts at U+2028 inside a text."""
    rest = b""
    async for chunk in response.aiter_bytes():
        *lines, rest = (rest + chunk).split(b"\n")
        for line in lines:
            data = line.removeprefix(b"data:").strip()
            if line.startswith(b"data:") and data != b"[DONE]":
                yield json.loads(data)
