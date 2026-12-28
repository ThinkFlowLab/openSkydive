"""Settings' Test connection: opens one session with a cloud voice, as Cloud voice does, and closes it. No sound is sent.

What the person reads is our own text. The provider's may name the account, so only its code goes on, when it is one."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Iterator, Mapping
from urllib.request import getproxies

from .live_port import INSTRUCTIONS, LiveEvent, ServerError
from .messages import Message, sentence_of, with_says
from .model_config import ConfigError
from .realtime_backend import create_backend
from .voice_refusal import NO_CREDIT, TOO_MANY, refusal
from .voice_refusal import why as refused_because

LIMIT_S = 35.0  # the handshake and the setup have 15 s each
NAMES = {"gemini": "Gemini", "openai": "OpenAI", "openrouter": "OpenRouter", "qwen": "DashScope", "asr-chat": "Local ASR + Chat"}
BAD_KEY, NO_ACCESS, TIMED_OUT = "bad_key", "no_access", "timeout"
# HTTP statuses, and the codes for a refused key; ``voice_refusal`` knows each provider's codes for credit and limits.
KINDS = {**dict.fromkeys(("401", "403", "invalid_api_key", "InvalidApiKey"), BAD_KEY), "402": NO_CREDIT, "429": TOO_MANY}
# Alibaba's own codes for access, and its 403, which a wrong workspace ID can cause as well as the key.
QWEN_ACCESS = frozenset({"403", "AccessDenied", "access_denied", "AccessDenied.Unpurchased", "Model.AccessDenied",
                         "Workspace.AccessDenied"})
CLOSING_WORDS = (("api key", BAD_KEY), ("quota", TOO_MANY))  # Gemini closes with a sentence and no code of its own


async def _ignore(_: LiveEvent) -> None:
    pass


async def problem(provider: str, env: Mapping[str, str]) -> str | None:
    """Why no session opens, in words for the person; None when one did."""
    if provider == "asr-chat":
        # Opening this backend only starts the local recognizer. Test the saved model directly.
        import httpx
        from .live_asr_chat import Reply, Server

        try:
            server = Server.of(env)
            async with asyncio.timeout(LIMIT_S), server.client(None, LIMIT_S) as client:
                response = await client.post(server.url, json={
                    "model": server.model, "messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1,
                })
                response.raise_for_status()
                Reply.of(response.json(), server)
        except httpx.HTTPStatusError as error:
            return Message("voiceLink.chatServer", why=f"HTTP {error.response.status_code}")
        except (TimeoutError, httpx.TimeoutException):
            return Message("voiceLink.late", provider=NAMES[provider])
        except Exception as error:  # noqa: BLE001 - server text and request details must stay out of errors
            return Message("voiceLink.chatServer", why=type(error).__name__)
        return None
    if provider == "qwen-omni":
        from .live_brain import BRAIN_PROMPT, BRAIN_TOOLS, QwenWire

        try:
            wire = QwenWire(env)
            async with asyncio.timeout(LIMIT_S):
                try:
                    await wire.open(BRAIN_PROMPT, BRAIN_TOOLS)
                finally:
                    await wire.close()
        except Exception as error:  # noqa: BLE001 - never echo a provider response
            return why("qwen", error)
        return None
    try:
        backend = create_backend(env, provider=provider)
        async with asyncio.timeout(LIMIT_S):
            await backend.open(INSTRUCTIONS, (), _ignore)
        await backend.close()
    except Exception as error:  # noqa: BLE001 - every way a connection fails ends in a sentence for the person
        return why(provider, error)
    return None


def _causes(error: BaseException | None) -> Iterator[BaseException]:
    while error is not None:
        yield error
        error = error.__cause__ or error.__context__


def _codes(error: BaseException) -> Iterator[str]:
    """The provider's code and the HTTP status, where this error has them. The code comes first: Alibaba answers an
    unpaid account with a 403 too, and only the code in its body tells that from a refused key."""
    if isinstance(error, ServerError):
        yield error.code
    response = getattr(error, "response", None)  # websockets' InvalidStatus
    status = getattr(response, "status_code", None)
    if status is None:
        return
    try:
        body = json.loads(getattr(response, "body", None) or b"")
    except (ValueError, RecursionError):
        body = None
    if isinstance(body, Mapping):
        yield ServerError(body).code
    yield str(status)


def _closing_kind(error: BaseException) -> str:
    said = getattr(getattr(error, "rcvd", None), "reason", "").lower()  # websockets' ConnectionClosed
    return next((kind for words, kind in CLOSING_WORDS if words in said), "")


def _kind_of_code(provider: str, code: str) -> str:
    if provider == "qwen" and code in QWEN_ACCESS:
        return NO_ACCESS
    return KINDS.get(code) or (refusal(provider, {"code": code}) if provider != "gemini" else "")  # Gemini has no codes


def kind(provider: str, error: BaseException) -> str:
    """Why no session opened, in one word of ours for the log; "" for a reason that is not known."""
    causes = list(_causes(error))
    named = (_kind_of_code(provider, code) for cause in causes for code in _codes(cause))
    known = next(filter(None, named), "") or next(filter(None, map(_closing_kind, causes)), "")
    return known or (TIMED_OUT if any(isinstance(cause, TimeoutError) for cause in causes) else "")


def _refused(provider: str, kind: str) -> str:
    """What is said of a refusal whose reason is known; "" for any other."""
    name = NAMES[provider]
    said = {
        BAD_KEY: Message("voiceLink.badKey", provider=name),
        NO_ACCESS: Message("voiceLink.noAccess", provider=name),
        NO_CREDIT: refused_because(provider, NO_CREDIT) or Message("voiceLink.noCredit", provider=name),
        TOO_MANY: Message("voiceLink.limited", provider=name),
    }
    return said.get(kind, "")


def _unanswered(provider: str, causes: list[BaseException]) -> str:
    proxied = "Proxy" if any(getproxies().get(scheme) for scheme in ("socks", "https", "http", "all")) else ""
    late = any(isinstance(cause, TimeoutError) for cause in causes)
    what = "late" if late else "unreachedRegion" if provider == "qwen" else "unreached"
    return Message(f"voiceLink.{what}{proxied}", provider=NAMES[provider])


def why(provider: str, error: Exception) -> str:
    if isinstance(error, ConfigError):
        return sentence_of(error)
    causes = list(_causes(error))
    if known := _refused(provider, kind(provider, error)):
        return known
    code = next((code for cause in causes for code in _codes(cause) if code), "")
    if not code:
        return _unanswered(provider, causes)
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", code):
        return Message("voiceLink.refusedCode", provider=NAMES[provider], code=code)
    return Message("voiceLink.refused", provider=NAMES[provider])


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m openskydive_bridge.voice_check")
    parser.add_argument("provider", choices=[*sorted(NAMES), "qwen-omni"])
    print(json.dumps(with_says({"problem": asyncio.run(problem(parser.parse_args(argv).provider, os.environ))}, str)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
