"""Short listener responses during audible speech. Never grants permission to run or resume a task."""
from __future__ import annotations

import re
import unicodedata
from array import array

# Only complete, unambiguous acknowledgements. In particular keep questions, numbers and negations.
_ACK = frozenset({"嗯", "嗯嗯", "嗯嗯嗯", "哦好的", "嗯好的", "嗯好", "哦哦", "我听着呢",
                  "mhm", "mmhmm", "uhhuh", "mmhm", "hmm"})
MAX_ACK_S = 1.0
MAX_BLANK_S = 0.48  # bound the wait for the first partial transcript


def _words(text: str) -> str:
    return re.sub(r"[\s,。.!、-]", "", unicodedata.normalize("NFKC", text).casefold())


def possible_ack(text: str, speech_s: float) -> bool:
    prefix = _words(text)
    if not prefix:
        return speech_s <= MAX_BLANK_S
    return speech_s <= MAX_ACK_S and any(word.startswith(prefix) for word in _ACK)


def acknowledgement(text: str) -> bool:
    return _words(text) in _ACK


class Overlap:
    """Only duck a recent, audible reply. A final word decides whether to cut it."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.until = 0.0
        self.checking = False
        self.reply = None  # only this turn may continue sending audio, never tools

    def start(self, now: float, reply: int | None = None):
        self.checking = now < self.until
        self.reply = reply if self.checking else None

    def playback(self, data: bytes, now: float) -> bytes:
        samples = memoryview(data).cast("h")
        if any(abs(s) > 128 for s in samples):
            # Leave a short margin between chunks. Silent WebRTC packets alone never start a reply.
            self.until = now + len(data) / 48000 + 0.16
        if self.checking:
            return array("h", (s // 4 for s in samples)).tobytes()
        return data
