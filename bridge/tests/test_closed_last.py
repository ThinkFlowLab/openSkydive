"""A task that ends on a window just closed, with nothing looked at since: the brain is told once, and answers again."""

import asyncio

import pytest

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from openskydive_bridge.closed_last import CLOSED_LAST, ClosedLast
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session
from .test_always_ask import authorizer_for
from .test_jiuwen_agent import _agent, _messages, _until, needs_computer_use  # noqa: F401

# As the driver writes them (Notepad, Windows): the read that opened it, and the click on its close button.
WINDOW = ('Window 1, App: "notepad"; computer.app(\'notepad\').read(window=1).\n%sTree: full\n'
          'AX: collected; Image: not requested.\n94 window (focusable) Untitled - Notepad\n'
          '\tRegion: 95 document (text-input) Text editor\n\t110 button Close')
LAUNCH = "Launch: The Windows desktop Shell opened a matching application window.\n"
OPENED, OPEN = WINDOW % LAUNCH, WINDOW % ""
CLOSED = ('OUTCOME: unconfirmed - the input may already have been delivered.\n\nApp: "notepad".\n'
          "Tree: not expanded; no unique observation window was selected.\n"
          "After action: no newly observed window entries; catalogue complete.\n\n"
          "Action [dispatched]: #1 Window 1 / Element 110 / click. Native object operation returned.\n"
          "Related observation [unavailable] for action #1: The requested observation content is unavailable.\n"
          "Original window: closed.\ndispatched closed")
# A dialog closed, and the driver shows the app's other window: its tree stands before the line.
DIALOG = (OPEN + "\nAfter action: no newly observed window entries; catalogue complete. Original window: closed. "
          "Other windows are listed without expansion.\n\n"
          "Action [dispatched]: #1 Window 2 / Element 140 / click. Native object operation returned.\nOriginal window: closed.")
# The app has no window left at all.
NO_WINDOW = ('App: "notepad".\nCurrent catalogue: no observable windows.\nOriginal window lifetime: closed.\n'
             "After action: no newly observed window entries; catalogue complete.")
FAMILY = ("After action: no newly observed window entries; catalogue complete. Original window: closed. "
          "Other windows are listed without expansion.")
# An app that hides its window when it is closed (Calculator, Windows): nothing says it ended, the complete list is empty.
HIDDEN = ('App: "计算器".\nCurrent window: unknown\nReported input window: unknown\n'
          "Tree: not expanded; no unique observation window was selected.\nObservable working window: unavailable.\n"
          "After action: no newly observed window entries; catalogue complete.\n\n"
          "Action [dispatched]: #1 Window 1 / Element 41 / click. Native object operation returned.\ndispatched unknown")
# The same close, the hiding not as far: the driver is refused the look after the action.
REFUSED = ("Action [dispatched]: #1 Window 3 / Element 148 / click. Native object operation returned.\nRelated observation "
           "[unavailable] for action #1: the observed running application no longer has an available window\ndispatched unknown")
CALCULATOR = OPENED.replace('"notepad"', '"计算器"').replace("Untitled - Notepad", "计算器")
EMPTY = NO_WINDOW.replace("closed", "unconfirmed")
ABSENT = FAMILY.replace("closed", "absent from this catalogue; lifetime unconfirmed")
WRITE = "Open Notepad and write three lines. Do not save"

READ = ("computer_use", {"title": "Look", "code": 'print(computer.app("notepad").read())'})
CLOSE = ("computer_use", {"title": "Click Close", "code": 'computer.app("notepad").element(110).click()'})
TYPE = ("computer_use", {"title": "Write", "code": 'computer.app("notepad").element(95).type_text("a")'})


class Notepad:
    """Answers as the driver does; ``opened``: the first read is what opened the window."""

    def __init__(self, opened: bool = True):
        self.reads, self.opened = 0, opened

    def __call__(self, name, inputs):
        code = inputs.get("code", "")
        if ".element(110).click()" in code:
            return CLOSED
        if ".type_text(" in code:
            return "Action [dispatched]: #1 Element 95 / type_text."
        if ".read(" in code:
            self.reads += 1
            return OPENED if self.opened and self.reads == 1 else OPEN
        return "ok"


async def _run(text, replies, driver=None):
    """The task's last answer, the model's requests, and the codes it had run."""
    model, connection, events = ScriptedModel(replies), Connection(driver or Notepad()), []
    session = Session(_agent(model, connection), events.append, confirm=False, scope=EveryApp())
    try:
        await session.handle(Command("start", {"task": "t1", "text": text, "mode": "act"}))
        await asyncio.wait_for(session._worker, 15)
    finally:
        await session.close()
        model.close()
    codes = [inputs["code"] for name, inputs in connection.calls if name == "computer_use"]
    (done,) = [event for event in events if event.type == "done"]
    return done.fields["summary"], model.requests, codes


def _told(request) -> int:
    return sum(CLOSED_LAST in str(message.get("content")) for message in _messages(request))


async def test_a_task_that_says_done_over_a_closed_window_is_told_once(needs_computer_use):
    summary, requests, _ = await _run(WRITE, [tool_reply(READ), tool_reply(CLOSE), text_reply("Wrote the lines."),
                                              text_reply("I closed Notepad and wrote nothing.")])
    assert summary == "I closed Notepad and wrote nothing."
    assert [_told(request) for request in requests] == [0, 0, 0, 1]


async def test_it_may_do_the_work_then_and_is_not_told_again(needs_computer_use):
    summary, requests, codes = await _run(WRITE, [
        tool_reply(READ), tool_reply(CLOSE), text_reply("Wrote the lines."),
        tool_reply(READ), tool_reply(TYPE), tool_reply(CLOSE), text_reply("Written, and closed.")])
    assert summary == "Written, and closed."
    assert len(requests) == 7 and _told(requests[-1]) == 1
    assert sum(".type_text(" in code for code in codes) == 1


async def test_a_window_that_was_open_and_was_typed_in_counts_too(needs_computer_use):
    summary, requests, _ = await _run(WRITE, [tool_reply(READ), tool_reply(TYPE), tool_reply(CLOSE), text_reply("Saved it."),
                                              text_reply("I closed it unsaved.")], Notepad(opened=False))
    assert summary == "I closed it unsaved." and [_told(request) for request in requests] == [0, 0, 0, 0, 1]


async def test_a_window_read_since_leaves_the_answer(needs_computer_use):
    summary, requests, _ = await _run(WRITE, [tool_reply(READ), tool_reply(CLOSE), tool_reply(READ), text_reply("Done.")])
    assert summary == "Done." and len(requests) == 4


@pytest.mark.parametrize(("text", "opened"), [
    ("Close Notepad", False), ("关掉记事本", False),  # it was open, and nothing was typed
    ("Close Notepad", True),  # it was not open: looking at it opened it
    # No order to close by its words, but nothing else was done:
    ("Get rid of that Notepad window, I do not need the text", False),
])
async def test_a_task_that_only_closes_asks_no_more_and_opens_nothing(needs_computer_use, text, opened):
    summary, requests, codes = await _run(text, [tool_reply(READ), tool_reply(CLOSE), text_reply("Closed.")], Notepad(opened))
    assert summary == "Closed." and len(requests) == 3
    assert ".element(110).click()" in codes[-1]  # nothing after the close


async def test_the_users_new_instruction_goes_first(needs_computer_use):
    """It came after the last model call: it is the next turn, and the note only comes if that one ends so too."""
    model = ScriptedModel([tool_reply(READ), tool_reply(CLOSE), text_reply("Wrote."), tool_reply(READ), text_reply("Open again.")])
    agent, authorize = _agent(model, Connection(Notepad())), _Stand()
    take = agent._steering.pending
    pushed = []

    def pending():
        if len(model.requests) == 3 and not pushed:
            pushed.append(agent._steering.push("Open it again"))
        return take()

    agent._steering.pending = pending
    try:
        assert await agent.run(WRITE, "c1", authorize.heard, authorize) == "Open again."
    finally:
        await agent.close()
        model.close()
    assert pushed == [True] and all(_told(request) == 0 for request in model.requests)


class _SlowAtFourth(ScriptedModel):
    """Holds its fourth answer, the one after the note, long enough to be stopped in."""

    delay = property(lambda self: 3.0 if len(self.requests) >= 4 else 0.0, lambda self, value: None)


async def test_a_stop_while_it_answers_again_is_a_stop(needs_computer_use):
    model = _SlowAtFourth([tool_reply(READ), tool_reply(CLOSE), text_reply("Wrote."), text_reply("late")])
    events = []
    session = Session(_agent(model, Connection(Notepad())), events.append, confirm=False, scope=EveryApp())
    try:
        await session.handle(Command("start", {"task": "t1", "text": WRITE, "mode": "act"}))
        await _until(lambda: len(model.requests) == 4, limit=15)
        await asyncio.wait_for(session.handle(Command("stop", {"task": "t1"})), 2)
        await _until(lambda: any(event.type == "stopped" for event in events))
    finally:
        await session.close()
        model.close()
    kinds = [event.type for event in events]
    assert "stopped" in kinds and "done" not in kinds


class _Stand:
    """An authorize with the one part this is about."""

    def __init__(self):
        self.last = ClosedLast()

    async def __call__(self, title, code, **options):
        return None

    async def may_look(self, code):
        return None

    def heard(self, kind, data):
        if kind == "tool_result":
            self.last.saw(data["result"])

    def closed_last(self):
        return self.last.note(WRITE)


# ---- what counts, by the driver's words ----


def _raw(text, error=False):
    return {"content": [{"type": "text", "text": text}], "isError": error}


@pytest.mark.parametrize(("results", "told"), [
    ([_raw(OPENED), _raw(CLOSED)], True),
    ([_raw(OPENED), _raw(FAMILY)], True),
    ([_raw(OPENED), _raw(NO_WINDOW)], True),
    ([_raw(OPENED), _raw(DIALOG)], False),  # the app's other window is shown
    ([_raw(CALCULATOR), _raw(HIDDEN)], True),
    ([_raw(OPENED), _raw(EMPTY)], True),
    ([_raw(OPENED), _raw(ABSENT)], True),
    ([_raw(CALCULATOR + "\n" + HIDDEN)], True),
    ([_raw(CALCULATOR), _raw(REFUSED)], True),
    ([_raw(CALCULATOR + "\n" + REFUSED)], True),
    ([_raw(CALCULATOR), _raw(REFUSED + "\n" + OPEN)], False),
    ([_raw(CALCULATOR), _raw(REFUSED), _raw(OPEN)], False),
    # Another reason for no look: the window may be there.
    ([_raw(CALCULATOR), _raw(REFUSED.replace("the observed running application no longer has an available window",
                                             "observation deadline exceeded"))], False),
    ([_raw(CALCULATOR), _raw(HIDDEN + "\n" + OPEN)], False),
    ([_raw(CALCULATOR), _raw(HIDDEN), _raw(OPEN)], False),
    # The list is not complete, so the window may be there; and a read, no action, that finds none has looked.
    *[([_raw(OPENED), _raw(text.replace("catalogue complete", f"catalogue {coverage}"))], False)
      for text in (HIDDEN, EMPTY, ABSENT) for coverage in ("partial", "unconfirmed")],
    ([_raw(CALCULATOR), _raw(HIDDEN.partition("After action")[0])], False),
    # One app's read finds no window; the action after it is in another app, which shows its own.
    ([_raw(OPENED), _raw(HIDDEN.partition("After action")[0] + OPEN + "\nAfter action: no newly observed window entries; "
                         "catalogue complete.")], False),
    ([_raw(OPEN), _raw(HIDDEN)], False),  # only closed
    ([_raw(OPENED), _raw(CLOSED), _raw("ComputerUseError: no window", error=True)], True),  # nothing was seen
    ([_raw(OPENED), _raw(CLOSED), _raw("")], True),
    ([_raw(OPENED + "\n" + CLOSED)], True),  # read, then closed, in one step
    ([_raw(OPENED), _raw(CLOSED + "\n" + OPEN)], False),  # closed, then read, in one step
    ([_raw(OPENED), _raw(CLOSED), OPEN], False),  # run_plan's own read, given as text
    ([_raw(OPENED), _raw(CLOSED), _raw("app=0 'Finder' (running)")], False),
    ([_raw(OPENED), _raw('96 text "Original window: closed."')], False),  # words on the screen
    ([_raw(OPEN), _raw(CLOSED)], False),  # only closed
])
def test_what_leaves_a_closed_window_last(results, told):
    last = ClosedLast()
    for result in results:
        last.saw(result)
    assert (last.note(WRITE) is not None) is told
    assert last.note(WRITE) is None  # once in a task


CHINESE = OPENED.replace("Untitled - Notepad", '无标题 - 记事本, Secondary Actions: "Window.Close"')


@pytest.mark.parametrize(("words", "opened", "told"), [
    # Work, then the close, in one breath: read as a name, "打开记事本写三行字再" is no app of this task's.
    ("打开记事本写三行字再关掉", CHINESE, True),
    ("在记事本写三行字并关闭", CHINESE, True),
    ("Close Notepad after writing three lines", OPENED, True),
    # Only a close, by the name the driver gives the app or its window shows.
    ("Close Notepad", OPENED, False),
    ("关掉记事本", CHINESE, False),
    ("把记事本关掉吧", CHINESE, False),
    ("关掉计算器", CALCULATOR, False),
    ("打开计算器算 135 乘以 565 再关掉", CALCULATOR, True),
])
def test_an_order_to_close_names_an_app_of_the_task(words, opened, told):
    last = ClosedLast()
    last.saw(_raw(opened))
    last.saw(_raw(REFUSED if opened is CALCULATOR else CLOSED))
    assert (last.note(words) is not None) is told


def test_the_name_a_step_used_is_an_app_of_the_task():
    """No window shows the user's word here; the driver took it for the app."""
    last = ClosedLast()
    last.ran('app = computer.app("记事本")\nprint(app.read())')
    last.saw(_raw(OPENED))
    last.saw(_raw(CLOSED))
    assert last.note("关掉记事本") is None


@pytest.mark.parametrize("code", ['app.element(95).type_text("a")', 'computer.paste("a")'])
def test_typing_in_a_window_that_was_open_counts_as_work(code):
    last = ClosedLast()
    last.ran(code)
    last.saw(_raw(CLOSED))
    assert last.note(WRITE) == CLOSED_LAST


@pytest.mark.parametrize(("asked", "told"), [("notepad", True), (None, False)])
def test_a_read_of_the_bridges_own_is_no_look_of_the_brains(asked, told):
    """The check of a step may read an app first (``asked``), and the brain is not given what that shows."""
    authorize, _arbiter, _questions = authorizer_for()
    authorize.asked_for = WRITE
    authorize.saw(_raw(OPENED))
    authorize.saw(_raw(CLOSED))
    authorize.saw(OPEN, asked=asked)
    assert (authorize.closed_last() is not None) is told


def test_the_note_names_nothing_of_the_screen_or_the_request():
    assert "notepad" not in CLOSED_LAST.casefold()
