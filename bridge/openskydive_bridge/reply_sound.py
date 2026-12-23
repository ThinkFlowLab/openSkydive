"""Which words of the voice model's replies this computer has played: only those can come back as its echo.

The transcript of a reply does not say when each word is spoken. Words spread evenly over a reply's audio to within
0.4 s (12 synthesized replies in Chinese and English, 2026-12-23), so what a reply said up to a moment is told by the
share of its audio played by then. ``MARGIN_S`` more is counted: a word too many is asked for again, and one too few
could let the app's own voice answer.
"""
import math
from collections.abc import Mapping
from dataclasses import dataclass

MARGIN_S = 1.0
SENTENCES_KEPT = 4  # what is not kept here counts as played


@dataclass
class _Part:
    """One reply: a sentence gets a second one after a tool result. ``start`` is where its words begin in the text."""

    start: int
    made_s: float = 0.0  # its audio so far, played or not
    sent_s: float = 0.0  # how far into that audio the player was sent
    began: float = math.inf  # when its first audio went to the player
    ends: float = 0.0  # when the player is through with what it was sent
    whole: bool = False  # the model has finished it

    def share(self, by: float) -> float:
        """The most of its words that were heard by then; all of them while its text or its audio may be incomplete."""
        if self.began > by:
            return 0.0
        if not self.whole:
            return 1.0
        return min(1.0, (max(0.0, self.sent_s - max(0.0, self.ends - by)) + MARGIN_S) / self.made_s)


class ReplySound:
    """The audio of the last replies, by the number of the sentence that each one answers."""

    def __init__(self) -> None:
        self._parts: dict[int, list[_Part]] = {}

    def _part(self, sentence: int, start: int) -> _Part:
        parts = self._parts.setdefault(sentence, [])
        if not parts or parts[-1].whole:
            parts.append(_Part(start))
        while len(self._parts) > SENTENCES_KEPT:
            del self._parts[next(iter(self._parts))]
        return parts[-1]

    def said(self, sentence: int, start: int) -> None:
        """Words of a reply came; ``start`` characters of the sentence's replies came before them."""
        self._part(sentence, start)

    def audio(self, sentence: int, start: int, seconds: float) -> None:
        self._part(sentence, start).made_s += seconds

    def played(self, sentence: int, now: float, ends: float) -> None:
        """The audio that came last went to the player, which is through with it at ``ends``."""
        part = self._parts[sentence][-1]
        part.sent_s, part.began, part.ends = part.made_s, min(part.began, now), ends

    def done(self, sentence: int) -> None:
        for part in self._parts.get(sentence, [])[-1:]:
            part.whole = True

    def cut(self, now: float) -> None:
        """The player drops what it has not played."""
        for part in (part for parts in self._parts.values() for part in parts):
            part.sent_s, part.ends = max(0.0, part.sent_s - max(0.0, part.ends - now)), min(part.ends, now)

    def heard(self, texts: Mapping[int | None, str], by: float) -> list[str]:
        """What of each sentence's replies was heard by then. Words that no sound is known of count as heard."""
        return [self._heard(self._parts[key], text, by) if key in self._parts else text for key, text in texts.items()]

    @staticmethod
    def _heard(parts: list[_Part], text: str, by: float) -> str:
        ends = [part.start for part in parts[1:]] + [len(text)]
        return "".join(text[part.start:part.start + math.ceil((end - part.start) * part.share(by))]
                       for part, end in zip(parts, ends, strict=True))
