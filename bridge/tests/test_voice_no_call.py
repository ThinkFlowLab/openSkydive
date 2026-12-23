"""Windows test, 2026-12-22, finding 4: "click it" with no task running got nothing back. The ear (GPT Realtime)
answered in words with no tool call; the app never plays the ear's own words, so the user heard nothing. A sentence
with words that the ear made no call for asks the user to say it again, with any ear."""
import pytest

from .test_live_voice import App, LiveEvent


@pytest.mark.parametrize("said", ["click it", "点它"])
async def test_words_the_ear_made_no_call_for_ask_to_say_it_again(said):
    app = App()
    try:
        await app.voice_on()
        await app.speak(said)
        await app.backend.says(LiveEvent("text", text="Which one?"), LiveEvent("turn_done"))  # words, no call
        assert app.of("voice_alert"), "the user heard nothing back"
        (intent,) = app.of("voice_intent")
        assert intent.fields["done"] is False and intent.fields["heard"] == said
        assert not app.of("voice_request")
    finally:
        await app.session.close()


async def test_no_words_and_no_call_with_no_task_stays_quiet():
    app = App()
    try:
        await app.voice_on()
        await app.speak()
        await app.backend.says(LiveEvent("turn_done"))
        assert not app.of("voice_alert") and not app.of("voice_intent")
    finally:
        await app.session.close()


async def test_an_answer_the_ear_said_aloud_needs_no_say_it_again():
    app = App()
    try:
        await app.voice_on()
        await app.speak("what time is it")
        await app.backend.says(LiveEvent("audio", data=b"\0" * 4800),
                               LiveEvent("turn_done"))
        assert not app.of("voice_alert")
    finally:
        await app.session.close()


@pytest.mark.parametrize("kind", ["unclear", "request"])
async def test_a_vague_sentence_the_ear_marks_gets_the_question_whatever_its_kind(kind):
    # Live GPT Realtime, 2026-12-22: "click it" came back as intent(kind unclear, needs_which, evidence "Click it")
    # with the transcript "Klik it." Asking which one does nothing on the desktop, so it needs no grounding.
    app = App()
    try:
        await app.voice_on()
        await app.speak("Klik it.")
        await app.backend.says(LiveEvent("call", call_id="c1", name="intent",
                                         args={"kind": kind, "evidence": "Click it", "needs_which": True}),
                               LiveEvent("turn_done"))
        assert not app.of("voice_request")
        assert any(s[0] == "tool_result" and "Which one" in s[2] for s in app.backend.sent) or any(
            s[0] in ("respond", "note") for s in app.backend.sent), app.backend.sent
    finally:
        await app.session.close()


async def test_an_unclear_sentence_with_no_task_asks_to_say_it_again():
    # Live GPT Realtime, 2026-12-22: "click it" was 1 time in 10 intent(kind unclear) with no needs_which.
    app = App()
    try:
        await app.voice_on()
        await app.speak("Klikit.")
        await app.backend.says(LiveEvent("call", call_id="c1", name="intent",
                                         args={"kind": "unclear", "evidence": "Click it."}), LiveEvent("turn_done"))
        assert app.of("voice_alert") and not app.of("voice_request")
    finally:
        await app.session.close()
