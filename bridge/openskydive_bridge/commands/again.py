"""The words for running the last command without a model once more."""

from ..instant import whole_command
from .shortcut import sentence

_MORE = r"(?:again|once more|one more time)"
_AGAIN = sentence(rf"(?:do (?:it|that|this) )?{_MORE}", r"repeat (?:it|that)", r"再(?:来|做|执行)?一[次遍]", r"重复一[次遍]")


def asks_again(text: str) -> bool:
    return _AGAIN.fullmatch((whole_command(text) or "").casefold()) is not None
