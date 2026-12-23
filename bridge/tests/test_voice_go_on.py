"""After a spoken pause, "continue" goes on once what the user said was taken or was only talk, and stays refused while a
correction is lost."""

import asyncio

import pytest

from openskydive_bridge import voice_decide as vd

from .test_live_voice import SLOW, App, LiveEvent, Steerable
from .test_local_words import FakeSpotter, spoken
from .test_voice_line_drops import LOSSES, Line, answered, dropped, pause_by_voice, say, talking_over_a_task, then_said, until
from .test_voice_resume import CommittedBackend, ear, holder

GO_ON = {"zh": ("继续", "继续"), "en": ("CONTINUE", "Continue.")}
REQUEST = "打开备忘录写个清单"


async def app_with(paused):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=FakeSpotter(""), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    if paused:
        await says(app, "停一下", "停一下", ear("pause", "停一下"))
        assert holder(app) == "voice"
    return app


async def says(app, local, cloud, *calls):
    """One sentence: what this computer hears, what the cloud writes, and the ear's calls."""
    app.live._spotter = FakeSpotter(local)
    await spoken(app)
    if app.live._pending:
        await app.backend.says(LiveEvent("heard", text=cloud), *calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


async def goes_on(app, language="zh"):
    local, cloud = GO_ON[language]
    await says(app, local, cloud, ear("resume", cloud))
    return holder(app) is None


@pytest.mark.parametrize("local, cloud, kind, language", [
    ("改成八乘七", "改成8乘7。", "change", "zh"), ("MAKE IT EIGHT TIMES SEVEN", "Make it 8 times 7.", "change", "en"),
    ("改成五百", "改成500", "change", "zh"), ("MAKE IT TWENTY FIVE", "Make it 25.", "change", "en"),
    ("导出 P D F", "导出PDF", "change", "zh"), ("八乘七等于多少", "8乘7等于多少？", "question", "zh"),
])
async def test_a_sentence_with_a_number_that_was_taken_or_answered_blocks_nothing(local, cloud, kind, language):
    app = await app_with(paused=True)
    try:
        await says(app, local, cloud, ear(kind, cloud))
        assert await goes_on(app, language)
    finally:
        await app.session.close()


@pytest.mark.parametrize("paused", [False, True])
async def test_small_talk_holds_the_task_and_blocks_nothing(paused):
    app = await app_with(paused)
    try:
        await says(app, "今天天气真不错啊", "今天天气真不错啊", ear("chat", "今天天气真不错啊"))
        assert holder(app) == "voice"
        assert await goes_on(app)
    finally:
        await app.session.close()


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("kind, settled", [("request", True), ("chat", False), ("question", False), ("ack", False)])
async def test_a_lost_sentence_is_settled_when_it_is_said_again_and_taken(paused, kind, settled):
    app = await app_with(paused)
    try:
        await says(app, REQUEST, REQUEST)  # the ear makes no call
        assert not await goes_on(app)
        await says(app, REQUEST, REQUEST + "。", ear(kind, REQUEST))
        assert await goes_on(app) is settled
    finally:
        await app.session.close()


@pytest.mark.parametrize("again, calls", [
    ("打开计算器算一下", (ear("request", "打开计算器算一下"),)),  # another request
    ("今天天气真不错啊", (ear("chat", "今天天气真不错啊"),)),
    (REQUEST, ()),  # lost again
    (REQUEST, (ear("unclear", REQUEST),)),
])
async def test_what_does_not_settle_a_lost_sentence_keeps_the_task_paused(again, calls):
    app = await app_with(paused=True)
    try:
        await says(app, REQUEST, REQUEST)
        await says(app, again, again, *calls)
        assert not await goes_on(app) and not app.of("resumed")
    finally:
        await app.session.close()


CHANGE, TALK, QUESTION, SOMEWHERE = "改成发给李四吧", "今天天气真不错啊", "现在做到哪一步了", "改一下那个地方"
AFTER_A_LOSS = {TALK: [ear("chat", TALK)], QUESTION: [ear("question", QUESTION)], REQUEST: [],
                SOMEWHERE: [ear("change", SOMEWHERE, needs_which=True)]}


async def continue_is_refused(app):
    before = len(app.of("resumed"))
    await then_said(app, "继续", ear("resume", "继续"))
    return app.session._arbiter.paused and len(app.of("resumed")) == before


@LOSSES
@pytest.mark.parametrize("then", AFTER_A_LOSS)
@pytest.mark.parametrize("pause", [None, pause_by_voice])
async def test_a_change_lost_with_the_line_is_not_forgotten_for_what_is_said_next(lose, then, pause):
    app, _ = await talking_over_a_task(CHANGE, then, "继续", "继续", CHANGE, "继续")
    try:
        await lose(app)
        await say(app)
        if pause is not None:
            await pause(app)
        Line.ready.set()
        await answered(app, then, *AFTER_A_LOSS[then])
        assert await continue_is_refused(app) and await continue_is_refused(app)
        await then_said(app, CHANGE, ear("change", CHANGE))
        await then_said(app, "继续", ear("resume", "继续"))
        assert not app.session._arbiter.paused
    finally:
        await app.session.close()


@LOSSES
@pytest.mark.parametrize("pause", [None, pause_by_voice])
@pytest.mark.parametrize("said, kind", [(CHANGE, "chat"), (CHANGE, "question"), (CHANGE, "ack"), ("算了", "cancel_queued"),
                                        ("算了", "ack")])
async def test_a_lost_change_stays_open_when_nothing_was_taken_after_it(lose, pause, said, kind):
    """The repeat that the model calls something else, and a take-back, which may mean the change or the task."""
    app, _ = await talking_over_a_task(CHANGE, said, "继续", "继续", CHANGE, "继续")
    try:
        await lose(app)
        await say(app)
        if pause is not None:
            await pause(app)
        Line.ready.set()
        await answered(app, said, ear(kind, said))
        if not app.session._arbiter.paused:  # an ack lets the task go on: a pause comes later
            await pause_by_voice(app)
        assert await continue_is_refused(app) and await continue_is_refused(app)
        await then_said(app, CHANGE, ear("change", CHANGE))
        await then_said(app, "继续", ear("resume", "继续"))
        assert not app.session._arbiter.paused
    finally:
        await app.session.close()


async def test_of_two_sentences_lost_in_a_row_both_are_kept():
    app, _ = await talking_over_a_task(CHANGE, REQUEST, TALK, REQUEST, "继续")
    try:
        await dropped(app)
        await say(app)
        await until(lambda: app.live._pending)
        await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
        await then_said(app, TALK, ear("chat", TALK))
        await then_said(app, REQUEST, ear("request", REQUEST))
        assert await continue_is_refused(app)
    finally:
        await app.session.close()


async def test_each_lost_request_is_settled_for_itself_and_a_change_that_is_taken_settles_all():
    other = "把标题改成蓝色的字"
    app = await app_with(paused=True)
    try:
        await says(app, REQUEST, REQUEST)
        await says(app, other, other)
        await says(app, other, other, ear("request", other))
        assert not await goes_on(app)
        await says(app, "改成发给李四吧", "改成发给李四吧", ear("change", "改成发给李四吧"))
        assert await goes_on(app)
    finally:
        await app.session.close()


@pytest.mark.parametrize("local, cloud, kind", [
    ("再加一行改成五百", "再加一行", "change"), ("改成五百", "改成", "change"), ("今天真热改成五百", "今天真热", "chat"),
])
async def test_words_that_the_cloud_lost_keep_the_task_paused(local, cloud, kind):
    app = await app_with(paused=True)
    try:
        await says(app, local, cloud, ear(kind, cloud))
        assert not await goes_on(app)
    finally:
        await app.session.close()


async def test_a_change_does_not_settle_what_is_lost_of_its_own_sentence():
    app = await app_with(paused=True)
    try:
        app.live._spotter = FakeSpotter("改成发给李四吧")
        await spoken(app)
        app.live._unsettled.append(app.live._pending[0])
        await app.backend.says(LiveEvent("heard", text="改成发给李四吧"), ear("change", "改成发给李四吧"), LiveEvent("turn_done"))
        await asyncio.sleep(0.02)
        assert not await goes_on(app)
    finally:
        await app.session.close()


@pytest.mark.parametrize("here, cloud, more", [
    ("改成八乘七", "改成8乘7", False), ("MAKE IT TWO THOUSAND", "Make it 2,000.", False), ("导出 P D F", "导出PDF", False),
    ("改成两千三百", "改成2300", False), ("改成三百五十", "改成350", False),
    ("禁止继续改成五百", "禁止继续", True), ("CHANGE IT TO TWENTY FIVE", "Change it to", True), ("改成五百", "改成", True),
    ("改成五百", "改成800", True), ("不要继续", "继续", True), ("", "继续", False), ("继续", "", True), ("嗯", "", False),
    ("把八改成九再发出去", "把8改成9", True), ("把八乘七改成五百吧", "把8乘7改成500", False), ("改成七", "改成9", False),
])
def test_only_words_or_numbers_that_the_cloud_lacks_count_as_more_heard_here(here, cloud, more):
    assert vd.more_said(here, cloud) is more
