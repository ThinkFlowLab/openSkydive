"""When you start to speak and no task runs, the driver's process starts and connects, ahead of the task (Windows).

On Windows a task's first call waited 1.56 s (median of 29 tasks, 2026-12-23): 0.75 s for the driver's worker to start
and 0.5 s for it to connect to the native driver. A spoken request takes 4 s or more from its first sound to its task,
so both can be done by then. Connecting reads nothing on screen, acts on nothing and sends nothing anywhere.
"""

import asyncio
import inspect
import sys
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_warm
from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.driver_warm import CONNECT_AND_LIST, CONNECT_ONLY
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.real_agent import RESET_TOOL, RealAgent
from openskydive_bridge.run_log import VARIABLE as RUN_LOGS
from openskydive_bridge.scope import OneApp

from .test_build_off_loop import Built
from .test_live_voice import App

WARM, WARM_AND_LIST, LIST = "warm", "warm and list", "list"


class Driver:
    """The driver's connection: one call at a time, as computer_use_agent/connection.py; it records each call."""

    def __init__(self, warm_s=0.0, holds_reset=False, warm_fails=False):
        self.calls, self.cut = [], []
        self.warm_s, self.warm_fails = warm_s, warm_fails
        self.reset_may_end = asyncio.Event()  # a reset takes until this is set
        if not holds_reset:
            self.reset_may_end.set()
        self._lock = asyncio.Lock()

    async def call(self, name, arguments):
        early = {CONNECT_ONLY: WARM, CONNECT_AND_LIST: WARM_AND_LIST}
        kind = "reset" if name == RESET_TOOL else early.get(arguments["code"], LIST)
        async with self._lock:
            self.calls.append(kind)
            try:
                await asyncio.sleep(self.warm_s if kind == WARM else 0)
                if kind == "reset":
                    await self.reset_may_end.wait()
            except asyncio.CancelledError:
                self.cut.append(kind)
                raise
        text = "'Notes' 1 window(s)" if kind == LIST else ""
        return SimpleNamespace(isError=kind == WARM and self.warm_fails,
                               content=[SimpleNamespace(type="text", text=text)])


async def came(driver, *calls):
    """Waits for these calls, not for a time: Windows' clock moves in steps of 15.6 ms."""
    async with asyncio.timeout(5):
        while len(driver.calls) < len(calls):
            await asyncio.sleep(0.001)
    assert driver.calls == list(calls)


class Authorize:
    async def __call__(self, title, code, **options):
        return None

    async def may_look(self, code):
        return None


def agent_with(cls, driver, platform="win32"):
    agent = cls({RUN_LOGS: "off"})
    agent._agent = Built()

    async def call(name, inputs):
        return SimpleNamespace(success=True, data={"content": ""}, error=None)

    agent._refresh_apps(SimpleNamespace(call=call, connection=driver))
    agent._warmth.platform = platform
    agent.marks = []
    agent._mark = lambda event, **fields: agent.marks.append((event, fields))
    return agent


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def run(agent):
    return agent.run("Do it", "c", lambda kind, data: None, Authorize())


CLASSES = pytest.mark.parametrize("cls", [RealAgent, JiuwenAgent])


# --- the driver -------------------------------------------------------------------------------------------
@CLASSES
async def test_warming_only_connects_and_the_task_then_lists_the_apps(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    assert agent.warm_driver() is True
    await settle()
    assert driver.calls == [WARM]
    assert await run(agent) == "Done."
    assert driver.calls == [WARM, LIST, "reset"]  # listed at the task's start, not before it; reset at its end


def test_connecting_asks_the_driver_for_nothing_on_screen():
    for reads in ("list_apps", "list_windows", "read", "screenshot", "click", "press", "type", "app("):
        assert reads not in CONNECT_ONLY


@CLASSES
async def test_getting_ready_lists_the_apps_and_the_task_still_lists_them_itself(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    assert agent.get_ready() is True
    await settle()
    assert agent.get_ready() is False  # the bar opened again: still ready
    assert agent.warm_driver() is False  # and so for a word said
    assert driver.calls == [WARM_AND_LIST]
    assert await run(agent) == "Done."
    assert driver.calls == [WARM_AND_LIST, LIST, "reset"]


@CLASSES
@pytest.mark.parametrize("platform", ["darwin", "linux"])
async def test_getting_ready_does_nothing_on_mac_and_linux(cls, platform):
    driver = Driver()
    agent = agent_with(cls, driver, platform)
    assert agent.get_ready() is False
    await settle()
    assert driver.calls == []


@CLASSES
async def test_getting_ready_does_nothing_while_a_task_runs(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    agent._runs = 1
    assert agent.get_ready() is False
    await settle()
    assert driver.calls == []


@pytest.fixture
def runtime(monkeypatch):
    """The installed driver's own runtime."""
    module = pytest.importorskip("computer_use_mcp.runtime", reason="needs computer-use; CI installs only .[dev,mcp]")
    from computer_use.session import operations

    # A runtime guards every operation in its process, and refuses them once its call has ended: undone for the next test.
    monkeypatch.setattr(operations, "_guard", operations._guard)
    return module


# Only Windows gets its driver ready early, and Linux has another driver commit, without the name CONNECT_ONLY imports. CI's
# driver-patches job runs these on Windows.
NOT_ON_LINUX = pytest.mark.skipif(sys.platform.startswith("linux"), reason="the Linux driver is not made ready early")


@NOT_ON_LINUX
async def test_getting_ready_in_the_driver_itself_asks_for_the_apps_without_window_titles(runtime, monkeypatch):
    """``CONNECT_AND_LIST`` run by the installed driver's own runtime: its log keeps every answer, so no title is asked for."""
    from computer_use.interaction.read.acquisition.directory.service import NativeDirectory
    from computer_use.native.connection import Connection

    asked, sent = [], []

    async def request(self, method, params, *_, **__):
        asked.append((method, params))
        return {"session": "s1", "platform": "windows", "capabilities": []}

    async def query(self, query, *_, **__):
        asked.append(query)
        return {"session": "s1", "applications": []}

    monkeypatch.setattr(Connection, "request", request)
    monkeypatch.setattr(NativeDirectory, "_query", query)
    result = await runtime.Runtime(sent.append).execute({"code": CONNECT_AND_LIST, "title": "x", "executionId": 1})
    assert asked == [(None, {}), {"kind": "applications"}]  # no "windowSummary", which adds window titles
    assert "Completed" in str(result) and not result.get("isError")
    assert not any("output" in message for message in sent)


@NOT_ON_LINUX
async def test_connecting_in_the_driver_itself_sends_its_handshake_alone(runtime, monkeypatch):
    """``CONNECT_ONLY`` run by the installed driver's own runtime, with the native driver stood in for."""
    from computer_use.native.connection import Connection

    asked = []

    async def request(self, method, params, *_, **__):
        asked.append((method, params))
        return {"session": "s1", "platform": "windows", "capabilities": []}

    monkeypatch.setattr(Connection, "request", request)
    result = await runtime.Runtime([].append).execute({"code": CONNECT_ONLY, "title": "x", "executionId": 1})
    assert "Completed" in str(result) and not result.get("isError")
    assert asked == [(None, {})]  # the handshake has no operation: no listing, read, picture or input


@CLASSES
async def test_a_driver_that_is_warm_or_warming_is_not_warmed_again(cls):
    driver = Driver(warm_s=0.02)
    agent = agent_with(cls, driver)
    assert agent.warm_driver() is True
    assert agent.warm_driver() is False  # while it connects
    await asyncio.sleep(0.05)
    assert agent.warm_driver() is False  # connected
    assert driver.calls == [WARM]


@CLASSES
async def test_after_a_task_the_next_speech_warms_the_new_worker(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    await run(agent)
    before = len(driver.calls)
    agent._worker.fresh = True  # the task's end reset the worker
    assert agent.warm_driver() is True
    await settle()
    assert driver.calls[before:] == [WARM]


@CLASSES
async def test_nothing_is_warmed_while_a_task_runs(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    agent._runs = 1
    assert agent.warm_driver() is False
    await settle()
    assert driver.calls == []


@CLASSES
@pytest.mark.parametrize("platform", ["darwin", "linux"])
async def test_mac_and_linux_stay_as_they_were(cls, platform):
    driver = Driver()  # there the driver starts its next worker, connected, after each reset (patch 0008)
    agent = agent_with(cls, driver, platform)
    assert agent.warm_driver() is False
    await run(agent)
    assert WARM not in driver.calls


@CLASSES
async def test_before_the_agent_is_built_nothing_is_warmed(cls):
    agent = cls({RUN_LOGS: "off"})
    agent._warmth.platform = "win32"
    assert agent.warm_driver() is False


@CLASSES
async def test_a_task_waits_a_little_for_the_connection_and_never_cancels_it(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "WAIT_S", 0.02)
    driver = Driver(warm_s=0.1)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    assert await run(agent) == "Done."
    assert driver.cut == []  # a cancelled call has the driver reset itself
    assert driver.calls[:2] == [WARM, LIST]
    waited = [fields for event, fields in agent.marks if event == "driver_warm"]
    assert len(waited) == 1 and waited[0]["ready"] is False


@CLASSES
async def test_a_failed_connection_leaves_the_task_as_before(cls):
    driver = Driver(warm_fails=True)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    assert await run(agent) == "Done."
    assert LIST in driver.calls


@CLASSES
async def test_with_no_task_the_worker_is_let_go(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.03)
    driver = Driver()
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await asyncio.sleep(0.1)
    assert driver.calls == [WARM, "reset"]
    assert agent._worker.cleared_note() is None  # nothing of the model's was in it: the next task is told nothing
    assert agent.ledger.notice() is False and agent.session == 1  # nor that element numbers changed
    assert agent.warm_driver() is True  # and speech warms the next one


@CLASSES
async def test_speech_keeps_a_warm_worker_for_the_same_time_again(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.1)
    driver = Driver()
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await asyncio.sleep(0.06)
    agent.warm_driver()
    await asyncio.sleep(0.06)
    assert driver.calls == [WARM]
    await asyncio.sleep(0.1)
    assert driver.calls == [WARM, "reset"]


@CLASSES
async def test_a_task_going_on_is_not_reset_when_the_time_is_up(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.02)
    driver = Driver()
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    agent._runs = 1
    await asyncio.sleep(0.06)
    assert driver.calls == [WARM]


@CLASSES
async def test_speech_while_the_worker_is_let_go_warms_the_one_after_it(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.01)
    driver = Driver(holds_reset=True)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await came(driver, WARM, "reset")  # under way
    monkeypatch.setattr(driver_warm, "KEEP_S", 60)
    assert agent.warm_driver() is True
    await settle()
    assert driver.calls == [WARM, "reset"]  # the next one waits for the reset
    driver.reset_may_end.set()
    await came(driver, WARM, "reset", WARM)
    await settle()
    await run(agent)
    assert driver.calls == [WARM, "reset", WARM, LIST, "reset"]


@CLASSES
async def test_apps_are_not_listed_when_that_is_no_longer_allowed_after_a_reset(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.01)
    driver = Driver(holds_reset=True)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await came(driver, WARM, "reset")  # under way
    allowed = [True]
    assert agent.get_ready(lambda: allowed[0]) is True
    allowed[0] = False  # Private mode, or a pause
    driver.reset_may_end.set()
    await agent._warmth._warming
    assert driver.calls == [WARM, "reset"]


@CLASSES
async def test_a_task_while_the_worker_is_let_go_lists_the_apps_in_the_one_after_it(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.01)
    driver = Driver(holds_reset=True)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await came(driver, WARM, "reset")  # under way
    asyncio.get_running_loop().call_later(0.02, driver.reset_may_end.set)
    assert await run(agent) == "Done."
    assert driver.calls[:3] == [WARM, "reset", LIST]
    listed = [fields for event, fields in agent.marks if event == "apps_listed"]
    assert driver.cut == [] and all(fields["ok"] for fields in listed)


@CLASSES
async def test_a_stop_while_it_connects_still_resets_the_worker(cls):
    driver = Driver(warm_s=0.02)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    await agent.clear()
    assert driver.calls == [WARM, "reset"] and driver.cut == []


@CLASSES
async def test_nothing_runs_in_a_worker_whose_last_reset_was_not_confirmed(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    agent._worker.unconfirmed = True
    assert agent.warm_driver() is False
    await settle()
    assert driver.calls == []


@CLASSES
async def test_what_an_earlier_task_is_owed_is_still_said_after_a_worker_is_let_go(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.02)
    driver = Driver()
    agent = agent_with(cls, driver)
    await run(agent)  # its end reset the worker: the conversation's next task is told so
    agent.warm_driver()
    await asyncio.sleep(0.06)
    assert driver.calls[-2:] == [WARM, "reset"]
    assert agent._worker.cleared_note() is not None and agent.ledger.notice() is True


@CLASSES
async def test_a_closed_agent_is_not_connected_again(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "KEEP_S", 0.02)
    driver = Driver()
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    await agent.close()
    assert agent.warm_driver() is False
    await asyncio.sleep(0.05)
    assert driver.calls == [WARM]


@CLASSES
async def test_a_connection_that_hangs_is_given_up_and_the_worker_let_go(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "CONNECT_S", 0.03)
    driver = Driver(warm_s=60)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await asyncio.sleep(0.1)
    assert driver.cut == [WARM] and driver.calls == [WARM, "reset"]
    driver.warm_s = 0
    assert agent.warm_driver() is True  # and the next speech tries again


@CLASSES
async def test_a_stop_s_reset_reaches_the_driver_after_a_connection_that_hangs(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "CONNECT_S", 0.03)
    driver = Driver(warm_s=60)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    await agent.clear()
    assert driver.calls == [WARM, "reset"] and not agent._worker.unconfirmed


@CLASSES
async def test_a_task_goes_on_after_a_connection_that_hangs(cls, monkeypatch):
    monkeypatch.setattr(driver_warm, "CONNECT_S", 0.06)
    monkeypatch.setattr(driver_warm, "WAIT_S", 0.02)
    driver = Driver(warm_s=60)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    assert await run(agent) == "Done."
    assert driver.calls == [WARM, LIST, "reset"]  # not reset under the task


@CLASSES
async def test_the_run_log_does_not_call_a_worker_ready_that_was_reset_since(cls):
    driver = Driver()
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    await agent.clear()  # a stop with no task
    await run(agent)
    assert driver.calls[:3] == [WARM, "reset", LIST]
    assert [fields["ready"] for event, fields in agent.marks if event == "driver_warm"] == [False]


@CLASSES
async def test_a_stop_while_the_task_waits_for_the_connection(cls):
    driver = Driver(warm_s=0.05)
    agent = agent_with(cls, driver)
    agent.warm_driver()
    await settle()
    task = asyncio.ensure_future(run(agent))
    await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.1)
    assert driver.calls == [WARM, "reset"] and driver.cut == []  # nothing listed, and the worker reset


# --- speech -----------------------------------------------------------------------------------------------
def voice(**options):
    app = App(**options)
    app.warmed = []
    app.session._agent.warm_driver = lambda allowed: app.warmed.append(1) or True
    return app


async def test_speech_with_no_task_warms_the_driver_at_its_first_sound():
    app = voice()
    await app.voice_on()
    await app.live.speech_start()
    assert app.warmed == [1]
    assert ("live_driver_warm", {"turn": 1}) in app.marks
    await app.session.close()


async def test_speech_while_a_task_runs_warms_nothing():
    app = voice()
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    assert app.warmed == []
    await app.session.close()


async def test_private_mode_and_one_shared_app_warm_nothing():
    app = voice()
    await app.voice_on()
    app.session._private = True
    await app.live.speech_start()
    app.session._private, app.session._scope = False, OneApp("Notes")
    await app.live.speech_start()
    assert app.warmed == []
    await app.session.close()


async def test_speech_while_paused_warms_nothing():
    app = voice()
    await app.voice_on()
    app.session._arbiter.signal(pause_button("Paused"))
    await app.live.speech_start()
    assert app.warmed == []
    await app.session.close()


async def test_the_app_s_own_sound_warms_nothing():
    app = voice()
    await app.voice_on()
    app.live._overlap.until = app.live._clock() + 5  # its reply plays now: the start may be its echo
    await app.live.speech_start()
    assert app.live._turn.near_playback and app.warmed == []
    await app.session.close()


async def test_a_sentence_held_back_on_this_computer_warms_nothing():
    app = voice()
    await app.voice_on()
    app.live._not_without_recognizer = lambda turn: True  # no recognizer to hear a stop: it goes nowhere
    app.live._recognizer_failed = lambda: False
    await app.live.speech_start()
    assert app.live._turn.withheld and app.warmed == []
    await app.session.close()


async def test_a_warming_that_fails_never_stops_the_voice():
    app = voice()

    def broken(allowed):
        raise RuntimeError("driver missing")

    app.session._agent.warm_driver = broken
    await app.voice_on()
    await app.live.speech_start()
    assert app.live.on and app.live._turn is not None
    await app.session.close()


# --- the bar ----------------------------------------------------------------------------------------------
def opened_bar(**options):
    app = App(**options)
    app.readied = []
    app.session._agent.get_ready = lambda allowed: app.readied.append(allowed) or True
    return app


async def test_opening_the_bar_gets_the_driver_ready():
    app = opened_bar()
    await app.send("get_ready")
    [allowed] = app.readied
    assert allowed() is True
    app.session._private = True  # turned on while the driver still resets: the agent asks again before it lists
    assert allowed() is False
    app.session._private = False
    app.session._arbiter.signal(pause_button("Paused"))
    assert allowed() is False
    await app.session.close()


async def test_opening_the_bar_gets_nothing_ready_in_private_mode_or_with_one_shared_app():
    app = opened_bar()
    app.session._private = True
    await app.send("get_ready")
    app.session._private, app.session._scope = False, OneApp("Notes")
    await app.send("get_ready")
    assert app.readied == []
    await app.session.close()


async def test_opening_the_bar_gets_nothing_ready_while_paused():
    app = opened_bar()
    app.session._arbiter.signal(pause_button("Paused"))
    await app.send("get_ready")
    assert app.readied == []
    await app.session.close()


async def test_opening_the_bar_gets_nothing_ready_while_a_task_runs():
    app = opened_bar()
    await app.start()
    await app.send("get_ready")
    assert app.readied == []
    await app.session.close()


async def test_getting_ready_that_fails_or_that_the_agent_does_not_offer_says_nothing():
    app = opened_bar()

    def broken(allowed):
        raise RuntimeError("driver missing")

    app.session._agent.get_ready = broken
    said = len(app.events)
    await app.send("get_ready")
    del app.session._agent.get_ready
    await app.send("get_ready")
    assert len(app.events) == said
    await app.session.close()


def test_warming_takes_no_words_and_no_sound():
    assert list(inspect.signature(RealAgent.warm_driver).parameters) == ["self", "allowed"]
