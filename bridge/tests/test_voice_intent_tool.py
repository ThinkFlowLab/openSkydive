"""RFC v2 step 2 (2026-12-21): the ear gets one tool, ``intent``, with the kind of what the user said and the words of
theirs it rests on; the legacy tools are still taken for one version. Schema and examples:
protocol/voice_intent_tool.json."""
import json
from pathlib import Path

import pytest

from openskydive_bridge.live_port import INTENT, INTENT_TOOL, KINDS, LEGACY_INTENTS

from .test_live_voice import SLOW, App, LiveEvent, Steerable, call

FIXTURE = json.loads((Path(__file__).parents[2] / "protocol" / "voice_intent_tool.json").read_text())


def intent(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name=INTENT, args={"kind": kind, "evidence": evidence, **more})


def test_the_tool_matches_the_fixture():
    assert INTENT_TOOL["name"] == FIXTURE["name"] == INTENT
    assert tuple(FIXTURE["kinds"]) == KINDS
    props = INTENT_TOOL["parameters"]["properties"]
    assert props["kind"]["enum"] == list(KINDS)
    assert set(INTENT_TOOL["parameters"]["required"]) == {"kind", "evidence"}
    for example in FIXTURE["examples"]:
        assert example["intent"]["kind"] in KINDS
        assert example["intent"]["evidence"] in example["said"]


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
