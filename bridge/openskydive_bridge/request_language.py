"""The script a request is written in, read from its text alone, so the preamble can say what it knows of the language.

A model told only to answer "in the same language as the request below" answered English requests in Chinese
(Windows report 12-22, finding 3: qwen4-35b-a3b in both Act and Background). Read from the script alone, with no
word lists: Chinese, Japanese or Korean from their scripts; LATIN when every letter is in the Latin alphabet (English,
and Spanish or French with or without accents alike), which says only that the request is not in one of those three.
Anything else (Cyrillic, Arabic, a mix, no letters at all) returns None, and the preamble keeps its rule as it was.
"""

import re
import unicodedata

LATIN = "Latin"  # not a language: the request's letters are all in the Latin alphabet
LANGUAGES = ("Chinese", "Japanese", "Korean", LATIN)  # every answer language_of gives
_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_HAN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def language_of(text: str) -> str | None:
    """Chinese, Japanese or Korean when the request's script says so, LATIN when every letter is Latin, else None."""
    if not isinstance(text, str):
        return None
    if _KANA.search(text):
        return "Japanese"
    if _HANGUL.search(text):
        return "Korean"
    if _HAN.search(text):
        return "Chinese"
    letters = _LETTER.findall(text)
    if letters and all(unicodedata.name(letter, "").startswith("LATIN ") for letter in letters):
        return LATIN
    return None
