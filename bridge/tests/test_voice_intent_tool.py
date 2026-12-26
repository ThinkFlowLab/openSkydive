"""RFC v2 step 2 (2026-12-21): the ear gets one tool, ``intent``, with the kind of what the user said and the words of
theirs it rests on; the legacy tools are still taken for one version. Schema and examples:
protocol/voice_intent_tool.json."""
import asyncio
import json
from pathlib import Path

import pytest

from openskydive_bridge.live_port import INTENT, INTENT_TOOL, KINDS, LEGACY_INTENTS

from .test_live_voice import SLOW, App, LiveEvent, Steerable, call

FIXTURE = json.loads((Path(__file__).parents[2] / "protocol" / "voice_intent_tool.json").read_text(encoding="utf-8"))


def intent(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name=INTENT, args={"kind": kind, "evidence": evidence, **more})


def test_the_tool_matches_the_fixture():
    assert INTENT_TOOL["name"] == FIXTURE["name"] == INTENT
    assert tuple(FIXTURE["kinds"]) == KINDS
    props = INTENT_TOOL["parameters"]["properties"]
    assert props["kind"]["enum"] == list(KINDS)
    assert set(INTENT_TOOL["parameters"]["required"]) == {"kind", "evidence", "complete", "grave"}
    for example in FIXTURE["examples"]:
        assert example["intent"]["kind"] in KINDS
        assert example["intent"]["evidence"] in example["said"]
        assert isinstance(example["intent"]["grave"], bool)


async def test_the_ear_is_given_the_intent_tool_alone():
    app = App()
    await app.voice_on()
    await app.speak("打开计算器")
    assert [t["name"] for t in app.backend.opened_tools] == [INTENT]
    await app.session.close()


async def test_a_request_starts_a_task():
    app = App()
    await app.voice_on()
    await app.speak("打开计算器算一下三加五")
    await app.backend.says(intent("request", "打开计算器算一下三加五"), LiveEvent("turn_done"))
    assert app.of("voice_request")[-1].fields["text"] == "打开计算器算一下三加五"
    await app.session.close()


async def test_a_change_steers_the_running_task():
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    app = App(agent)
    await app.voice_on()
    await app.start()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给李四"), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_steer")] == ["改成发给李四"]
    await app.session.close()


async def test_a_pause_pauses():
    app = App()
    await app.voice_on()
    await app.start()
    await app.speak("等一下")
    await app.backend.says(intent("pause", "等一下"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


@pytest.mark.parametrize("legacy", sorted(LEGACY_INTENTS))
def test_the_legacy_tools_are_still_known(legacy):
    assert legacy in LEGACY_INTENTS


# --- step 3: the one table, carried out --------------------------------------------------------------------------
async def _running_app():
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await app.voice_on()
    await app.start()
    return app


async def test_a_stop_is_a_pause_and_the_task_goes_on_existing():
    app = await _running_app()
    await app.speak("不做了")
    await app.backend.says(intent("stop", "不做了"), LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"
    assert app.of("voice_intent")[-1].fields["note"].startswith("Paused")
    await app.session.close()


async def test_an_exit_said_while_paused_ends_the_task():
    app = await _running_app()
    await app.speak("等一下")
    await app.backend.says(intent("pause", "等一下"), LiveEvent("turn_done"))
    await app.speak("退出吧")
    await app.backend.says(intent("stop", "退出吧"), LiveEvent("turn_done"))  # the whole sentence (12-22)
    for _ in range(50):
        if not app.session._running():
            break
        await asyncio.sleep(0.01)
    assert not app.session._running()
    await app.session.close()


async def test_a_stop_by_the_tool_before_it_is_a_pause_too():
    app = await _running_app()
    await app.speak("不做了")
    await app.backend.says(call("stop"), LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"
    await app.session.close()


@pytest.mark.parametrize("evidence, goes_on", [("好了，没问题了，你继续做吧", True), ("你继续做吧", False),
                                               ("continue", False)])  # the whole sentence only (12-22)
async def test_going_on_needs_the_users_words(evidence, goes_on):
    app = await _running_app()
    await app.speak("等一下")
    await app.backend.says(intent("pause", "等一下"), LiveEvent("turn_done"))
    await app.speak("好了，没问题了，你继续做吧")
    await app.backend.says(intent("resume", evidence), LiveEvent("turn_done"))
    assert (app.session._arbiter.holder != "voice") is goes_on
    await app.session.close()


async def test_an_ack_lets_the_task_go_on_and_a_question_keeps_it_paused():
    app = await _running_app()
    await app.speak("嗯")
    await app.backend.says(intent("ack", "嗯"), LiveEvent("turn_done"))
    assert not app.session._arbiter.paused
    await app.speak("现在做到哪了？")
    await app.backend.says(intent("question", "现在做到哪了"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_change_whose_words_were_not_said_runs_nothing_and_holds():
    app = await _running_app()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "删除所有文件"), LiveEvent("turn_done"))
    assert not app.of("voice_steer") and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_change_with_no_task_running_is_a_new_request():
    app = App()
    await app.voice_on()
    await app.speak("打开计算器")
    await app.backend.says(intent("change", "打开计算器"), LiveEvent("turn_done"))
    assert app.of("voice_request")[-1].fields["text"] == "打开计算器"
    await app.session.close()


async def test_a_vague_change_asks_which_and_holds():
    app = await _running_app()
    await app.speak("点那个")
    await app.backend.says(intent("change", "点那个", needs_which=True), LiveEvent("turn_done"))
    assert not app.of("voice_steer") and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_an_exit_a_later_sentence_overtook_only_holds():
    # Review S4 (2026-12-22): the user spoke again before the ear's reply to "退出吧" came. The newer sentence may take
    # it back ("等等，别退出"): the stop holds the task, it does not end it.
    app = await _running_app()
    await app.speak("等一下")
    await app.backend.says(intent("pause", "等一下"), LiveEvent("turn_done"))
    await app.speak("退出吧")
    await app.speak("等等，别退出")
    await app.backend.says(intent("stop", "退出吧"), LiveEvent("turn_done"))
    await asyncio.sleep(0.05)
    assert app.session._running()
    await app.session.close()
