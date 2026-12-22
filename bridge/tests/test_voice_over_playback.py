"""Windows test, 2026-12-22, finding 5: talking over the ear's question started a task, 2 times in 2. 0.6 s of echo or
noise over the question, transcribed "体を" and "好。", was joined onto the vague request ("Press that button，好。").
The user's rule (2026-12-22): speech heard while the app plays audio may cut the playback, but it is no answer and no
approval. The user's later decision (2026-12-22): it is echo when it says the app's own words (test_voice_echo_by_content.py);
other speech over the app's voice is the user's. "体を" for "位置" is told by what this computer heard of it."""
import pytest

from .test_live_voice import App, LiveEvent
from .test_live_voice_answer import asking

LOUD_REPLY = b"\x00\x10" * 24000  # 1 s of the ear's voice
QUESTION = "好的，你指的是哪一个？说说它的颜色或位置。"  # what the ear says aloud


def ear(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": kind, "evidence": evidence, **more})


async def asked_which(app):
    await app.voice_on()
    await app.speak("press that button")
    await app.backend.says(ear("request", "press that button", needs_which=True), LiveEvent("said", text=QUESTION),
                           LiveEvent("audio", data=LOUD_REPLY))


@pytest.mark.parametrize("echo", ["好。", "位置"])
async def test_speech_over_the_ears_question_is_no_answer_and_starts_nothing(echo):
    app = App()
    try:
        await asked_which(app)
        await app.speak(echo)  # begins while the question still plays
        await app.backend.says(LiveEvent("turn_done"), ear("request", echo), LiveEvent("turn_done"))
        assert not app.of("voice_request"), [e.fields for e in app.of("voice_request")]
    finally:
        await app.session.close()


async def test_a_whole_answer_after_the_question_ended_goes_with_it():
    app = App()
    try:
        await asked_which(app)
        await app.backend.says(LiveEvent("turn_done"))
        app.live._overlap.until = 0.0  # the question has finished playing
        await app.speak("the red one")
        await app.backend.says(ear("request", "the red one"), LiveEvent("turn_done"))
        (request,) = app.of("voice_request")
        assert request.fields["text"].startswith("press that button") and "the red one" in request.fields["text"]
    finally:
        await app.session.close()


async def test_a_one_syllable_answer_after_the_question_starts_nothing():
    app = App()
    try:
        await asked_which(app)
        await app.backend.says(LiveEvent("turn_done"))
        app.live._overlap.until = 0.0
        await app.speak("好")
        await app.backend.says(ear("request", "好"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
    finally:
        await app.session.close()


# Re-review B-1 (2026-12-22): the playback clock is estimated from when audio arrives; speakers, Bluetooth and the
# speech detector put the echo's start after it. Its words just after it are still its echo (ECHO_TAIL_S).
@pytest.mark.parametrize("after", [0.01, 0.4])
async def test_the_app_s_words_just_after_the_estimated_end_of_playback_are_still_its_echo(after):
    app = App()
    try:
        await asked_which(app)
        await app.backend.says(LiveEvent("turn_done"))
        app.live._overlap.until = app.live._clock() - after
        await app.speak("好的")
        await app.backend.says(ear("request", "好的"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
    finally:
        await app.session.close()


async def test_a_which_one_with_no_words_heard_asks_to_say_it_again_and_nothing_joins_it():
    # Re-review S-3 (2026-12-22): the ear marked needs_which with no transcript; "好的" after it started "，好的".
    app = App()
    try:
        await app.voice_on()
        await app.live.speech_start()
        await app.live.audio(b"\1" * 640)
        await app.live.speech_end()
        await app.backend.says(ear("request", "click it", needs_which=True), LiveEvent("turn_done"))
        assert app.of("voice_alert")
        app.live._overlap.until = 0.0
        await app.speak("好的好的")
        await app.backend.says(ear("request", "好的好的"), LiveEvent("turn_done"))
        assert all(not e.fields["text"].startswith("，") for e in app.of("voice_request"))
    finally:
        await app.session.close()
