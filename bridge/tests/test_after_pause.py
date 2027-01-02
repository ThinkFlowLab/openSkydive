"""A pause between two steps keeps the driver and its numbers; the first step after it runs only on an app that still is as the
model last saw it."""

import asyncio
from types import SimpleNamespace

import pytest

from openskydive_bridge.after_pause import CHANGED, UNSEEN, Aims, aims_of, covers, same_window, whole_window
from openskydive_bridge.code_loop import NAMES_GONE_SAID, PAUSED_NAMES_GONE, Worker, reset_when_held
from openskydive_bridge.error_kind import error_kind
from openskydive_bridge.id_ledger import IdLedger
from openskydive_bridge.plan_runner import PAUSED_SINCE, UNTOLD
from openskydive_bridge.scope import EveryApp

from .test_code_loop import tool_output
from .test_kept_driver import MAIL, READ, MailAgent, MailDriver, _ended
from .test_plan_runner import Calculator, Watch, acts, plan, press, runner
from .test_session import Overlay

CLICK = f"{MAIL}.element(5).click()"
TYPE = f'{MAIL}.type_text("hello", window=0)'


class Mail(MailDriver):
    """Also takes keys, and lists itself while it runs."""

    def __init__(self):
        super().__init__()
        self.runs, self.forgetting, self.whole_reads = True, None, 0

    async def call(self, name, inputs):
        if ".type_text(" in inputs["code"]:
            self.clicked.append(inputs["code"])
            return SimpleNamespace(success=True, data={"content": "Typed."}, error=None)
        return await super().call(name, inputs)

    async def connection_call(self, name, inputs):
        code = inputs.get("code", "")
        if "list_apps" in code:
            text = "'Mail' 1 window(s)" if self.runs else ""
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])
        if "_forget" in inputs and self.forgetting is not None:
            await self.forgetting.wait()
        self.whole_reads += "full=True" in code
        return await super().connection_call(name, inputs)


class Steps(MailAgent):
    """The model's calls, with what the user does between them: a function among them is called."""

    async def _invoke(self, toolkit, inputs):
        for step in self.tasks.pop(0):
            if callable(step):
                await step()
            else:
                self.tasks.insert(0, [step])
                await super()._invoke(toolkit, inputs)
        return {"output": "done"}


@pytest.fixture
def played(monkeypatch):
    """Plays one task for each list of steps, each a follow-up of the one before; "pause" is a pause and a resume."""
    tool_output(monkeypatch)
    made = []

    async def go(driver, *tasks, how="button", confirm_all=False, during=lambda: None):
        async def pause():
            if how == "voice":
                overlay.session._arbiter.signal(voice_pause())
            elif how == "hands":
                overlay.session._arbiter.signal(user_input("moved"))
            else:
                await overlay.send("pause", task="t1")
            await asyncio.sleep(0.02)
            during()
            await overlay.send("resume", task="t1")

        agent = Steps(driver, *[[pause if step == "pause" else step for step in steps] for steps in tasks])
        overlay = Overlay(agent, confirm=True, confirm_all=confirm_all, scope=EveryApp())
        made.append(overlay)
        for n in range(len(tasks)):
            await (overlay.send("follow_up", task="t1", text="Go on") if n else overlay.start())
            async with asyncio.timeout(4):
                while len(overlay.of("done") + overlay.of("failed")) <= n:
                    await asyncio.sleep(0.002)
            await _ended(agent)
        assert not overlay.of("failed"), overlay.of("failed")
        return agent, overlay

    from openskydive_bridge.arbiter import user_input, voice_pause
    yield go


@pytest.mark.parametrize("how", ["button", "hands", "voice"])
async def test_the_first_step_after_a_pause_runs_with_the_numbers_from_before_it(played, how):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", CLICK], how=how)
    assert driver.clicked == [CLICK] and driver.resets == 0, agent.notes
    assert driver.forgot[0] == ["variables"] and driver.whole_reads == 1


async def test_without_a_pause_nothing_more_is_read(played):
    driver = Mail()
    await played(driver, [READ, CLICK, TYPE], [CLICK])
    assert len(driver.clicked) == 3 and driver.whole_reads == 0


async def test_one_look_is_enough_for_the_steps_after_one_pause_and_each_pause_has_its_own(played):
    driver = Mail()
    await played(driver, [READ, "pause", CLICK, TYPE, "pause", CLICK])
    assert len(driver.clicked) == 3 and driver.whole_reads == 2


@pytest.mark.parametrize("step", [CLICK, TYPE])
async def test_an_app_the_user_changed_during_the_pause_gets_no_input_and_the_model_gets_it_as_it_is(played, step):
    driver = Mail()
    agent, overlay = await played(driver, [READ, "pause", step], during=lambda: driver.shows.update({16: "text Draft saved"}))
    assert driver.clicked == [] and overlay.of("confirm") == []
    assert agent.notes[-1].startswith(CHANGED) and "16 text Draft saved" in agent.notes[-1]
    assert error_kind({"error": agent.notes[-1]}) == "changed_in_pause"


async def test_after_such_a_refusal_the_next_step_runs_on_the_new_read(played):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", CLICK, CLICK], during=lambda: driver.shows.update({16: "text Draft"}))
    assert driver.clicked == [CLICK] and driver.whole_reads == 1, agent.notes


async def test_an_app_the_user_closed_during_the_pause_is_not_opened_again(played):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", TYPE], during=lambda: setattr(driver, "runs", False))
    assert driver.clicked == [] and driver.whole_reads == 0 and agent.notes[-1].startswith(UNSEEN)


async def test_the_model_s_own_read_after_the_pause_needs_no_other(played):
    driver = Mail()
    await played(driver, [READ, "pause", f"{MAIL}.read(full=True)", CLICK], during=lambda: driver.shows.update({16: "text Draft"}))
    assert driver.clicked == [CLICK] and driver.whole_reads == 0


@pytest.mark.parametrize("step", ['computer.app("Ma" + "il").type_text("hello", window=0)', 'app.type_text("hello", window=0)'])
async def test_a_step_on_an_app_that_the_code_does_not_name_is_answered_with_the_one_the_model_read(played, step):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", step, CLICK])
    assert driver.clicked == [CLICK] and driver.whole_reads == 1
    assert agent.notes[1].startswith(CHANGED) and PAUSED_NAMES_GONE in agent.notes[1] and "12 button Send" in agent.notes[1]


async def test_a_step_on_two_apps_waits_for_a_read(played):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", f'{TYPE}\ncomputer.app("Notes").type_text("hello", window=0)'])
    assert driver.clicked == [] and driver.whole_reads == 0 and agent.notes[-1].startswith(UNSEEN)


async def test_the_names_that_went_at_the_pause_are_told_with_the_refusal_and_only_once(played):
    driver = Mail()
    agent, _ = await played(driver, [READ, "pause", TYPE, CLICK], during=lambda: driver.shows.update({16: "text Draft"}))
    assert agent.notes[1].count(PAUSED_NAMES_GONE) == 1 and PAUSED_NAMES_GONE not in agent.results[2]


# ---- the app by the id that a read's header gives

ID = "application:0a1b2c3d4e5f60718293a4b5c6d7e8f9"


class ById(Mail):
    """Gives its app's id in each header, and takes it for the app's name, as the driver does."""

    def tree(self, only=None):
        return super().tree(only).replace('"Mail"', f"\"Mail\"; computer.app('{ID}').read(window=0).", 1)


@pytest.mark.parametrize("step", [CLICK, TYPE])
@pytest.mark.parametrize("read", [READ, f'computer.app("{ID}").read()'])
@pytest.mark.parametrize("changed", [False, True])
async def test_an_app_named_by_its_id_is_compared_as_by_its_name(played, step, read, changed):
    driver, step = ById(), step.replace('"Mail"', f'"{ID}"')
    agent, _ = await played(driver, [read, "pause", step, step],
                            during=lambda: changed and driver.shows.update({16: "text Draft"}))
    assert driver.whole_reads == 1 and len(driver.clicked) == 2 - changed, agent.notes
    if changed:
        assert agent.notes[1].startswith(CHANGED) and "16 text Draft" in agent.notes[1]


async def test_one_look_is_enough_for_both_ways_to_name_the_app(played):
    driver = ById()
    await played(driver, [READ, "pause", TYPE, TYPE.replace('"Mail"', f'"{ID}"'), TYPE])
    assert len(driver.clicked) == 3 and driver.whole_reads == 1


def test_a_read_of_what_changed_since_ends_the_whole_tree_kept_under_the_id_too():
    head = f"Window 0, App: \"Mail\"; computer.app('{ID}').read(window=0).\n"
    ledger = IdLedger()
    ledger.given(f"{MAIL}.read()", f"{head}Tree: full\n5 button Send", holds=0)
    ledger.given(f"{MAIL}.read()", f"{head}Tree: diff\n~\t5 button Sent", holds=0)
    ledger.plan()
    assert ledger.unseen({("s", ID)}, 1) == ledger.unseen({("s", "mail")}, 1) == ""


def test_two_windows_of_one_name_are_told_apart_by_their_ids():
    ledger, other = IdLedger(), ID.replace("0a", "ff")
    for holds, id_ in enumerate((ID, other)):
        ledger.given(f'computer.app("{id_}").read()', f"Window 0, App: \"Mail\"; computer.app('{id_}').read(window=0).\n"
                     f"Tree: full\n5 button {id_[-4:]}{holds}", holds=holds)
    ledger.plan()
    assert ledger.unseen({("s", other)}, 1) is None and "button e8f90" in ledger.unseen({("s", ID)}, 1)


async def test_a_read_after_a_pause_makes_no_look_of_its_own(played):
    driver = Mail()
    await played(driver, [READ, "pause", READ])
    assert driver.whole_reads == 0


async def test_a_driver_that_does_not_forget_is_reset_and_the_old_numbers_are_refused(played):
    driver = Mail()
    driver.forgets = False
    agent, _ = await played(driver, [READ, "pause", CLICK])
    assert driver.resets >= 1 and driver.clicked == [] and agent.notes[-1] is not None


async def test_a_change_during_the_pause_is_seen_in_the_next_task_too(played):
    driver = Mail()
    await played(driver, [READ, "pause"], [CLICK], during=lambda: driver.shows.update({16: "text Draft"}))
    assert driver.clicked == []


async def test_a_step_paused_while_the_user_was_asked_does_not_run_on_the_yes(monkeypatch):
    tool_output(monkeypatch)
    driver = Mail()
    agent = Steps(driver, [READ, f"{MAIL}.element(12).click()"])
    overlay = Overlay(agent, confirm=True, scope=EveryApp())
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("pause", task="t1")
    await asyncio.sleep(0.02)
    driver.shows[16] = "text Draft"
    await overlay.send("resume", task="t1")
    asked = overlay.of("confirm")[-1]
    await overlay.send("answer", task="t1", id=asked.fields["id"], allow=True)
    await overlay.until("done")
    assert driver.clicked == [] and agent.notes[-1].startswith("Not run")


# ---- the worker

def worker_with(forget):
    order = []

    async def reset():
        order.append("reset")
        return SimpleNamespace(isError=False)

    async def forgets(kinds):
        order.append(kinds)
        return await forget()

    worker = Worker(reset)
    worker.set_forget(forgets)
    return worker, order


async def yes():
    return SimpleNamespace(isError=False)


async def test_a_pause_between_calls_has_the_driver_forget_the_names_only_and_the_model_is_told():
    worker, order = worker_with(yes)
    await worker.running(yes)
    assert await worker.hold() is True
    assert order == [("variables",)]
    note = worker.cleared_note()
    assert note.startswith(PAUSED_NAMES_GONE) and "as they were" in note and worker.cleared_note() is None
    await worker.running(yes)
    await worker.end_task()
    assert worker.cleared_note() == NAMES_GONE_SAID


async def test_a_pause_during_a_call_leaves_the_reset_to_the_cut_of_that_call():
    worker, order = worker_with(yes)
    held = []

    async def call():
        held.append(await worker.hold())

    await worker.running(call)
    assert held == [False] and order == []


@pytest.mark.parametrize("ends", ["clear", "let_go"])
async def test_a_stop_or_private_mode_while_the_driver_forgets_resets_it(ends):
    go = asyncio.Event()

    async def slow():
        await go.wait()
        return SimpleNamespace(isError=False)

    worker, order = worker_with(slow)
    await worker.running(yes)
    holding = asyncio.ensure_future(worker.hold())
    await asyncio.sleep(0.01)
    await asyncio.wait_for(getattr(worker, ends)(), 1)
    go.set()
    assert await holding is False
    assert order == [("variables",), "reset"] and worker.fresh


async def test_a_call_after_a_quick_resume_waits_until_the_names_are_gone():
    go = asyncio.Event()

    async def slow():
        await go.wait()
        return SimpleNamespace(isError=False)

    worker, order = worker_with(slow)
    await worker.running(yes)
    holding = asyncio.ensure_future(worker.hold())
    await asyncio.sleep(0.01)
    call = asyncio.ensure_future(worker.running(lambda: _note(order)))
    await asyncio.sleep(0.01)
    assert order == [("variables",)]
    go.set()
    await asyncio.gather(holding, call)
    assert order == [("variables",), "call"]


async def _note(order):
    order.append("call")


@pytest.mark.parametrize("looks", [True, False])
async def test_only_an_agent_that_looks_after_a_pause_keeps_the_worker(looks):
    worker, order = worker_with(yes)
    await worker.running(yes)
    states, kept = iter(["pause", "stop"]), []

    async def held():
        return next(states)

    async def admitted():
        pass

    await reset_when_held(SimpleNamespace(held=held, admitted=admitted), worker, (lambda: kept.append(1)) if looks else None)
    await asyncio.sleep(0.05)
    assert order == ([("variables",), "reset"] if looks else ["reset"]) and kept == ([1] if looks else [])


# ---- what counts as changed

TREE = ('Window 0: "Mail", App: "Mail"; computer.app(1).read(window=0).\nReported input window: 0\n\nTree: full\n'
        'AX: collected; Image: not requested.\n0 window Mail\n\t1 button Reply\n\t2 text 3 new\nCaret [2]: active; UTF-16 0..0')


def test_the_order_of_the_elements_and_how_it_was_read_are_no_change():
    other = TREE.replace("\t1 button Reply\n\t2 text 3 new", "\t2 text 3 new\n\t1 button Reply")
    other = "Launch: opened\n" + other.replace("Reported input window: 0", "Reported input window: unknown")
    assert whole_window(other).startswith("Window 0") and same_window(whole_window(TREE), whole_window(other))


@pytest.mark.parametrize("was, now", [
    ("3 new", "4 new"), ("UTF-16 0..0", "UTF-16 3..3"), ("Window 0:", "Window 1:"), ('"Mail",', '"Draft",'),
    ("\t1 button Reply\n", ""), ("1 button Reply", "7 button Reply"),
])
def test_another_value_caret_window_title_or_number_is_a_change(was, now):
    assert not same_window(whole_window(TREE), whole_window(TREE.replace(was, now)))


@pytest.mark.parametrize("text", ["", TREE.replace("Tree: full", "Tree: diff"), f"{TREE}\n{TREE}", "Tree: full\n0 window Mail"])
def test_what_is_not_one_whole_tree_with_its_window_compares_with_nothing(text):
    assert whole_window(text) == "" and not same_window(whole_window(text), whole_window(text))


def test_a_step_on_another_window_an_unknown_element_or_a_point_is_not_covered():
    tree = whole_window(TREE)
    app = 'computer.app("Mail")'
    assert covers(tree, aims_of(f"{app}.element(1).click()")) and covers(tree, aims_of(f'{app}.press_key("a", window=0)'))
    for code in (f"{app}.element(9).click()", f'{app}.press_key("a", window=1)', f'{app}.press_key("a", window=w)',
                 f"{app}.click(at=(3, 4))", f"for n in x:\n    {app}.element(n).click()"):
        assert not covers(tree, aims_of(code)), code
    assert not covers("", Aims())


def test_a_read_in_the_same_reply_is_not_what_the_step_was_written_on():
    ledger = IdLedger()
    ledger.given('computer.app("Mail").read(full=True)', TREE, holds=0)
    ledger.plan()
    ledger.given('computer.app("Mail").read(full=True)', TREE.replace("3 new", "4 new"), holds=1)
    assert "3 new" in ledger.unseen({("s", "mail")}, 1)
    ledger.plan()
    assert ledger.unseen({("s", "mail")}, 1) is None


MAIL_KEY, HEAD = {("s", "mail")}, 'Window 0, App: "Mail"\n'


@pytest.mark.parametrize("shows", ["Tree: partial\n\t5 button Send", "Tree: unavailable", "Tree: not requested",
                                   "Tree: deferred (900 elements).", "Window 1: \"Draft\"; window=1"])
@pytest.mark.parametrize("step", [f"{MAIL}.click(at=(3, 4))", TYPE])
async def test_an_app_that_never_shows_its_whole_tree_takes_input_once_the_model_read_it_after_the_pause(played, shows, step):
    driver = Mail()
    driver.tree = lambda only=None: HEAD + shows
    agent, _ = await played(driver, [READ, "pause", step, READ, step], [step])
    assert agent.notes[1].startswith(UNSEEN) and agent.notes[2:] == [None] * 3


def test_a_tree_without_a_header_counts_as_a_read_and_one_element_s_own_does_not():
    for text, unseen in (("Tree: full\n\t5 button Send", None), ("Element 5:\nTree: full\n5 button Send", TREE)):
        ledger = IdLedger()
        ledger.given(f"{MAIL}.read(full=True)", TREE, holds=0)
        ledger.paused()
        ledger.given(f"{MAIL}.read()", text, holds=1)
        ledger.plan()
        assert ledger.unseen(MAIL_KEY, 1) == (unseen and whole_window(unseen))


def test_a_list_of_windows_after_a_pause_is_no_look_at_the_one_the_model_read_before_it():
    ledger = IdLedger()
    ledger.given(f"{MAIL}.read()", TREE, holds=0)
    ledger.paused()
    ledger.given(f"{MAIL}.read()", HEAD + 'Window 1: "Draft"; window=1', holds=1)
    ledger.plan()
    assert ledger.unseen(MAIL_KEY, 1) == whole_window(TREE)


@pytest.mark.parametrize("last", ["diff\n~\t5 button Sent", "partial\n\t5 button Send", "unavailable"])
def test_a_list_of_windows_after_a_pause_is_no_look_at_a_window_whose_tree_the_model_has_only_in_part(last):
    windows = HEAD + 'Window 1: "Draft"; window=1'
    ledger = IdLedger()
    ledger.given(f"{MAIL}.read()", TREE, holds=0)
    ledger.given(f"{MAIL}.read()", f"{HEAD}Tree: {last}", holds=0)
    ledger.next_task(0, 1)
    ledger.paused()
    for _ in range(2):
        ledger.given(f"{MAIL}.read()", windows, holds=2)
        ledger.plan()
        assert ledger.unseen(MAIL_KEY, 2) == ""
    ledger.given(f"{MAIL}.read(window=0)", f"{HEAD}Tree: {last}", holds=2)
    ledger.plan()
    assert ledger.unseen(MAIL_KEY, 2) is None


def test_a_list_of_windows_stays_a_look_at_an_app_that_shows_nothing_else():
    ledger = IdLedger()
    for holds in range(3):
        ledger.paused()
        ledger.given(f"{MAIL}.read()", HEAD + 'Window 1: "Draft"; window=1', holds=holds)
        ledger.plan()
        assert ledger.unseen(MAIL_KEY, holds) is None


async def test_typing_on_a_list_of_windows_after_a_pause_waits_for_a_read_of_the_window(played):
    driver = Mail()
    replies, call = [driver.tree(), HEAD + "Tree: diff\n~\t5 button Sent", HEAD + 'Window 1: "Draft"; window=1', driver.tree()], driver.call

    async def told(name, inputs):
        if ".read(" in inputs["code"]:
            return SimpleNamespace(success=True, data={"content": replies.pop(0)}, error=None)
        return await call(name, inputs)

    driver.call = told
    agent, _ = await played(driver, [READ, READ, "pause", READ, TYPE, READ, TYPE])
    refused = agent.notes.pop(3)
    assert refused.startswith(CHANGED) and "5 button" in refused
    assert agent.notes == [None] * 5 and driver.clicked == [TYPE]


def test_an_unknown_handle_s_read_counts_for_the_app_its_header_names():
    ledger = IdLedger()
    ledger.paused()
    ledger.given("app.read()", HEAD + "Tree: partial", holds=1)
    ledger.plan()
    assert ledger.unseen(MAIL_KEY, 1) is None


@pytest.mark.parametrize("last,kept", [("unchanged", True), ("diff\n~\t5 button Sent", False), ("partial", False)])
def test_a_read_that_found_nothing_changed_keeps_the_tree_to_compare_with(last, kept):
    ledger = IdLedger()
    ledger.given(f"{MAIL}.read()", TREE, holds=0)
    ledger.given(f"{MAIL}.read()", f"{HEAD}Tree: {last}", holds=0)
    ledger.plan()
    assert ledger.unseen(MAIL_KEY, 1) == (whole_window(TREE) if kept else "")


async def test_the_first_step_runs_also_when_the_last_read_before_the_pause_found_nothing_changed(played):
    driver = Mail()
    await played(driver, [READ, READ, "pause", CLICK])
    assert driver.clicked == [CLICK]
    driver = Mail()
    await played(driver, [READ, READ, "pause", CLICK], during=lambda: driver.shows.update({16: "text Draft"}))
    assert driver.clicked == []


@pytest.mark.parametrize("first", [["pause"], [READ, "pause"]])
async def test_a_pause_in_an_earlier_task_holds_back_no_app_the_model_never_read(played, first):
    driver = Mail()
    other = 'computer.app("Notes").type_text("hello", window=0)'
    agent, _ = await played(driver, first, [other])
    assert driver.clicked == [other] and driver.whole_reads == 0, agent.notes


# ---- run_plan

class Paused(Watch):
    """A plan the model wrote before a pause, on ``before``."""

    def __init__(self, before):
        super().__init__()
        self.before = before

    def unseen_since_pause(self, app):
        return self.before


@pytest.mark.parametrize("step", ["by number", "by keys"])
@pytest.mark.parametrize("changed", [False, True])
async def test_a_plan_written_before_a_pause_runs_only_on_the_app_as_it_was(step, changed):
    desktop = Calculator()
    before = whole_window(desktop.tree())
    assert before
    if changed:
        desktop.display = "5"
    one = press(9, "7") if step == "by number" else {
        "kind": "key", "title": "Press 7", "text": "7", "window": 0, "expect": {"kind": "none"}}
    outcome = await runner(desktop, watch=Paused(before))(plan(one))
    assert acts(desktop) == (0 if changed else 1)
    assert (PAUSED_SINCE in outcome.text) == changed and whole_window(outcome.tree)
    if changed:
        assert outcome.records[-1]["result"] == "changed while paused"


async def test_a_plan_with_nothing_to_compare_with_does_not_run():
    desktop = Calculator()
    outcome = await runner(desktop, watch=Paused(""))(plan(press(9, "7")))
    assert acts(desktop) == 0 and PAUSED_SINCE in outcome.text


async def test_a_pause_after_a_step_with_no_check_ends_a_plan_that_goes_on_by_number():
    desktop, watch = Calculator(), Watch()
    act = desktop.act

    async def then_paused(*given, **options):
        reply = await act(*given, **options)
        watch.pauses = 1
        return reply

    desktop.act = then_paused
    outcome = await runner(desktop, watch=watch)(plan(press(9, "7"), press(10, "8", "78")))
    assert acts(desktop) == 1 and UNTOLD in outcome.text
