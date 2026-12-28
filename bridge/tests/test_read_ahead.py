"""A long result of the driver's is read on another thread, and a pause or a stop goes through meanwhile."""

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from openskydive_bridge import read_ahead as ahead_module
from openskydive_bridge.code_loop import Worker
from openskydive_bridge.driver import run_step
from openskydive_bridge.element_labels import ElementLabels, tree_labels
from openskydive_bridge.read_ahead import LONG, GivenUp, aside, read_ahead, read_answers_ahead, while_wanted
from openskydive_bridge.secret_fields import SecretFields
from openskydive_bridge.task_outcome import app_blocker

from .test_element_labels import TOO_MUCH
from .test_session import CLICK, Overlay, Scripted

TREE = 'Window 0, App: "Mail"\nTree: full\n\t3 button Delete\n' + "\t4 text a line of a letter\n" * 1000


@pytest.fixture(autouse=True)
def nothing_read_yet(monkeypatch):
    monkeypatch.setattr(ahead_module, "_ahead", ("", {}))


@pytest.fixture
def slow_reader(monkeypatch):
    """A reader that takes until it is told to go on, or nobody waits for it any more."""
    slow = SimpleNamespace(begun=threading.Event(), go_on=threading.Event(), given_up=threading.Event(), on=None)

    def read(text):
        slow.on = threading.current_thread()
        slow.begun.set()
        try:
            for _ in while_wanted(iter(lambda: slow.go_on.wait(0.005), True)):
                pass
        except GivenUp:
            slow.given_up.set()
            raise

    monkeypatch.setattr(ahead_module, "_readers", [*ahead_module._readers, read])
    yield slow
    slow.go_on.set()


async def until(event):
    async with asyncio.timeout(5):
        while not event.is_set():
            await asyncio.sleep(0.001)


def reads_a_long_window_then_clicks(notes, tree=TREE):
    async def run(on_event, authorize):
        answer = SimpleNamespace(content=[SimpleNamespace(type="text", text=tree)])

        async def call():
            return answer

        connection = SimpleNamespace(call=call)
        read_answers_ahead(connection)
        assert await authorize("Reading the window", "app.read()") is None
        on_event("tool_result", {"result": (await connection.call()).content[0].text})
        notes.append(await authorize("Press it", CLICK[1]))
        return {"output": "done", "result_type": "answer"}

    return run


async def test_a_stop_while_a_long_result_is_read_takes_effect_at_once(slow_reader):
    notes = []
    overlay = Overlay(Scripted(reads_a_long_window_then_clicks(notes)))
    await overlay.start()
    await until(slow_reader.begun)
    started = time.monotonic()
    await overlay.send("stop", task="t1")
    assert overlay.of("stopped") and time.monotonic() - started < 0.4
    assert slow_reader.on is not threading.current_thread() and not notes
    await until(slow_reader.given_up)  # and its thread does not go on for nobody


async def test_a_pause_while_a_long_result_is_read_takes_effect_and_the_next_step_is_judged_by_it(slow_reader):
    notes = []
    overlay = Overlay(Scripted(reads_a_long_window_then_clicks(notes)))
    await overlay.start()
    await until(slow_reader.begun)
    started = time.monotonic()
    await overlay.send("pause", task="t1")
    assert overlay.of("paused") and time.monotonic() - started < 0.4
    slow_reader.go_on.set()
    await overlay.quiet()
    assert not notes and not overlay.of("confirm")  # held: the click is neither sent nor asked about yet
    await overlay.send("resume", task="t1")
    await overlay.until("confirm")  # 3 is Delete, as only the long result says
    assert not notes
    await overlay.send("stop", task="t1")


@pytest.mark.parametrize("kind", ["pause", "stop"])
async def test_a_pause_or_a_stop_while_a_page_that_takes_the_most_work_is_read_goes_through(kind, monkeypatch):
    """The driver's own reader, on a page whose reading takes the whole limit."""
    begun, read = threading.Event(), ahead_module._readers[:]
    monkeypatch.setattr(ahead_module, "_readers", [lambda text: begun.set(), *read])
    notes = []
    overlay = Overlay(Scripted(reads_a_long_window_then_clicks(notes, TOO_MUCH)))
    await overlay.start()
    await until(begun)
    started = time.monotonic()
    await overlay.send(kind, task="t1")
    assert overlay.of("paused" if kind == "pause" else "stopped") and time.monotonic() - started < 0.4
    assert not notes and ahead_module._ahead[0] != "\n" + TOO_MUCH  # it was still being read
    await overlay.send("stop", task="t1")


async def clicks_after(tree):
    """What the task was told of its click, and whether the user was asked."""
    notes = []
    overlay = Overlay(Scripted(reads_a_long_window_then_clicks(notes, tree)))
    await overlay.start()
    async with asyncio.timeout(20):
        while not notes and not overlay.of("confirm"):
            await asyncio.sleep(0.01)
    asked = bool(overlay.of("confirm"))
    await overlay.send("stop", task="t1")
    return asked


async def test_a_click_after_a_page_too_much_to_read_is_asked_about():
    assert await clicks_after(TOO_MUCH)


async def test_a_click_after_a_long_page_without_a_risky_button_is_not_asked_about():
    assert not await clicks_after(TREE.replace("Delete", "Export"))


async def test_a_step_stopped_while_its_long_result_is_read_is_still_in_the_record(slow_reader):
    events = []

    class Desktop:
        async def call(self, title, code):
            return {"content": [{"type": "text", "text": TREE}], "isError": False}

    async def allow(title, code, *, risky=False):
        return None

    step = asyncio.create_task(run_step(
        Desktop(), Worker(), "Press it", CLICK[1], lambda kind, data: events.append(kind), allow))
    await until(slow_reader.begun)
    step.cancel()
    with pytest.raises(asyncio.CancelledError):
        await step
    assert events == ["tool_call", "tool_cancelled"]


async def test_what_was_read_ahead_is_what_a_plain_read_gives(monkeypatch):
    plain = ElementLabels()
    plain.saw(TREE)
    labels = tree_labels(TREE)
    await read_ahead(TREE)
    known, made = ahead_module._ahead
    assert known == TREE and made
    monkeypatch.setattr("openskydive_bridge.element_labels.elements_on", lambda line: pytest.fail("read a second time"))
    after = ElementLabels()
    after.saw(TREE)
    code = "app.element(3).click()"
    assert after.of(code) == plain.of(code) != ""
    monkeypatch.undo()
    assert dict(tree_labels(TREE)) == dict(labels)


async def test_the_fields_for_a_password_are_read_ahead_too(monkeypatch):
    page = TREE + "\t5 secure text field Password\n"
    await read_ahead(page)
    monkeypatch.setattr("openskydive_bridge.secret_fields.shows_a_secret", lambda text: pytest.fail("read a second time"))
    fields = SecretFields(lambda number: ())
    fields.saw(page)
    assert fields._pages["mail"].secret == {"0"}


async def test_a_text_that_only_begins_the_same_is_read_for_itself():
    await read_ahead(TREE)
    other = TREE.replace("Delete", "Remain")
    assert len(other) == len(TREE)
    labels = ElementLabels()
    labels.saw(other)
    assert "Delete" not in labels.of("app.element(3).click()")


async def test_a_short_text_is_read_where_it_is_needed():
    here = threading.current_thread()
    assert await aside(lambda text: threading.current_thread(), "a" * LONG) is here
    assert await aside(lambda text: threading.current_thread(), "a" * (LONG + 1)) is not here


async def test_an_answer_is_passed_on_as_it_came_and_a_connection_wrapped_once():
    answer = SimpleNamespace(content=[SimpleNamespace(type="image", data="x"), SimpleNamespace(type="text", text=TREE)])

    async def call(name, inputs):
        return answer

    connection = SimpleNamespace(call=call)
    read_answers_ahead(connection)
    once = connection.call
    read_answers_ahead(connection)
    assert connection.call is once and await connection.call("computer_use", {}) is answer
    assert ahead_module._ahead[0] == "\n" + TREE


@pytest.mark.parametrize("line", ["Elements [button]: 1–5000", "Elements 1–5000 [button]", "", "a"])
def test_the_time_to_read_a_text_goes_by_its_length(line):
    """Not by how many numbers its lines name, or how many lines are empty: a page writes its own text."""
    def spent(times):
        text = 'Window 0, App: "微信"\nTree: full\n' + f"{line}\n" * times
        started = time.thread_time()
        ElementLabels().saw(text)
        app_blocker("用微信发送消息", text)
        return time.thread_time() - started

    spent(10)
    assert spent(3000) < 1.0  # ranges took 12 to 19 s
    assert spent(24_000) < 16 * max(spent(3000), 0.05)
