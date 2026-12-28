"""Reads the shapes openJiuwen hands back: tool arguments and invoke results."""

import json
from dataclasses import dataclass
from typing import Any, Mapping

from .messages import Message

PLAIN_ANSWER = Message("done.done")
PLAIN_FAILURE = Message("failed.agentFailed")


class AgentFailed(RuntimeError):
    """The agent returned an error instead of an answer."""


class NothingSent(AgentFailed):
    """The one change that the agent was to make was not sent."""


@dataclass(frozen=True)
class Call:
    """A computer_use call read from its arguments, which are what runs if it is allowed."""

    title: str
    code: str
    arguments: Mapping[str, object]


def read_call(arguments: object) -> Call | None:
    """The computer_use call these arguments make, or None when they cannot be read as one."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return None
    if not isinstance(arguments, dict) or not isinstance(arguments.get("code"), str):
        return None
    title = arguments.get("title")
    return Call(title if isinstance(title, str) else "", arguments["code"], arguments)


def argument_names(arguments: object) -> list[str]:
    """The names of a call's arguments, also of one that is no computer_use call; none when they cannot be read."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return []
    return [str(name) for name in arguments] if isinstance(arguments, dict) else []


def as_sent(call: Call, sent: object) -> object:
    """The call's checked arguments in the form they were sent: JSON text or a mapping."""
    return json.dumps(dict(call.arguments), ensure_ascii=False) if isinstance(sent, str) else dict(call.arguments)


def answer_text(result: Any) -> str:
    """The final answer of an invoke result; an error result raises AgentFailed."""
    if isinstance(result, dict):
        output = result.get("output")
        text = output.strip() if isinstance(output, str) else ""
        if result.get("result_type") == "error":
            raise AgentFailed(text or PLAIN_FAILURE)
        return text or PLAIN_ANSWER
    return (result.strip() if isinstance(result, str) else "") or PLAIN_ANSWER
