"""A sentence said by macOS ``say`` and sent as microphone frames, so that the room stays silent."""

import base64
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

RATE, FRAME_BYTES, FRAME_S = 16000, 640, 0.02  # 320 mono 16-bit samples, the only size the bridge takes
LEAD_S, TRAILING_S = 0.5, 1.0  # silence around the sentence, as a microphone hears it


def frames(pcm: bytes) -> list[dict]:
    pcm += bytes(-len(pcm) % FRAME_BYTES)
    return [{"type": "voice_pcm", "pcm": base64.b64encode(pcm[i:i + FRAME_BYTES]).decode("ascii")}
            for i in range(0, len(pcm), FRAME_BYTES)]


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * RATE) * 2)


def recording(words: str, voice: str, folder: Path) -> bytes:
    path = folder / "said.wav"
    subprocess.run(["say", "-v", voice, "-o", str(path), "--file-format=WAVE", f"--data-format=LEI16@{RATE}", words],
                   check=True)
    with wave.open(str(path), "rb") as clip:
        return clip.readframes(clip.getnframes())


def speak(pcm: bytes, send: Callable[[dict], None], clock: Callable[[], float],
          sleep: Callable[[float], None]) -> tuple[float, float]:
    """Sends the sentence at the speed it is said; when it began and ended."""
    began = clock()
    for n, frame in enumerate(frames(silence(LEAD_S) + pcm + silence(TRAILING_S)), 1):
        sleep(max(0.0, began + n * FRAME_S - clock()))
        send(frame)
    return began + LEAD_S, began + LEAD_S + len(pcm) / (2 * RATE)
