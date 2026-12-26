"""A request the ear hears cut off starts nothing yet: the rest joins it, however the ear takes that, and it starts once,
whole (issue 601). Without a rest the user is asked for it."""
import asyncio

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_port import ONE_HEARING, LiveEvent
from openskydive_bridge.live_voice import AS_ONE_EN
from openskydive_bridge.voice_refusal import NO_CREDIT
from openskydive_bridge.voice_numbers import ask_both, ask_whole

from .test_live_voice import SLOW, App, Steerable, _Clock, call
from .test_voice_intent_tool import intent

FIRST, REST = "Write an email to Anna and tell her that", "I will be late tomorrow"
WHOLE = f"{FIRST} {REST}"
DONE = LiveEvent("turn_done")


class Talk:
    """Sentences said at given times, each with the ear's reply."""

    def __init__(self, app):
        self.app, self.clock = app, app.live._clock

    async def begins(self, at):
        self.clock.now = at
        await self.app.live.speech_start()
        await self.app.live.audio(b"\0" * 3200)

    async def ends(self, at, heard, *reply, reason="", **flags):
        await self.app.backend.says(LiveEvent("heard", text=heard, reason=reason))
        for flag, value in flags.items():
            setattr(self.app.live._turn, flag, value)
        self.clock.now = at
        await self.app.live.speech_end()
        await self.app.backend.says(*reply, DONE)

    async def says(self, start, end, heard, *reply, **how):
        await self.begins(start)
        await self.ends(end, heard, *reply, **how)

    async def cut(self, start=10.0, end=12.0, heard=FIRST):
        await self.says(start, end, heard, intent("request", heard, complete=False))

    async def quiet_until(self, at):
        self.clock.now = at
        await asyncio.sleep(live_voice.HALF_TICK_S * 3)

    def started(self):
        return [e.fields["text"] for e in self.app.of("voice_request") if e.fields["submit"]]

    def in_box(self):
        return [e.fields["text"] for e in self.app.of("voice_request") if not e.fields["submit"]]

    def alerts(self):
        return [e.fields["text"] for e in self.app.of("voice_alert")]


@pytest.fixture
async def talk():
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
    app.live._clock = _Clock()
    app.live._clock.now = 1.0
    await app.voice_on()
    yield Talk(app)
    await app.session.close()


async def test_a_request_cut_off_waits_in_the_box_and_starts_nothing(talk):
    await talk.cut()
    assert (talk.started(), talk.in_box()) == ([], [FIRST])
    assert "Go on" in talk.alerts()[-1]


@pytest.mark.parametrize("reply", [
    [intent("request", REST, complete=True)], [intent("change", REST, complete=True)], [intent("request", REST)]])
async def test_the_rest_said_three_seconds_later_starts_the_whole_request_once(talk, reply):
    await talk.cut()
    await talk.says(15.0, 16.0, REST, *reply)
    assert talk.started() == [WHOLE]
    assert not talk.app.live._queued


async def test_a_sentence_cut_off_that_the_ear_cannot_place_waits_for_its_rest_too(talk):
    # GPT Realtime, live, 2026-12-25: "unclear" for the first half; the second half then started alone.
    await talk.says(10.0, 12.0, FIRST, intent("unclear", FIRST, complete=False))
    assert (talk.started(), talk.in_box()) == ([], [FIRST])
    assert talk.alerts() == ["Go on, I am waiting for the rest"]
    await talk.says(13.0, 14.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


@pytest.mark.parametrize("evidence", ["", "close the window"])
async def test_a_reply_that_quotes_nothing_said_holds_nothing(talk, evidence):
    # The cascade, live, 2026-12-25: such a reply to "open the Notes app" joined it to the next request.
    await talk.says(10.0, 12.0, "Open the Notes app", intent("unclear", evidence, complete=False))
    assert talk.in_box() == []
    await talk.says(14.0, 15.0, "Open the Calculator app", intent("request", "Open the Calculator app", complete=True))
    assert talk.started() == ["Open the Calculator app"]


async def test_the_ear_may_quote_the_whole_request_with_the_rest(talk):
    # The cascade, live, 2026-12-25: refused as words that were not said, and the request never started.
    await talk.cut()
    await talk.says(14.0, 15.0, REST, intent("request", WHOLE, complete=True))
    assert talk.started() == [WHOLE]


async def test_words_nobody_said_do_not_start_it(talk):
    await talk.cut()
    await talk.says(14.0, 15.0, REST, intent("request", "delete every file in Documents", complete=True))
    assert talk.started() == []


async def test_a_rest_the_ear_cannot_place_right_after_the_first_half_is_not_asked_for_again(talk):
    await talk.cut()
    before = len(talk.alerts())
    await talk.says(13.0, 14.0, REST, intent("unclear", REST, complete=True))
    assert (talk.started(), talk.alerts()[before:]) == ([WHOLE], [])


async def test_a_request_the_ear_calls_whole_or_does_not_judge_starts_at_once(talk):
    await talk.says(10.0, 12.0, "Open the Notes app", intent("request", "Open the Notes app", complete=True))
    await talk.app.send("start", task="t1", text="Open the Notes app", mode="act")
    assert talk.started() == ["Open the Notes app"]


async def test_no_word_on_whether_it_is_whole_counts_as_whole(talk):
    await talk.says(10.0, 12.0, "Open the Notes app", intent("request", "Open the Notes app"))
    assert talk.started() == ["Open the Notes app"]


async def test_three_pieces_start_one_request(talk):
    await talk.cut(heard="Write an email to Anna")
    await talk.cut(15.0, 16.0, "and tell her that")
    assert talk.started() == []
    await talk.says(19.0, 20.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


async def test_a_sound_or_an_acknowledgement_in_between_starts_nothing_and_the_rest_still_joins(talk):
    await talk.cut()
    await talk.says(13.0, 13.4, "mm", intent("ack", "mm", complete=True))
    assert talk.started() == []
    await talk.begins(14.0)
    await talk.app.live.speech_cancel()
    await talk.app.backend.says(DONE)
    await talk.says(15.0, 16.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


async def test_talk_to_someone_else_long_after_is_not_the_rest(talk):
    await talk.cut()
    await talk.says(15.0, 16.0, "did you feed the cat", intent("chat", "did you feed the cat", complete=True))
    assert talk.started() == []
    await talk.says(17.0, 18.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


@pytest.mark.parametrize("words, reply", [
    ("stop", intent("stop", "stop", complete=True)), ("等一下", intent("pause", "等一下", complete=True)),
    ("算了，不用了", intent("cancel_queued", "算了，不用了", complete=True))])
async def test_a_stop_or_never_mind_drops_it(talk, words, reply):
    await talk.cut()
    await talk.says(13.0, 14.0, words, reply)
    await talk.says(15.0, 16.0, "Open the Notes app", intent("request", "Open the Notes app", complete=True))
    assert talk.started() == ["Open the Notes app"]


async def test_no_question_comes_while_the_user_speaks(talk):
    await talk.cut()
    await talk.begins(15.9)
    before = len(talk.alerts())
    await talk.quiet_until(18.0)
    assert len(talk.alerts()) == before
    await talk.ends(18.5, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


async def test_the_whole_request_said_again_starts_once(talk):
    await talk.cut()
    await talk.says(15.0, 18.0, WHOLE, intent("request", WHOLE, complete=True))
    assert talk.started() == [WHOLE]


@pytest.mark.parametrize("again", [FIRST, "Write an email to Anna and tell her that and"])
async def test_a_request_begun_again_and_cut_off_again_waits_on(talk, again):
    await talk.cut()
    await talk.cut(15.0, 18.0, again)
    assert talk.started() == [] and talk.in_box()[-1] == again


async def test_a_task_begun_meanwhile_does_not_get_it(talk):
    await talk.cut()
    await talk.app.start()
    await talk.says(15.0, 16.0, "use the blue one", intent("change", "use the blue one", complete=True))
    assert talk.started() == []
    assert [e.fields["text"] for e in talk.app.of("voice_steer")] == ["use the blue one"]


async def test_run_pressed_on_the_half_starts_it_and_the_rest_goes_to_that_task(talk):
    await talk.cut()
    await talk.app.send("start", task="t1", text=FIRST, mode="act")
    await talk.says(12.7, 14.0, REST, intent("unclear", REST, complete=True))
    assert [e.fields["text"] for e in talk.app.of("voice_steer")] == [WHOLE]


async def test_voice_off_forgets_it(talk):
    await talk.cut()
    await talk.app.send("set_live_voice", on=False)
    await talk.app.voice_on()
    await talk.says(15.0, 16.0, "Open the Notes app", intent("request", "Open the Notes app", complete=True))
    assert talk.started() == ["Open the Notes app"]


async def test_a_request_cut_off_while_a_task_runs_is_queued_as_before(talk):
    await talk.app.start()
    await talk.cut()
    assert talk.app.live._queued == [FIRST]


async def test_korean_pieces_keep_their_space():
    assert live_voice.whole("계산기를 열고", "십이 곱하기 칠") == "계산기를 열고 십이 곱하기 칠"
    assert live_voice.whole("打开计算器", "算一下") == "打开计算器算一下"


@pytest.mark.parametrize("reply", [[], [intent("chat", REST, complete=True)], [intent("unclear", REST, complete=True)]])
@pytest.mark.parametrize("began, joins", [(13.5, True), (13.6, False)])
async def test_what_the_ear_takes_for_no_request_joins_only_right_after_the_first_half(talk, began, joins, reply):
    await talk.cut()
    await talk.says(began, began + 1, REST, *reply)
    assert talk.started() == ([WHOLE] if joins else [])


async def test_a_sentence_that_was_not_the_rest_leaves_time_to_go_on(talk):
    await talk.cut()
    await talk.begins(15.9)
    await talk.quiet_until(17.0)
    await talk.ends(17.0, "mm", intent("ack", "mm", complete=True))
    await talk.quiet_until(18.4)
    assert talk.app.live._half is not None
    await talk.quiet_until(18.5)
    assert talk.app.live._half is None


async def test_the_questions_are_in_the_language_of_the_request(talk):
    await talk.cut(heard="发邮件给张三告诉他")
    await talk.quiet_until(16.5)
    assert talk.alerts() == ["请接着说", "没听到后半句，未开始。请完整地再说一遍: “发邮件给张三告诉他”"]


async def test_a_stop_said_right_after_the_rest_keeps_the_whole_from_starting(talk):
    await talk.cut()
    await talk.begins(13.0)
    await talk.app.backend.says(LiveEvent("heard", text=REST))
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    await talk.begins(14.2)  # before the reply to the rest
    await talk.app.backend.says(intent("change", REST, complete=True), DONE)
    assert talk.started() == []
    await talk.ends(14.8, "stop", intent("stop", "stop", complete=True))
    assert talk.started() == []


async def test_other_words_after_the_rest_let_the_whole_start(talk):
    await talk.cut()
    await talk.begins(13.0)
    await talk.app.backend.says(LiveEvent("heard", text=REST))
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    await talk.begins(14.2)
    await talk.app.backend.says(intent("change", REST, complete=True), DONE)
    await talk.ends(14.8, "mm", intent("ack", "mm", complete=True))
    assert talk.started() == [WHOLE]


async def test_a_request_dropped_is_told_as_not_started(talk):
    await talk.cut()
    await talk.says(13.0, 14.0, "never mind", intent("cancel_queued", "never mind", complete=True))
    told = [e.fields for e in talk.app.of("voice_intent") if e.fields["text"] == FIRST and not e.fields["done"]]
    assert len(told) == 1 and told[0]["note"]


async def test_a_typed_task_of_other_words_ends_the_wait(talk):
    await talk.cut()
    await talk.app.start()
    assert talk.app.live._half is None and talk.app.live._started_by is None


async def test_a_half_the_ear_cannot_place_waits_behind_a_running_task_like_any_other(talk):
    await talk.app.start()
    await talk.says(10.0, 12.0, FIRST, intent("unclear", FIRST, complete=False))
    assert talk.app.live._half is None and talk.in_box() == []


@pytest.mark.parametrize("reply", [
    [intent("request", FIRST, complete=False)], [intent("unclear", FIRST, complete=False)]])
async def test_a_stop_said_before_the_reply_to_the_first_half_ends_it(talk, reply):
    await talk.begins(10.0)
    await talk.app.backend.says(LiveEvent("heard", text=FIRST))
    talk.clock.now = 12.0
    await talk.app.live.speech_end()
    await talk.begins(12.3)
    await talk.app.backend.says(*reply, DONE)
    await talk.ends(12.8, "stop", intent("stop", "stop", complete=True))
    await talk.says(14.0, 15.0, REST, intent("change", REST, complete=True))
    assert WHOLE not in talk.started()


async def test_never_mind_drops_only_what_waits_and_the_request_on_its_way_is_held(talk):
    await talk.says(10.0, 12.0, "Open the Notes app", intent("request", "Open the Notes app", complete=True))
    await talk.says(12.5, 13.0, "never mind", intent("cancel_queued", "never mind", complete=True))
    assert talk.app.live._hold_start is not None


async def test_the_apps_own_voice_is_not_the_rest(talk):
    await talk.cut()
    await talk.app.backend.says(LiveEvent("said", text="Sure, go on please"), LiveEvent("audio", data=b"\x00\x10" * 12000))
    talk.app.live._overlap.until = 13.0
    await talk.says(13.1, 14.0, "Sure, go on please", intent("change", "Sure, go on please", complete=True))
    assert talk.started() == []


@pytest.mark.parametrize("kind", ["request", "unclear"])
async def test_the_wait_is_told_and_logged_as_done(talk, kind):
    await talk.says(10.0, 12.0, FIRST, intent(kind, FIRST, complete=False))
    told = talk.app.of("voice_intent")[-1].fields
    assert (told["done"], told["note"]) == (True, live_voice.WAITS_FOR_REST)
    assert [fields["done"] for event, fields in talk.app.marks if event == "live_intent"] == [True]


async def test_a_rest_with_no_words_heard_is_asked_for_again(talk):
    await talk.cut()
    await talk.begins(13.0)
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    await talk.app.backend.says(intent("request", REST, complete=True), DONE)
    assert talk.started() == [] and talk.alerts()[-1] != "Go on, I am waiting for the rest"


async def test_a_whole_sentence_the_ear_cannot_place_is_not_held(talk):
    await talk.says(10.0, 12.0, "Open the Notes app", intent("unclear", "Open the Notes app", complete=True))
    assert talk.in_box() == [] and "say it again" in talk.alerts()[-1]
    assert talk.app.of("voice_intent")[-1].fields["done"] is False


async def test_the_log_says_that_a_request_was_cut_off(talk):
    await talk.cut()
    assert [fields["why"] for event, fields in talk.app.marks if event == "live_intent"] == ["cut_off"]


async def test_an_older_tool_call_with_no_words_heard_adds_nothing(talk):
    await talk.cut()
    await talk.begins(13.0)
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    before = len(talk.alerts())
    await talk.app.backend.says(call("start_task", text=REST), DONE)
    assert talk.started() == [] and len(talk.alerts()) > before
    await talk.says(15.0, 16.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


async def test_a_half_the_ear_cannot_place_does_not_wait_beside_a_request_on_its_way(talk):
    await talk.says(5.0, 7.0, "Open the Notes app", intent("request", "Open the Notes app", complete=True))
    await talk.says(10.0, 12.0, FIRST, intent("unclear", FIRST, complete=False))
    assert (talk.started(), talk.in_box()) == (["Open the Notes app"], [])
    assert "Didn't catch that" in talk.alerts()[-1]


async def test_a_change_reaches_the_running_task_while_the_next_sentence_is_said(talk):
    await talk.app.start()
    await talk.begins(10.0)
    await talk.app.backend.says(LiveEvent("heard", text="use the blue one"))
    talk.clock.now = 12.0
    await talk.app.live.speech_end()
    await talk.begins(12.5)
    await talk.app.backend.says(intent("change", "use the blue one", complete=True), DONE)
    assert [e.fields["text"] for e in talk.app.of("voice_steer")] == ["use the blue one"]
    assert talk.app.live._deferred == []


# --- the checks of a request said in one go hold for one said in two (review, 2026-12-25) ---------------------------
AMOUNT = "Send Anna"


async def test_an_amount_heard_once_is_read_back_before_the_whole_starts(talk):
    await talk.cut(heard=AMOUNT)
    await talk.says(13.0, 14.0, "1500 dollars", intent("change", "1500 dollars", complete=True), reason=ONE_HEARING)
    assert talk.started() == [] and "1500" in talk.alerts()[-1]
    await talk.says(15.0, 15.5, "yes", intent("ack", "yes", complete=True), local_words="yes")
    assert talk.started() == [f"{AMOUNT} 1500 dollars"]


@pytest.mark.parametrize("kind", ["request", "unclear"])
async def test_an_amount_heard_once_in_the_first_half_is_read_back_once_the_request_is_whole(talk, kind):
    first = "Send 1500 dollars to"
    await talk.says(10.0, 12.0, first, intent(kind, first, complete=False), reason=ONE_HEARING)
    assert talk.started() == [] and talk.alerts() == ["Go on, I am waiting for the rest"]
    await talk.says(13.0, 14.0, "Anna", intent("change", "Anna", complete=True))
    assert talk.started() == [] and "1500" in talk.alerts()[-1]


async def test_an_amount_that_two_hearings_differ_in_does_not_start(talk):
    await talk.cut(heard=AMOUNT)
    await talk.says(13.0, 14.0, "50 dollars", intent("change", "50 dollars", complete=True), local_words="FIFTEEN DOLLARS")
    assert talk.started() == []


async def test_a_quote_of_the_whole_request_is_no_number_conflict(talk):
    first = "Send 1500 dollars to"
    await talk.cut(heard=first)
    await talk.says(13.0, 14.0, "Anna", intent("request", f"{first} Anna", complete=True))
    assert talk.started() == [f"{first} Anna"]


@pytest.mark.parametrize("reply", [[], [intent("change", REST, complete=True)], [intent("unclear", REST, complete=True)]])
async def test_a_rest_too_quiet_to_act_on_starts_nothing_and_can_be_said_again(talk, reply):
    await talk.cut()
    await talk.says(13.0, 14.0, REST, *reply, faint=True)
    assert talk.started() == []
    await talk.says(15.0, 16.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


@pytest.mark.parametrize("flags", [{"faint": True}, {"local_words": "SEND FIFTEEN DOLLARS TO"}])
async def test_a_first_half_too_quiet_or_heard_in_two_ways_is_not_kept(talk, flags):
    first = "Send 50 dollars to"
    await talk.says(10.0, 12.0, first, intent("unclear", first, complete=False), **flags)
    assert talk.in_box() == [] and talk.app.live._half is None


async def test_a_rest_that_only_points_at_something_is_asked_about_and_the_answer_goes_with_it(talk):
    await talk.cut(heard="In Mail please")
    await talk.says(13.0, 14.0, "click it", intent("request", "click it", complete=True, needs_which=True))
    assert talk.started() == []
    await talk.says(15.0, 16.0, "the blue button", intent("change", "the blue button", complete=True))
    assert len(talk.started()) == 1 and "In Mail please click it" in talk.started()[0] and "blue" in talk.started()[0]


async def test_a_quote_of_the_first_half_alone_does_not_start_other_words(talk):
    await talk.cut()
    await talk.says(13.0, 14.0, "delete everything", intent("request", FIRST, complete=True))
    assert talk.started() == []


async def test_a_half_behind_a_request_that_waits_is_queued_as_before(talk):
    await talk.begins(5.0)
    await talk.app.backend.says(LiveEvent("heard", text="Open the Notes app"))
    talk.clock.now = 7.0
    await talk.app.live.speech_end()
    await talk.begins(7.5)
    await talk.app.backend.says(intent("request", "Open the Notes app", complete=True), DONE)
    await talk.ends(9.0, FIRST, intent("request", FIRST, complete=False))
    assert talk.started() == ["Open the Notes app"] and talk.app.live._queued == [FIRST]


async def test_another_task_ending_the_wait_is_told(talk):
    await talk.cut()
    await talk.app.start()
    assert [e.fields["note"] for e in talk.app.of("voice_intent") if not e.fields["done"]] == [live_voice.HALF_DROPPED]


async def test_the_first_half_said_again_starts_once_the_ear_calls_it_whole(talk):
    await talk.cut(heard="Open Calculator")
    await talk.says(13.0, 14.0, "Open Calculator", intent("request", "Open Calculator", complete=True))
    assert talk.started() == ["Open Calculator"]


async def test_words_heard_once_with_no_number_in_them_are_no_doubt(talk):
    await talk.cut()
    await talk.says(13.0, 14.0, REST, reason=ONE_HEARING)
    assert talk.started() == [WHOLE]


async def test_an_amount_in_a_request_cut_off_while_a_task_runs_is_read_back_at_once(talk):
    first = "Send 1500 dollars to"
    await talk.app.start()
    await talk.says(10.0, 12.0, first, intent("request", first, complete=False), reason=ONE_HEARING)
    assert talk.app.live._queued == [] and "1500" in talk.alerts()[-1]


async def test_a_corrected_amount_goes_with_the_request_it_corrects(talk):
    await talk.says(5.0, 7.0, "Send Anna 1500 dollars", intent("request", "Send Anna 1500 dollars", complete=True), reason=ONE_HEARING)
    await talk.says(8.0, 9.0, "no 1700", intent("change", "no 1700", complete=True), reason=ONE_HEARING)
    assert talk.started() == [] and "1700" in talk.alerts()[-1]


# --- second review, 2026-12-25 --------------------------------------------------------------------------------------
@pytest.mark.parametrize("later, kind", [("Send Ben 1500 dollars", "request"), ("Open the Notes app", "request"),
                                         ("no the calculator", "change")])
async def test_four_seconds_without_a_rest_end_the_wait_and_what_is_said_next_is_a_request_of_its_own(talk, later, kind):
    await talk.cut()
    await talk.quiet_until(15.99)
    assert talk.app.live._half is not None
    before = len(talk.alerts())
    await talk.quiet_until(16.0)
    assert talk.app.live._half is None and talk.started() == []
    assert [FIRST in text and "Say all of it again" in text for text in talk.alerts()[before:]] == [True]
    await talk.says(17.0, 18.0, later, intent(kind, later, complete=True))
    assert talk.started() == [later]


@pytest.mark.parametrize("words, how", [("1500 dollars", {"reason": ONE_HEARING}), ("50 dollars", {"local_words": "FIFTEEN DOLLARS"}),
                                        (REST, {"faint": True}), (REST, {"failed": True}), (REST, {"no_reply": True})])
async def test_a_rest_in_doubt_that_the_ear_made_no_call_for_is_left_out_and_can_be_said_again(talk, words, how):
    await talk.cut(heard=AMOUNT)
    await talk.says(13.0, 14.0, words, **how)
    assert talk.started() == []
    await talk.says(14.5, 15.0, "a card", intent("change", "a card", complete=True))
    assert talk.started() == [f"{AMOUNT} a card"]


async def test_a_rest_whose_reply_the_provider_refused_starts_nothing(talk):
    await talk.cut()
    await talk.begins(13.0)
    await talk.app.backend.says(LiveEvent("heard", text="I will"))
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    await talk.app.backend.says(LiveEvent("turn_done", text="No credit left.", reason=NO_CREDIT))
    assert talk.started() == []


async def test_a_rest_with_no_reply_in_time_starts_nothing(talk):
    await talk.cut()
    talk.app.live._reply_timeout_s = 0.02
    await talk.begins(13.0)
    await talk.app.backend.says(LiveEvent("heard", text="I will"))
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    waiting = asyncio.create_task(talk.app.live._let_go_without_reply(talk.app.live._turn))
    await asyncio.sleep(0)
    await waiting
    assert talk.started() == [] and talk.app.live._half is not None


async def test_a_stop_heard_here_before_an_unclear_reply_ends_the_first_half(talk):
    await talk.begins(10.0)
    await talk.app.backend.says(LiveEvent("heard", text=FIRST))
    talk.clock.now = 12.0
    await talk.app.live.speech_end()
    talk.app.live._stop_said = talk.app.live._turns + 1
    await talk.app.backend.says(intent("unclear", FIRST, complete=False), DONE)
    assert talk.app.live._half is None and talk.in_box() == []


@pytest.mark.parametrize("complete", [True, False])
async def test_an_unclear_piece_said_later_is_asked_for_again_and_the_wait_goes_on(talk, complete):
    await talk.cut()
    await talk.says(14.0, 15.0, "and also say the", intent("unclear", "and also say the", complete=complete))
    assert "say it again" in talk.alerts()[-1] and talk.started() == []
    await talk.says(15.5, 16.5, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


async def test_the_apps_own_voice_does_not_end_the_wait(talk):
    await talk.cut()
    await talk.app.backend.says(LiveEvent("said", text="Sure, go on and click it please"), LiveEvent("audio", data=b"\x00\x10" * 12000))
    talk.app.live._overlap.until = 13.0
    await talk.says(13.1, 14.0, "Sure, go on and click it please", intent("request", "Sure, go on and click it please", complete=True, needs_which=True))
    assert talk.app.live._half is not None and talk.started() == []


async def test_a_stop_word_heard_on_this_machine_ends_the_wait(talk):
    await talk.cut()
    await talk.app.live._control(live_voice.STOP)
    assert talk.app.live._half is None


async def test_the_full_instruction_repeated_after_two_hearings_differed_stands_alone(talk):
    await talk.cut(heard=AMOUNT)
    await talk.says(13.0, 14.0, "50 dollars", intent("change", "50 dollars", complete=True), local_words="FIFTEEN DOLLARS")
    assert talk.started() == [] and talk.alerts()[-1].endswith("Is that right?")
    again = "Send 50 dollars to Anna"
    await talk.says(15.0, 17.0, again, intent("request", again, complete=True), local_words=again.upper())
    assert talk.started() == [] and talk.alerts()[-1] == ask_whole(again, False)  # no yes was said yet
    await talk.says(18.0, 18.8, "yes", intent("ack", "yes", complete=True))
    assert talk.started() == [again]


async def test_what_is_said_after_the_microphone_was_gone_is_not_the_rest(talk):
    # Words said in the gap ("do not") are lost: the half and what follows them are no one request.
    await talk.cut()
    before = len(talk.alerts())
    await talk.app.live._hear_anew()
    await talk.quiet_until(12.1)
    assert talk.app.live._half is None and [FIRST in text for text in talk.alerts()[before:]] == [True]
    await talk.says(15.0, 16.0, REST, intent("change", REST, complete=True))
    assert WHOLE not in talk.started()


async def test_a_microphone_that_was_gone_says_nothing_of_a_wait_when_there_is_none(talk):
    await talk.app.live._hear_anew()
    assert talk.alerts() == []


async def test_a_rest_said_in_full_before_the_microphone_was_gone_still_joins(talk):
    await talk.cut()
    await talk.begins(13.0)
    await talk.app.backend.says(LiveEvent("heard", text=REST))
    talk.clock.now = 14.0
    await talk.app.live.speech_end()
    await talk.app.live._hear_anew()
    await talk.app.backend.says(intent("change", REST, complete=True), DONE)
    assert talk.started() == [WHOLE]


@pytest.mark.parametrize("reply", [[intent("change", REST, complete=True)], [intent("unclear", REST, complete=True)]])
async def test_a_first_half_decided_after_the_microphone_was_gone_waits_for_no_rest(talk, reply):
    await talk.begins(10.0)
    await talk.app.backend.says(LiveEvent("heard", text=FIRST))
    talk.clock.now = 12.0
    await talk.app.live.speech_end()
    await talk.app.live._hear_anew()
    await talk.app.backend.says(intent("request", FIRST, complete=False), DONE)
    await talk.says(12.8, 14.0, REST, *reply)
    assert WHOLE not in talk.started()
    await talk.quiet_until(14.1)
    assert talk.app.live._half is None and "Go on, I am waiting for the rest" not in talk.alerts()


async def test_a_half_kept_after_the_microphone_was_gone_is_asked_for_at_once(talk):
    await talk.begins(10.0)
    await talk.app.backend.says(LiveEvent("heard", text=FIRST))
    talk.clock.now = 12.0
    await talk.app.live.speech_end()
    await talk.app.live._hear_anew()
    await talk.app.backend.says(intent("request", FIRST, complete=False), DONE)
    await talk.quiet_until(12.1)
    assert ["Say all of it again" in text for text in talk.alerts()] == [True]


async def test_a_request_begun_after_the_microphone_was_gone_waits_for_its_rest_as_ever(talk):
    await talk.app.live._hear_anew()
    await talk.cut(15.0, 17.0)
    await talk.says(18.0, 19.0, REST, intent("change", REST, complete=True))
    assert talk.started() == [WHOLE]


# --- what is not joined to the request before it --------------------------------------------------------------------
async def begun_before_run(talk, first, rest, *reply, **how):
    """Run is pressed on the first half while its rest is being said."""
    await talk.cut(heard=first)
    await talk.begins(12.7)
    await talk.app.send("start", task="t1", text=first, mode="act")
    await talk.ends(14.0, rest, *reply, **how)
    return [e.fields["text"] for e in talk.app.of("voice_steer")]


@pytest.mark.parametrize("faint, sent", [(False, [WHOLE]), (True, [])])
async def test_a_rest_begun_before_run_goes_to_the_task_only_if_it_was_loud_enough(talk, faint, sent):
    assert await begun_before_run(talk, FIRST, REST, intent("change", REST, complete=True), faint=faint) == sent


async def test_an_amount_in_a_rest_begun_before_run_is_read_back_first(talk):
    rest = "1500 dollars"
    assert await begun_before_run(talk, AMOUNT, rest, intent("change", rest, complete=True), reason=ONE_HEARING) == []
    assert "1500" in talk.alerts()[-1]


async def test_a_change_whose_task_ended_follows_that_task_and_joins_nothing():
    app = App(FakeAgent([("Reading", "app.read()")], step_delay=0.05))
    await app.voice_on()
    await app.send("start", task="t1", text="Open the calculator", mode="act")
    await app.speak(FIRST)
    await app.live.speech_start()  # right after it, before its answer
    await app.backend.says(intent("ack", FIRST, complete=False), DONE)
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("heard", text=REST))
    await app.live.speech_end()
    await app.send("resume", task="t1")
    async with asyncio.timeout(2):
        while app.session._running():
            await asyncio.sleep(0.01)
    await app.backend.says(intent("change", REST, complete=True), DONE)
    assert [e.fields["text"] for e in app.of("voice_request")] == [f'After the last task ("Open the calculator"): {REST}']
    await app.session.close()


async def test_a_corrected_number_is_asked_about_with_the_first_words_and_waits_for_a_yes(talk):
    first = "Send 1500 dollars to"
    await talk.app.start()
    await talk.says(10.0, 12.0, first, intent("request", first, complete=False), reason=ONE_HEARING)
    assert "1500" in talk.alerts()[-1]
    await talk.says(12.7, 13.5, "no, 1600", intent("change", "no, 1600", complete=True))
    assert talk.app.live._queued == [] and talk.alerts()[-1] == ask_both("Send 1500 dollars to, no, 1600", False)
    await talk.says(15.0, 15.8, "yes", intent("ack", "yes", complete=True))
    assert talk.app.live._queued == [AS_ONE_EN.format(words="Send 1500 dollars to, no, 1600")]
