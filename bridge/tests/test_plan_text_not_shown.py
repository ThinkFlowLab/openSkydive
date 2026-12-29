"""A type step whose text the driver could not see arrive is not reported as done.

The driver posts text to a window without a text field and then looks at the window's texts. When none of them
changed, its receipt says so (scripts/computer-use-patches/0032). A step with no check of its own read "ok" there.
"""

import pytest

from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.typed_password import PASSWORD_NOT_WHOLE, PASSWORD_UNCERTAIN

from .test_plan_runner import Calculator, plan, press, runner

QUEUED = "The original window's input queue accepted the characters. Read the window to verify their effect."
NOT_SHOWN = ("Dispatched the characters, but the window may not have taken them. No text in the window changed. "
             "Read the window before typing them again.")


class Typing(Calculator):
    """A Calculator whose driver answers a type step with this receipt."""

    def __init__(self, detail: str, shows: str = "0"):
        super().__init__()
        self.detail, self.shows = detail, shows

    async def act(self, title, code, **options):
        if "type_text" not in code:
            return await super().act(title, code, **options)
        self.log.append(("act", code))
        self.display = self.shows
        return Reply(True, f"{self.delivery.deliver(self.tree())}\n"
                           f"Action [dispatched]: #1 Window 0 / insert. {self.detail}")


def typed(expect: dict) -> dict:
    return {"kind": "type", "title": "Type 12", "text": "12", "expect": expect}


async def test_text_that_no_text_of_the_window_shows_ends_the_plan():
    desktop = Typing(NOT_SHOWN)
    outcome = await runner(desktop)(plan(typed({"kind": "none"}), press(9, "7")))
    assert not outcome.complete
    assert ("1. Type 12 -> ran, but no text in the window changed: it may not have taken effect. Read the app "
            "before trying it again.") in outcome.text
    assert "Steps after 1 were not run." in outcome.text
    assert outcome.records[0]["result"] == "unchanged"
    assert sum(kind == "act" for kind, _ in desktop.log) == 1  # neither typed again nor carried on


async def test_a_check_of_the_step_itself_outweighs_the_receipt():
    outcome = await runner(Typing(NOT_SHOWN, shows="12"))(plan(typed({"kind": "tree_text", "text": "text 12"})))
    assert outcome.complete and outcome.records[0]["result"] == "ok"


@pytest.mark.parametrize("detail", [QUEUED, "Typed 'No text in the window changed.' into the field."])
async def test_text_the_window_took_goes_on(detail):
    outcome = await runner(Typing(detail, shows="12"))(plan(typed({"kind": "none"}), press(9, "7")))
    assert outcome.complete and [r["result"] for r in outcome.records] == ["ok", "ok"]


NO_CHANGE = ("Dispatched the addressed keyboard messages. No change was seen in the field, so it may not hold the text. "
             "Read it before you rely on it, and do not type the text again because of this message alone.")
CANNOT_TELL = ("Dispatched the addressed keyboard messages. Whether the field took the text cannot be told. Read the "
               "window to verify their effect.")


@pytest.mark.parametrize("detail, words", [(NO_CHANGE, "; no change was seen in the field"),
                                           (CANNOT_TELL, "; whether the field took the text cannot be told")])
async def test_text_the_field_may_not_hold_is_told(detail, words):
    desktop = Typing(detail)
    outcome = await runner(desktop)(plan(typed({"kind": "none"}), press(9, "7")))
    first, second = (line for line in outcome.text.splitlines() if line.startswith(("1. ", "2. ")))
    assert words in first and "the field" not in second
    # Told, not refused: a field may take text without showing it. Nothing is typed again.
    assert outcome.complete and sum("type_text" in code for kind, code in desktop.log if kind == "act") == 1


PASSWORD = "Dispatched the addressed keyboard messages. "
WHOLE = PASSWORD + "The password field took every character."
NOT_WHOLE = (PASSWORD + "The password field did not take every character. Do not submit it. Clear the field before "
             "typing again.")
WHOLE_UNKNOWN = (PASSWORD + "Whether the password field took every character cannot be told. Look at the field before "
                 "you submit it.")


@pytest.mark.parametrize("expect", [{"kind": "none"}, {"kind": "tree_text", "text": "text 12"}])
async def test_a_password_that_did_not_arrive_whole_ends_the_plan_before_the_sign_in(expect):
    desktop = Typing(NOT_WHOLE, shows="12")  # its own check would hold
    outcome = await runner(desktop)(plan(typed(expect), press(9, "7")))
    assert not outcome.complete and outcome.records[0]["result"] == "password not whole"
    assert "ran, but the password field did not take every character. Do not sign in." in outcome.text
    assert "1. Type 12 -> ok" not in outcome.text and "Steps after 1 were not run." in outcome.text
    assert sum(kind == "act" for kind, _ in desktop.log) == 1  # neither typed again nor carried on


@pytest.mark.parametrize("receipt", [NOT_WHOLE, WHOLE_UNKNOWN])
def test_a_password_typed_over_what_was_there_is_told_of_in_the_same_way(receipt):
    said = f"Action [dispatched]: #1 Window 0 / Element 4 / replace. {receipt}"
    assert PASSWORD_NOT_WHOLE.search(said) or PASSWORD_UNCERTAIN.search(said)


async def test_a_password_that_arrived_whole_goes_on():
    outcome = await runner(Typing(WHOLE))(plan(typed({"kind": "none"}), press(9, "7")))
    assert outcome.complete and "cannot be told" not in outcome.text


@pytest.mark.parametrize("expect", [{"kind": "none"}, {"kind": "tree_text", "text": "text 12"}])
async def test_a_password_that_cannot_be_counted_is_looked_at_before_the_next_step(expect):
    desktop = Typing(WHOLE_UNKNOWN, shows="12")
    outcome = await runner(desktop)(plan(typed(expect), press(9, "7")))
    assert not outcome.complete and outcome.records[0]["result"] == "password not confirmed"
    assert "cannot be told. Look at the field before you sign in" in outcome.text
    assert "did not take" not in outcome.text and "Steps after 1 were not run." in outcome.text
    assert sum(kind == "act" for kind, _ in desktop.log) == 1


async def test_a_password_alone_in_its_plan_is_told_to_be_looked_at():
    outcome = await runner(Typing(WHOLE_UNKNOWN))(plan(typed({"kind": "none"})))
    assert outcome.complete and "Look at the field before you sign in" in outcome.text


async def test_a_check_that_found_the_text_needs_no_word_about_the_field():
    outcome = await runner(Typing(NO_CHANGE, shows="12"))(plan(typed({"kind": "tree_text", "text": "text 12"})))
    assert outcome.complete and "no change was seen" not in outcome.text


async def test_a_failed_check_also_says_that_the_field_did_not_change():
    outcome = await runner(Typing(NO_CHANGE))(plan(typed({"kind": "tree_text", "text": "text 12"})))
    assert not outcome.complete and "; no change was seen in the field" in outcome.text


class Refusing(Calculator):
    """A Calculator whose driver answers a type or key step with this error."""

    def __init__(self, said: str):
        super().__init__()
        self.said = said

    async def act(self, title, code, **options):
        if "type_text" not in code and "press_key" not in code:
            return await super().act(title, code, **options)
        self.log.append(("act", code))
        return Reply(False, self.said)


@pytest.mark.parametrize("step, said, kind", [
    (typed({"kind": "none"}), "ComputerUseError: insert [Window 0 / _WwG]: the document shows no change before its caret, so it may not "
     "hold the text; read the document before you type again.\nEffect: possible", "driver"),
    ({"kind": "key", "title": "Go to the end", "text": "ctrl+end", "expect": {"kind": "none"}},
     "ComputerUseError: key [Window 0 / Original keyboard target]: this window cannot receive the shortcut as one unit. "
     "The shortcut was not sent. Use its menu or button.\nEffect: none", "shortcut_not_sent"),
])
async def test_a_step_the_driver_refused_ends_the_plan_with_its_reason_and_is_recorded_by_its_kind(step, said, kind):
    desktop = Refusing(said)
    outcome = await runner(desktop)(plan(step, press(9, "7")))
    assert not outcome.complete and "Steps after 1 were not run." in outcome.text
    assert said.partition(": ")[2].splitlines()[0] in outcome.text
    [record] = [record for record in outcome.records if record.get("result") == "failed"]
    assert record["error"] == kind
    assert "_WwG" not in str(record)  # the record is for the run log, which keeps no words of an error
    assert sum(done == "act" for done, _ in desktop.log) == 1
