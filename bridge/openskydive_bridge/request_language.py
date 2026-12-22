"""The language a request is written in, read from its text alone, so the preamble can name it.

A model told only to answer "in the same language as the request below" answered English requests in Chinese
(Windows report 12-22, finding 3: qwen4-35b-a3b in both Act and Background; GPU box 12-22, the first title of an
English request in Chinese 9 of 12 times as sent, 0 of 16 with the language named). Named only where the text
leaves no doubt: Chinese, Japanese or Korean by their scripts, English by plain ASCII with common English words.
Anything else returns None, and the preamble keeps its rule without a name.
"""

import re

LANGUAGES = ("English", "Chinese", "Japanese", "Korean")  # every name language_of gives
_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_HAN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_WORD = re.compile(r"[A-Za-z]+")
# Words found in English requests and not words of their own in the other Latin-script languages people use here
# (no "a", "in", "on", "an", "die", "de": Spanish, German, French and Italian have them too).
_ENGLISH = frozenset((
    "the", "and", "then", "with", "from", "this", "that", "these", "those", "please", "of", "for", "my", "your",
    "is", "are", "it", "write", "open", "click", "type", "press", "change", "save", "compute", "times", "add",
    "find", "show", "send", "tell", "what", "when", "where", "which", "after", "before", "into", "every", "all",
))


def language_of(text: str) -> str | None:
    """The language the request is written in, as English names it, or None when its text does not say."""
    if not isinstance(text, str) or not text.strip():
        return None
    if _KANA.search(text):
        return "Japanese"
    if _HANGUL.search(text):
        return "Korean"
    if _HAN.search(text):
        return "Chinese"
    letters = _LETTER.findall(text)
    if not letters or any(not letter.isascii() for letter in letters):
        return None
    words = [word.lower() for word in _WORD.findall(text)]
    return "English" if len(words) >= 2 and _ENGLISH.intersection(words) else None
