"""Reading the selected text aloud."""

from .shortcut import sentence

_SELECTED = r"(?:this|it|(?:the |my )?(?:selection|selected text)|(?:this|the selected) (?:text|paragraph))"
_CHOSEN = r"(?:这个|这段(?:文字|话)?|选中的?(?:内容|文字|文本)?)"
READ_ALOUD = sentence(
    rf"read {_SELECTED} (?:to me|aloud|out loud|out)|read (?:aloud|out loud)|read (?:to|for) me",
    rf"(?:把{_CHOSEN})?[读念]给我听|(?:朗读|念一下|读一下|读出来){_CHOSEN}?|把{_CHOSEN}(?:读|念)(?:出来|一下)",
)
