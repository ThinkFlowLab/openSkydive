"""The bar lets a step's own click through: the bridge asks before a step that uses the shared mouse, and says when it is over."""

import asyncio
import json
import os
import subprocess
import sys

import pytest

from openskydive_bridge.__main__ import BAR_VARIABLE
from openskydive_bridge.arbiter import Arbiter
from openskydive_bridge.authorizer import Agreement, Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp

from .test_session import CLICK, NO_ASKING, READ, FakeAgent, Overlay, Scripted, event

GLOBAL_CLICK = ("Open the folder", "computer.click(at=computer.point((640, 700)))")


def overlay_with_bar(agent, confirm=NO_ASKING, **options):
    overlay = Overlay(agent, confirm=confirm, **options)
    overlay.session._bar = True  # noqa: SLF001
    return overlay


def steps_then_report(order, *steps):
    async def run(on_event, authorize):
        for title, code in steps:
            assert await authorize(title, code) is None
            order.append(title)
            on_event("tool_call", {"name": "computer_use", "arguments": {"title": title, "code": code}})
            on_event("tool_result", {"name": "computer_use", "result": {}})
        return "Done"

    return run


async def test_a_click_on_the_screen_waits_until_the_bar_lets_it_through_and_the_bar_is_given_back():
    order = []
    overlay = overlay_with_bar(Scripted(steps_then_report(order, GLOBAL_CLICK)), keys_timeout=60)
    await overlay.start()
    await overlay.until("pointer")
    await asyncio.sleep(0.02)
    assert order == [], "the click ran while the bar could still take it"
    await overlay.send("pointer_ready", task="old")
    await asyncio.sleep(0.02)
    assert order == []
    await overlay.send("pointer_ready", task="t1")
    await overlay.until("done")
    assert overlay.of("pointer") == [event("pointer", active=True), event("pointer", active=False)]


async def test_a_run_that_ends_without_a_result_gives_the_bar_back_first():
    async def run(on_event, authorize):
        assert await authorize(*GLOBAL_CLICK) is None
        return "No result event"

    overlay = overlay_with_bar(Scripted(run), keys_timeout=0.01)
    await overlay.start()
    await overlay.until("done")
    kinds = [e.type for e in overlay.events]
    assert overlay.of("pointer")[-1] == event("pointer", active=False)
    assert kinds.index("done") > max(i for i, kind in enumerate(kinds) if kind == "pointer")


@pytest.mark.parametrize("step", [READ, CLICK], ids=["a read", "an app's own click"])
async def test_a_step_that_leaves_the_shared_mouse_alone_leaves_the_bar_alone(step):
    overlay = overlay_with_bar(FakeAgent([step]))
    await overlay.start()
    await overlay.until("done")
    assert not overlay.of("pointer")


async def test_every_step_of_a_drag_passes_the_bar():
    drag = [("Pick it up", "g = computer.begin_drag(p)"), ("Drop it", "g.release()")]
    overlay = overlay_with_bar(Scripted(steps_then_report([], *drag)), keys_timeout=0.01)
    await overlay.start()
    await overlay.until("done")
    assert [e.fields["active"] for e in overlay.of("pointer")] == [True, False, True, False]


async def test_a_click_after_one_that_never_ran_asks_again():
    async def run(on_event, authorize):
        assert await authorize(*GLOBAL_CLICK) is None  # its element was gone: no call, so no event ends it
        assert await authorize(*GLOBAL_CLICK) is None
        return "Done"

    overlay = overlay_with_bar(Scripted(run), keys_timeout=0.01)
    await overlay.start()
    await overlay.until("done")
    assert [e.fields["active"] for e in overlay.of("pointer")] == [True, True, False]


async def test_a_click_of_agreed_repeated_clicking_does_not_ask_for_itself():
    code = 'computer.click(target=computer.app("Wizard").point((195, 214), window=0))'

    async def run(on_event, authorize):
        token = Agreement("Wizard", (150, 180, 250, 260), 10, 1e9, window=0)
        assert await authorize("Click Next repeatedly", code, always_ask=True, repeat=token) is None
        assert await authorize("Click Next", code, repeat=token) is None
        return "Done"

    overlay = overlay_with_bar(Scripted(run), confirm=True, keys_timeout=0.01)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert not overlay.of("pointer")


async def test_a_bridge_with_no_bar_over_the_screen_asks_nothing():
    order = []
    overlay = Overlay(Scripted(steps_then_report(order, GLOBAL_CLICK)), confirm=NO_ASKING)
    await overlay.start()
    await overlay.until("done")
    assert order and not overlay.of("pointer")


@pytest.mark.parametrize("bar", ["1", None])
def test_the_bridge_asks_for_the_bar_only_when_the_app_says_it_has_one(bar):
    env = {name: value for name, value in os.environ.items() if name != BAR_VARIABLE} | ({BAR_VARIABLE: bar} if bar else {})
    lines = [{"type": "drive", "text": "Open the folder", "mode": "act"},
             {"type": "step", "id": "s1", "title": GLOBAL_CLICK[0], "code": GLOBAL_CLICK[1]},
             {"type": "pointer_ready"}, {"type": "finish", "summary": "Opened it"}]
    sent = "".join(json.dumps({"dir": "command", "task": "t1", **line}) + "\n" for line in lines)
    bridge = subprocess.Popen([sys.executable, "-m", "openskydive_bridge", "--fake", "--no-confirm", "--step-delay", "0"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
    try:
        bridge.stdin.write(sent)
        bridge.stdin.flush()
        kinds = []
        while not kinds or kinds[-1] != "done":
            line = bridge.stdout.readline()
            assert line, "the bridge closed its output before finishing"
            told = json.loads(line)
            kinds.append(told["type"])
            if told["type"] == "confirm":  # no model judges the steps of this bridge, so it asks
                bridge.stdin.write(json.dumps({"dir": "command", "type": "answer", "task": "t1", "id": told["id"], "allow": True}) + "\n")
                bridge.stdin.flush()
    finally:
        bridge.kill()
        bridge.stdin.close()
        bridge.stdout.close()
    assert kinds.count("confirm") == 1
    assert ("pointer" in kinds) is (bar is not None)


async def test_a_step_checked_without_an_app_asks_nothing():
    events, confirmations = [], Confirmations()
    run = Run("t1", events.append, keys_timeout=0.01)
    arbiter = Arbiter(lambda: False)
    arbiter.begin(run.say)
    gate = Gate("act", EveryApp(), confirm=False)
    authorize = Authorizer(run, gate, confirmations, arbiter, on_refused=lambda title, code: None)
    assert await authorize(*GLOBAL_CLICK) is None
    assert not events
