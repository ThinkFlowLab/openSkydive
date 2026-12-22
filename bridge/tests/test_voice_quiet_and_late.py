"""#294's protections (main, 2026-12-22), in the terms of the one decision table: faint speech cannot approve a
card, resume, start or change a task (a denial and a pause still work); a cloud yes cannot override a conflicting
local transcript; a late call or a timed-out fragment cannot approve."""
import asyncio

import pytest

from .test_live_voice import App, LiveEvent, silence, tone
from .test_live_voice_answer import asking


def ear(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": kind, "evidence": evidence, **more})


async def microphone_sentence(app, words, amplitude=850, spike=False):
    speech = bytearray(tone(400, amplitude))
    if spike:
        speech[3200:3202] = b"\xff\x7f"
    for data in (silence(400), speech, silence(850)):
        for i in range(0, len(data), 640):
            await app.live.listen(data[i:i + 640])
    assert app.live._turn is not None and app.live._turn.spoken
    await app.backend.says(LiveEvent("heard", text=words))


@pytest.mark.parametrize("amplitude,spike", [(850, False), (850, True), (1600, False)])
async def test_faint_approval_keeps_the_card_open_for_an_audible_retry(amplitude, spike):
    app = await asking()
    await microphone_sentence(app, "确认", amplitude, spike)
    await app.backend.says(ear("answer", "确认", answer="allow"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() == ("c1", "")
    await microphone_sentence(app, "确认", amplitude=8000)
    await app.backend.says(ear("answer", "确认", answer="allow"), LiveEvent("turn_done"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [True]
    await app.session.close()


async def test_faint_denial_still_blocks_the_step():
    app = await asking()
    await microphone_sentence(app, "不要")
    await app.backend.says(ear("answer", "不要", answer="deny"), LiveEvent("turn_done"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [False]
    await app.session.close()


async def test_faint_speech_cannot_resume_a_paused_task_or_start_a_task():
    app = App()
    await app.voice_on()
    await microphone_sentence(app, "打开计算器")
    await app.backend.says(ear("request", "打开计算器"), LiveEvent("turn_done"))
    assert not app.of("voice_request")
    await app.start()
    await app.speak("wait")
    await app.backend.says(ear("pause", "wait"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused
    await microphone_sentence(app, "继续", amplitude=1600)
    await app.backend.says(ear("resume", "继续"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused
    await microphone_sentence(app, "继续", amplitude=8000)
    await app.backend.says(ear("resume", "继续"), LiveEvent("turn_done"))
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("local", ["好的", "不要", "不要提交", "还要确认吗", "改成五十"])
async def test_a_cloud_yes_cannot_override_a_conflicting_local_transcript(local):
    from .test_local_words import FakeSpotter
    app = await asking()
    app.live._spotter = FakeSpotter(local)
    await app.speak("确认")
    await app.backend.says(ear("answer", "确认", answer="allow"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() == ("c1", "")
    await app.session.close()


@pytest.mark.parametrize("late", ["pause", "stop"])
async def test_a_late_control_call_cannot_approve_after_user_speaks_again(late):
    app = await asking()
    await app.speak("确认")
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(ear(late, "确认"))
    assert not app.of("voice_answer") and app.session._open_question() == ("c1", "")
    await app.session.close()


async def test_a_timed_out_transcript_fragment_cannot_approve():
    app = await asking()
    app.live._reply_timeout_s = .02
    await app.speak("确认")
    for _ in range(100):
        if app.live._turn is None:
            break
        await asyncio.sleep(.01)
    assert app.live._turn is None
    assert not app.of("voice_answer") and app.session._open_question() == ("c1", "")
    await app.session.close()


@pytest.mark.parametrize("said", ["确认", "確認", "可以", "确定", "同意", "允许", "yes", "go ahead",
                                  "好", "好的", "行", "OK", "ok"])
async def test_a_whole_yes_the_ear_calls_an_allow_answers_the_card(said):
    app = await asking()
    await app.speak(said)
    await app.backend.says(ear("answer", said, answer="allow"), LiveEvent("turn_done"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [True]
    await app.session.close()


@pytest.mark.parametrize("said", ["嗯", "可以吗？", "好吗?", "OK?"])
async def test_a_bare_backchannel_or_a_question_answers_no_card(said):
    # The ear may still call these allow: a bare "嗯" is an ack, and a question is never a yes.
    app = await asking()
    await app.speak(said)
    await app.backend.says(ear("ack" if said == "嗯" else "answer", said, answer="allow"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() == ("c1", "")
    await app.session.close()
