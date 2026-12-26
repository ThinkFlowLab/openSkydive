"""What "undo that" does to the windows, and what it says."""
import asyncio
from contextlib import asynccontextmanager

import pytest

from openskydive_bridge.driver import Driving
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session
from openskydive_bridge.undo_log import Field, Why
from tests.test_instant import _auto_ack_keys
from tests.test_session import CLICK, Scripted, command, plays
from tests.undo_desktop import Box, UndoDesktop, Window

NAME = "text field Name"


def kept(before="", after="Ada", app="Shop", name=NAME, window="Orders", key=5):
    return Field(app, (name,), window, before, after, (0, key))


def shop(*boxes, title="Orders", **more):
    return UndoDesktop({"Shop": [Window(title, list(boxes))]}, **more)


class Bar:
    """The app: one task that left this record behind, then what the person says after it."""

    def __init__(self, desktop, fields=(), not_kept=(), others=(), runs=(), scope=EveryApp(), confirm_all=False, dropped=False):
        self.desktop, self.events = desktop, []

        async def typed(on_event, authorize):
            undo = authorize.undo
            for field in fields:
                undo.add(field)
            for name, why in not_kept:
                undo.leave_out(name, why)
            for title in others:
                undo.did_more(title)
            undo.dropped = dropped
            return "Done"

        self.agent = Scripted(typed, *runs)
        self.session = Session(self.agent, lambda _: None, scope=scope, confirm_all=confirm_all,
                               driving=Driving(desktop, lambda _: None))
        self.session._emit = self.session._to_the_app(_auto_ack_keys(self.session, self.events))  # noqa: SLF001

    async def ends(self, count=1):
        async with asyncio.timeout(5):
            while sum(event.type in ("done", "failed", "stopped") for event in self.events) < count:
                await asyncio.sleep(0.001)
        return self.events[-1]

    async def says(self, text="undo that", kind="follow_up", **fields):
        """The first task, unless it ran, and then this: how it ended."""
        if not self.agent.conversations:
            await self.session.handle(command("start", task="t1", text="Add an order", mode="act"))
            await self.ends()
        self.events.clear()
        await self.session.handle(command(kind, task="t1", text=text, **fields))
        return await self.ends()

    async def asked(self):
        async with asyncio.timeout(5):
            while not (found := [event for event in self.events if event.type == "confirm"]):
                await asyncio.sleep(0.001)
        return found[-1]

    async def answer(self, allow):
        question = await self.asked()
        await self.session.handle(command("answer", task="t1", id=question.fields["id"], allow=allow))
        return await self.ends()


@asynccontextmanager
async def bar(*args, **more):
    made = Bar(*args, **more)
    yield made
    await made.session.close()


def words(event):
    return event.fields["summary" if event.type == "done" else "reason"]


@pytest.mark.parametrize("before", ["", "Berlin", "你好 'x' \"y\""])
async def test_the_field_gets_its_old_text_back_without_a_model(before):
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept(before)]) as said:
        ended = await said.says()
    assert (ended.type, words(ended)) == ("done", 'Put back the text in "Name".')
    assert box.text == before and said.desktop.typed == [("Name", before)]
    assert len(said.agent.conversations) == 1, "the agent ran only for the first task"
    assert not [event for event in said.events if event.type in ("task_model", "confirm")]


async def test_a_new_task_that_says_it_undoes_too():
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept()]) as said:
        ended = await said.says("撤销", kind="start", mode="act")
    assert ended.type == "done" and box.text == ""


async def test_several_fields_are_put_back_the_last_one_first():
    boxes = [Box(name, "Ada") for name in "ABCDE"]
    fields = [kept(str(at), name=f"text field {box.name}", key=at) for at, box in enumerate(boxes)]
    async with bar(shop(*boxes), fields) as said:
        ended = await said.says()
    assert [box.text for box in boxes] == ["0", "1", "2", "3", "4"]
    assert [name for name, _ in said.desktop.typed] == ["E", "D", "C", "B", "A"]
    assert words(ended) == 'Put back the text in "E", "D", "C" and 2 more.'


@pytest.mark.parametrize("now, says", [
    ("Ada and Bob", 'Left alone, because the text I wrote is no longer there: "Name".'),
    ("", 'Left alone, because the text I wrote is no longer there: "Name".')])
async def test_a_field_that_somebody_changed_is_left_alone(now, says):
    box = Box("Name", now)
    async with bar(shop(box), [kept("Berlin")]) as said:
        ended = await said.says()
    assert (ended.type, words(ended), box.text, said.desktop.typed) == ("failed", says, now, [])


async def test_a_text_longer_than_the_one_written_is_a_change_however_it_begins():
    after = "a" * 4096
    async with bar(shop(Box("Name", after + "b")), [kept("Berlin", after)]) as said:
        ended = await said.says()
    assert ended.type == "failed" and said.desktop.typed == []


async def test_a_field_that_has_its_old_text_already_needs_nothing():
    async with bar(shop(Box("Name", "Berlin")), [kept("Berlin")]) as said:
        ended = await said.says()
    assert (ended.type, words(ended), said.desktop.typed) == ("done", 'Already as before: "Name".', [])


@pytest.mark.parametrize("desktop", [
    UndoDesktop({"Notes": [Window("n", [Box("Name", "Ada")])]}), UndoDesktop({"Shop": []}),
    shop(Box("City", "Ada")), shop(Box("Name", "Ada", secret=True)), shop(Box("Name", "Ada", role="button"))],
    ids=["the app has quit", "no window", "another field", "it became a password field", "another control"])
async def test_a_field_that_is_not_there_is_not_looked_for_elsewhere(desktop):
    async with bar(desktop, [kept()]) as said:
        ended = await said.says()
    assert ended.type == "failed" and desktop.typed == [] and desktop.opened == []
    assert words(ended) == 'Not found: "Name". Its window may be closed or may have changed.'


async def test_an_app_is_found_by_any_of_its_names():
    box = Box("Name", "Ada")
    async with bar(shop(box, aliases={"Shop": ("ShopApp",)}), [kept(app="shopapp")]) as said:
        said.desktop.aliases["Shop"] += ("shopapp",)
        assert (await said.says()).type == "done"
    assert box.text == ""


async def test_of_two_fields_with_the_same_name_the_one_with_the_text_is_meant():
    boxes = [Box("Name", "Bob"), Box("Name", "Ada")]
    async with bar(shop(*boxes), [kept("x")]) as said:
        assert (await said.says()).type == "done"
    assert [box.text for box in boxes] == ["Bob", "x"]


async def test_a_field_that_cannot_be_read_is_not_said_to_have_changed():
    desktop = shop(Box("Name", "Ada"))
    async with bar(desktop, [kept()]) as said:
        async def renumber(title, code):
            if "OSD_FIELD" in code:
                await desktop.reset()

        desktop.before_call = renumber
        ended = await said.says()
    assert words(ended).startswith("Not found") and desktop.typed == []


async def test_when_two_fields_fit_neither_is_touched():
    async with bar(shop(Box("Name", "Ada"), Box("Name", "Ada")), [kept("x")]) as said:
        ended = await said.says()
    assert (ended.type, said.desktop.typed) == ("failed", [])
    assert words(ended) == 'Left alone, because more than one field fits: "Name".'


async def test_every_window_of_the_app_is_looked_through():
    box = Box("Name", "Ada")
    desktop = UndoDesktop({"Shop": [Window("Start", [Box("Search")]), Window("Orders", [box])]})
    async with bar(desktop, [kept("x")]) as said:
        assert (await said.says()).type == "done"
    assert box.text == "x"


@pytest.mark.parametrize("allow", [True, False])
@pytest.mark.parametrize("window", ["Invoices", None])
async def test_in_a_window_with_another_title_it_asks_first(window, allow):
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept("x", window=window)]) as said:
        saying = asyncio.ensure_future(said.says())
        await said.asked()
        assert box.text == "Ada", "nothing is typed before the answer"
        ended = await said.answer(allow)
        await saying
    question = next(event for event in said.events if event.type == "confirm")
    assert question.fields["question"] == 'Put back the text in "Name", in the window "Orders"?'
    assert (box.text, ended.type) == (("x", "done") if allow else ("Ada", "failed"))
    assert allow or words(ended) == 'Left as it was: "Name".'


async def test_a_change_made_while_the_question_was_open_is_seen():
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept("x", window="Invoices")]) as said:
        saying = asyncio.ensure_future(said.says())
        await said.asked()
        box.text = "Ada, by hand"
        ended = await said.answer(True)
        await saying
    assert (ended.type, box.text, said.desktop.typed) == ("failed", "Ada, by hand", [])
    assert words(ended) == 'Left alone, because the text I wrote is no longer there: "Name".'


async def test_an_app_that_does_not_take_the_text_is_told_about(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.undo_agent.AGAIN_S", 0)
    async with bar(shop(Box("Name", "Ada"), keeps_text=True), [kept("x")]) as said:
        ended = await said.says()
    assert (ended.type, said.desktop.typed) == ("failed", [("Name", "x")])
    assert words(ended) == 'Not sure that the old text is back: "Name". Please look at it.'


async def test_a_text_that_the_app_shows_late_counts(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.undo_agent.AGAIN_S", 0)
    box, desktop = Box("Name", "Ada"), shop(keeps_text=True)
    desktop.apps["Shop"][0].boxes.append(box)

    async def late(title, code):
        if desktop.typed and (reads := getattr(desktop, "reads", 0) + 1):
            desktop.reads = reads
            box.text = "x" if reads == 3 else box.text

    desktop.before_call = late
    async with bar(desktop, [kept("x")]) as said:
        assert (await said.says()).type == "done"
    assert desktop.typed == [("Name", "x")]


@pytest.mark.parametrize("why, says", [
    (Why.PASSWORD, 'I keep nothing from password fields: "Name".'),
    (Why.CUT, 'Left alone, because my typing was cut off: "Name".'),
    (Why.TOO_LONG, 'The old text was not kept: "Name". I keep only one short line that I could read.'),
    (Why.UNREAD, 'The old text was not kept: "Name". I keep only one short line that I could read.'),
    (Why.APP_UNKNOWN, 'The old text was not kept: "Name". I keep only one short line that I could read.')])
async def test_what_was_not_kept_is_told_with_its_reason_and_sends_nothing(why, says):
    async with bar(shop(Box("Name", "Ada")), not_kept=[(NAME, why)]) as said:
        ended = await said.says()
    assert (ended.type, words(ended), said.desktop.calls) == ("failed", says, [])


async def test_every_part_is_told_and_the_other_steps_are_named():
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept()], [("text field", Why.CUT), ("edit " + "n" * 90, Why.CUT), ("text entry area Note", Why.TOO_LONG)],
                   ["Click Save", "Press Return", "Click Next", "Click Send", "Scroll"], dropped=True) as said:
        ended = await said.says()
    assert ended.type == "done"
    assert words(ended).split("\n\n") == [
        'Put back the text in "Name".', f'Left alone, because my typing was cut off: "text field", "{"n" * 59}…".',
        'The old text was not kept: "Note". I keep only one short line that I could read.',
        "Not undone: Click Save, Press Return, Click Next and 2 more.", "There was more than I keep, so some of it is not undone."]


async def test_a_second_undo_says_that_nothing_is_left():
    async with bar(shop(Box("Name", "Ada")), [kept()], [("text field City", Why.CUT)]) as said:
        await said.says()
        calls = len(said.desktop.calls)
        ended = await said.says()
    assert (ended.type, words(ended)) == ("done", "There is nothing more to put back.") and len(said.desktop.calls) == calls


async def test_a_field_that_was_not_found_can_be_put_back_once_its_window_is_open():
    box = Box("Name", "Ada")
    desktop = UndoDesktop({"Notes": []})
    async with bar(desktop, [kept("x")]) as said:
        assert (await said.says()).type == "failed"
        desktop.apps["Shop"] = [Window("Orders", [box])]
        assert (await said.says()).type == "done"
    assert box.text == "x"


@pytest.mark.parametrize("when, at", [("Look at the window", "before_call"), ("Put back", "before_call"), ("Put back", "after_call")])
async def test_a_pause_holds_it_and_then_it_goes_on_with_the_new_numbers(when, at):
    box, paused = Box("Name", "Ada"), []
    desktop = shop(Box("City"), box)
    async with bar(desktop, [kept("x")]) as said:
        async def pause(title, code):
            if when in title and not paused:
                paused.append(title)
                await said.session.handle(command("pause", task="t1"))
                await asyncio.sleep(5)

        setattr(desktop, at, pause)
        saying = asyncio.ensure_future(said.says())
        async with asyncio.timeout(5):
            while desktop.first == 1:
                await asyncio.sleep(0.001)
        await asyncio.sleep(0.02)
        assert box.text == ("x" if at == "after_call" else "Ada") and not saying.done()
        await said.session.handle(command("resume", task="t1"))
        ended = await saying
    assert (ended.type, words(ended)) == ("done", 'Put back the text in "Name".')
    assert box.text == "x" and desktop.typed == [("Name", "x")]


async def test_a_stop_ends_it_and_the_rest_can_still_be_put_back():
    boxes = [Box("A", "Ada"), Box("B", "Ada")]
    desktop = shop(*boxes)
    async with bar(desktop, [kept("1", name="text field A", key=1), kept("2", name="text field B", key=2)]) as said:
        stops = []

        async def stop(title, code):
            if boxes[1].text == "2" and "A" in title:
                desktop.before_call = None
                stops.append(asyncio.ensure_future(said.session.handle(command("stop", task="t1"))))
                await asyncio.sleep(5)

        desktop.before_call = stop
        assert (await said.says()).type == "stopped"
        await stops[0]
        assert [box.text for box in boxes] == ["Ada", "2"]
        ended = await said.says()
    assert (ended.type, words(ended)) == ("done", 'Put back the text in "A".') and boxes[0].text == "1"


async def test_with_every_step_asked_about_it_asks_once():
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept("x")], confirm_all=True) as said:
        saying = asyncio.ensure_future(said.says())
        await said.answer(True)
        await saying
    assert box.text == "x" and sum(event.type == "confirm" for event in said.events) == 1


async def test_with_one_app_shared_only_that_app_is_read():
    box = Box("Name", "Ada")
    async with bar(shop(box), [kept("x"), kept("y", app="Notes", key=6)], scope=OneApp("Shop")) as said:
        assert (await said.says()).type == "done"
    assert box.text == "x" and not any("list_apps" in code or "Notes" in code for _, code in said.desktop.calls)


async def test_no_text_of_a_field_is_in_an_event():
    async with bar(shop(Box("Name", "written-1")), [kept("old-1", "written-1")]) as said:
        await said.says()
    assert "old-1" not in str(said.events) and "written-1" not in str(said.events)


@pytest.mark.parametrize("record, text, mode", [
    ({}, "undo that", "act"), ({"others": ["Click Save"]}, "undo that", "act"),
    ({"fields": [kept()]}, "undo that and send it", "act"), ({"fields": [kept()]}, "undo that", "dry"), ({"fields": [kept()]}, "undo that", "guide")],
    ids=["it only read", "it only clicked", "a longer request", "dry run", "guide"])
async def test_everything_else_goes_to_the_agent_as_it_was_said(record, text, mode):
    async with bar(shop(Box("Name", "Ada")), runs=[plays(CLICK)], **record) as said:
        await said.session.handle(command("start", task="t1", text="Add an order", mode="act"))
        await said.ends()
        said.events.clear()
        await said.session.handle(command("start", task="t2", text=text, mode=mode))
        await said.ends()
    assert len(said.agent.conversations) == 2 and text in said.agent.conversations[1][0] and said.desktop.calls == []


async def test_words_still_being_said_undo_nothing():
    async with bar(shop(Box("Name", "Ada")), [kept()], runs=[plays()]) as said:
        await said.says(kind="start", mode="act", early=True)
    assert said.desktop.calls == []


async def test_the_next_request_tells_the_agent_what_was_undone():
    async with bar(shop(Box("Name", "Ada")), [kept()], runs=[plays()]) as said:
        ended = await said.says()
        await said.says("now add Bob", previous_request="undo that", previous_summary=str(words(ended)))
    assert 'Put back the text in "Name".' in said.agent.conversations[1][0]
