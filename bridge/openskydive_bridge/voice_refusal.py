"""Why a voice provider refused to answer, for the person: read from the provider's own error codes. Its message may name
the account, so that is never shown or logged."""
from __future__ import annotations

from collections.abc import Mapping

from .messages import Message

NO_CREDIT, TOO_MANY = "no_credit", "too_many_requests"  # also what the run log says
REFUSALS = frozenset({NO_CREDIT, TOO_MANY})
_WHY = {
    ("openai", NO_CREDIT): Message("voiceLink.openaiNoCredit"),
    ("openai", TOO_MANY): Message("voiceLink.openaiLimited"),
    ("openrouter", NO_CREDIT): Message("voiceLink.openrouterNoCredit"),
    ("openrouter", TOO_MANY): Message("voiceLink.openrouterLimited"),
    ("qwen", NO_CREDIT): Message("voiceLink.qwenNoCredit"),
    ("qwen", TOO_MANY): Message("voiceLink.qwenLimited"),
    ("gemini", TOO_MANY): Message("voiceLink.geminiLimited"),
}
_WAIT_ZH = "暂时限制了请求次数。请等一分钟再说一遍。"
_CHINESE = {
    "voiceLink.openaiNoCredit": "你的 OpenAI 账户没有余额了，或已达到消费上限。请在 platform.openai.com 查看 Billing。",
    "voiceLink.openaiLimited": f"OpenAI {_WAIT_ZH}",
    "voiceLink.openrouterNoCredit": "你的 OpenRouter 账户没有余额了。请在 openrouter.ai/settings/credits 充值。",
    "voiceLink.openrouterLimited": f"OpenRouter {_WAIT_ZH}",
    "voiceLink.qwenNoCredit": "你的阿里云账户已欠费。请在“费用与成本”中付清，等几分钟再试。",
    "voiceLink.qwenLimited": f"阿里云{_WAIT_ZH}",
    "voiceLink.geminiLimited": "你的 Gemini 密钥已达到配额。请等一分钟，或在 Google AI Studio 查看配额和账单。",
}
_LIMITED = dict.fromkeys(("rate_limit_exceeded", "slow_down"), TOO_MANY)
# Read 2026-12-23: developers.openai.com/api/docs/guides/error-codes, openrouter.ai/docs/api/reference/errors-and-debugging,
# help.aliyun.com/en/model-studio/error-code-start. OpenAI gives each of its credit and spending codes the type
# ``insufficient_quota``; at Alibaba that code is a request quota.
_CODES: Mapping[str, Mapping[str, str]] = {
    "openai": {**_LIMITED, "insufficient_quota": NO_CREDIT},
    "openrouter": {**_LIMITED, "402": NO_CREDIT, "429": TOO_MANY},
    "qwen": {**dict.fromkeys(("Throttling", "Throttling.RateQuota", "Throttling.AllocationQuota", "insufficient_quota"), TOO_MANY),
             "Arrearage": NO_CREDIT},
}


class Refused(ConnectionError):
    """The provider ended a connection for a reason it named; its text is the kind alone."""


def refusal(provider: str, error: object) -> str:
    """The kind of refusal an ``error`` object names, by its ``code`` or else its ``type``; "" for any other."""
    if not isinstance(error, Mapping):
        return ""
    kinds = _CODES[provider]
    return kinds.get(str(error.get("code"))) or kinds.get(str(error.get("type"))) or ""


def provider_error(provider: str, error: object) -> ConnectionError:
    """What ends a connection whose server sent ``error``."""
    kind = refusal(provider, error)
    return Refused(kind) if kind else ConnectionError("provider error")


def error_in(event: Mapping) -> object:
    """The error a server's message carries, or None. Alibaba also sends the bare error, with no ``type``."""
    if event.get("type") == "error":
        return event.get("error") or event
    return event if "type" not in event and "code" in event else None


def failed_reply(provider: str, response: Mapping | None) -> str:
    """The kind of refusal that ended a reply (its ``response.done``); "" for any other end."""
    if response is None or response.get("status") != "failed":
        return ""
    details = response.get("status_details")
    return refusal(provider, details.get("error") if isinstance(details, Mapping) else None)


def closed_because(error: Exception) -> str:
    """What is said of a connection that ended with ``error``: its kind only, the message may name the request."""
    return str(error) if isinstance(error, Refused) else type(error).__name__


def in_chinese(reason: str) -> str:
    """The same reason for a person who speaks Chinese; any other text as it is."""
    return reason.worded(_CHINESE[reason.code]) if isinstance(reason, Message) and reason.code in _CHINESE else reason


def why(provider: str, kind: str) -> str:
    """What the person is told; "" when the provider named no reason they can act on."""
    return _WHY.get((provider, kind), "")
