"""A clear yes said in under 0.6 s while a question is read out counts; a hum, an echo and a yes in doubt do not.
Synthetic PCM and a scripted voice, no external services."""
import asyncio
import math
import random
from array import array

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import ANSWER_ECHO_ZH
from openskydive_bridge.voice_overlap import ACK_UNDER_S, Overlap

from . import spoken_consent
from .spoken_consent import JUST_AFTER, LOUD, READ_S, WHILE_READ, Asked
from .test_live_voice import ear
from .test_voice_number_button import beside_a_card, is_open
from .test_voice_number_yes import says

SHORT = 0.4
assert SHORT < ACK_UNDER_S

STEPS = ["发送：把新建文件夹重命名为123", "Pay 200 USD to Bob", "永久删除 report.txt"]


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("words, local", [
    ("同意。", "同意"), ("可以。", "可以"), ("允许。", "允许"), ("同意啊。", "同意"), ("Yes.", "YES"), ("Go ahead.", "GO AHEAD")])
async def test_a_short_clear_yes_over_the_read_out_counts(step, words, local):
    async with Asked(step=step) as asked:
        await asked.says(words, at=WHILE_READ, local=local, seconds=SHORT)
        assert asked.allowed == [True] and asked.alerts == []


@pytest.mark.parametrize("words, local, why", [
    ("嗯。", "嗯", "quiet"), ("Mm-hmm.", "MM HMM", "quiet"),  # a hum that the ear takes for a yes
    ("好。", "好", "quiet"), ("OK.", "OK", "quiet"),  # said while listening, too
    ("同意。", "嗯", "local_differs"), ("嗯。", "同意", "local_differs"),  # heard as a yes by one of the two
    ("可以。", "不可以", "local_differs"), ("可以。", "可以吗", "local_differs"), ("同意。", "先别同意", "local_differs"),
    ("可以吗？", "可以", None), ("不同意。", "不同意", "quiet"), ("Yes.", "YEAH BUT", "local_differs"),
    ("同意发送。", "同意", "quiet"), ("Yes.", "YE", "quiet")])
async def test_any_other_short_sound_the_ear_takes_for_a_yes_does_not_count(words, local, why):
    async with Asked() as asked:
        await asked.says(words, at=WHILE_READ, local=local, seconds=SHORT)
        assert asked.allowed == [] and asked.app.session._open_question() is not None
        assert why is None or asked.why == [why]
        assert why != "quiet" or len(asked.alerts) == 1  # never passed over in silence


@pytest.mark.parametrize("at", [WHILE_READ, JUST_AFTER])
@pytest.mark.parametrize("words, local", [("确认。", "确认"), ("确认。", "")])
async def test_a_short_yes_in_the_words_of_the_read_out_is_its_echo(at, words, local):
    async with Asked() as asked:
        await asked.says(words, at=at, local=local, seconds=SHORT)
        assert asked.allowed == [] and asked.alerts == [ANSWER_ECHO_ZH]


@pytest.mark.parametrize("read, heard", [("请点允许或者拒绝。", "允许"), ("Allow this? Say yes or no.", "yes")])
async def test_a_word_the_question_offers_is_its_echo_in_either_hearing(read, heard):
    async with Asked(read=read) as asked:
        await asked.says("同意。", at=WHILE_READ, local=heard, seconds=SHORT)
        assert asked.allowed == []


async def test_a_short_no_counts_at_once():
    async with Asked() as asked:
        await asked.says("不要。", at=WHILE_READ, seconds=SHORT, answer="deny")
        assert asked.allowed == [False]


@pytest.mark.parametrize("kind", ["ack", "chat", "unclear", "question", "request", "change"])
async def test_a_short_yes_the_ear_does_not_call_an_answer_allows_nothing(kind):
    async with Asked() as asked:
        await asked.says("同意。", at=WHILE_READ, seconds=SHORT, kind=kind)
        assert asked.allowed == []


async def test_a_short_yes_too_faint_to_count_still_does_not(monkeypatch):
    monkeypatch.setattr(spoken_consent, "LOUD", b"\x00\x01" * 320)
    async with Asked() as asked:
        await asked.says("同意。", at=WHILE_READ, seconds=SHORT)
        assert asked.allowed == [] and asked.why == ["quiet"]


async def test_a_short_yes_after_a_change_that_was_not_taken_does_not_run_the_old_step():
    async with Asked() as asked:
        await asked.says("把新建文件夹重命名为124", at=WHILE_READ, kind="chat")
        assert asked.allowed == []
        await asked.says("同意。", seconds=SHORT)
        assert asked.allowed == []


async def test_a_short_continue_over_the_read_out_does_not_end_a_pause():
    async with Asked() as asked:
        asked.app.live._hands.pause()
        await asked.says("继续。", at=WHILE_READ, seconds=SHORT, kind="resume")
        assert asked.app.session._arbiter.paused and asked.allowed == []


async def test_a_short_yes_for_an_older_question_does_not_answer_the_new_one():
    async with Asked() as asked:
        live, answered = asked.app.live, asked.app.live._answer_question

        async def after_a_new_question(turn, allow):
            turn.question = "an older one"
            return await answered(turn, allow)

        live._answer_question = after_a_new_question
        await asked.says("同意。", at=WHILE_READ, seconds=SHORT)
        assert asked.allowed == [] and asked.app.session._open_question() is not None


async def test_with_a_number_and_a_step_waiting_a_short_yes_is_for_neither_and_a_second_one_is_for_the_step():
    app = await beside_a_card()
    for allowed in ([], [True]):
        app.live._play_audio(b"\1\7" * 48_000)  # the read-out goes on
        await says(app, "同意", "同意", ear("answer", "同意", answer="allow"), seconds=SHORT)
        assert [e.fields["allow"] for e in app.of("voice_answer")] == allowed and not app.of("voice_steer") and is_open(app)
    await app.session.close()


# --- the app's own voice, misheard as a yes ("统一" as "同意") --------------------------------------------------
def voice_like(seed, seconds, rate):
    """A made-up voice: a new mix of tones every 60 ms, the same one at any ``rate``."""
    made = random.Random(seed)
    sounds = [[(made.uniform(200, 5000), made.uniform(0.2, 1)) for _ in range(6)] for _ in range(int(seconds / 0.06) + 1)]
    return array("h", (int(1500 * sum(loud * math.sin(2 * math.pi * hertz * n / rate) for hertz, loud in sounds[int(n / rate / 0.06)]))
                       for n in range(int(seconds * rate)))).tobytes()


def quieter(pcm, by):
    return array("h", (int(sample * by) for sample in memoryview(pcm).cast("h"))).tobytes()


@pytest.mark.parametrize("late, loud", [(0.0, 1.0), (0.1, 0.6), (0.5, 0.4)])
async def test_a_piece_of_the_apps_voice_that_both_mishear_as_a_yes_does_not_count(late, loud):
    said = int((WHILE_READ - late - 0.16) * 16_000) * 2  # the app's player is taken to start 0.16 s after its sound came
    echo = quieter(voice_like(1, READ_S, 16_000)[said:said + 12_800], loud)
    async with Asked(voice=voice_like(1, READ_S, 24_000)) as asked:
        await asked.says("同意。", at=WHILE_READ, sound=echo)
        assert asked.allowed == [] and asked.why == ["quiet"] and len(asked.alerts) == 1
        await asked.says("同意。")  # the reading has stopped
        assert asked.allowed == [True]


async def test_a_yes_in_another_voice_over_the_apps_counts():
    async with Asked(voice=voice_like(1, READ_S, 24_000)) as asked:
        await asked.says("同意。", at=WHILE_READ, sound=voice_like(2, SHORT, 16_000))
        assert asked.allowed == [True]


def test_with_nothing_played_to_compare_with_a_short_yes_may_be_the_apps():
    assert Overlap().sounds_like_app(voice_like(2, SHORT, 16_000), 100.0)


def test_only_the_last_seconds_of_what_was_heard_are_kept():
    overlap = Overlap()
    for second in range(20):
        overlap.playback(b"\1\7" * 24_000, 100.0 + second)
    assert len(overlap._played) <= 6
    overlap.cut(120.0)
    assert all(played.ends <= 120.01 for played in overlap._played)


# --- a yes that did not count is always told -------------------------------------------------------------------
NOT_AS_ANSWER = ("no_speech", "ack", "unclear", "chat", "question", "request", "no call", "no words", "no reply")


async def ends_as(asked, heard, how):
    """The ear hears the user's sentence as something else than an answer, or does not answer at all."""
    if how == "no reply":
        asked.app.live._reply_timeout_s = 0.05
    live = asked.app.live
    await live.speech_start()
    for frame in range(1, round(asked.seconds * 50) + 1):
        asked.now += 0.02
        await live.audio(LOUD, speech_s=frame / 50)
    asked.now += 0.5
    await live.speech_end()
    await asked._read_to_the_end()
    said = [] if how in ("no_speech", "no words", "no reply") else [LiveEvent("heard", text=heard)]
    call = [] if how in ("no call", "no words") else [
        LiveEvent("call", call_id="c1", name="intent", args={"kind": how, "evidence": heard})]
    if how != "no reply":
        await asked.app.backend.says(*said, *call, LiveEvent("turn_done"))
    for _ in range(200 if how == "no reply" else 4):
        asked.now += 0.1
        await asyncio.sleep(0.005)


@pytest.mark.parametrize("seconds", [SHORT, 0.8])
@pytest.mark.parametrize("how", NOT_AS_ANSWER)
@pytest.mark.parametrize("words, local", [("同意。", "同意"), ("Yes.", "YES"), ("好。", "好"), ("不要。", "不要")])
async def test_a_yes_or_no_that_the_ear_takes_for_something_else_is_told(words, local, how, seconds):
    async with Asked() as asked:
        asked.now, asked.seconds = asked.began + WHILE_READ, seconds
        asked.spotter.final = asked.spotter.partial = local
        await ends_as(asked, words, how)
        assert True not in asked.allowed
        assert asked.allowed == [False] or len(asked.alerts) == 1, asked.alerts


@pytest.mark.parametrize("how", ["no_speech", "ack", "no words"])
@pytest.mark.parametrize("local", ["", "嗯", "MM HMM"])
async def test_a_hum_or_a_cough_at_a_question_is_not_told(local, how):
    async with Asked() as asked:
        asked.now, asked.seconds = asked.began + WHILE_READ, SHORT
        asked.spotter.final = asked.spotter.partial = local
        await ends_as(asked, local, how)
        assert asked.allowed == [] and asked.alerts == []
