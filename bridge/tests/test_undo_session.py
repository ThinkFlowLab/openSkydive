"""How long the session keeps what a request typed over, and for which runs."""
import asyncio

import pytest

from openskydive_bridge import session as session_module
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import ABORT_PREFIX, MARKER_SENT, Target
from openskydive_bridge.session import Session
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.undo_log import Field, Why
from tests.test_instant import FakeDesktop, _auto_ack_keys, _wait_for
from tests.test_session import CLICK, Overlay, Scripted, command, plays


def types(before, *, hangs=False, seen=None):
    async def run(on_event, authorize):
        if seen is not None:
            seen.append(authorize.undo)
        if authorize.undo is not None:
            authorize.undo.add(Field("Shop", ("text field Name",), "Orders", before, "Ada", (0, 5)))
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


@pytest.mark.parametrize("end", [
    lambda overlay: overlay.send("private_mode", on=True), lambda overlay: overlay.send("private_mode", on=False),
    lambda overlay: overlay.session.close()], ids=["private mode on", "private mode off", "the app quits"])
async def test_private_mode_and_quitting_forget_the_typing(end):
    overlay = Overlay(Scripted(types("a")))
    await overlay.start()
    await overlay.until("done")
    await end(overlay)
    assert kept(overlay) == [] and overlay.session._undo_until is None  # noqa: SLF001


async def test_a_call_under_way_when_private_mode_changes_leaves_nothing_behind():
    overlay, logs = Overlay(Scripted(types("a", hangs=True, seen=(logs := [])))), logs
    await overlay.start()
    await asyncio.sleep(0.02)
    await overlay.send("private_mode", on=False)
    [log] = logs
    log.add(Field("Shop", ("text field Name",), "Orders", "late", "Ada", (0, 6)))
    assert kept(overlay) == [] and overlay.session._authorize.undo is None  # noqa: SLF001
    await overlay.send("stop", task="t1")


async def test_only_the_session_holds_the_record_once_a_task_is_over():
    seen, authorizers = [], []

    async def run(on_event, authorize):
        authorizers.append(authorize)
        return await types("a", seen=seen)(on_event, authorize)

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("done")
    assert seen == [overlay.session._undo] and authorizers[0].undo is None  # noqa: SLF001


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


@pytest.fixture
def quick(monkeypatch):
    """A session whose "next tab" runs without the model; ``said`` is what the driver answers it."""
    monkeypatch.setattr(session_module, "PLATFORM", "darwin")

    async def tasks(said, runs, *texts):
        events, desktop = [], FakeDesktop(reply_text=said)
        session = Session(Scripted(*runs), lambda _: None, scope=EveryApp(), driving=Driving(desktop, lambda _: None),
                          instant=True, instant_target=lambda: Target("Google Chrome", window=101, title="Docs"))
        session._emit = session._to_the_app(_auto_ack_keys(session, events))  # noqa: SLF001
        for number, text in enumerate(texts):
            events.clear()
            await session.handle(command("start", task=f"t{number}", text=text, mode="act"))
            await _wait_for(events, "done")
        assert desktop.calls, "the command went to the driver without the model"
        return session

    return tasks


async def test_a_command_without_a_model_leaves_the_record_and_a_driven_task_does_not(quick):
    session = await quick(MARKER_SENT, [types("a")], "Add an order", "next tab")
    assert [f.before for f in session._undo.fields] == ["a"]  # noqa: SLF001
    await session.handle(command("drive", task="t3", text="Another agent's", mode="act"))
    assert session._undo.fields == [] and session._authorize.undo is None  # noqa: SLF001
    await session.close()


async def test_a_command_that_goes_on_to_the_agent_is_a_request_of_its_own(quick):
    session = await quick(ABORT_PREFIX + "missing", [types("a"), types("b")], "Add an order", "next tab")
    assert [f.before for f in session._undo.fields] == ["b"]  # noqa: SLF001
    await session.close()
