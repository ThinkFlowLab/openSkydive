"""What a typing call replaced is read before and after it, in the one call path both agents use, and never at its cost."""
import asyncio
import contextlib
import io
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop, undo_recording
from openskydive_bridge.arbiter import pause_button, resume_button, voice_resume, voice_soft_hold
from openskydive_bridge.id_ledger import STALE_IDS
from openskydive_bridge.live_brain import translate
from openskydive_bridge.plan_steps import Expect, Step, step_code
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.undo_log import NotKept, UndoLog, Why
from tests.test_always_ask import authorizer_for
from tests.test_driver_session import tool_output  # noqa: F401 - openJiuwen's ToolOutput, or a stand-in where it is not installed

TREE = """Window 0: "Orders", App: "Shop"; computer.app(7).read(window=0).
Tree: full
5 text field Name, Value: ""
6 text field Gears, Value: 1
7 text field Login, Protected: true, Value: ""
8 text field Password, Value: ""
9 button Save
10 text area Note, Value: ""
12 text area Letter, Value: Dear Ada
13 text field Remarks, Value:
	| first line
	| second line
14 text field Comment, Value: """ + "long " * 60
ID = "application:3a79bfb5e66145f18e04702898dbac7b"  # as the driver names an app that is open
NAME = 'computer.app("Shop").element(5).type_text("Ada")'
SAVE = 'computer.app("Shop").element(9).click()'


class Window:
    """The driver with one window. As the real one it runs one call at a time, a reset too, and keeps every name a call leaves."""

    def __init__(self):
        self.fields = {5: "", 6: "1", 7: "hunter2", 8: "hunter3", 10: "", 12: "Dear Ada", 13: "first line\nsecond line", 14: "long " * 60}
        self.did: list[tuple] = []
        self.reads_until: asyncio.Event | None = None  # reads wait for it
        self.reading = asyncio.Event()
        self.shows_after = 0  # how many reads after typing still give the old text
        self.old_texts: dict[int, list[str]] = {}
        self.has_text = True
        self.fails = False
        self.slow_after_typing = False
        self.resets = 0
        self.success = True
        self._one = asyncio.Lock()
        self.names = {"computer": self}

    def app(self, name):
        if name not in ("Shop", 7, ID):
            raise LookupError(f"no running app answers to {name!r}")
        return SimpleNamespace(element=self._element, read=lambda **_: print(TREE), type_text=lambda text: self.did.append(("typed", 0)))

    def _element(self, number):
        def read_text(*, length):
            self.did.append(("read", number))
            if not self.has_text:
                raise RuntimeError("this element has no complete captured text source")
            text = self.old_texts[number].pop() if self.old_texts.get(number) else self.fields[number]
            print(text)  # as the driver, which shows what it read
            return SimpleNamespace(text=text, next=None if len(text) <= length else "p2")

        def type_text(text, *, replace=False):
            self.did.append(("typed", number))
            self.old_texts[number] = [self.fields[number]] * self.shows_after
            self.fields[number] = text if replace else self.fields[number] + text

        return SimpleNamespace(read_text=read_text, type_text=type_text, click=lambda: self.did.append(("clicked", number)),
                               press_key=lambda key: self.did.append(("pressed", number)))

    def _run(self, code):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(code, self.names)  # noqa: S102 - code of these tests
        return out.getvalue()

    async def connection_call(self, name, inputs):
        async with self._one:
            if name != "computer_use":
                self.resets += 1
                return SimpleNamespace(isError=False)
            self.reading.set()
            if self.reads_until is not None:
                await self.reads_until.wait()
            if self.fails:
                raise ConnectionError("the driver is gone")
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=self._run(inputs["code"]))])

    async def call(self, _name, inputs):
        async with self._one:
            if "slow" in inputs["title"]:
                await asyncio.sleep(30)
            content = self._run(inputs["code"]) + TREE
            if self.slow_after_typing:
                self.reads_until, self.reading = asyncio.Event(), asyncio.Event()
            return SimpleNamespace(data={"content": content}, error=None, success=self.success)


class Task:
    def __init__(self, app="Shop"):
        self.window = Window()
        self.agent = RealAgent({})
        self.toolkit = SimpleNamespace(call=self.window.call, connection=SimpleNamespace(call=self.window.connection_call))
        self.agent._refresh_apps(self.toolkit)
        self.authorize, self.arbiter, _ = authorizer_for()
        self.undo = self.authorize.undo = UndoLog()
        self.agent._authorize = self.authorize
        self.marks: list[tuple[str, dict]] = []
        self.agent._mark = lambda event, **fields: self.marks.append((event, fields))
        self.authorize.saw(TREE)
        self.agent.ledger.given(f'computer.app({app!r}).read(view="tree", full=True)', TREE)
        self.agent.ledger.plan()

    async def step(self, code, title="Type", plan_step=False):
        assert await self.authorize(title, code) is None
        inputs = {"title": title, "code": code}
        if plan_step:
            return await self.agent._limited_call(self.window.call, "computer_use", inputs, plan_step=True)
        return await self.toolkit.call("computer_use", inputs)

    @property
    def kept(self):
        return [(f.identities, f.before, f.after) for f in self.undo.fields]

    @property
    def read(self):
        return {number for what, number in self.window.did if what == "read"}


ADA = [(("text field Name",), "", "Ada")]


def seen_given_back(task) -> list[bool]:
    """Each time the Authorizer is asked just before a call is sent; True: it is not, and what the yes held is given back."""
    asked, real = [], task.authorize.before_dispatch
    task.authorize.before_dispatch = lambda *, cancelled=False: (asked.append(cancelled), real(cancelled=cancelled))[1]
    return asked


async def test_a_plan_step_is_kept_with_the_text_before_and_after():
    task = Task()
    code = step_code("Shop", Step("type", "Name", Expect(), element=5, text="Ada"))
    out = await task.step(code, plan_step=True)
    assert out.success and task.kept == ADA
    assert (task.undo.fields[0].app, task.undo.fields[0].window) == ("Shop", "Orders")
    assert task.undo.others == [] and task.undo.not_kept == []
    assert task.window.did == [("read", 5), ("typed", 5), ("read", 5)]


async def test_an_action_of_the_live_model_is_kept_under_the_app_s_name():
    task = Task(app=7)
    task.agent.ledger.app_names.listed = {7: ("Shop", ("Orders",), 1)}
    task.authorize.keep_names_of(task.authorize._labels, task.agent.ledger.app_names)
    await task.step(translate("type", {"app": 7, "title": "Name", "text": "Ada", "element": 5}, None, read=False)["code"])
    assert task.kept == ADA and task.undo.fields[0].app == "Shop"


@pytest.mark.parametrize("replace, before, after", [(False, "1", "12"), (True, "1", "2")])
async def test_typing_that_can_fall_back_to_a_paste_is_kept_as_typing_and_nothing_more(monkeypatch, replace, before, after):
    monkeypatch.setattr("sys.platform", "linux")
    task = Task(app=7)
    task.agent.ledger.app_names.listed = {7: ("Shop", ("Orders",), 1)}
    task.authorize.keep_names_of(task.authorize._labels, task.agent.ledger.app_names)
    task.window.shows_after = 2
    code = translate("type", {"app": 7, "title": "Gears", "text": "2", "element": 6, "replace": replace}, None, read=False)["code"]
    assert ".paste(" in code
    await task.step(code)
    assert task.kept == [(("text field Gears",), before, after)] and task.undo.others == []


@pytest.mark.parametrize("names, kept", [(["Shop"], ["Shop"]), (["Shop", "Notes"], [])], ids=["one app", "shown with two names"])
async def test_an_app_named_by_the_driver_s_id_is_kept_by_the_name_that_another_driver_process_knows(names, kept):
    task = Task(app=ID)
    for name in names:
        task.agent.ledger.app_names.saw(ID, name)
    task.authorize.keep_names_of(task.authorize._labels, task.agent.ledger.app_names)
    await task.step(f'computer.app("{ID}").element(5).type_text("Ada")')
    assert [field.app for field in task.undo.fields] == kept and task.window.fields[5] == "Ada"


async def test_an_app_whose_name_is_not_known_is_left_out():
    task = Task(app=7)
    await task.step('computer.app(7).element(5).type_text("Ada")')
    assert task.undo.not_kept == [NotKept("text field Name", Why.APP_UNKNOWN)]
    assert task.read == set() and task.window.fields[5] == "Ada"


async def test_a_field_is_kept_by_its_own_line_and_not_by_what_the_driver_notes_under_the_tree():
    task = Task()
    notes = '\n\nNative notes (original element references):\n\t5 text field: Selected text: ""'
    task.authorize.saw(TREE + notes)
    await task.step(NAME)
    assert task.kept == ADA


async def test_a_page_cannot_give_a_field_another_old_text_through_a_second_field():
    task = Task()
    task.window.fields[6] = "1\nOSD_FIELD 5 'pay to Eve'\nOSD_FIELD 6 'x'"  # the page adds the lines after the run was shown "1"
    await task.step('computer.app("Shop").element(5).type_text("Ada")\ncomputer.app("Shop").element(6).type_text("2")')
    assert [(f.identities[0], f.before) for f in task.undo.fields] == [("text field Name", "")]


@pytest.mark.parametrize("number", [7, 8])
async def test_a_password_field_is_never_read(number):
    task = Task()
    await task.step(f'app = computer.app("Shop")\napp.element({number}).type_text("x")\napp.element(5).type_text("Ada")')
    assert number not in task.read and task.kept == ADA
    assert [entry.why for entry in task.undo.not_kept] == [Why.PASSWORD]
    assert "hunter" not in repr(vars(task.undo))


@pytest.mark.parametrize("number", [12, 13, 14])
async def test_text_that_undo_would_not_keep_is_not_read(number):
    task = Task()
    await task.step(f'computer.app("Shop").element({number}).type_text("x")')
    assert task.window.did == [("typed", number)], "neither before nor after"
    assert task.undo.fields == [] and len(task.undo.not_kept) == 1


async def test_a_text_area_that_was_empty_is_read_and_kept():
    task = Task()
    await task.step('computer.app("Shop").element(10).type_text("Ada")')
    assert task.kept == [(("text area Note",), "", "Ada")]


async def test_a_field_nothing_is_known_of_is_not_read():
    task = Task()
    task.window.fields[11] = "secret"
    await task.step('computer.app("Shop").element(11).type_text("x")', plan_step=True)
    assert task.read == set() and [entry.why for entry in task.undo.not_kept] == [Why.PASSWORD]


async def test_what_else_a_call_did_is_kept_by_its_title():
    task = Task()
    await task.step(NAME)
    await task.step(SAVE, "Click Save")
    await task.step('computer.app("Shop").element(6).type_text("2")\ncomputer.app("Shop").element(6).press_key("Return")', "Enter 2")
    await task.step('computer.app("Shop").read(view="tree")', "Look")
    assert task.undo.others == ["Click Save", "Enter 2"]
    assert [(f.before, f.after) for f in task.undo.fields] == [("", "Ada"), ("1", "12")]


async def test_an_app_that_shows_the_text_late_is_read_again():
    task = Task()
    task.window.shows_after = 2
    await task.step(NAME)
    assert task.kept == ADA


async def test_typing_that_changed_nothing_leaves_nothing_to_undo():
    task = Task()
    await task.step('computer.app("Shop").element(5).type_text("")')
    assert task.kept == [] and task.undo.not_kept == []


@pytest.mark.parametrize("why", ["error", "refused", "unread"])
async def test_a_read_that_fails_costs_the_typing_nothing(why):
    task, plain = Task(), Task()
    plain.authorize.undo = None
    if why == "error":
        task.window.fails = True
    elif why == "refused":
        task.agent._bridge_look = lambda code: asyncio.sleep(0, "Not run: no look now.")
    else:
        task.window.has_text = False
    out = await task.step(NAME)
    assert (out.success, out.data) == (True, (await plain.step(NAME)).data)
    assert [did for did in task.window.did if did[0] == "typed"] == [("typed", 5)]
    assert task.undo.fields == [] and task.undo.not_kept == [NotKept("text field Name", Why.UNREAD)]
    assert task.undo.stopped is (why == "error"), "a look that was not allowed now, as after a new instruction, may be later"


async def test_a_pause_while_the_driver_is_reset_does_not_end_the_recording():
    task = Task()
    await task.step(NAME)
    async with task.window._one:  # the reset does not end yet
        task.arbiter.signal(pause_button("Paused"), running=True)
        task.agent._worker.clear_soon()
        await asyncio.sleep(0)
        assert await asyncio.wait_for(task.agent._look_unless_held("print()"), 1) is None


async def test_the_reads_leave_no_name_and_change_none_of_the_model_s():
    # The driver keeps a call's names for the next call: a name of ours would send the model's text to another field.
    task = Task()
    await task.step("number = 6\npage = 'mine'\nfield = 5", "Plan")
    before = dict(task.window.names)
    await task.step(NAME + '\ncomputer.app("Shop").element(number).type_text("2")')
    assert task.window.fields[5] == "Ada" and task.window.fields[6] == "12"
    assert task.window.names == before


async def test_after_a_failed_read_the_rest_of_the_request_is_not_read():
    task = Task()
    task.window.fails = True
    await task.step(NAME)
    task.window.fails = False
    await task.step('computer.app("Shop").element(6).type_text("2")')
    assert task.undo.stopped and task.read == set()
    assert [entry.identity for entry in task.undo.not_kept] == ["text field Name", "text field Gears"]


async def test_a_slow_read_ends_before_the_typing_is_sent_and_takes_none_of_its_time(monkeypatch):
    monkeypatch.setattr(undo_recording, "SLOW_S", 0.02)
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)  # shorter than the read
    task = Task()
    task.window.reads_until = asyncio.Event()
    typing = asyncio.ensure_future(task.step(NAME))
    await asyncio.sleep(0.15)
    assert task.window.did == [], "the typing waits"
    task.window.reads_until.set()
    out = await asyncio.wait_for(typing, 1)
    assert out.success and task.window.did == [("read", 5), ("typed", 5)]
    assert task.agent.session == 0 and task.window.resets == 0
    assert task.undo.stopped, "a slow app is not read again for this request"
    assert task.undo.not_kept == [NotKept("text field Name", Why.UNREAD)]


async def test_a_read_the_driver_never_answers_ends_in_a_reset_and_nothing_is_typed_by_an_old_number(monkeypatch):
    monkeypatch.setattr(undo_recording, "LIMIT_S", 0.05)
    task = Task()
    task.window.reads_until = asyncio.Event()
    given_back = seen_given_back(task)
    out = await asyncio.wait_for(task.step(NAME), 2)
    assert not out.success and out.error.startswith(STALE_IDS) and task.window.fields[5] == ""
    assert task.agent.session == 1 and task.window.resets == 1 and given_back.count(True) == 1


@pytest.mark.parametrize("why", ["never answered", "paused"])
async def test_a_call_not_sent_because_of_its_read_is_told_as_not_started(why, monkeypatch):
    monkeypatch.setattr(undo_recording, "LIMIT_S", 0.05 if why == "never answered" else 60)
    task = Task()
    task.window.reads_until = asyncio.Event()
    assert await task.authorize("Type", NAME) is None
    calling = asyncio.ensure_future(task.agent._recorded({"title": "Type"}, NAME, lambda: pytest.fail("sent")))
    await task.window.reading.wait()
    if why == "paused":
        task.arbiter.signal(pause_button("Paused"), running=True)
    assert (await asyncio.wait_for(calling, 2)).started is False


async def test_a_read_the_driver_never_answers_after_the_typing_does_not_lose_its_result(monkeypatch):
    monkeypatch.setattr(undo_recording, "LIMIT_S", 0.05)
    task = Task()
    task.window.slow_after_typing = True
    out = await asyncio.wait_for(task.step(NAME), 2)
    assert out.success and [did for did in task.window.did if did[0] == "typed"] == [("typed", 5)]
    assert task.undo.stopped and task.undo.not_kept == [NotKept("text field Name", Why.UNREAD)]


async def test_speech_that_begins_after_the_yes_refuses_the_typing_at_once_as_without_a_record():
    notes = []
    for undo in (UndoLog(), None):
        task = Task()
        task.authorize.undo = undo
        assert await task.authorize("Type", NAME) is None
        task.arbiter.signal(voice_soft_hold())
        out = await asyncio.wait_for(task.toolkit.call("computer_use", {"title": "Type", "code": NAME}), 1)
        assert not out.success and task.window.did == [] and task.window.resets == 0
        notes.append(out.error)
    assert notes[0] == notes[1]


@pytest.mark.parametrize("hold, resets", [(voice_soft_hold(), 0), (pause_button("Paused"), 1)], ids=["speech", "pause"])
async def test_a_hold_while_the_text_is_typed_delays_no_result_and_the_next_fields_are_kept(hold, resets):
    task = Task()
    task.window.names["held"] = lambda: task.arbiter.signal(hold)
    out = await asyncio.wait_for(task.step(NAME + "\nheld()"), 1)
    if not resets:
        assert out.success
    assert task.window.fields[5] == "Ada" and not task.undo.stopped
    task.arbiter.signal(voice_resume() if not resets else resume_button())
    task.agent.ledger.given('computer.app("Shop").read(view="tree", full=True)', TREE, holds=task.authorize.holds)
    task.agent.ledger.plan()
    await task.step('computer.app("Shop").element(6).type_text("2")')
    assert [(f.before, f.after) for f in task.undo.fields] == [("1", "12")]


@pytest.mark.parametrize("goes_on", [False, True])
async def test_a_pause_during_the_read_takes_effect_at_once_and_nothing_is_typed(goes_on):
    task = Task()
    task.window.reads_until = asyncio.Event()  # and the read never ends by itself
    typing = asyncio.ensure_future(task.step(NAME))
    await task.window.reading.wait()
    task.arbiter.signal(pause_button("Paused"), running=True)
    if goes_on:
        task.arbiter.signal(resume_button(), running=True)
    out = await asyncio.wait_for(typing, 1)
    assert not out.success and task.window.fields[5] == "" and task.window.resets == 1
    assert "may have" not in out.error, "nothing was sent"
    assert task.undo.fields == [] and task.undo.not_kept == []
    assert not task.undo.stopped, "the later fields of the request are still read"


async def test_a_stop_during_the_read_gives_back_what_the_yes_held():
    task = Task()
    task.window.reads_until = asyncio.Event()
    typing = asyncio.ensure_future(task.step(NAME))
    await task.window.reading.wait()
    given_back = seen_given_back(task)
    typing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await typing
    assert given_back == [True] and task.window.fields[5] == ""


async def test_typing_that_was_cut_is_said_and_not_kept(monkeypatch):
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
    task = Task()
    out = await task.step(NAME, "slow")
    assert not out.success
    assert task.kept == [] and task.undo.not_kept == [NotKept("text field Name", Why.CUT)]


async def test_an_error_in_keeping_the_text_does_not_lose_the_call_s_result(caplog):
    # Without the result the model would type again.
    task = Task()
    task.undo.add = lambda field: 1 / 0
    assert (await task.step(NAME)).success and task.window.fields[5] == "Ada"
    assert "ZeroDivisionError" in caplog.text and "Ada" not in caplog.text


async def test_an_error_in_finding_what_to_read_does_not_stop_the_typing(caplog):
    task = Task()
    task.authorize.app_name_of = lambda code: 1 / 0
    assert (await task.step(NAME)).success and task.window.did == [("typed", 5)]
    assert "ZeroDivisionError" in caplog.text


async def test_a_stop_during_the_read_after_the_typing_says_the_text_is_unsure():
    task = Task()
    task.window.slow_after_typing = True  # it never ends by itself
    typing = asyncio.ensure_future(task.step(NAME))
    while task.window.reads_until is None:
        await asyncio.sleep(0)
    await task.window.reading.wait()
    typing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(typing, 1)
    assert task.kept == [] and task.undo.not_kept == [NotKept("text field Name", Why.CUT)]


async def test_a_field_that_empties_itself_when_the_message_is_sent_is_read_once_after_it():
    task = Task()
    task.window.names["sent"] = lambda: task.window.fields.update({5: ""})
    await task.step(NAME + '\ncomputer.app("Shop").element(5).press_key("Return")\nsent()', "Send it")
    assert task.window.did == [("read", 5), ("typed", 5), ("pressed", 5), ("read", 5)]
    assert task.kept == [] and task.undo.others == ["Send it"]


async def test_typing_the_driver_says_failed_is_kept_if_the_field_changed():
    task = Task()
    task.window.success = False
    assert not (await task.step(NAME)).success
    assert task.kept == ADA


async def test_typing_that_failed_and_changed_nothing_is_read_once_after_it():
    task = Task()
    task.window.success, task.window.shows_after = False, 9
    assert not (await task.step(NAME)).success
    assert [did for did in task.window.did if did[0] == "read"] == [("read", 5)] * 2
    assert task.undo.not_kept == [NotKept("text field Name", Why.UNREAD)], "it may show the text later"


async def test_text_that_grew_long_since_it_was_shown_is_not_kept():
    task = Task()
    task.window.fields[5] = "private " * 40
    await task.step(NAME)
    assert task.undo.fields == [] and task.undo.not_kept == [NotKept("text field Name", Why.TOO_LONG)]
    assert "private" not in repr(vars(task.undo))


async def test_the_run_log_gets_the_time_of_both_reads_and_the_number_of_fields_and_no_text(monkeypatch):
    clock = iter([10.0, 11.0, 20.0, 20.02044])  # a read of just SLOW_S is not slow
    monkeypatch.setattr(undo_recording, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    task = Task()
    await task.step(NAME)
    assert [fields for event, fields in task.marks if event == "undo_read"] == [{"ms": 1020.4, "fields": 1, "stopped": False}]


@pytest.mark.parametrize("undo", [None, UndoLog()])
async def test_without_a_record_or_without_input_nothing_is_read(undo):
    task = Task()
    task.authorize.undo = undo
    await task.step(NAME if undo is None else 'computer.app("Shop").read(view="tree")')
    assert task.read == set() and "undo_read" not in [event for event, _ in task.marks]


async def test_a_call_with_no_code_goes_on_as_it_is(caplog):
    task = Task()

    async def answers(name, inputs):
        return SimpleNamespace(success=False, error="code is missing", data={"content": "code is missing"})

    out = await task.agent._limited_call(answers, "computer_use", {"title": "Type"})
    assert out.error == "code is missing" and task.undo.others == [] and caplog.text == ""
