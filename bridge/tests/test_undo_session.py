"""How long the session keeps what a request typed over, and for which runs."""
import asyncio

import pytest

from openskydive_bridge import session as session_module
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import Target
from openskydive_bridge.session import Session
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.undo_log import Field, Why
from tests.test_instant import FakeDesktop
from tests.test_session import CLICK, Overlay, Scripted, command, plays


def typed(before, after="Ada"):
    return Field("Shop", ("text field Name",), "Orders", before, after, (0, 5))


def types(before, *, hangs=False, seen=None):
    async def run(on_event, authorize):
        if seen is not None:
            seen.append(authorize.undo)
        if authorize.undo is not None:
            authorize.undo.add(typed(before))
            authorize.undo.leave_out("text field N", Why.UNREAD)
        if hangs:
            await asyncio.sleep(30)
        return "Done"

    return run


def kept(overlay):
    return [field.before for field in overlay.session._undo.fields]  # noqa: SLF001 - nothing shows it yet


@pytest.mark.parametrize("run, ending", [(types("a"), "done"), (types("a", hangs=True), "stopped")])
async def test_what_a_task_typed_is_kept_after_it_ends_also_after_a_stop(run, ending):
    overlay = Overlay(Scripted(run))
    await overlay.start()
    if ending == "stopped":
        await asyncio.sleep(0.02)
        await overlay.send("stop", task="t1")
    await overlay.until(ending)
    assert kept(overlay) == ["a"]


async def test_the_next_request_begins_with_an_empty_record():
    overlay = Overlay(Scripted(types("a"), types("b"), plays(CLICK)))
    await overlay.start()
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="And this")
    await overlay.until("done", 2)
    assert kept(overlay) == ["b"] and len(overlay.session._undo.not_kept) == 1  # noqa: SLF001
    await overlay.start(task="t2")
    await overlay.until("done", 3)
    assert kept(overlay) == []


async def test_a_dry_run_keeps_nothing_and_leaves_the_record():
    seen = []
    overlay = Overlay(Scripted(types("a"), types("b", seen=seen)))
    await overlay.start()
    await overlay.until("done")
    await overlay.start("dry", "t2")
    await overlay.until("done", 2)
    assert seen == [None] and kept(overlay) == ["a"]


@pytest.mark.parametrize("on", [True, False])
async def test_private_mode_forgets_the_typing(on):
    overlay = Overlay(Scripted(types("a")))
    await overlay.start()
    await overlay.until("done")
    await overlay.send("private_mode", on=on)
    assert kept(overlay) == []


async def test_closing_forgets_the_typing():
    overlay = Overlay(Scripted(types("a")))
    await overlay.start()
    await overlay.until("done")
    await overlay.session.close()
    assert kept(overlay) == [] and overlay.session._undo_until is None  # noqa: SLF001


async def test_the_typing_is_forgotten_after_a_while_counted_from_its_own_request(monkeypatch):
    monkeypatch.setattr(session_module, "KEEP_S", 0.1)
    overlay = Overlay(Scripted(types("a"), types("b"), types("c")))
    await overlay.start()
    await overlay.until("done")
    await asyncio.sleep(0.06)
    await overlay.start(task="t2")
    await overlay.until("done", 2)
    await asyncio.sleep(0.06)
    assert kept(overlay) == ["b"], "the first request's time ends nothing of the second"
    await overlay.start("dry", "t3")
    await overlay.until("done", 3)
    await asyncio.sleep(0.06)
    assert kept(overlay) == [], "nor does a dry run make it last longer"


async def driving_session(agent, events, monkeypatch):
    monkeypatch.setattr(session_module, "PLATFORM", "darwin", raising=False)
    return Session(agent, events.append, scope=EveryApp(), driving=Driving(FakeDesktop(), lambda _: None), instant=True,
                   instant_target=lambda: Target("Google Chrome", window=101, title="Docs"))


async def test_a_command_without_a_model_leaves_the_record_and_a_driven_task_does_not(monkeypatch):
    events, ends = [], lambda: [e.type for e in events if e.type in ("done", "failed")]
    session = await driving_session(Scripted(types("a")), events, monkeypatch)
    session._emit = session._to_the_app(lambda event: (events.append(event), asyncio.ensure_future(session.handle(  # noqa: SLF001
        command("keys_ready", task=event.fields["task"]))) if event.type == "keys" and event.fields["active"] else None))

    async def until(count):
        async with asyncio.timeout(3):
            while len(ends()) < count:
                await asyncio.sleep(0.002)

    await session.handle(command("start", task="t1", text="Add an order", mode="act"))
    await until(1)
    await session.handle(command("start", task="t2", text="next tab", mode="act"))
    await until(2)
    assert session._driving.desktop.calls, "the command ran without the model"  # noqa: SLF001
    assert [f.before for f in session._undo.fields] == ["a"]  # noqa: SLF001
    await session.handle(command("drive", task="t3", text="Another agent's", mode="act"))
    assert session._undo.fields == [] and session._authorize.undo is None  # noqa: SLF001
    await session.close()
