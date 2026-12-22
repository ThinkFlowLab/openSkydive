"""The user's decisions (2026-12-22): the app's own words coming back over its audio, or within ECHO_TAIL_S after it
seems to end, may only cut it. Its echo starts no task and changes none (as it answers, approves, resumes and ends
nothing); a real "停" still pauses. Other speech over the app's voice is the user's (test_voice_echo_by_content.py)."""
from openskydive_bridge.voice_decide import DEFAULT, NOTHING, State, decide

from .test_live_voice import App, LiveEvent
from .test_voice_decide import said
from .test_voice_echo_by_content import replied
from .test_voice_over_playback import ear


def test_a_request_or_a_change_that_is_the_apps_own_echo_is_no_decision():
    assert decide(said("request", "打开计算器"), State(echo=True)) == (NOTHING, "echo")
    assert decide(said("change", "改成发给李四"), State(running=True, echo=True)) == (DEFAULT, "echo")


# The app's own echo starts no task, changes none, goes on or ends nothing; the bar asks to say it again. A real "停"
# still pauses.
async def test_the_apps_echo_of_a_request_starts_nothing_and_asks_to_say_it_again():
    app = App()
    try:
        await app.voice_on()
        await replied(app, "好的，打开计算器。")
        app.live._overlap.until = app.live._clock() + 5
        await app.speak("打开计算器")
        await app.backend.says(ear("request", "打开计算器"), LiveEvent("turn_done"))
        assert not app.of("voice_request") and app.of("voice_alert")
    finally:
        await app.session.close()


async def test_a_request_said_after_the_apps_audio_starts_the_task():
    app = App()
    try:
        await app.voice_on()
        app.live._overlap.until = app.live._clock() - 1.5
        await app.speak("打开计算器")
        await app.backend.says(ear("request", "打开计算器"), LiveEvent("turn_done"))
        assert [e.fields["text"] for e in app.of("voice_request")] == ["打开计算器"]
    finally:
        await app.session.close()


async def test_the_apps_echo_of_a_change_changes_nothing_and_a_stop_word_still_pauses():
    app = App()
    try:
        await app.voice_on()
        await app.start()
        await replied(app, "好的，改成发给李四。")
        app.live._overlap.until = app.live._clock() + 5
        await app.speak("改成发给李四")
        await app.backend.says(ear("change", "改成发给李四"), LiveEvent("turn_done"))
        assert not app.of("voice_steer") and not app.of("steered")
        await app.speak("停")
        await app.backend.says(ear("pause", "停"), LiveEvent("turn_done"))
        assert app.session._arbiter.holder == "voice"
    finally:
        await app.session.close()


def test_the_apps_echo_of_dropping_the_queued_request_drops_nothing():  # delta review S-B
    assert decide(said("cancel_queued", "那个不要了"), State(running=True, queued=True, echo=True))[0] == DEFAULT


async def test_the_apps_echo_of_dropping_the_queued_request_keeps_it_and_asks_to_say_it_again():
    app = App()
    try:
        await app.voice_on()
        await app.start()
        await replied(app, "好，那个不要了。")
        app.live._queued.append("打开备忘录")
        app.live._overlap.until = app.live._clock() + 5
        await app.speak("那个不要了")
        await app.backend.says(ear("cancel_queued", "那个不要了"), LiveEvent("turn_done"))
        assert list(app.live._queued) == ["打开备忘录"] and app.of("voice_alert")
    finally:
        await app.session.close()
