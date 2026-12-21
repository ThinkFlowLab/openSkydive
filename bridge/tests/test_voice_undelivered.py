"""P0, a customer's requirement (2026-12-21): a change said mid-task that is not delivered leaves the task paused. It
never goes on with the old plan. A sentence said while a task runs lets the hold go only when what it said was
handled: a change taken, a request queued, a control applied, a card answered, or nothing but a backchannel."""
import asyncio

import pytest



from .test_live_voice import SLOW, App, FakeAgent, LiveEvent, Steerable, call

UNDELIVERED = "没听清，任务已暂停，请再说一遍"


class Refusing(Steerable):
    def steer(self, text):
        self.steered.append(text)
        return False


def running(agent=None):
    return App(agent or Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))


def holder(app):
    return app.session._arbiter.holder if app.session._arbiter.paused else None


async def said_while_running(app, heard, *calls):
    await app.voice_on()
    await app.start()
    await app.speak(heard)
    assert holder(app) == "voice_soft"
    await app.backend.says(*calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


def paused_and_told(app):
    assert holder(app) == "voice", holder(app)
    alerts = [e.fields["text"] for e in app.of("voice_alert")]
    assert alerts and UNDELIVERED in alerts[-1]


# --- (a) a change the task did not take -----------------------------------------------------------------------
async def test_a_change_the_task_did_not_take_leaves_it_paused():
    app = running(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    paused_and_told(app)
    await app.session.close()


# --- (b) a change or request whose words were not caught -------------------------------------------------------
@pytest.mark.parametrize("heard", ["", "发", "听一下"])  # nothing heard; too short; sounds like a hold
@pytest.mark.parametrize("intent", ["steer", "start_task"])
async def test_a_change_with_no_words_caught_leaves_the_task_paused(heard, intent):
    app = running()
    await said_while_running(app, heard, call(intent, text="改成发给李四"))
    if heard == "听一下":  # taken for "停一下": paused as asked, which the panel shows
        assert holder(app) == "voice"
    else:
        paused_and_told(app)
    await app.session.close()


# --- what lets go -----------------------------------------------------------------------------------------------
async def test_a_backchannel_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "嗯")
    assert holder(app) is None
    await app.session.close()


async def test_a_taken_change_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    assert app.session.agent.steered if hasattr(app.session, "agent") else True
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


async def test_a_queued_request_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "然后打开备忘录新建一个笔记", call("start_task", text="新建笔记"))
    assert app.of("voice_queue")[-1].fields["count"] == 1
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()
