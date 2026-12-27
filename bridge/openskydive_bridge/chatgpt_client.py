"""openJiuwen's OpenAI client on a person's ChatGPT plan: the Responses API, with an hour's token from the app.

openJiuwen has the Responses API, but leaves the pictures of tool answers out, takes a stream that broke off for a whole
answer and loses why OpenAI ended one. It also cannot change its key between two calls.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Iterator, Mapping
from typing import cast

import httpx
from openjiuwen.core.foundation.llm import AssistantMessage, AssistantMessageChunk, OpenAIModelClient
from openjiuwen.core.foundation.llm.utils.request_sanitizer import clean_unicode
from openjiuwen.core.foundation.llm.utils.responses_transport import OpenAIAccountResponsesTransport
from openjiuwen.core.foundation.llm.utils.responses_utils import ResponsesStreamParser, build_headers
from socksio.exceptions import SOCKSError  # comes with httpx[socks], which lets it through as it is

from .failure import causes, message_in
from .messages import Message
from .model_config import CHATGPT_CLIENT
from .model_proxy import direct
from .plan_access import PlanAccess
from .sse import events

_LOG = logging.getLogger(__name__)
CONNECT_S = 30.0
KEPT_S = 60.0  # how long a connection waits for the next step, as openJiuwen has it for its other clients
WAITS_S = (2.0, 15.0)  # before a call is made again: OpenAI was not there or too busy, or the connection broke
# What may be sent, of all that openJiuwen puts in a request: this address refuses a request with any other setting of its.
SENT = frozenset({"model", "tools", "tool_choice", "parallel_tool_calls"})
# OpenAI's codes (https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery, read 2026-12-26).
TOLD = {
    "subscription_sharing_usage_limit_exceeded": "limit", "subscription_sharing_user_not_eligible": "notEligible",
    "subscription_sharing_usage_unavailable": "unavailable", "subscription_sharing_user_unavailable": "unavailable",
    "subscription_sharing_unsupported_capability": "unsupported", "subscription_sharing_route_not_supported": "unsupported",
    "subscription_sharing_invalid_user": "notAccepted", "chatpass_v2_scope_not_authorized": "planOff",
    "chatpass_v2_invalid_authorization_context": "planOff",
    # Codes and types of OpenAI's servers (https://developers.openai.com/api/docs/guides/error-codes, read 2026-12-26).
    "server_is_overloaded": "unavailable", "slow_down": "unavailable", "rate_limit_exceeded": "unavailable",
    "server_error": "unavailable", "service_unavailable_error": "unavailable",
}
STATUSES = {401: "notAccepted", 403: "notAllowed", 408: "unavailable", 500: "unavailable"}  # for an answer without one of those codes
_CODE = re.compile(r"[\w.-]{1,80}")
Json = dict[str, object]


class PlanRefused(RuntimeError):
    """OpenAI refused the call for a reason of the plan. ``told``: which sentence of ``chatgpt`` says it."""

    def __init__(self, told: str, model: str, what: str):
        super().__init__(Message(f"chatgpt.{told}", **({"model": model, "what": what} if told == "unsupported" else {})))
        self.told = told


class Refused(RuntimeError):
    """Any other refusal, in OpenAI's words: failure.py and screenshot_budget.py know what follows from them."""

    def __init__(self, status: int, body: object):
        said = message_in(body)
        super().__init__(f"HTTP {status}: {said}" if status != 200 else said or Message("chatgpt.unavailable"))
        self.status_code = status
        self.body = body


class BrokeOff(ConnectionError):
    """There was no connection, or it ended before the answer did."""


def refusal(status: int, body: object, model: str) -> RuntimeError:
    """``status``: 200 for a reply that OpenAI ended itself."""
    match body:
        case {"error": {**error}}:
            code, kind, param = (str(error.get(name) or "") for name in ("code", "type", "param"))
        case _:
            code = kind = param = ""
    _LOG.warning("OpenAI refused a call on the ChatGPT plan: HTTP %d, code %s", status, code if _CODE.fullmatch(code) else "none")
    told = TOLD.get(code) or TOLD.get(kind) or STATUSES.get(min(status, 500))  # all from 500 on are the server's
    return PlanRefused(told, model, param or code) if told else Refused(status, body)


def refusal_in(event: Json, model: str) -> RuntimeError | None:
    """Why OpenAI ended a reply that it had begun, when this event of the stream says so."""
    match event.get("type"):
        case "response.failed":
            return refusal(200, event.get("response"), model)
        case "error":
            return refusal(200, event if isinstance(event.get("error"), dict) else {"error": event}, model)
    return None


class PlanTransport(OpenAIAccountResponsesTransport):
    """Kept from call to call, and its connection with it."""

    def _make_client(self) -> httpx.AsyncClient:
        transport = httpx.AsyncHTTPTransport(verify=self._verify, proxy=self._proxy, limits=httpx.Limits(keepalive_expiry=KEPT_S))
        return httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds, connect=CONNECT_S), transport=transport)

    async def stream_response(self, *, body: Json, access_token: str, model_name: str | None = None, session_id: str | None = None,
                              extra_headers: dict[str, str] | None = None) -> AsyncIterator[AssistantMessageChunk]:
        model = str(body["model"])
        try:
            async for chunk in self._chunks(model, body, build_headers(access_token=access_token, extra_headers=extra_headers)):
                yield chunk
        except httpx.ReadTimeout as error:  # not asked again: it has waited for minutes, and the plan may count the call
            raise RuntimeError(Message("chatgpt.unavailable")) from error
        except (httpx.TransportError, SOCKSError) as error:
            raise BrokeOff(Message("chatgpt.unreached")) from error

    async def _chunks(self, model: str, body: Json, headers: dict[str, str]) -> AsyncIterator[AssistantMessageChunk]:
        parser, ended = ResponsesStreamParser(model_name=model), False
        client = await self._get_client()
        async with client.stream("POST", self._responses_url(), json={**body, "stream": True}, headers=headers) as response:
            if response.status_code != 200:
                raise refusal(response.status_code, _json(await response.aread()), model)
            async for event in events(response):
                if (why := refusal_in(event, model)) is not None:
                    raise why
                ended = ended or event.get("type") in ("response.completed", "response.incomplete")
                if (chunk := parser.parse(event)) is not None:
                    yield chunk
        if not ended:
            raise BrokeOff(Message("chatgpt.brokeOff"))


class ChatGPTClient(OpenAIModelClient):
    # openJiuwen registers the class under this name when it is defined, so import this module before the model.
    __client_name__ = [CHATGPT_CLIENT]
    _access: PlanAccess
    _token = ""
    _transport: PlanTransport | None = None

    def use(self, access: PlanAccess) -> None:
        self._access = access

    async def invoke(self, messages: object, **asked: object) -> AssistantMessage:
        """Nothing of a reply is given before it is whole, so that a call which broke off can be made again."""
        tries = _Tries(self._access)
        while True:
            token = self._token = await self._access.token()
            try:
                return await super().invoke(messages, **asked)
            except Exception as error:  # noqa: BLE001 - raised again unless one more try may help
                failed = error
            await tries.after(failed, token)

    async def stream(self, messages: object, **asked: object) -> AsyncIterator[AssistantMessageChunk]:
        """Made again only before its first piece."""
        tries = _Tries(self._access)
        while True:
            token = self._token = await self._access.token()
            begun = False
            try:
                async for chunk in super().stream(messages, **asked):
                    begun = True
                    yield chunk
                return
            except Exception as error:  # noqa: BLE001 - as above
                if begun:
                    raise
                failed = error
            await tries.after(failed, token)

    def _resolved_api_key(self) -> str:
        return self._token

    def _build_responses_request_body(self, **asked: object) -> Json:
        body = cast(Json, super()._build_responses_request_body(**asked))
        instructions, items = conversation(self._convert_messages_to_dict(asked["messages"]))
        effort = cast(Json, body.get("reasoning") or {}).get("effort")  # some versions of openJiuwen add a mode of their own
        if tools := cast(list[Json], body.get("tools")):  # OpenAI may make every field of a tool required otherwise
            body["tools"] = [{"strict": False, **tool} for tool in tools]
        return {**{name: value for name, value in body.items() if name in SENT}, **({"reasoning": {"effort": effort}} if effort else {}),
                "instructions": clean_unicode(instructions), "input": clean_unicode(items), "store": False}

    def _make_responses_transport(self, *, timeout: float | None) -> PlanTransport:
        if self._transport is None:
            made = super()._make_responses_transport(timeout=timeout)
            self._transport = PlanTransport(base_url=made.base_url, timeout_seconds=made.timeout_seconds, verify=made._verify,
                                            proxy=None if direct(made.base_url) else made._proxy)
        return self._transport


class _Tries:
    """Whether a call that failed is made once more: with another token after a refused one, and after a wait."""

    def __init__(self, access: PlanAccess):
        self._access = access
        self._waits = iter(WAITS_S)
        self._replaced = False

    async def after(self, error: Exception, token: str) -> None:
        """Returns when it is to be made again. Called with no error at hand, which would be the cause of the one raised here."""
        told = next((cause.told for cause in causes(error) if isinstance(cause, PlanRefused)), "")
        if told == "notAccepted" and not self._replaced:
            self._replaced = True
            return self._access.refused(token)
        lost = next((cause for cause in causes(error) if isinstance(cause, BrokeOff)), None)
        if told != "unavailable" and lost is None:
            raise error
        wait = next(self._waits, None)
        if wait is not None:
            return await asyncio.sleep(wait)
        # The driver has three tries of its own for a lost connection (install_stream_retry), and knows one by its class.
        raise error if lost is None else RuntimeError(lost.args[0])


def conversation(messages: list[Json]) -> tuple[str, list[Json]]:
    """The first system messages as instructions, and the rest in its order: a later one stays in its place, so that what the
    model has read before it is the same. The pictures of tool answers follow the last answer, as the API takes none in them."""
    first = next((at for at, message in enumerate(messages) if message["role"] != "system"), len(messages))
    items: list[Json] = []
    pictures: list[Json] = []
    for message in messages[first:]:
        role, parts = message["role"], list(_parts(message.get("content")))
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": _text(parts)})
            pictures += [part for part in parts if part["type"] == "input_image"]
            continue
        items, pictures = [*items, *_said("user", pictures)], []
        if role == "assistant":
            items += _said(role, [{"type": "output_text", "text": _text(parts)}] if _text(parts) else [])
            items += [{"type": "function_call", "call_id": call["id"], **cast(Json, call["function"])}
                      for call in cast(list[Json], message.get("tool_calls") or [])]
        else:
            items += _said("developer" if role == "system" else "user", parts)
    return "\n\n".join(_text(list(_parts(message.get("content")))) for message in messages[:first]), [*items, *_said("user", pictures)]


def _said(role: str, parts: list[Json]) -> list[Json]:
    return [{"role": role, "content": parts}] if parts else []


def _parts(content: object) -> Iterator[Json]:
    for part in content if isinstance(content, list) else [content]:
        match part:
            case str(text) | {"type": "text", "text": str(text)} if text:
                yield {"type": "input_text", "text": text}
            case {"type": "image_url", "image_url": {"url": str(url)} | str(url)}:
                yield {"type": "input_image", "image_url": url}


def _text(parts: list[Json]) -> str:
    return "\n".join(str(part["text"]) for part in parts if part["type"] == "input_text")


def _json(answer: bytes) -> object:
    try:
        return json.loads(answer)
    except ValueError:
        return None
