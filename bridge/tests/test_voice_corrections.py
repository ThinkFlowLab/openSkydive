"""A spoken retry must reach the running task before another voice can let it continue."""
import asyncio

import pytest

from .test_live_voice import SLOW, App, LiveEvent, Steerable, call
from .test_local_words import FakeSpotter, spoken
from .test_voice_undelivered import Refusing, holder, running, said_while_running


def ear(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": kind, "evidence": evidence, **more})


@pytest.mark.parametrize("timeout", [False, True])
async def test_lost_change_cannot_be_released_by_a_local_continue(timeout):
    spotter = FakeSpotter("把金额改成两千元")
    app = App(spotter=spotter, reply_timeout_s=0.01 if timeout else 3.0)
    await app.voice_on()
    await app.start()
    await spoken(app)
    if timeout:
        await asyncio.sleep(0.06)
    else:
        await app.backend.says(LiveEvent("turn_done"))
    assert holder(app) == "voice"
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
    assert holder(app) == "voice" and not app.of("resumed")
    await app.send("resume", task="t1")
    assert holder(app) is None
    spotter.final = spotter.partial = "等一下"
    await spoken(app)
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
    assert holder(app) is None  # RFC v2: going on is the ear's resume with the user's words
    await app.session.close()


async def test_a_rejected_change_blocks_cloud_resume_even_if_already_paused():
    app = running(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await said_while_running(app, "等一下", call("pause"))
    await app.speak("把金额改成两千元")
    await app.backend.says(call("steer", text="把金额改成两千元"), LiveEvent("turn_done"))
    await app.speak("继续")
    await app.backend.says(call("resume"), LiveEvent("turn_done"))
    assert holder(app) == "voice" and not app.of("resumed")
    await app.session.close()


@pytest.mark.parametrize("local,heard,tool", [
    ("把金额改成两千元", "把金额改成20000元", "把金额改成2000元"),
    ("把账号改成零零一二三四五六", "把账号改成00123465", "把账号改成00123465"),
    ("把金额改成两千元", "把金额改成2000元", "把金额改成20000元"),
])
async def test_conflict_stays_paused_until_a_corrected_instruction_is_taken(local, heard, tool):
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    spotter = FakeSpotter(local)
    app = App(agent, spotter=spotter)
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text=heard), call("steer", text=tool), LiveEvent("turn_done"))
    assert not app.of("voice_steer") and not agent.steered
    assert holder(app) == "voice" and app.of("voice_alert")
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
    assert holder(app) == "voice"
    spotter.final = spotter.partial = local
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text=local), call("steer", text=local), LiveEvent("turn_done"))
    assert len(agent.steered) == 1 and agent.steered[0].endswith(local)
    assert holder(app) == "voice"
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
    assert holder(app) is None  # RFC v2: going on is the ear's resume with the user's words
    await app.session.close()


@pytest.mark.parametrize("active", [False, True])
async def test_conflicting_task_is_neither_started_nor_queued(active):
    app = running()
    await app.voice_on()
    if active:
        await app.start()
    await app.speak("把金额填成2000元")
    await app.backend.says(call("start_task", text="把金额填成20000元"), LiveEvent("turn_done"))
    assert not app.of("voice_request") and not app.of("voice_queue")
    assert app.of("voice_alert")
    if active:
        assert holder(app) == "voice"
    await app.session.close()


async def test_an_empty_reply_during_an_existing_voice_pause_still_needs_a_retry():
    app = running()
    await said_while_running(app, "等一下", call("pause"))
    await app.speak()
    await app.backend.says(LiveEvent("turn_done"))
    await app.speak("继续")
    await app.backend.says(LiveEvent("turn_done"))
    assert holder(app) == "voice"
    await app.session.close()


async def test_local_continue_does_not_release_a_rejected_change_before_reply_ends():
    spotter = FakeSpotter("替换成备用地址")
    app = App(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=spotter)
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text=spotter.final), call("steer", text=spotter.final))
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("turn_done"))
    assert holder(app) == "voice" and not app.of("resumed")
    await app.session.close()


@pytest.mark.parametrize("word", ["继续", "好的"])
async def test_local_words_cannot_release_an_unanswered_change(word):
    spotter = FakeSpotter("把金额改成两千元")
    app = App(spotter=spotter)
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert holder(app) == "voice_soft"
    spotter.final = spotter.partial = word
    await spoken(app)
    assert app.session._arbiter.paused and not app.of("resumed")  # RFC v2: the words go to the ear, still held
    await app.backend.says(LiveEvent("turn_done"))  # the change: nothing done
    await app.backend.says(LiveEvent("heard", text=word), ear("ack" if word == "好的" else "resume", word),
                           LiveEvent("turn_done"))  # said over it: it cannot let the lost change go
    spotter.final = spotter.partial = "继续"
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
    assert holder(app) == "voice" and not app.of("resumed")
    await app.session.close()
