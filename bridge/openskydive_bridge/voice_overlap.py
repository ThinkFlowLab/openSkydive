"""Short listener responses during audible speech. Never grants permission to run or resume a task."""
from __future__ import annotations

from array import array
from math import ceil
from typing import NamedTuple

from .voice_decide import hold

# Speech this short while a reply plays does not cut it (RFC v2: a duration, no word list): "嗯", "ok", "Halt". The reply
# goes on until the ear has said what it was. Longer speech cuts it at once.
ACK_UNDER_S = 0.6
# The most of a reply that waits to be played: the longest text read aloud (600 characters) takes about 150 s in Chinese.
PLAYER_MAX_S = 180.0  # the core's player takes a little more (``MAX_QUEUED`` in duplex.rs), so it drops nothing of this
JITTER_S = 0.16  # sound is taken to play this much after it came, as the player may still wait for it
# Only sound that plays this soon after it came is lowered during a check: what plays later is heard after it. It leaves
# room for frames that a stalled line brings together, a quarter of a second of them.
DUCK_AHEAD_S = JITTER_S + 0.25
FRAME = 480  # samples in 20 ms: a frame has one level, as a step inside each would buzz
# A short sound over the app's voice is taken for its echo from this likeness on (``likeness``, 1 is the same sound). With
# synthetic voices and rooms (2026-12-31) the least of 1360 echoes was 0.81, and 22 of 368 yeses in another voice were over it.
ECHO_LIKENESS = 0.7
ROOMS = (0.0, 0.1, 0.4)  # how much of the sound before still rings, against the sound itself: none, a little, a lot
RINGS_S = 0.4  # how long a room takes to go quiet (by 60 dB)
PLAYED_KEPT_S = 3.0  # how long played sound is kept to compare with: longer than a short sound and its delay
ECHO_LATE_S = 1.0  # the most that the player, the speakers and the microphone may be late together
CONTINUATION_MS = 800  # how long the GPT-Live preview waits for more words it was told to expect


def possible_ack(text: str, speech_s: float, final: bool = False) -> bool:
    """Short speech, by its length alone; never a holding word (``voice_decide.HOLD``). Once the sentence has ended
    (``final``) it needs words heard: unrecognized speech may have been a "停" the recognizer missed."""
    return speech_s < ACK_UNDER_S and not hold(text) and (bool(text.strip()) or not final)


def faint_audio(pcm: bytes) -> bool:
    return all(abs(s) < 1024 for s in memoryview(pcm).cast("h"))


def _bands(pcm: bytes, rate: int):
    """How strong each of 24 bands (200 to 6000 Hz) is, every 10 ms: what a speech recognizer hears of a sound."""
    import numpy as np  # the local recognizer brings it, and only a sentence that it heard is compared

    size, hop = rate * 32 // 1000, rate // 100
    wave = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float64)
    if len(wave) < size:
        return np.zeros((0, 24))
    window = np.hanning(size) / np.hanning(size).sum()
    frames = np.lib.stride_tricks.sliding_window_view(wave, size)[::hop] * window
    hertz = np.fft.rfftfreq(size, 1 / rate)
    edges = 700 * (10 ** (np.linspace(*(2595 * np.log10(1 + f / 700) for f in (200, 6000)), 26) / 2595) - 1)
    bands = np.stack([np.interp(hertz, edges[n:n + 3], [0, 1, 0], 0, 0) for n in range(24)], 1)
    return np.abs(np.fft.rfft(frames)) ** 2 @ bands


def _in_room(bands, rings: float):
    """The same sound where what came before still rings."""
    import numpy as np

    keeps, tail, out = 10 ** (-6 * 0.01 / RINGS_S), np.zeros(24), np.zeros_like(bands)
    for n, now in enumerate(bands):
        out[n] = now + rings * tail
        tail = (tail + now) * keeps
    return out


def likeness(heard: bytes, played: bytes) -> float:
    """How much a sound at the microphone (16 kHz) is like the best stretch of what was played (24 kHz): 1 for the same one,
    whatever its loudness and the room. No words are read, so an echo that is misheard is told too."""
    import numpy as np

    mic, app = _bands(heard, 16000), _bands(played, 24000)
    size = len(mic)
    if not size or len(app) < size:
        return 1.0  # too little to tell them apart
    mic = np.log(mic + 0.15)
    mic, best = mic - mic.mean(0), 0.0
    for rings in ROOMS:
        room = np.log(_in_room(app, rings) + 0.15)
        for at in range(len(app) - size + 1):
            part = room[at:at + size]
            part = part - part.mean(0)
            both = float(np.sqrt((mic * mic).sum() * (part * part).sum()))
            if both > 1e-6:
                best = max(best, float((mic * part).sum()) / both)
    return best


class _Played(NamedTuple):
    starts: float
    pcm: bytes  # 24 kHz

    @property
    def ends(self) -> float:
        return self.starts + len(self.pcm) / 48000


class Overlap:
    """Only duck a recent, audible reply. A final word decides whether to cut it."""

    def __init__(self):
        # When the last audible part of each reply has been heard, by the sentence it answers. A cut keeps them.
        self.ends: dict[int, float] = {}
        self._played: list[_Played] = []  # in memory only: the last seconds, and what waits to be heard
        self.reset()

    def cut(self, now: float):
        """The player is emptied: what was still to be heard ends now."""
        self.ends = {reply: min(end, now) for reply, end in self.ends.items()}
        self._played = [_Played(p.starts, p.pcm[:int((now - p.starts) * 24000) * 2]) for p in self._played if p.starts < now]
        self.reset()

    def reset(self):
        self.until = 0.0  # when the last audible part of what was sent has been heard
        self.queued_until = 0.0  # when the player has nothing left, silence included
        self.full = False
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

    def delay(self, since: float, now: float):
        """No speaker played from ``since`` until ``now``: what was still to be heard is heard that much later."""
        if self.queued_until > since:
            self.until += now - since
            self.queued_until += now - since
            self.ends = {reply: end + now - since if end > since else end for reply, end in self.ends.items()}
            self._played = [_Played(p.starts + now - since, p.pcm) if p.ends > since else p for p in self._played]

    def playback(self, data: bytes, now: float, reply: int | None = None) -> bytes:
        """What of ``data`` goes to the player: nothing once ``PLAYER_MAX_S`` wait, until they are played, so a reply
        that long ends early and never skips words."""
        # Providers may send several chunks in a burst. Count what is queued with one jitter margin.
        starts = max(now + JITTER_S, self.queued_until)
        ends = starts + len(data) / 48000
        self.full = ends > now + PLAYER_MAX_S or (self.full and now < self.queued_until)
        if self.full:
            return b""
        self.queued_until = ends
        self._played = [p for p in self._played if p.ends > now - PLAYED_KEPT_S] + [_Played(starts, data)]
        samples = memoryview(data).cast("h")
        if any(abs(s) > 128 for s in samples):
            self.awaiting_until = 0.0
            self.until = ends
            if reply is not None:
                self.ends[reply] = ends
        if self.checking:
            low = max(0, ceil((now + DUCK_AHEAD_S - starts) * 24000 / FRAME)) * FRAME
            # Keep the live playout clock running instead of queueing a burst for an ack.
            # Duck 36 dB on onset, then 18 dB once a possible acknowledgement is heard.
            divisor = 64 if self.pending_words else 8
            return array("h", (s // divisor for s in samples[:low])).tobytes() + bytes(samples[low:])
        return data

    def sounds_like_app(self, heard: bytes, began: float) -> bool:
        """Whether a short sound at the microphone may be the app's own voice: it is like what was played as it was heard, or
        a little before. With nothing to compare it with, it may be."""
        since, until = began - ECHO_LATE_S, began + len(heard) / 32000 + JITTER_S  # it may have been played sooner too
        played = b"".join(p.pcm[max(0, int((since - p.starts) * 24000)) * 2:max(0, int((until - p.starts) * 24000)) * 2]
                          for p in self._played)
        return likeness(heard, played) >= ECHO_LIKENESS
