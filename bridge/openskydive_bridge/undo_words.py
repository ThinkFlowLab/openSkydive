"""The sentences that ask to put back what the last request typed. Only a whole sentence counts: every other one, also a
question or one that names what to undo, goes to the agent."""

import re

from .live_voice import now_said

_ENGLISH = re.compile(
    r"(?:(?:(?:ok|okay|oh|please)\b,?|no,) )*"
    r"(?:undo(?: (?:that|it|this|what you(?: just)? did|(?:your|the) last change))?|revert (?:that|it)|take that back"
    r"|change (?:that|it) back|put (?:that|it) back(?: (?:how|the way) it was)?)"
    r"(?:,? please)?")
_CHINESE = re.compile(
    r"(?:请|請|帮我|麻烦)*"
    r"(?:(?:撤销|撤消|撤銷|还原|還原)(?:刚才的(?:操作|修改)?|上一步)?|(?:把它)?改回[去来]|恢复原样)"
    r"(?:一下|吧)*")


def asks_undo(text: str) -> bool:
    """Whether the request, typed or said, only asks to undo; also one said while the task before it ran."""
    words = " ".join(now_said(text).casefold().split()).rstrip(".!。！ ")
    return any(pattern.fullmatch(words) for pattern in (_ENGLISH, _CHINESE))
