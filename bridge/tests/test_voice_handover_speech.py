"""The handover with real speech: the Silero detector and the on-device recognizer hear a sentence with a pause after
its start, whatever moment the microphones change hands. The speech is synthesized to memory and never played."""

import asyncio
import shutil
import subprocess
import wave

import pytest

from openskydive_bridge import local_words, speech_detect
from openskydive_bridge.live_voice import HANDOVER_GAP_S, PAUSE_OVER_S, says_again

from .test_live_voice import App

RATE = 16000
BLOCK = 640
TAIL = "delete the second note but open the first one"
STARTS = ["do not", "please don't", "whatever you do, do not"]
DICTATION_OPENS_S = 0.15
BRIDGE_ANSWERS_S = 0.2

pytestmark = pytest.mark.skipif(
    not (shutil.which("say") and speech_detect.silero_path() and local_words.available()),
    reason="needs macOS say and both speech models")


@pytest.fixture(scope="module")
def recognizer():
    return local_words.default_spotter()


@pytest.fixture(scope="module")
def speech(tmp_path_factory):
    folder, said = tmp_path_factory.mktemp("said"), {}

    def of(words):
        if words not in said:
            path = folder / f"{len(said)}.wav"
            subprocess.run(["say", "-v", "Samantha", "-o", str(path), "--file-format=WAVE", f"--data-format=LEI16@{RATE}", words], check=True)
            with wave.open(str(path), "rb") as clip:
                said[words] = clip.readframes(clip.getnframes())
        return said[words]

    return of


def sounding(pcm):
    """The blocks from the first to the last that are loud."""
    blocks = [pcm[i:i + BLOCK] for i in range(0, len(pcm) - BLOCK + 1, BLOCK)]
    loud = [n for n, block in enumerate(blocks) if speech_detect._rms(block) > 150]
    return blocks[loud[0]:loud[-1] + 1]


def cloud_opens(start_s, end_s, tail_s, gap):
    """When Cloud voice's microphone opens, or None when dictation has the whole sentence: it is asked for after quiet, and
    a sound before it is on calls it back (controller.ts)."""
    asked = DICTATION_OPENS_S + PAUSE_OVER_S
    if start_s < asked + BRIDGE_ANSWERS_S:
        return None if tail_s - end_s < PAUSE_OVER_S else end_s + PAUSE_OVER_S + BRIDGE_ANSWERS_S + gap
    return asked + BRIDGE_ANSWERS_S + gap


async def reaches_the_model(recognizer, sound, opens, gap):
    """What the model is given of the sound, from the microphone's opening on, on the sound's own clock."""
    app = App(spotter=recognizer, detector_factory=speech_detect.SileroDetector)
    await app.voice_on()
    app.live._ready_spotter()
    app.live._ready_at = opens - gap
    for n in range(round(opens * 50), len(sound)):
        app.live._clock = lambda at=n / 50: at
        app.live.feed(sound[n])
        while not app.live._frames.empty():
            await asyncio.sleep(0)
    await asyncio.sleep(0)
    given = [] if not app.backends else [item for item in app.backend.sent if item[0] == "audio"]
    await app.session.close()
    return sum(size for _, size in given) / (2 * RATE)


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("pause", [0.3, 0.7, 1.0, 1.5])
async def test_the_model_never_gets_a_paused_sentence_without_its_start(recognizer, speech, start, pause, step=0.4):
    first, rest = sounding(speech(start)), sounding(speech(TAIL))
    quiet = [bytes(BLOCK)]
    cut = []
    for gap in (0.3, 0.8):
        opens_at = DICTATION_OPENS_S + PAUSE_OVER_S + BRIDGE_ANSWERS_S + gap
        for n in range(round((gap + 0.8) / step)):
            begins = opens_at - gap + n * step
            sound = quiet * round(begins * 50) + first + quiet * round(pause * 50) + rest + quiet * 60
            ends = begins + len(first) / 50
            opens = cloud_opens(begins, ends, ends + pause, gap)
            if opens is None or begins >= opens or (ends <= opens and gap <= HANDOVER_GAP_S):
                continue  # dictation has all of it, Cloud voice has, or it was all said in a gap too short to notice
            if heard := await reaches_the_model(recognizer, sound, opens, gap):
                cut.append((gap, round(begins, 2), round(heard, 2)))
    assert cut == []


async def test_the_repeat_that_the_bar_asks_for_is_told_from_the_rest(recognizer, speech):
    def words(text):
        recognizer.begin()
        for block in sounding(speech(text)) + [bytes(BLOCK)] * 25:
            recognizer.accept(block)
        return recognizer.finish()

    tail = words(TAIL)
    assert says_again(words(TAIL), tail) and not says_again(words("but open the first one"), words("delete the second note"))
