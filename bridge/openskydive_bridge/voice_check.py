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
from .model_config import ConfigError
from .realtime_backend import create_backend
from .voice_refusal import NO_CREDIT, TOO_MANY, refusal
from .voice_refusal import why as refused_because

LIMIT_S = 35.0  # the handshake and the setup have 15 s each
NAMES = {"gemini": "Gemini", "openai": "OpenAI", "openrouter": "OpenRouter", "qwen": "DashScope"}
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
        BAD_KEY: f"{name} refused the key. Paste a new one, or check that it may use this voice.",
        NO_ACCESS: f"{name} refused access. Check the workspace ID, and that your key may use this voice.",
        NO_CREDIT: refused_because(provider, NO_CREDIT) or f"Your {name} account has no credit left.",
        TOO_MANY: f"{name} is limiting your requests. Wait a minute and try again.",
    }
    return said.get(kind, "")


def _unanswered(provider: str, causes: list[BaseException]) -> str:
    proxied = any(getproxies().get(scheme) for scheme in ("socks", "https", "http", "all"))
    places = ["the proxy this computer uses"] * proxied + ["the network"]
    if any(isinstance(cause, TimeoutError) for cause in causes):
        return f"{NAMES[provider]} did not answer in time. Check {_listed(places)}{',' * proxied} and try again."
    if provider == "qwen":
        places += ["the region", "the workspace ID"]
    return f"Could not reach {NAMES[provider]}. Check {_listed(places)}."


def _listed(places: list[str]) -> str:
    return " and ".join(filter(None, (", ".join(places[:-1]), places[-1])))


def why(provider: str, error: Exception) -> str:
    if isinstance(error, ConfigError):
        return str(error)
    causes = list(_causes(error))
    if known := _refused(provider, kind(provider, error)):
        return known
    code = next((code for cause in causes for code in _codes(cause) if code), "")
    if not code:
        return _unanswered(provider, causes)
    shown = f" ({code})" if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", code) else ""
    return f"{NAMES[provider]} refused the connection{shown}."


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m openskydive_bridge.voice_check")
    parser.add_argument("provider", choices=[*sorted(NAMES), "qwen-omni"])
    print(json.dumps({"problem": asyncio.run(problem(parser.parse_args(argv).provider, os.environ))}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
