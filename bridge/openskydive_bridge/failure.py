"""Why a run failed, in a sentence a person can act on.

openJiuwen wraps provider errors (bad key, no credits) in its own error whose text may be
just its class name, so the whole chain of causes is read.
"""

import os
import re
import sys
from collections.abc import Iterator

from .messages import Message, sentence_of
from .openjiuwen_shapes import AgentFailed
from .redact import Redactor

PLAIN_FAILURE = Message("failed.agentStopped")
CONTEXT_FULL = Message("failed.contextFull")
SAID_KEEP = 300  # characters of a provider's explanation that are shown
_ADDRESS = re.compile(r"https?://\S+?(?=[\s,;)]|$)")
_HTTP_413 = re.compile(
    r"""\b(?:HTTP(?:/\d(?:\.\d)?)?|status(?:[ _]code)?|error code|client error)\s*[:=]?\s*['"]?413\b"""
    r"|\b413\s+(?:(?:payload|content|request(?: entity)?) too large|client error)\b", re.I,
)


def _status(code: int) -> str:
    """The code as a number of its own: not the end of "140,429 tokens" or of a request id."""
    return rf"(?<![\w,]){code}(?![\d,]*\d)\b"


# (pattern, reason). The first match in any message of the chain wins.
_KNOWN = (
    (
        re.compile(_status(402) + r"|more credits|insufficient (credits|funds|balance)|payment required", re.I),
        Message("failed.noCredits"),
    ),
    (
        re.compile(_status(401) + r"|no auth credentials|user not found|invalid.{0,20}api key|incorrect api key|unauthori[sz]ed", re.I),
        Message("failed.keyRefusedMac" if sys.platform == "darwin" else "failed.keyRefused"),
    ),
    (re.compile(_status(429) + r"|rate.?limit|too many tokens.{0,40}(wait|per (minute|hour|day))", re.I), Message("failed.busy")),
    # The conversation outgrew the model's window (docs/jiuwen-agent.md): providers say it in their own words, often
    # inside a plain "400 Bad Request" whose text is only the URL. The phrases are openJiuwen's own overflow test's and a
    # few more. HintRail shortens the conversation for them, so none may fit an error that this does not help.
    (
        re.compile(r"context.?(length|window)|context (size|limit)|maximum (context|prompt length)|"
                   r"(?<![\w.])(prompt|input) (is )?too long|"
                   r"too many tokens|range of input length|exceeded model token limit|"
                   r"(?<![\w.])(prompt|input)(?![\w.])[^.]{0,60}exceeds (the )?max(imum)? (length|number of tokens)", re.I),
        CONTEXT_FULL,
    ),
    (
        re.compile(r"\b404\b.{0,40}(model|endpoint)|no endpoints found|model.{0,20}not (found|exist)", re.I),
        Message("failed.notAvailable"),
    ),
    # The texts can have only the status and the address of the model call: Google answers so for a model it does not
    # offer to this key (issue 336), and a custom server for a wrong address.
    (
        re.compile(r"\b404 not found\b.{0,20}https?://\S+/(chat/completions|messages|responses)\b", re.I),
        Message("failed.notOffered"),
    ),
    # A model that checks thinking blocks, without that setting: its name was not recognised.
    (
        re.compile(r"signature.{0,40}thinking.{0,80}bound to a different conversation", re.I | re.S),
        Message("failed.reasoningRefused"),
    ),
    # The setting that lets Anthropic drop outdated thinking (model_config.DROP_OUTDATED_THINKING) was refused:
    # its beta was withdrawn or renamed.
    (
        re.compile(r"thinking-binding-controls|block_binding|prefix_mismatch_behavior.{0,40}(not permitted|invalid|unknown)", re.I),
        Message("failed.thinkingRefused"),
    ),
)


def causes(error: BaseException) -> Iterator[BaseException]:
    """The error and everything that caused it, outermost first."""
    seen = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def is_payload_too_large(error: BaseException) -> bool:
    """Prefer the HTTP status over a wrapper's text. A size complaint alone cannot justify a retry."""
    matched = False
    for cause in causes(error):
        status = getattr(cause, "status_code", None)
        if status is None:
            status = getattr(getattr(cause, "response", None), "status_code", None)
        if status is not None:
            return status in (413, "413")
        if _HTTP_413.search(_ADDRESS.sub("", str(cause))):
            matched = True
    return matched


def message_in(body: object) -> str:
    """The message of an error body, in the shapes model servers use; Google puts the error in a list."""
    match body[0] if isinstance(body, list) and body else body:
        case {"error": {"message": str(message)}} | {"error": str(message)} | {"detail": str(message)}:
            return message
        case {"detail": [{"msg": str(message)}, *_]} | {"message": str(message)}:
            return message
    return ""


def _said(error: BaseException) -> str:
    """The provider's explanation from the error's body, on one line: the texts of the chain can lack it."""
    scrub = Redactor.from_env(os.environ).scrub
    for cause in causes(error):
        # Scrubbed before the cut: half a key would pass redact.py.
        said = " ".join(scrub(message_in(getattr(cause, "body", None))).split())[:SAID_KEEP]
        if said:
            return said
    return ""


def _first_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else ""


def _most_specific(messages: list[str], said: str) -> str:
    """The first line of the innermost message that says more than its class, or the explanation that line lacks."""
    lines = (_first_line(text) for text in reversed(messages))
    line = next((line for line in lines if line and not re.fullmatch(r"\w*(Error|Exception)", line)), PLAIN_FAILURE)
    return line if said in " ".join(line.split()) else said


def _in_detail(reason: Message, text: str, said: str) -> Message:
    """The reason with what the error adds to it: where to buy credits, or the provider's explanation."""
    if reason.code == "failed.noCredits" and (address := _ADDRESS.search(text)):
        return Message("failed.noCreditsAt", address=address.group(0))
    if reason.code in ("failed.notAvailable", "failed.notOffered") and said:
        return Message(f"{reason.code}Said", said=said)
    return reason


def reason_for(error: BaseException) -> str:
    if isinstance(error, AgentFailed) and isinstance(told := sentence_of(error), Message):
        return told  # an agent chose this sentence: what a driver or a library said below it picks no other
    if is_payload_too_large(error):
        return Message("failed.tooLarge")
    said = _said(error)
    messages = [str(cause) for cause in causes(error)]
    for pattern, reason in _KNOWN:
        for text in messages:
            if pattern.search(text):
                return _in_detail(reason, text, said)
    # The bridge's own sentence says what to do; what a library said below it does not.
    own = (words for words in map(sentence_of, causes(error)) if isinstance(words, Message))
    return next(own, None) or _most_specific(messages, said)


def is_context_full(error: BaseException) -> bool:
    """Whether a shorter conversation would help: not so for a rate limit or HTTP 413, whose text can say the same."""
    return reason_for(error) == CONTEXT_FULL
