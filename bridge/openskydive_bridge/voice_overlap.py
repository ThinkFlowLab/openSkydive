"""Short listener responses during audible speech. Never grants permission to run or resume a task."""
from __future__ import annotations

import re
import unicodedata
from array import array

# Only complete, unambiguous acknowledgements. In particular keep questions, numbers and negations.
_ACK = frozenset({"嗯", "嗯嗯", "嗯嗯嗯", "好的", "哦好的", "嗯好的", "嗯好", "哦哦", "我听着呢", "我知道了",
                  "mhm", "mmhmm", "uhhuh", "mmhm", "hmm"})
# The local decoder updates every 160 ms. Allow one more update for a prefix such
# as “哦好” and keep completed matches below the two-second command handoff.
MAX_ACK_S = 1.36
MAX_COMPLETE_ACK_S = 1.98
# X-ASR can take 800 ms to return the first character of "哦，好的". Duck from onset throughout.
MAX_BLANK_S = 0.84
CONTINUATION_MS = 800

# Give explicit corrections and incomplete phrases a little more time. A complete question,
# a bare "stop" or a missing transcript must not add latency to every turn.
_OPEN_END = re.compile(
    r"(?:^不|不对|不是这个|我是说|我的意思是|换成|改成|改为|我要查|我想|我想查|帮我查|查一下|"
    r"\b(?:i mean|actually|change (?:it|that) to|switch to|i (?:want|need) to|i'd like to))$"
)


def unfinished(text: str) -> bool:
    tail = unicodedata.normalize("NFKC", text[-96:]).casefold().rstrip(" ,、…")
    return bool(_OPEN_END.search(tail))


def _words(text: str) -> str:
    return re.sub(r"[\s,。.!、-]", "", unicodedata.normalize("NFKC", text).casefold())


def possible_ack(text: str, speech_s: float) -> bool:
    prefix = _words(text)
    if not prefix:
        return speech_s <= MAX_BLANK_S
    if prefix in _ACK:
        return speech_s <= MAX_COMPLETE_ACK_S
    return speech_s <= MAX_ACK_S and any(word.startswith(prefix) for word in _ACK)


def acknowledgement(text: str) -> bool:
    return _words(text) in _ACK


def faint_audio(pcm: bytes) -> bool:
    return all(abs(s) < 1024 for s in memoryview(pcm).cast("h"))


class Overlap:
    """Only duck a recent, audible reply. A final word decides whether to cut it."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.until = 0.0
        self.checking = False
        self.faint = False
        self.pending_words = False
        self.awaiting_until = 0.0
        self.protecting = False
        self.reply = None  # only this turn may continue sending audio, never tools

    def start(self, now: float, reply: int | None = None):
        self.checking = now < self.until
        self.faint = self.checking
        self.reply = reply if self.checking else None

    def observe(self, pcm: bytes, text: str, speech_s: float):
        self.pending_words = not text.strip()
        # A click can trip the detector. Exempt only a blank burst <=100 ms with every
        # sample below -30 dBFS. Never use this to release a task or to discard input.
        if self.faint and (text.strip() or speech_s > 0.1 or not faint_audio(pcm)):
            self.faint = False

    def playback(self, data: bytes, now: float) -> bytes:
        samples = memoryview(data).cast("h")
        if any(abs(s) > 128 for s in samples):
            self.awaiting_until = 0.0
            # Providers may send several chunks in a burst. Count queued speech with one jitter
            # margin, bounded by the native player's 32 packets of at most 200 ms each.
            self.until = min(now + 6.4, max(now + 0.16, self.until) + len(data) / 48000)
        if self.checking:
            # Keep the live playout clock running instead of queueing a burst for an ack.
            # Duck 36 dB on onset, then 18 dB once a possible acknowledgement is heard.
            divisor = 64 if self.pending_words else 8
            return array("h", (s // divisor for s in samples)).tobytes()
        return data
