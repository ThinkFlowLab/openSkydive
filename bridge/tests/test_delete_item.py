"""One item deleted in File Explorer as one action: what is deleted, when it is asked about, and what the model is told
(delete_item.py, ``Authorizer.delete_item``). The disk is a fake here: test_explorer_items.py has the real one."""

import asyncio
import gc
import itertools
import ntpath
import random
import re
import threading
import time
from dataclasses import replace

import pytest

from openskydive_bridge import delete_item, explorer_items as disk
from openskydive_bridge.arbiter import resume_button
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.delete_worker import Lost
from openskydive_bridge.gate import Gate
from openskydive_bridge.kept_names import StoredStep
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session

from .test_ask_first import NOTHING
from .test_normal_mode import EXPLORER, steps
from .test_session import command

DOCS = "C:\\Docs"


class Disk:
    """The process: the folders open in File Explorer, and what it was asked to delete."""

    def __init__(self, *names, folders=(DOCS,), selected=(), bin=True, result=None, above=()):
        self.items = [{"name": ntpath.basename(path), "path": path, "folder": ntpath.dirname(path), "dir": "." not in path, "link": False,
                       "id": [1, n], "selected": list(selected) == [path]}
                      for n, path in enumerate(name if ntpath.isabs(name) else ntpath.join(DOCS, name) for name in names)]
        self.folders, self.selected, self.bin, self.result = folders, selected, bin, result
        self.deleted, self.closed, self.probed = [], 0, 0
        self.lost, self.asked_of = False, []  # of the delete keys
        self.above, self.looked = above, []  # what is in a folder further up that is not open; None: it does not answer

    def ask(self, request, limit=None):
        match request["do"]:
            case "selected":
                return {"selected": len(self.selected)}
            case "keys_bin":
                self.asked_of.append(request["moves"])
                if self.lost:
                    raise Lost
                return {"bin": self.bin}
            case "has_bin":
                self.probed += 1
                return {"bin": self.bin}
            case "find":
                return self._find(**request)
            case "above":
                self.looked.append(request["folder"])
                items = [item for item in Disk(*self.above or ()).items if item["folder"] == request["folder"]]
                return {"rivals": None if self.above is None else disk.same_named(self.items[0], items, request["words"])}
            case "kept":
                return {"each": None}
        return self._delete(request["item"]["path"], request["for_good"])

    def _delete(self, path, for_good):
        if self.result is not None:
            return self.result
        if not self.bin and not for_good:
            return {"done": disk.NOT_DONE, "why": disk.NO_BIN, "at": ""}
        self.deleted.append((ntpath.basename(path), for_good))
        return {"done": disk.FOR_GOOD if for_good else disk.BIN}

    def _find(self, do, name, words, missed=()):
        fit = [item for item in self.items if item["path"] == name] if ntpath.isabs(name) else disk.called(self.items, name)
        told = {"folders": len(self.folders), "fit": [item["path"] for item in fit], "items": fit,
                "within": [], "close": disk.close_to(self.items, [ntpath.basename(name)]), **disk.in_words(self.items, fit, words, missed)}
        return {**told, "each": [[item["path"], item["dir"], []] for item in self.items if item["path"] in {*told["fit"], *told["rivals"]}]}

    def tell(self, line):
        pass

    def close(self):
        self.closed += 1


def place_answer(question, place, longer="whole"):
    """What a model says that finds this place in the words; None: it is asked something else."""
    if "Look at the word right before" in question:
        return longer
    return place if "Which place do they say" in question or "Do they say in which place" in question else None


def says(asks="yes", names="no", heard=None):
    """A model with these answers: whether they ask to delete it, and whether they say a name. They say no folder."""
    async def judge(question):
        if heard is not None:
            heard.append(question)
        if (place := place_answer(question, "none")) is not None:
            return place
        return names if "refer to" in question else asks
    return judge


def desk(files, said, judge, *, safe=False, yes=True, scope=None, mode="act"):
    run = steps(safe=safe, apps=EXPLORER)
    run.authorize._gate = Gate(mode, scope or EveryApp(), confirm=safe)
    run.authorize.given = [said] if said else []
    run.authorize.asked_for = said or "Delete a.txt"
    run.authorize.ask_first = AskFirst(judge, said) if judge else None
    run.authorize.delete_worker = lambda: files
    run.authorize.offers_delete = True
    run.asked = []

    async def answer(question, allow, shown=None):
        run.asked.append(question)
        return yes
    run.authorize._answer = answer
    return run


async def deletes(files, said, judge, name="a.txt", for_good=False, **options):
    run = desk(files, said, judge, **options)
    done, text = await run.authorize.delete_item([name], for_good)
    assert done == bool(files.deleted) == text.startswith("Done")
    return files.deleted, [question.code for question in run.asked], text


# ---- normal mode -------------------------------------------------------------------------------------------------

async def test_a_plain_delete_goes_to_the_bin_without_a_question():
    files = Disk("a.txt", "b.txt")
    assert (await deletes(files, "Delete a.txt", says()))[:2] == ([("a.txt", False)], [])
    assert files.probed == 0  # Windows tells right before it deletes whether there is a Recycle Bin


@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("judge", [None, says(), says(asks="maybe")])
@pytest.mark.parametrize("said", ["Permanently delete a.txt", "Delete a.txt completely", "Delete a.txt"])
async def test_deleting_for_good_is_asked_about_once_every_time(said, judge, safe):
    run = desk(files := Disk("a.txt"), said, judge, safe=safe)
    assert (await run.authorize.delete_item(["a.txt"], True))[0] and files.deleted == [("a.txt", True)]
    [question] = run.asked
    assert question.code == "ask.deletesForGood" and "“a.txt”" in question and DOCS in question and "cannot be restored" in question


async def test_a_no_to_deleting_for_good_deletes_nothing_until_the_user_says_something_new():
    run = desk(files := Disk("a.txt"), "Permanently delete a.txt", says(), yes=False)
    done, text = await run.authorize.delete_item(["a.txt"], True)
    assert not done and not files.deleted and text == delete_item.DECLINED and "in another way" in text
    for for_good in (True, False):  # without new words it stays, and no question comes again
        assert await run.authorize.delete_item(["a.txt"], for_good) == (False, delete_item.DECLINED)
    assert not files.deleted and len(run.asked) == 1
    run.authorize.given.append("The Recycle Bin is fine")
    run.authorize.new_app_request("The Recycle Bin is fine")  # as the session tells both
    assert (await run.authorize.delete_item(["a.txt"], False))[0]
    assert files.deleted == [("a.txt", False)] and len(run.asked) == 1


@pytest.mark.parametrize("safe", [False, True])
async def test_without_a_recycle_bin_it_is_asked_about_once(safe):
    assert (await deletes(Disk("a.txt", bin=False), "Delete a.txt", says(), safe=safe))[:2] == ([("a.txt", True)], ["ask.deletesNoBin"])
    assert (await deletes(Disk("a.txt", bin=False), "Delete a.txt", says(), safe=safe, yes=False))[:2] == ([], ["ask.deletesNoBin"])


async def test_with_no_model_an_item_named_in_the_words_goes_to_the_bin():
    assert (await deletes(Disk("a.txt"), "Delete a.txt", None))[:2] == ([("a.txt", False)], [])
    assert (await deletes(Disk("a.txt"), "Delete the letter", None))[1] == ["ask.deletesToBin"]
    assert not (await deletes(Disk("a.txt", "b.txt"), "Delete b.txt", None))[0]


async def test_it_without_a_name_is_the_only_item_selected():
    path = DOCS + "\\a.txt"
    assert (await deletes(Disk("a.txt", selected=[path]), "Delete it", says()))[:2] == ([("a.txt", False)], [])
    assert (await deletes(Disk("a.txt"), "Delete it", says()))[1] == ["ask.deletesToBin"]


async def test_an_item_that_a_step_of_the_task_may_have_selected_is_asked_about():
    run = desk(Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Delete it", says())
    assert await run.authorize("Select it", 'computer.app("Explorer").element(7).click()') is None
    run.asked.clear()
    assert (await run.authorize.delete_item(["a.txt"], False))[0]
    assert [question.code for question in run.asked] == ["ask.deletesToBin"]


async def test_it_is_never_deleted_for_good_without_a_question():
    files = Disk("a.txt", selected=[DOCS + "\\a.txt"])
    assert (await deletes(files, "Permanently delete it", says(), for_good=True))[1] == ["ask.deletesForGood"]


@pytest.mark.parametrize("judge", [says(asks="no"), says(names="?"), says(asks="")])
async def test_a_selected_item_is_asked_about_when_the_words_may_not_mean_it(judge):
    assert (await deletes(Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Tidy up", judge))[1] == ["ask.deletesToBin"]


@pytest.mark.parametrize("said, for_good", [("Delete a2.txt", False), ("Permanently delete a2.txt", True)])
@pytest.mark.parametrize("safe", [False, True])
async def test_a_name_that_fits_no_item_deletes_none_also_not_the_selected_one(said, for_good, safe):
    files = Disk("a.txt", "b.pdf", selected=[DOCS + "\\a.txt"])
    deleted, asked, text = await deletes(files, said, says(names="calls"), for_good=for_good, safe=safe)
    assert not deleted and not asked and '"a.txt"' in text and "b.pdf" not in text and "Ask the user" in text


async def test_an_item_that_the_user_wants_to_keep_is_not_deleted():
    deleted, asked, text = await deletes(Disk("a.txt", "b.txt"), "Delete b.txt, but keep a.txt", says(asks="no"))
    assert not deleted and not asked and "do not ask to delete it" in text


async def test_shift_and_delete_do_not_make_it_for_good():
    files = Disk("a.txt", selected=[DOCS + "\\a.txt"])
    run = desk(files, "Delete a.txt", says())
    assert await run.authorize("Delete it", 'computer.app("Explorer").press_key("Shift+Delete")') == delete_item.USE_THE_TOOL
    assert (await run.authorize.delete_item(["a.txt"], False))[0] and files.deleted == [("a.txt", False)] and not run.asked


# ---- the item is the one the user named ---------------------------------------------------------------------------

async def test_another_item_than_the_one_named_is_not_deleted():
    deleted, asked, text = await deletes(Disk("a.txt", "b.txt"), "Delete b.txt", says(names="yes"))
    assert not deleted and not asked and '"b.txt"' in text


async def test_an_item_whose_name_is_part_of_the_one_named_is_not_deleted():
    said = "Permanently delete old a.txt"
    deleted, asked, text = await deletes(Disk("a.txt", "old a.txt"), said, says(names="calls"), for_good=True)
    assert not deleted and not asked and "old a.txt" in text


@pytest.mark.parametrize("missed", ["old a.txt", "old a", "OLD  A.txt"])
@pytest.mark.parametrize("for_good", [False, True])
async def test_the_shorter_name_is_not_the_one_named_once_the_longer_was_not_found(missed, for_good):
    files = Disk("a.txt")
    run = desk(files, "Permanently delete old a.txt", says(names="calls"))
    assert not (await run.authorize.delete_item([missed], for_good))[0]
    done, text = await run.authorize.delete_item(["a.txt"], for_good)
    assert not done and not files.deleted and not run.asked and "do not have the name" in text


async def test_a_name_not_found_before_its_folder_was_open_is_still_the_one_named():
    files = Disk()
    run = desk(files, "Delete a.txt", says())
    assert not (await run.authorize.delete_item(["a.txt"], False))[0]
    files.items = Disk("a.txt").items
    assert (await run.authorize.delete_item(["a.txt"], False))[0] and not run.asked


async def test_with_two_items_of_the_name_the_user_is_asked_which_one():
    files = Disk("a.txt", "D:\\More\\a.txt")
    deleted, asked, text = await deletes(files, "Delete a.txt", says())
    assert not deleted and not asked and "C:\\Docs\\a.txt" in text and "D:\\More\\a.txt" in text
    # The agent alone picking one of them is not the user's choice.
    assert (await deletes(files, "Delete a.txt", says(), name="D:\\More\\a.txt"))[1] == ["ask.deletesToBin"]


@pytest.mark.parametrize("answer, asks", [("the one in More", []), ("the other one", ["ask.deletesToBin"]), ("in More, not in Docs", ["ask.deletesToBin"])])
async def test_the_one_whose_folder_the_user_then_names_is_deleted(answer, asks):
    files = Disk("a.txt", "D:\\More\\a.txt")
    result = await deletes(files, f"Delete a.txt\n{answer}", places("marked" if "More" in answer else "none"), name="D:\\More\\a.txt")
    assert result[:2] == ([("a.txt", False)], asks)


async def test_two_items_that_differ_in_their_ending_are_two():
    deleted, _, text = await deletes(Disk("a.txt", "a.pdf"), "Delete a", says(), name="a.txt")
    assert not deleted and "a.pdf" in text


@pytest.mark.parametrize("files, note", [(Disk("b.txt"), "no folder open in File Explorer has an item"), (Disk(folders=()), "no folder is open")])
async def test_an_item_that_is_not_there_is_not_deleted(files, note):
    assert note in (await deletes(files, "Delete a.txt", says()))[2]


# ---- safe mode ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, for_good, asks", [
    ("Delete a.txt", False, "ask.deletesToBin"), ("Permanently delete a.txt", True, "ask.deletesForGood")])
async def test_safe_mode_asks_once_with_the_name_on_disk(said, for_good, asks):
    run = desk(Disk("a.txt"), said, says(), safe=True)
    assert (await run.authorize.delete_item(["A"], for_good))[0]
    [question] = run.asked
    assert question.code == asks and "“a.txt”" in question and DOCS in question


async def test_a_no_deletes_nothing():
    deleted, _, text = await deletes(Disk("a.txt"), "Delete a.txt", says(), safe=True, yes=False)
    assert not deleted and text == delete_item.DECLINED


# ---- the user stays in control ------------------------------------------------------------------------------------

async def test_private_mode_deletes_only_where_file_explorer_is_shared():
    deleted, _, text = await deletes(Disk("a.txt"), "Delete a.txt", None, scope=OneApp("Notes"))
    assert not deleted and "Private mode" in text
    assert (await deletes(Disk("a.txt"), "Delete a.txt", None, scope=OneApp("File Explorer")))[0]


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_dry_run_and_guide_delete_nothing(mode):
    deleted, asked, text = await deletes(Disk("a.txt"), "Delete a.txt", None, mode=mode)
    assert not deleted and not asked and text == NOT_RUN[mode]


async def test_a_new_instruction_at_the_question_deletes_nothing():
    files = Disk("a.txt")
    run = desk(files, "Delete a.txt", None, safe=True)

    async def steered(*_):
        run.authorize._confirmations.withdraw()
        return False
    run.authorize._answer = steered
    assert await run.authorize.delete_item(["a.txt"], False) == (False, STEERED_NOTE) and not files.deleted


async def test_a_pause_while_the_folders_are_looked_into_deletes_nothing():
    files = Disk("a.txt")

    async def judge(question):
        run.authorize._arbiter.signal(pause())
        await asyncio.sleep(5)
    run = desk(files, "Delete a.txt", judge)
    done, text = await asyncio.wait_for(run.authorize.delete_item(["a.txt"], False), 3)
    assert not done and "interrupted" in text and not files.deleted
    await asyncio.sleep(0.1)
    assert files.closed == 1


def pause():
    from openskydive_bridge.arbiter import pause_button
    return pause_button("Paused")


# ---- what the model is told ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("result, says", [
    ({"done": disk.NOT_DONE, "why": disk.IN_USE, "at": "a.txt"}, "Not deleted: \"a.txt\" is open in an app"),
    ({"done": disk.NOT_DONE, "why": disk.DENIED, "at": "a.txt"}, "may need an administrator"),
    ({"done": disk.NOT_DONE, "why": disk.READ_ONLY, "at": "a.txt"}, "read-only"),
    ({"done": disk.NOT_DONE, "why": disk.CHANGED, "at": "a.txt"}, "after it was checked"),
    ({"done": disk.NOT_DONE, "why": disk.STOPPED, "at": "", "part": 3}, "Not finished: 3 items"),
    ({"done": disk.UNSURE}, "Not certain"),
])
async def test_only_a_checked_deletion_is_called_done(result, says):
    assert says in (await deletes(Disk("a.txt", result=result), "Delete a.txt", None))[2]


@pytest.mark.parametrize("do, says", [("find", "Not deleted"), ("delete", "Not certain")])
async def test_a_process_that_is_lost_is_told(do, says):
    files, ask = Disk("a.txt"), Disk.ask

    def lost(request, limit=None):
        if request["do"] == do:
            raise Lost
        return ask(files, request)
    files.ask = lost
    assert (await deletes(files, "Delete a.txt", None))[2].startswith(says)


# ---- the user's words ---------------------------------------------------------------------------------------------

def asked(files, said):
    words = [said]
    target = delete_item.target(files._find("find", "a.txt", said), "a.txt", words)
    return delete_item.questions(target, words)


def test_a_model_is_asked_for_one_word():
    [question] = asked(Disk("a.txt"), "Delete a.txt")
    assert '"Delete a.txt"' in question and "not what they want themselves" in question


def test_a_model_is_not_told_the_name_of_an_item_that_the_user_did_not_name():
    assert len(questions := asked(Disk("a.txt"), "Delete it")) == 2 and not any("a.txt" in question for question in questions)


async def test_a_password_in_the_users_words_is_not_sent():
    said = "Log in with password Zebra99x, then permanently delete a.txt"
    files = Disk("a.txt")
    assert (await deletes(files, said, says(heard=(heard := [])), for_good=True))[0] == [("a.txt", True)]
    assert len(heard) == 2 and "Zebra99x" not in "".join(heard)


async def test_a_name_that_may_have_the_password_in_it_is_not_sent():
    said = "Log in with password Zebra99x, then permanently delete Zebra99x.txt"
    heard = []
    assert (await deletes(Disk("Zebra99x.txt"), said, says(heard=heard), name="Zebra99x.txt", for_good=True))[1] == ["ask.deletesForGood"]
    assert not heard


@pytest.mark.parametrize("name, said", [("password list.txt", "Delete password list.txt"), ("密码本.txt", "把密码本.txt删掉"), ("密码本.txt", "删掉密码本")])
def test_a_file_name_that_tells_of_passwords_is_no_password(name, said):
    files = Disk(name)
    assert delete_item.to_send(delete_item.target(files._find("find", name, said), name, [said]), [said]) == [said]


@pytest.mark.parametrize("answer, verdict", [("Yes.", True), (" **no**", False), ("Delete", True), ("keep", False), ("", None), ("Yesterday", None), ("I think yes", None)])
def test_only_a_plain_answer_counts(answer, verdict):
    assert delete_item._yes(answer) is verdict


def test_a_path_is_told_without_the_users_name(monkeypatch):
    monkeypatch.setattr(delete_item.os.path, "expanduser", lambda _: "C:\\Users\\someone")
    path = "C:\\Users\\someone\\Desktop\\a.txt"
    assert delete_item.short(path) == "~\\Desktop\\a.txt" and delete_item.whole("~\\Desktop\\a.txt") == path


def test_a_name_cannot_be_shown_as_another():
    assert delete_item.shown("cod\u202etxt.exe") == "cod\ufffdtxt.exe"


# ---- the delete keys ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["Delete", "del", "Shift+Delete", "ctrl+d"])
async def test_file_explorers_delete_keys_lead_to_the_tool(key):
    run = desk(Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Delete a.txt", None)
    assert await run.authorize("Delete it", f'computer.app("Explorer").press_key("{key}")') == delete_item.USE_THE_TOOL
    assert run.asked == []


@pytest.mark.parametrize("selected, app, offered", [
    ((), "Explorer", True), (("a", "b"), "Explorer", True), (("a",), "Notes", True), (("a",), "Explorer", False)])
async def test_the_delete_key_stays_as_it_was_elsewhere(selected, app, offered):
    run = desk(Disk(selected=selected), "Delete the word", None)
    run.apps = replace(EXPLORER, others=EXPLORER.others | {"notes"})
    run.authorize.offers_delete = offered
    assert await run.authorize("Delete it", f'computer.app("{app}").press_key("Delete")') is None


async def test_a_click_that_selects_and_the_key_in_one_step_lead_to_the_tool():
    run = desk(Disk("a.txt"), "Delete a.txt", None)
    code = 'app = computer.app("Explorer")\napp.element(7).click()\napp.press_key("Delete")'
    assert await run.authorize("Delete it", code) == delete_item.USE_THE_TOOL


TWO = [DOCS + "\\a.txt", DOCS + "\\b.txt"]
KEY = 'computer.app("Explorer").press_key("Delete")'


def told_of_bin(run):
    """The questions that say what becomes of the items without a Recycle Bin."""
    return [str(one) for one in run.asked if "The Recycle Bin does not take this" in one or "cannot tell whether the Recycle Bin" in one]


def by_key(files, *, safe=True, apps=("explorer",)):
    """A desk where a model says of each step that it deletes nothing for good."""
    async def judge(question):
        return NOTHING if "The assistant's next step:" in question else "might"
    run = desk(files, "Delete both", judge, safe=safe)
    run.apps = replace(EXPLORER, others=EXPLORER.others | set(apps))
    run.authorize.looks_in_explorer = True
    run.authorize.saw('Window 0, App: "Explorer"\nTree: full\n\t7 item a.txt\n\t8 item b.txt\n')
    return run


@pytest.mark.parametrize("bin, lost, says", [(True, False, 0), (False, False, 1), (None, False, 1), (True, True, 1)],
                         ids=["a bin", "no bin", "not told", "no answer"])
@pytest.mark.parametrize("offered, selected", [(True, TWO), (False, TWO), (False, TWO[:1])])
async def test_safe_mode_says_where_the_recycle_bin_does_not_take_what_a_delete_key_deletes(bin, lost, says, offered, selected):
    """It asks about the key anyway: once, and with this in the same question."""
    files = Disk("a.txt", "b.txt", selected=selected, bin=bin)
    files.lost = lost
    run = by_key(files)
    run.authorize.offers_delete = offered
    assert await run.authorize("Delete them", KEY) is None
    assert len(run.asked) == 1 and len(told_of_bin(run)) == says and files.asked_of == [False]


@pytest.mark.parametrize("code", [
    KEY, 'computer.app("explorer.exe").press_key("Delete")', 'computer.press_key("delete")', 'computer.app("Explorer").press_key("")',
    'e = computer.app("Explorer")\ne.press_key("ctrl+a")\ne.press_key("Delete")',
    'e = computer.app("Explorer")\nfor k in ("ctrl+a", "delete"):\n    e.press_key(k)'])
@pytest.mark.parametrize("bin", [True, False, None])
async def test_normal_mode_neither_asks_about_a_delete_key_nor_looks_for_a_recycle_bin(code, bin, monkeypatch):
    for selected in (TWO, TWO[:1]):
        files = Disk("a.txt", "b.txt", selected=selected, bin=bin)
        run = by_key(files, safe=False, apps=("explorer", "explorer.exe"))
        run.authorize._driver_blocks = True  # noqa: SLF001
        run.authorize.saw('Window 0, App: "explorer.exe"\nTree: full\n\t7 item a.txt\n\t8 item b.txt\n')
        monkeypatch.setattr(run.authorize, "_name", lambda app: "explorer")
        await run.authorize("Delete them", code)
        assert run.asked == [] and files.asked_of == []


async def test_shift_delete_has_its_own_question():
    files = Disk("a.txt", "b.txt", selected=TWO, bin=None)
    run = by_key(files)
    await run.authorize("Delete them", 'computer.app("Explorer").press_key("shift+delete")')
    [question] = run.asked
    assert "without the Recycle Bin" in question and files.asked_of == []


async def test_a_pause_while_the_recycle_bin_is_looked_for_keeps_the_key_back(monkeypatch):
    run = by_key(Disk("a.txt", "b.txt", selected=TWO, bin=False))

    async def paused(*_):
        run.authorize._arbiter.signal(pause())
        run.authorize._arbiter.signal(resume_button())
        return "ask.keysNoBin"
    monkeypatch.setattr(run.authorize, "_past_the_bin", paused)
    assert await run.authorize("Delete them", KEY) is not None and run.asked == []


@pytest.mark.parametrize("code, moves", [
    ('app = computer.app("Explorer")\napp.press_key("ctrl+a")\napp.press_key("Delete")', True),
    ('app = computer.app("Explorer")\napp.element(7).click()\napp.press_key("ctrl+d")', True),
    ('computer.app("Explorer").element(7).press_key("del")', False)])
async def test_a_step_that_may_select_other_items_first_says_so(code, moves):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=False)
    run = by_key(files)
    assert await run.authorize("Delete them", code) is None
    assert files.asked_of == [moves] and len(run.asked) == len(told_of_bin(run)) == 1


@pytest.mark.parametrize("name", [*delete_item.EXPLORER_NAMES, "explorer.exe", "application:0f3a"])
async def test_file_explorer_is_known_by_each_of_its_names(name):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=False)
    run = by_key(files, apps=(name.casefold(),))
    run.authorize.saw(f'Window 0, App: "{name}"\nTree: full\n\t7 item a.txt\n\t8 item b.txt\n')
    assert await run.authorize("Delete them", f'computer.app("{name}").press_key("Delete")') is None
    assert len(told_of_bin(run)) == 1


@pytest.mark.parametrize("keys", [
    'for k in ("ctrl+a", "delete"):\n    e.press_key(k)', 'k = "delete"\ne.press_key(k)', 'e.press_key("del" + "ete")',
    'p = e.press_key\np("delete")', 'e.press_key(*["delete"])'])
@pytest.mark.parametrize("bin, says", [(False, 1), (None, 1), (True, 0)])
async def test_a_key_that_is_not_written_out_may_be_the_delete_key(keys, bin, says):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=bin)
    run = by_key(files)
    run.authorize._driver_blocks = True  # noqa: SLF001 - the driver checks keys, so the step is not sent back for them
    assert await run.authorize("Go on", f'e = computer.app("Explorer")\n{keys}') is None
    assert len(run.asked) == 1 and len(told_of_bin(run)) == says and files.asked_of == [True]


@pytest.mark.parametrize("bin, lost, says", [
    (False, False, "The Recycle Bin does not take this, so it is deleted for good and cannot be restored."),
    (None, False, "may be deleted for good"), (None, True, "may be deleted for good")])
async def test_the_question_says_that_it_is_for_good(bin, lost, says):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=bin)
    files.lost = lost
    run = by_key(files)
    await run.authorize("Delete both", KEY)
    [question] = [str(one) for one in run.asked]
    assert says in question and question.startswith('Press Delete in "Explorer"')


@pytest.mark.parametrize("bin", [False, None])
async def test_a_command_in_the_same_step_is_shown_too(bin):
    run = by_key(Disk("a.txt", "b.txt", selected=TWO, bin=bin))
    await run.authorize("Go on", 'e = computer.app("Explorer")\ne.press_key("delete")\ne.type_text("powershell -c calc\\n", window=0)')
    [question] = [str(one) for one in run.asked]
    assert "powershell -c calc" in question and "deleted for good" in question


PRESS = "def press(k):\n    c.press_key(k)"


@pytest.mark.parametrize("app, asks", [("Calculator", 0), ("Explorer", 1)])
@pytest.mark.parametrize("kept, code", [
    (PRESS, 'c = computer.app("APP")\npress("1")'),
    ("def press(c, k):\n    c.press_key(k)", 'press(computer.app("APP"), "1")'),
    ('def press(k):\n    computer.app("APP").press_key(k)', 'press("1")'),
    ('def press(k):\n    computer.app("APP").press_key(k)', 'for k in "12":\n    press(k)')])
async def test_keys_that_a_kept_function_presses_are_looked_at_only_where_file_explorer_gets_them(kept, code, app, asks):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=None)  # as with a window of This PC open
    run = by_key(files, apps=("explorer", "calculator"))
    kept, code = kept.replace("APP", app), code.replace("APP", app)
    run.authorize.code_ran(kept, True)
    run.authorize._kept.allow(StoredStep(kept, None, None))  # noqa: SLF001
    await run.authorize("Press 1", code)
    assert len(told_of_bin(run)) == asks and bool(files.asked_of) is bool(asks)


@pytest.mark.parametrize("front, looks", [("Calculator", False), ("explorer", True), (None, True)])
async def test_a_delete_key_to_the_app_in_front_is_looked_at_only_where_that_is_file_explorer(front, looks, monkeypatch):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=None)
    run = by_key(files)
    monkeypatch.setattr(run.authorize, "_name", lambda app: front)
    await run.authorize("Go on", 'computer.press_key("delete")')
    assert bool(files.asked_of) is looks


@pytest.mark.parametrize("key, looks", [('"delete"', True), ("k", False)])
async def test_a_step_whose_app_is_not_known_is_looked_at_only_for_a_written_delete_key(key, looks):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=None)
    run = by_key(files)
    await run.authorize("Go on", f"k = pick()\nmystery.press_key({key})")
    assert bool(files.asked_of) is looks


async def test_a_delete_key_kept_from_an_earlier_step_is_looked_at_too():
    files = Disk("a.txt", "b.txt", selected=TWO, bin=False)
    run = by_key(files)
    kept = f"def go():\n    {KEY}"
    run.authorize.code_ran(kept, True)
    run.authorize._kept.allow(StoredStep(kept, None, None))  # noqa: SLF001
    await run.authorize("Delete them", "go()")
    assert files.asked_of and len(run.asked) == len(told_of_bin(run)) == 1


async def test_a_step_with_no_title_is_asked_about_in_whole_words():
    run = by_key(Disk("a.txt", "b.txt", selected=TWO, bin=False))
    await run.authorize("", KEY)
    assert str(run.asked[0]).startswith("Press Delete in") and "The Recycle Bin does not take this" in run.asked[0]


async def test_it_is_looked_at_also_where_this_step_names_another_app():
    files = Disk("a.txt", "b.txt", selected=TWO, bin=False)
    run = by_key(files, apps=("explorer", "notes"))
    kept = f"def go():\n    {KEY}"
    run.authorize.code_ran(kept, True)
    run.authorize._kept.allow(StoredStep(kept, None, None))  # noqa: SLF001
    await run.authorize("Go on", 'print(computer.app("Notes").read())\ngo()')
    assert files.asked_of and len(run.asked) == len(told_of_bin(run)) == 1


@pytest.mark.parametrize("code", ['computer.app("Notes").press_key("Delete")', 'computer.app("Explorer").press_key("F5")'])
async def test_another_key_or_app_has_no_folder_looked_into(code):
    files = Disk("a.txt", "b.txt", selected=TWO, bin=False)
    run = by_key(files, apps=("explorer", "notes"))
    run.authorize.saw('Window 1, App: "Notes"\nTree: full\n\t3 text Hello\n')
    await run.authorize("Go on", code)
    assert files.asked_of == [] and told_of_bin(run) == []


# ---- the folder that the user said -------------------------------------------------------------------------------

def places(place, longer="whole", asks="delete"):
    """A model with these answers to where they say the item is."""
    async def judge(question):
        return asks if (answer := place_answer(question, place, longer)) is None else answer
    return judge


async def where(path, said, judge, **options):
    options.setdefault("name", ntpath.basename(path))
    return await deletes(Disk(path, folders=(ntpath.dirname(path),)), said, judge, **options)


def named(files, *within):
    """What Windows calls the folder that the item is in, and then each further up."""
    find = files._find
    files._find = lambda **request: {**find(**request), "within": list(within)}
    return files


TESTS, REPORT = "D:\\Work\\测试文件夹\\旧资料", "D:\\旧\\工作\\报告.docx"
TEAM, SHARED = "C:\\Old\\Team\\plan.txt", "\\\\nas\\share\\旧\\工作\\a.txt"
WORK = "D:\\Work\\a.txt"


@pytest.mark.parametrize("for_good", [False, True])
@pytest.mark.parametrize("path, said, answers", [
    (TESTS, "把测试文件夹备份里的旧资料删掉", ("marked", "part")),
    (TESTS, "把测试文件夹备份里的旧资料删掉", ("other", "whole")),
    (TESTS, "把发票里的旧资料删掉", ("other",)),
    (TESTS, "把测试里的旧资料删掉", ("other",)),
    (TESTS, "删掉桌面上的旧资料", ("Desktop",)),
    ("C:\\Docs\\a.txt", "Delete a.txt in Docs Backup", ("marked", "part")),
    ("C:\\Docs\\a.txt", "Delete a.txt in my downloads", ("Downloads",)),
])
async def test_an_item_of_another_folder_than_the_one_said_is_not_deleted(path, said, answers, for_good):
    deleted, asked, text = await where(path, said, places(*answers), for_good=for_good)
    assert not deleted and not asked
    assert "another folder" in text and "Open the folder they said" in text
    assert ntpath.dirname(path) not in text.replace("\\\\", "\\")  # nor is the agent's model told where it is


@pytest.mark.parametrize("path, said, place", [
    (TESTS, "把旧资料删掉", "none"),
    (TESTS, "把测试文件夹里的旧资料删掉", "marked"),
    (TESTS, "删掉Work里的旧资料", "marked"),
    (TESTS, "把D盘里的旧资料删掉", "marked"),
    (TESTS, "把D盘测试文件夹里的旧资料删掉", "marked"),
    (TESTS, "删掉 D:\\Work\\测试文件夹 里的旧资料", "marked"),
    ("\\\\nas\\team\\a.txt", "Delete a.txt on the nas", "marked"),
    ("C:\\Docs\\a.txt", "Delete a.txt in the docs folder on drive C", "marked"),
])
async def test_the_folder_said_or_one_that_it_is_in_leaves_no_question(path, said, place):
    assert (await where(path, said, places(place)))[:2] == ([(ntpath.basename(path), False)], [])


@pytest.mark.parametrize("answer", ["", "no idea", "测试文件夹", "Desktop", "yes"])
async def test_a_place_that_is_not_told_for_certain_is_asked_about_once(answer):
    run = desk(Disk(TESTS), "把测试文件夹里的旧资料删掉", places(answer))
    assert (await run.authorize.delete_item(["旧资料"], False))[0]
    [question] = run.asked
    assert question.code == "ask.deletesToBin" and "测试文件夹" in question


@pytest.mark.parametrize("own, shown", [("Downloads", "下载"), ("Desktop", "桌面"), ("Documents", "文档"), ("Music", "音乐"), ("Pictures", "图片"), ("Videos", "视频")])
async def test_a_folder_of_windows_own_is_known_in_every_language(own, shown):
    path = f"C:\\Users\\li\\{own}\\a.txt"
    for said in (f"把{shown}里的 a.txt 删掉", f"Delete a.txt in my {own.lower()}"):
        for within in ([own, shown], [own]):  # Windows in Chinese, and in English
            judge = places("marked" if any(name.casefold() in said for name in map(str.casefold, (*within, own))) else own)
            assert (await deletes(named(Disk(path), within), said, judge))[:2] == ([("a.txt", False)], []), (said, within)
            assert not (await where(WORK, said, places(own)))[0]


# ---- the drive ---------------------------------------------------------------------------------------------------

DRIVES = ["把{}盘里的 a.txt 删掉", "把{} 盘Work里的 a.txt 删掉", "把{}磁盘里的 a.txt 删掉", "把硬盘{}里的 a.txt 删掉", "把{}:里的 a.txt 删掉", "把{}：里的 a.txt 删掉",
          "把{}:\\ 里的 a.txt 删掉", "把{}:\\里的 a.txt 删掉", "把{}:/ 里的 a.txt 删掉", "从{}:删掉 a.txt", "删掉{}:a.txt",
          "Delete a.txt on drive {}", "Delete a.txt on the {} drive", "Delete a.txt in Work on disk {}", "Delete a.txt from {}:", "Delete a.txt on {}:\\", "Delete a.txt on {}: please"]


@pytest.mark.parametrize("for_good", [False, True])
@pytest.mark.parametrize("letter", ["E", "e", "Ｅ"])
@pytest.mark.parametrize("said", DRIVES)
@pytest.mark.parametrize("answers", [("marked",), ("other",), ("",), ("Desktop",)])
async def test_an_item_of_another_drive_than_the_one_said_is_not_deleted_whatever_the_model_says(said, letter, answers, for_good):
    deleted, asked, text = await where(WORK, said.format(letter), places(*answers), for_good=for_good)
    assert not deleted and not asked and "another folder" in text


@pytest.mark.parametrize("letter", ["D", "d", "Ｄ"])
@pytest.mark.parametrize("path", [WORK, "D:\\a.txt"])
@pytest.mark.parametrize("said", DRIVES)
async def test_the_drive_that_it_is_on_leaves_no_question(said, path, letter):
    if ntpath.dirname(path) == "D:\\" and "Work" in said:
        return
    assert (await where(path, said.format(letter), places("marked")))[:2] == ([("a.txt", False)], [])


@pytest.mark.parametrize("said", DRIVES)
@pytest.mark.parametrize("judge", [None, places("none")])
async def test_another_drive_without_a_place_told_by_the_model_is_asked_about(said, judge):
    # "Copy a.txt to drive E, then delete it" says that drive too.
    assert (await where(WORK, said.format("E"), judge))[1] == ["ask.deletesToBin"]


@pytest.mark.parametrize("path, said, place", [
    ("D:\\A项目\\a.txt", "把A项目文件夹里的 a.txt 删掉", "marked"),
    ("D:\\C语言\\a.txt", "把C语言文件夹里的 a.txt 删掉", "marked"),
    ("D:\\Project X\\a.txt", "Delete a.txt in the Project X folder", "marked"),
    ("D:\\E盘备份\\a.txt", "把E盘备份里的 a.txt 删掉", "marked"),
    ("D:\\E drive\\a.txt", "Delete a.txt in the E drive folder", "marked"),
    (WORK, "方案B：删掉 a.txt", "none"),
    (WORK, "Plan B: delete a.txt", "none"),
    (WORK, "See https://example.com/b, then delete a.txt", "none"),
    (WORK, "Delete a.txt, the drive I use is full", "none"),
    (WORK, "磁盘满了，删掉 a.txt", "none"),
    (WORK, "打开E盘\n不对，删掉D盘里的 a.txt", "marked"),
])
async def test_a_letter_that_is_no_drive_leaves_no_question(path, said, place):
    assert (await where(path, said, places(place)))[:2] == ([("a.txt", False)], [])


@pytest.mark.parametrize("path, said", [
    (WORK, "把D盘的 a.txt 删掉，E盘的留着"), (WORK, "Delete a.txt on drive E, not on drive D"), (SHARED, "把Z盘里的 a.txt 删掉")])
async def test_two_drives_and_one_of_the_network_are_asked_about(path, said):
    assert (await where(path, said, places("marked")))[1] == ["ask.deletesToBin"]


@pytest.mark.parametrize("said", ["把U盘里的 a.txt 删掉", "把数据盘里的 a.txt 删掉", "Delete a.txt on the Backup drive", "Delete a.txt on my USB stick"])
async def test_a_drive_said_by_a_name_that_windows_does_not_show_is_asked_about(said):
    assert (await where("F:\\Files\\a.txt", said, places("other")))[:2] == ([("a.txt", False)], ["ask.deletesToBin"])


@pytest.mark.parametrize("label", ["数据", "软件", "库", "Data", "D盘"])
@pytest.mark.parametrize("said, deleted", [("D盘", True), ("E盘", False), ("{}盘", True)])
async def test_the_name_of_a_drive_does_not_change_which_drive_it_is(label, said, deleted):
    result = await deletes(named(Disk(WORK), ["Work"], [label]), f"把{said.format(label)}里的 a.txt 删掉", places("marked"))
    assert result[:2] == ([("a.txt", False)] if deleted else [], [])


# ---- a path ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path, said", [
    # It has to be the item's own, or that of its folder.
    (REPORT, "把 D:\\工作\\报告.docx 删掉"),
    (REPORT, "删掉 D:/工作/旧/报告.docx"),
    (REPORT, "删掉 D:\\旧\\报告.docx"),
    (REPORT, "把 D:\\工作 里的报告.docx 删掉"),
    (REPORT, "删掉 D:\\旧\\工作\\报告.docx，留着 D:\\工作\\报告.docx"),
    (REPORT, "删掉 D:\\旧\\工作\\发票\\报告.docx"),
    (REPORT, "删掉 E:\\旧\\工作\\报告.docx"),
    (REPORT, "删掉D:工作\\报告.docx"),
    (REPORT, "deleteD:\\工作\\报告.docx"),
    (TESTS, "删掉 D:\\Work\\测试文件夹\\旧资料备份\\旧资料"),
    (TEAM, 'Please delete "C:\\Team\\plan.txt" for me'),
    # Marks that may be in a name.
    ("D:\\工作\\旧\\报告，终稿.docx", "把 D:\\工作\\报告，终稿.docx 删掉"),
    ("D:\\工作\\旧\\报告。终稿！.docx", "把 D:\\工作\\报告。终稿！.docx 删掉"),
    ("D:\\旧\\资料，合同\\a.txt", "删掉 D:\\资料，合同\\a.txt"),
    # A folder on the network.
    (SHARED, "删掉 \\\\nas\\share\\工作\\a.txt"),
    (SHARED, "删掉 //nas/share/工作/a.txt"),
    # Only the end of one.
    ("C:\\Desktop\\旧\\工作\\a.txt", "删掉Desktop\\工作\\a.txt"),
    ("C:\\Desktop\\旧\\工作\\a.txt", "删掉 Desktop/工作/a.txt"),
    ("C:\\Desktop\\工作\\a.txt", "删掉 Desktop/作业/a.txt"),
    (REPORT, "删掉工作\\旧里的报告.docx"),
    (REPORT, "删掉发票\\报告.docx"),
    (TESTS, "删掉旧资料\\a.txt"),
])
@pytest.mark.parametrize("judge", [places("marked"), places("none"), None])
async def test_another_path_is_asked_about_once_whatever_the_model_says(path, said, judge):
    assert (await where(path, said, judge))[:2] == ([(ntpath.basename(path), False)], ["ask.deletesToBin"])


@pytest.mark.parametrize("path, said, place", [
    (REPORT, "删掉 D:\\旧\\工作\\报告.docx", "marked"),
    (REPORT, "删掉Ｄ：/旧/工作/报告.docx。", "marked"),
    (REPORT, "把“D:\\旧\\工作\\报告.docx”删掉", "marked"),
    (REPORT, "把 D:\\旧\\工作 里的报告.docx 删掉", "marked"),
    (REPORT, "打开 D:\\旧\\工作\n把报告.docx删掉", "none"),
    (REPORT, "删掉旧文件夹里工作文件夹的报告.docx", "marked"),
    (REPORT, "删掉旧\\工作里的报告.docx", "marked"),
    (REPORT, "删掉工作/报告.docx", "marked"),
    (REPORT, "删掉报告.docx/发票.docx", "none"),
    (TESTS, "删掉 D:\\Work\\测试文件夹\\旧资料 吧", "marked"),
    (TESTS, "删掉测试文件夹\\旧资料", "marked"),
    (TEAM, "delete C:\\Old\\Team\\plan.txt please", "marked"),
    (SHARED, "删掉 \\\\nas\\share\\旧\\工作\\a.txt", "marked"),
    ("D:\\资料，合同\\报告，终稿！.docx", "把 D:\\资料，合同\\报告，终稿！.docx 删掉", "marked"),
])
async def test_the_path_that_it_has_leaves_no_question(path, said, place):
    assert (await where(path, said, places(place)))[:2] == ([(ntpath.basename(path), False)], [])


@pytest.mark.parametrize("path, said", [
    (REPORT, "把 D:\\旧\\工作备份 里的报告.docx 删掉"), (TEAM, "delete plan.txt in C:\\Old\\Team Backup"), ("D:\\资料\\a.txt", "删掉 D:\\资料，合同 里的 a.txt")])
async def test_a_longer_folder_than_its_own_is_another(path, said):  # where the name ends, the model tells
    assert not (await where(path, said, places("marked", "part")))[0]
    assert (await where(path, said, None))[1] == ["ask.deletesToBin"]


async def test_the_items_own_path_beside_another_place_is_asked_about():
    said = "打开 D:\\旧\\工作\\报告.docx\n删掉发票里的报告.docx"
    assert (await where(REPORT, said, places("other")))[1] == ["ask.deletesToBin"]


async def test_of_random_paths_only_the_items_own_leaves_no_question():
    chosen = random.Random(1)
    names = ["旧", "工作", "工作备份", "资料，合同", "项目A", "Team", "Old Team", "B", "v1.2", "完成！"]
    for _ in range(3000):
        root = chosen.choice(["D:", "\\\\nas\\share"])
        real, said = ("\\".join([root, *chosen.choices(names, k=chosen.randint(1, 3))]) for _ in range(2))
        said = real if chosen.random() < 0.3 else said
        item = chosen.choice(["a.txt", "报告，终稿.docx"])
        target = delete_item.Target({"name": item, "dir": False, "folder": real}, True, True, ())
        whole = chosen.random() < 0.5
        shown = said.replace("\\", chosen.choice(["\\", "/"]))
        words = chosen.choice(["把 {} 删掉", "delete {} please", "删掉{}"]).format(shown + "\\" + item) if whole else f"把 {shown} 里的 {item} 删掉"
        longer = "part" if said != real and said.startswith(real) else "whole"
        for answers in (["marked", longer], ["none", "whole"], ["other", "part"], ["", ""], None):
            there, _ = delete_item.said_folder(target, answers, [words])
            assert there is not True or said == real, (real, words, answers)
        assert said != real or delete_item.said_folder(target, ["marked", "whole"], [words]) == (True, []), (real, words)


@pytest.mark.parametrize("path, name, said", [
    (TESTS, "测试文件夹\\旧资料", "把测试文件夹里的旧资料删掉"), (TESTS, "Work/测试文件夹/旧资料", "把测试文件夹里的旧资料删掉")])
async def test_the_agent_may_give_the_name_with_its_folder(path, name, said, monkeypatch):
    monkeypatch.setattr(disk, "_within", lambda folder: [])
    files = Disk(path)
    files._find = lambda do, name, words, missed=(): Disk._find(files, do, path if disk._ends_with(
        ntpath.dirname(path), re.split(r"[\\/]", name)[:-1]) else "D:\\none", words, missed)
    assert (await deletes(files, said, places("marked"), name=name))[:2] == ([("旧资料", False)], [])
    assert not (await deletes(Disk(path), said, places("marked"), name="发票\\旧资料"))[0]


async def test_an_item_selected_in_another_folder_than_the_one_said_is_not_deleted():
    async def judge(question):
        return place_answer(question, "other") or ("points" if "refer to" in question else "yes")
    deleted, asked, text = await deletes(Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Delete it, in Invoices", judge)
    assert not deleted and not asked and "another folder" in text


async def slow(question):
    raise TimeoutError


@pytest.mark.parametrize("judge", [None, slow])
@pytest.mark.parametrize("path, said, asks", [
    (REPORT, "把 D:\\工作\\报告.docx 删掉", ["ask.deletesToBin"]),
    (REPORT, "delete E:\\旧\\工作\\报告.docx please", ["ask.deletesToBin"]),
    (REPORT, "把E盘工作里的报告.docx删掉", ["ask.deletesToBin"]),
    (REPORT, "把 D:\\旧\\工作\\报告.docx 删掉", []),
    (REPORT, "把D盘工作里的报告.docx删掉", []),
    (REPORT, "把发票里的报告.docx删掉", []),  # only a model could tell: it can be restored
])
async def test_without_a_models_answer_only_another_drive_or_path_is_asked_about(path, said, asks, judge):
    assert (await where(path, said, judge))[:2] == ([("报告.docx", False)], asks)


@pytest.mark.parametrize("judge", [None, slow])
async def test_without_a_models_answer_deleting_for_good_is_still_asked_about(judge):
    assert (await where(REPORT, "彻底删除发票里的报告.docx", judge, for_good=True))[1] == ["ask.deletesForGood"]


INSIDE = "D:\\项目A\\备份\\报告.docx"


@pytest.mark.parametrize("for_good", [False, True])
async def test_an_item_of_the_name_right_in_the_folder_said_is_another_that_fits(for_good):
    files = Disk(INSIDE, above=("D:\\项目A\\报告.docx",))
    deleted, asked, text = await deletes(files, "把项目A里的报告.docx删掉", places("marked"), name="报告.docx", for_good=for_good)
    assert not deleted and not asked and text.startswith("Not deleted: more than one item fits") and "备份" in text
    assert files.looked == ["D:\\项目A"]


@pytest.mark.parametrize("said, place, above, looked, asks", [
    ("把项目A里的报告.docx删掉", "marked", ("D:\\项目A\\计划.docx",), ["D:\\项目A"], []),
    ("把项目A里的报告.docx删掉", "marked", None, ["D:\\项目A"], ["ask.deletesToBin"]),  # it did not answer
    ("把D盘里的报告.docx删掉", "marked", ("D:\\项目A\\报告.docx",), ["D:\\"], []),  # only in the folder said
    ("把项目A的备份里的报告.docx删掉", "marked", ("D:\\项目A\\报告.docx",), [], []),
    ("把 D:\\项目A\\备份\\报告.docx 删掉", "marked", ("D:\\报告.docx",), [], []),
    ("把报告.docx删掉", "none", ("D:\\项目A\\报告.docx",), [], []),
])
async def test_only_the_folder_said_is_looked_into(said, place, above, looked, asks):
    files = Disk(INSIDE, above=above)
    assert (await deletes(files, said, places(place), name="报告.docx"))[:2] == ([("报告.docx", False)], asks)
    assert files.looked == looked


INNER, BACKUP = "D:\\资料\\测试文件夹\\a.txt", "D:\\备份\\项目A\\报告.docx"
SEEDS = "D:\\Seeds\\Garden\\a.txt"


@pytest.mark.parametrize("path, said", [
    (INNER, "把资料里的 a.txt 删掉，测试文件夹里的留着"),
    (INNER, "打开测试文件夹\n把资料里的 a.txt 删掉"),
    (INNER, "把测试文件夹里的 a.txt 复制到资料，再删掉资料里的 a.txt"),
    (INNER, "把D盘根目录的 a.txt 删掉，测试文件夹里的留着"),
    (INNER, "把 a.txt 从测试文件夹复制到资料然后删掉那边的"),
    (INNER, "测试文件夹里的留着，把资料里的 a.txt 删掉"), (INNER, "先打开测试文件夹，再把资料里的 a.txt 删掉"),
    (INNER, "把资料里的 a.txt 删掉\n测试文件夹里的别动"), (INNER, "测试文件夹留着 资料里测试文件夹外面的 a.txt 删掉"),
    (BACKUP, "把项目A里备份文件夹的报告.docx删掉"),
    ("D:\\Work\\Invoices\\a.txt", "Delete a.txt in Work, not the one in Invoices"),
    ("D:\\Work\\Invoices\\a.txt", "Keep the one in Invoices. Delete a.txt in Work"),
    ("D:\\Work\\Invoices\\a.txt", "Copy a.txt from Invoices to Work and delete it from Work"),
    ("D:\\Backup\\Project\\a.txt", "Delete a.txt in Project's Backup"),
])
async def test_of_two_folders_said_the_inner_one_is_not_taken_for_granted(path, said):
    """The model answers rightly that it is in a marked one: it does not say in which."""
    deleted, asked, _ = await where(path, said, places("marked"), yes=False)
    assert not deleted and asked == ["ask.deletesToBin"]


@pytest.mark.parametrize("path, said", [
    (INNER, "删掉资料里测试文件夹的 a.txt"), (INNER, "把D盘资料里的测试文件夹里的 a.txt 删掉"), (INNER, "删掉“资料”里“测试文件夹”中的 a.txt"),
    (INNER, "删掉资料\\测试文件夹\\a.txt"), (INNER, "删掉资料/测试文件夹 里的 a.txt"), (INNER, "删掉资料 > 测试文件夹 里的 a.txt"),
    ("D:\\学校\\论文\\初稿.docx", "D盘学校文件夹里的论文 把初稿.docx删掉"),
    (SEEDS, "Delete a.txt, it's in Garden under Seeds"), ("D:\\Garden\\Seeds\\a.txt", "Delete a.txt, it's in Garden under Seeds"), (SEEDS, "Delete a.txt in the Garden folder on drive D"),
    ("D:\\旧\\工作\\旧\\a.txt", "删掉旧/工作/旧 里的 a.txt"), (SEEDS, "Delete a.txt on drive D in Garden"), (SEEDS, "Delete a.txt in my Seeds folder's Garden"), (SEEDS, "Delete Seeds/Garden/a.txt"),
])
async def test_folders_said_as_one_inside_the_other_leave_no_question(path, said):
    deleted, asked, _ = await where(path, said, places("marked"))
    assert deleted == [(ntpath.basename(path), False)] and not asked


APART = "把资料里的旧资料删掉，测试文件夹里的留着"


@pytest.mark.parametrize("said", [APART, "测试文件夹里的留着，把资料里的旧资料删掉", "打开测试文件夹\n把资料里的旧资料删掉", "Delete 旧资料 in 资料, not the one in 测试文件夹"])
@pytest.mark.parametrize("answers", [("marked", "whole"), ("none",), ("", ""), ("Desktop",), None])
async def test_two_folders_said_apart_are_asked_about_whatever_the_model_says(said, answers):
    deleted, asked, _ = await where("D:\\资料\\测试文件夹\\旧资料", said, answers and places(*answers), yes=False)
    assert not deleted and asked == ["ask.deletesToBin"]


@pytest.mark.parametrize("answers", [("marked", "part"), ("other", "whole"), ("other", "part")])
async def test_two_folders_said_apart_with_another_place_told_leave_the_item(answers):
    deleted, _, text = await where("D:\\资料\\测试文件夹\\旧资料", APART, places(*answers))
    assert not deleted and "another folder" in text


@pytest.mark.parametrize("answers", [("marked",), ("none",), None])
@pytest.mark.parametrize("said, above, deletes_it", [
    ("把旧资料从资料复制到测试文件夹再删掉原来的", ("D:\\资料\\旧资料",), False), ("把旧资料从资料复制到测试文件夹再删掉原来的", (), True),
    ("打开测试文件夹，再把资料里测试文件夹的旧资料删掉", ("D:\\资料\\旧资料",), True), ("打开测试文件夹\n把旧资料删掉", ("D:\\资料\\旧资料",), True),
    ("把资料里测试文件夹的旧资料删掉\n资料里的测试文件夹", ("D:\\资料\\旧资料",), True)])
async def test_the_outer_folder_is_looked_into_whatever_the_model_says(said, above, deletes_it, answers):
    path = "D:\\资料\\测试文件夹\\旧资料"
    files = Disk(path, folders=(ntpath.dirname(path),), above=above)
    deleted, asked, _ = await deletes(files, said, answers and places(*answers), name="旧资料")
    assert bool(deleted) is deletes_it and not asked


@pytest.mark.parametrize("said", ["删掉资料里测试文件夹外面的 a.txt", "删掉资料里的测试文件夹旁边那个 a.txt", "把 a.txt 从资料复制到测试文件夹再删掉原来的 a.txt"])
async def test_words_that_do_not_only_name_the_folders_lead_to_a_look_into_the_outer_one(said):
    files = Disk(INNER, folders=(ntpath.dirname(INNER),), above=["D:\\资料\\a.txt"])
    deleted, asked, text = await deletes(files, said, places("marked"))
    assert not deleted and not asked and "more than one item fits" in text and files.looked == ["D:\\资料"]


@pytest.mark.parametrize("said, asks", [
    ("从资料复制到测试文件夹 然后删掉它", ["ask.deletesToBin"]), ("打开测试文件夹\n删掉资料里选中的", ["ask.deletesToBin"]),
    ("删掉它，它在资料里的测试文件夹里", [])])
async def test_without_a_name_two_folders_said_apart_are_asked_about(said, asks):
    """The outer one cannot be looked into for an item that the words do not name."""
    files, answers = Disk(INNER, folders=(ntpath.dirname(INNER),), selected=(INNER,)), says()

    async def judge(question):
        return place_answer(question, "marked") or await answers(question)
    assert (await deletes(files, said, judge))[1] == asks


@pytest.mark.parametrize("said, place, asks", [
    ("Delete a.txt, keep the one in More", "none", ["ask.deletesToBin"]), ("打开 More\n把 a.txt 删掉", "none", ["ask.deletesToBin"]),
    ("Keep D:\\More\\a.txt and delete the other a.txt", "none", ["ask.deletesToBin"]),
    ("Delete a.txt in More", "marked", []), ("Delete a.txt\nthe one in More", "marked", [])])
async def test_of_two_items_open_a_folder_that_is_only_mentioned_does_not_choose_one(said, place, asks):
    files = Disk("a.txt", "D:\\More\\a.txt")
    result = await deletes(files, said, places(place), name="D:\\More\\a.txt")
    assert result[1] == asks


ON_D, ON_E = "D:\\Work\\测试文件夹\\旧资料", "E:\\备份\\测试文件夹\\旧资料"
IN_WORK, IN_MORE = "D:\\Work\\a.txt", "D:\\More\\a.txt"


@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize("one, other, said", [
    (ON_D, ON_E, "把D盘测试文件夹里的旧资料删掉"), (ON_E, ON_D, "把E盘测试文件夹里的旧资料删掉"), (ON_E, ON_D, "把备份里的旧资料删掉"),
    (ON_D, ON_E, "删掉D盘里的旧资料"), (ON_D, ON_E, f"删掉 {ON_D}"), (ON_D, ON_E, "删掉 D:\\Work\\测试文件夹 里的旧资料"),
    (IN_MORE, IN_WORK, "Delete a.txt in More"), (IN_MORE, IN_WORK, "Delete a.txt in the More folder on drive D"),
    ("D:\\More\\a.txt", "D:\\More\\Old\\a.txt", "Delete D:\\More\\a.txt"),
    ("D:\\测试文件夹备份\\a.txt", "D:\\测试文件夹\\a.txt", "把测试文件夹备份里的 a.txt 删掉"),
])
async def test_of_two_items_open_the_only_one_in_the_folder_said_is_deleted_without_a_question(one, other, said, full):
    files, heard = Disk(one, other, folders=(ntpath.dirname(one), ntpath.dirname(other))), []

    async def judge(question):
        heard.append(question)
        return await places("marked")(question)
    deleted, asked, _ = await deletes(files, said, judge, name=one if full else ntpath.basename(one))
    assert deleted == [(ntpath.basename(one), False)] and not asked
    assert len(heard) == 3  # as for one item: the other one is not asked about


@pytest.mark.parametrize("said, answers", [
    ("把测试文件夹里的旧资料删掉", ("marked",)), ("把旧资料删掉", ("none",)), ("把D盘和E盘测试文件夹里的旧资料删掉", ("marked",)),
    ("把旧资料从D盘测试文件夹复制到备份，再删掉它", ("marked",)), ("把旧资料删掉，D盘测试文件夹里的留着", ("marked",)),
    ("把D盘测试文件夹里的旧资料删掉", ("none",)), ("把D盘测试文件夹里的旧资料删掉", ("",)), ("把D盘测试文件夹里的旧资料删掉", ("other",)),
    ("把D盘测试文件夹里的旧资料删掉", ("marked", "part")), ("把F盘测试文件夹里的旧资料删掉", ("marked",)),
    ("打开D盘\n把测试文件夹里的旧资料删掉", ("marked",)), ("把D盘测试文件夹里的旧资料删掉", None)])
async def test_of_two_items_open_one_not_told_for_certain_is_not_deleted(said, answers):
    files = Disk(ON_D, ON_E, folders=(ntpath.dirname(ON_D), ntpath.dirname(ON_E)))
    deleted, asked, text = await deletes(files, said, answers and places(*answers), name="旧资料")
    assert not deleted and not asked and ON_D in text and ON_E in text


async def test_of_two_items_open_one_that_a_third_folder_may_mean_is_not_deleted():
    """The outer folder is said too, is not open, and has one of the name."""
    files = Disk(ON_D, ON_E, folders=(ntpath.dirname(ON_D), ntpath.dirname(ON_E)), above=["D:\\Work\\旧资料"])
    deleted, asked, text = await deletes(files, "把Work里测试文件夹外面的旧资料删掉", places("marked"), name="旧资料")
    assert not deleted and not asked and "D:\\Work\\旧资料" in text


def test_a_name_that_windows_shows_for_the_other_folder_keeps_them_apart_no_more():
    each = [["D:\\桌面\\a.txt", False, []], ["C:\\Users\\li\\Desktop\\a.txt", False, [["Desktop", "桌面"]]]]
    assert delete_item.only_one({"each": each}, ["把桌面里的 a.txt 删掉"]) is None
    assert delete_item.only_one({"each": each}, ["把D盘桌面里的 a.txt 删掉"]) == "D:\\桌面\\a.txt"


@pytest.mark.parametrize("safe, for_good, code", [(True, False, "ask.deletesToBin"), (False, True, "ask.deletesForGood")])
async def test_of_two_items_open_the_one_said_is_asked_about_only_as_any_other(safe, for_good, code):
    files = Disk(ON_D, ON_E, folders=(ntpath.dirname(ON_D), ntpath.dirname(ON_E)))
    result = await deletes(files, "把D盘测试文件夹里的旧资料删掉", places("marked"), name="旧资料", safe=safe, for_good=for_good)
    assert result[:2] == ([], [code]) or result[1] == [code] and files.deleted == [("旧资料", for_good)]


async def test_of_two_folders_said_neither_has_the_item():
    files = Disk(folders=(ntpath.dirname(INNER),))
    deleted, asked, text = await deletes(files, "把资料里的 a.txt 删掉，测试文件夹里的留着", places("marked"))
    assert not deleted and not asked and "no folder open in File Explorer has an item" in text


@pytest.mark.parametrize("above, asks", [(["D:\\资料\\a.txt"], []), (["D:\\a.txt"], None), (None, ["ask.deletesToBin"])])
async def test_each_folder_further_up_that_is_said_is_looked_into(above, asks):
    """"The original" is the one in the outer folder, and nothing stands between the two to tell so."""
    files = Disk(INNER, folders=(ntpath.dirname(INNER),), above=above)
    deleted, asked, text = await deletes(files, "把 a.txt 从资料复制到测试文件夹再删掉原来的 a.txt", places("marked"))
    assert files.looked == ["D:\\资料"]
    if asks is None:  # it is not in the folder they said, but further up: nothing that they said
        assert deleted and not asked
    else:
        assert asked == asks and (asks or not deleted and "more than one item fits" in text and "D:\\资料\\a.txt" in text)


async def test_the_one_that_the_agent_names_by_its_path_is_asked_about_when_the_folder_said_has_one_too():
    files = Disk(INSIDE, above=("D:\\项目A\\报告.docx",))
    assert (await deletes(files, "把项目A里的报告.docx删掉", places("marked"), name=INSIDE))[1] == ["ask.deletesToBin"]


async def test_after_another_folder_only_new_words_lead_to_a_question():
    run = desk(files := Disk(TESTS), "把发票里的旧资料删掉", places("other"))
    for _ in range(2):
        assert not (await run.authorize.delete_item(["旧资料"], False))[0]
    assert not run.asked
    run.authorize.given.append("就是现在打开的这个")
    assert (await run.authorize.delete_item(["旧资料"], False))[0]
    assert files.deleted == [("旧资料", False)] and [question.code for question in run.asked] == ["ask.deletesToBin"]


@pytest.mark.parametrize("said", ["Delete a.txt", "Delete a.txt in Invoices", "Delete a.txt on drive E"])
async def test_the_folder_it_is_in_is_not_sent(said):
    heard = []

    async def judge(question):
        heard.append(question)
        return place_answer(question, "none") or "delete"
    await where("D:\\Secret plans\\a.txt", said, judge)
    assert len(heard) == 2 and "secret" not in "".join(heard).casefold() and "D:" not in "".join(heard)


# ---- several items in one call -----------------------------------------------------------------------------------

THREE = ["a.txt", "b.txt", "notes.md"]
ALL_THREE = "Delete a.txt, b.txt and notes.md"


def about(answers, other="yes"):
    """A model that answers by the item it is asked about: whether they ask to delete it. They say no folder."""
    async def judge(question):
        if place_answer(question, "none") is not None:
            return place_answer(question, "none")
        return next((answer for name, answer in answers.items() if f'become of "{name}"' in question), other)
    return judge


async def several(files, said, judge, names=THREE, for_good=False, **options):
    run = desk(files, said, judge, **options)
    done, text = await run.authorize.delete_item(list(names), for_good)
    assert done == text.startswith("Done")
    return files.deleted, run.asked, text


async def test_all_items_that_the_user_named_are_deleted_at_once():
    files = Disk(*THREE, "keep.txt")
    requests, ask = [], files.ask
    files.ask = lambda request, limit=None: requests.append(request["do"]) or ask(request, limit)
    deleted, asked, text = await several(files, ALL_THREE, says())
    assert deleted == [(name, False) for name in THREE] and not asked and files.closed == 1
    assert all(f'"{name}"' in text for name in THREE) and "all 3 items" in text and "keep.txt" not in text
    assert requests[-4:] == ["kept", "delete", "delete", "delete"]  # all are looked at before the first goes


async def test_what_the_user_wants_is_asked_about_all_items_at_the_same_time():
    under_way, most = 0, 0

    async def judge(question):
        nonlocal under_way, most
        under_way += 1
        most = max(most, under_way)
        await asyncio.sleep(0.01)
        under_way -= 1
        return place_answer(question, "none") or "yes"
    assert len((await several(Disk(*THREE), ALL_THREE, judge))[0]) == 3
    assert most >= 3


@pytest.mark.parametrize("for_good", [False, True])
@pytest.mark.parametrize("files, said, names, why", [
    (Disk("a.txt", "b.txt"), "Delete a.txt and c.txt", ["a.txt", "c.txt"], 'has an item named "c.txt"'),
    (Disk("report 1.txt", "report 11.txt"), "Delete report 1.txt and report 2.txt", ["report 1.txt", "report 11.txt"], "do not have the name"),
    (Disk("a.txt", "old a.txt", "b.txt"), "Delete old a.txt and b.txt", ["a.txt", "b.txt"], "do not have the name"),
    (Disk("a.txt", "b.txt", "D:\\More\\b.txt"), "Delete a.txt and b.txt", ["a.txt", "b.txt"], "D:\\More\\b.txt"),
    (Disk("a.txt", "b.txt", "b.pdf"), "Delete a.txt and b", ["a.txt", "b"], "b.pdf"),
    (Disk("a.txt", "b.txt", selected=[DOCS + "\\b.txt"]), "Delete a.txt and this one", ["a.txt", "b.txt"], "do not have the name"),
    (Disk("a.txt", "b.txt"), "Delete both", ["a.txt", "b.txt"], "do not have the name"),
    (Disk("a.txt", "D:\\More\\b.txt"), "Delete a.txt and b.txt", ["a.txt", "b.txt"], "different folders"),
    (Disk("a.txt", "b.txt"), "Delete a.txt and b.txt", ["a.txt", "A"], "there twice"),
], ids=["not there", "a close name", "part of a name", "the name twice", "two endings", "one only selected", "no names", "two folders", "one item twice"])
async def test_one_item_that_is_not_certain_keeps_all(files, said, names, why, for_good):
    deleted, asked, text = await several(files, said, says(), names, for_good)
    assert not deleted and not asked and why in text


async def test_one_item_that_the_user_wants_to_keep_keeps_all_and_the_others_can_go_without_it():
    run = desk(files := Disk(*THREE), "Delete a.txt and b.txt but not notes.md", about({"notes.md": "no"}))
    done, text = await run.authorize.delete_item(THREE, False)
    assert not done and not files.deleted and "do not ask to delete it" in text and "notes.md" in text and "None of the 3 items" in text
    assert (await run.authorize.delete_item(THREE[:2], False))[0] and files.deleted == [("a.txt", False), ("b.txt", False)] and not run.asked


@pytest.mark.parametrize("slow", ["a.txt", "notes.md"])
async def test_an_answer_that_does_not_come_loses_none_about_another_item(slow, monkeypatch):
    """With no answer in time an item goes by its name alone, as it does when it is deleted by itself."""
    monkeypatch.setattr("openskydive_bridge.ask_first.STEP_S", 0.05)
    answers = about({"b.txt": "no"})

    async def judge(question):
        if f'become of "{slow}"' in question:
            await asyncio.sleep(5)
        return await answers(question)
    deleted, asked, text = await several(Disk(*THREE), "Delete a.txt and notes.md, and b.txt stays", judge)
    assert not deleted and not asked and "do not ask to delete it" in text and "b.txt" in text


async def test_in_private_mode_every_question_about_the_items_is_taken_back():
    heard, taken_back = [], []

    async def judge(question):
        heard.append(question)
        if len(heard) == 6:
            run.authorize.ask_first.without_model()
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            taken_back.append(question)
            raise
    run = desk(Disk(*THREE), ALL_THREE, judge)
    await run.authorize.delete_item(THREE, False)
    assert len(heard) == 6 and sorted(taken_back) == sorted(heard)


async def test_an_item_whose_folder_the_user_said_otherwise_keeps_all():
    deleted, asked, text = await several(Disk("a.txt", "b.txt"), "Delete a.txt and b.txt in my downloads", places("Downloads"), THREE[:2])
    assert not deleted and not asked and "another folder" in text


async def test_an_item_that_cannot_be_looked_at_keeps_all():
    files = Disk("a.txt", "b.txt")
    find = files._find
    files._find = lambda **request: {**find(**request), **({"items": []} if request["name"] == "b.txt" else {})}
    deleted, asked, text = await several(files, "Delete a.txt and b.txt", says(), THREE[:2])
    assert not deleted and not asked and "may need an administrator" in text and "None of the 2 items" in text


async def test_what_is_selected_does_not_count_for_items_that_are_named():
    """Nor does a selection that changes meanwhile, or a list that is sorted anew."""
    files = Disk("a.txt", "b.txt", "keep.txt", selected=[DOCS + "\\keep.txt"])

    async def judge(question):
        files.items.reverse()
        for item in files.items:
            item["selected"] = item["name"] == "keep.txt"
        return place_answer(question, "none") or "yes"
    assert (await several(files, "Delete a.txt and b.txt", judge, THREE[:2]))[:2] == ([("a.txt", False), ("b.txt", False)], [])


@pytest.mark.parametrize("for_good, code", [(False, "ask.deletesSeveralToBin"), (True, "ask.deletesSeveralForGood")])
async def test_safe_mode_asks_once_and_shows_every_name(for_good, code):
    files = Disk(*(f"{n}.txt" for n in range(delete_item.MOST)))
    names = [item["name"] for item in files.items]
    deleted, asked, _ = await several(files, "Delete " + ", ".join(names), says(), names, for_good, safe=True)
    [question] = asked
    assert question.code == code and all(f"“{name}”" in question for name in names) and DOCS in question
    assert ("cannot be restored" in question) is for_good and deleted == [(name, for_good) for name in names]


@pytest.mark.parametrize("safe", [False, True])
async def test_several_items_are_asked_about_once_before_they_go_for_good(safe):
    _, asked, _ = await several(Disk(*THREE), ALL_THREE, says(), for_good=True, safe=safe)
    assert [question.code for question in asked] == ["ask.deletesSeveralForGood"]
    deleted, asked, _ = await several(Disk(*THREE, bin=False), ALL_THREE, says(), safe=safe)
    assert [question.code for question in asked] == ["ask.deletesSeveralNoBin"] and deleted == [(name, True) for name in THREE]


async def test_one_item_that_is_to_be_asked_about_has_all_asked_about():
    _, asked, _ = await several(Disk(*THREE), ALL_THREE, about({"b.txt": "maybe"}))
    assert [question.code for question in asked] == ["ask.deletesSeveralToBin"]


async def test_a_no_to_several_holds_for_each_of_them():
    run = desk(files := Disk(*THREE), ALL_THREE, says(), safe=True, yes=False)
    assert await run.authorize.delete_item(THREE, False) == (False, delete_item.DECLINED)
    for names in (*([name] for name in THREE), THREE[:2], THREE[::-1]):
        assert await run.authorize.delete_item(names, False) == (False, delete_item.DECLINED)
    assert not files.deleted and len(run.asked) == 1


async def test_a_no_to_one_holds_for_it_among_others():
    run = desk(files := Disk(*THREE), ALL_THREE, says(), safe=True, yes=False)
    assert await run.authorize.delete_item(["b.txt"], False) == (False, delete_item.DECLINED)
    assert await run.authorize.delete_item(THREE, False) == (False, delete_item.DECLINED)
    assert not files.deleted and len(run.asked) == 1


class Process(Disk):
    """With the process's own code for all that it is asked from the first deletion on. Only what it asks Windows is a fake:
    ``goes`` tells what becomes of an item."""

    def __init__(self, monkeypatch, goes, *names):
        super().__init__(*names)
        self.word, self.begun = disk.Word(), []

        def gone(path, identity, ready):
            try:
                ready()
            except disk.Blocked as blocked:
                return {"done": disk.NOT_DONE, "why": blocked.why, "at": blocked.name}
            self.begun.append(name := ntpath.basename(path))
            return goes(name)
        for name, fake in {"_unchanged": lambda *_: None, "_room": lambda _: 100, "_size": lambda *_: 1, "_to_bin": gone, "_for_good": gone}.items():
            monkeypatch.setattr(disk, name, fake)

    def ask(self, request, limit=None):
        return super().ask(request, limit) if request["do"] in ("find", "above") else disk.answer(None, request, self.word.ready)

    def tell(self, line):
        self.word.said(line)

    def close(self):
        self.word.said("stop")


IN_BIN, UNSURE, IN_USE, MOVED = ({"done": disk.BIN}, {"done": disk.UNSURE}, {"done": disk.NOT_DONE, "why": disk.IN_USE, "at": "x"},
                                 {"done": disk.NOT_DONE, "why": disk.CHANGED, "at": ""})


@pytest.mark.parametrize("came, start, lines", [
    ([IN_BIN, IN_USE, IN_BIN], "Not finished: 2 of the 3 items are deleted.",
     ['In the Recycle Bin now, checked: "a.txt", "notes.md".', 'Not deleted, "b.txt": "x" is open in an app']),
    ([IN_BIN, MOVED], "Not finished: 1 of the 3 items is deleted.",
     ['In the Recycle Bin now, checked: "a.txt".', 'Not begun: "notes.md".', 'Not deleted, "b.txt": it changed']),
    ([MOVED], "Not finished: none of the 3 items is deleted.", ['Not begun: "b.txt", "notes.md".', 'Not deleted, "a.txt": it changed']),
    ([UNSURE], "Not certain: 0 of the 3 items are checked as deleted, and 1 could not be checked.",
     ['could not check what became of it: "a.txt".', 'Not begun: "b.txt", "notes.md".']),
    ([IN_BIN, UNSURE], "Not certain: 1 of the 3 items is checked as deleted, and 1 could not be checked.",
     ['In the Recycle Bin now, checked: "a.txt".', 'could not check what became of it: "b.txt".', 'Not begun: "notes.md".']),
    ([IN_USE, UNSURE], "Not certain: 0 of the 3 items are checked as deleted, and 1 could not be checked.",
     ['could not check what became of it: "b.txt".', 'Not begun: "notes.md".', 'Not deleted, "a.txt"']),
    ([IN_BIN, None], "Not certain: 1 of the 3 items is checked as deleted, and 1 could not be checked.",
     ['In the Recycle Bin now, checked: "a.txt".', 'could not check what became of it: "b.txt".', 'Not begun: "notes.md".']),
], ids=["in use", "changed", "first changed", "first unsure", "second unsure", "in use, then unsure", "process lost"])
async def test_deleted_not_certain_not_deleted_and_not_begun_are_told_apart(monkeypatch, came, start, lines):
    def goes(name):
        if (result := came[len(files.begun) - 1]) is None:
            raise Lost
        return result
    files = Process(monkeypatch, goes, *THREE)
    done, text = await desk(files, ALL_THREE, says()).authorize.delete_item(THREE, False)
    assert not done and files.begun == THREE[:len(came)]
    assert text.startswith(start) and all(line in text for line in lines) and "still there:" not in text
    assert ("none of" in text) is (came == [MOVED])


@pytest.mark.parametrize("for_good", [False, True])
@pytest.mark.parametrize("later", [0.005, 0.15], ids=["at once", "once the process was told"])
@pytest.mark.parametrize("kind", ["pause", "steer", "stop"])
async def test_no_item_is_begun_once_a_pause_a_new_instruction_or_a_stop_is_taken(monkeypatch, kind, later, for_good):
    """The first item ends right after the session took it, sooner than the process hears of it."""
    loop, under_way, taken, told = asyncio.get_running_loop(), asyncio.Event(), threading.Event(), []

    def goes(name):
        if name == "a.txt":
            loop.call_soon_threadsafe(under_way.set)
            assert taken.wait(5)
            time.sleep(later)
        return {"done": disk.FOR_GOOD if for_good else disk.BIN}
    files = Process(monkeypatch, goes, *THREE)

    async def yes(*_, **__):
        return True

    class Agent:
        def steer(self, text):
            return True

        async def run(self, query, conversation_id, emit, authorize):
            authorize.delete_worker, authorize._answer = lambda: files, yes
            told.append(await authorize.delete_item(THREE, for_good))
            return "Finished"

        async def close(self):
            pass
    session = Session(Agent(), lambda event: None, scope=EveryApp(), confirm=False)

    async def send(what, **fields):
        session.arrived(said := command(what, task="t1", **fields))
        await session.handle(said)
    try:
        await send("start", text=ALL_THREE, mode="act", by_user=True)
        await asyncio.wait_for(under_way.wait(), 5)
        await (send("follow_up", text="Keep b.txt and notes.md", steer=True, by_user=True) if kind == "steer" else send(kind))
        taken.set()
        await asyncio.sleep(later + 0.15)
        assert files.begun == ["a.txt"]
        if kind == "pause":
            assert not told
            await send("resume")
            async with asyncio.timeout(5):
                while not told:
                    await asyncio.sleep(0.01)
            assert files.begun == THREE and told[0][0] and told[0][1].startswith("Done: all 3")
        elif kind == "steer":
            [(done, text)] = told
            assert not done and "1 of the 3 items is deleted" in text and 'Not begun: "b.txt", "notes.md".' in text and text.endswith(delete_item.STEERED)
            assert STEERED_NOTE not in text  # some of it was run
    finally:
        taken.set()
        await session.close()


def failing(how):
    async def fail():
        if how == "late":
            await asyncio.sleep(5)
        raise asyncio.CancelledError if how == "taken back" else OSError("busy")
    return fail


@pytest.mark.parametrize("how", ["fails", "late", "taken back"])
@pytest.mark.parametrize("names", [["c.txt"], ["a.txt", "b.txt", "c.txt"]], ids=["one item", "three items"])
@pytest.mark.parametrize("came, why", [("intent", "do not ask to delete it"), ("place", "another folder")])
async def test_an_answer_that_keeps_an_item_counts_when_another_about_it_does_not_come(monkeypatch, came, why, names, how):
    monkeypatch.setattr("openskydive_bridge.ask_first.STEP_S", 0.05)
    heard, answered, fail, broken = [], asyncio.Event(), failing(how), False

    async def judge(question):
        heard.append(question)
        if broken:
            raise OSError("busy")
        if '"c.txt"' not in question:
            return place_answer(question, "none") or "delete"
        if (place_answer(question, "none") is not None) is (came == "place"):
            answered.set()
            return "other" if came == "place" else "keep"
        await answered.wait()
        return await fail()
    run = desk(files := Disk("a.txt", "b.txt", "c.txt"), "Delete a.txt and b.txt but keep c.txt", judge)
    done, text = await run.authorize.delete_item(names, False)
    assert not done and not files.deleted and not run.asked and why in text and "c.txt" in text
    first, broken = len(heard), True  # the next time none comes: what is known stays known
    done, text = await run.authorize.delete_item(names, False)
    assert not done and not files.deleted and not run.asked and why in text and len(heard) == first


async def test_a_model_that_takes_no_more_questions_at_a_time_loses_no_item_that_is_to_stay():
    """It refuses the sixth, as one with a limit does: where c.txt is. That c.txt stays is known by then."""
    under_way, kept = 0, asyncio.Event()

    async def judge(question):
        nonlocal under_way
        if under_way == 5:
            await kept.wait()
            raise OSError("busy")
        under_way += 1
        await asyncio.sleep(0.01)
        under_way -= 1
        if (place := place_answer(question, "none")) is not None:
            return place
        if '"c.txt"' in question:
            kept.set()
            return "keep"
        return "delete"
    names = ["a.txt", "b.txt", "c.txt"]
    deleted, asked, text = await several(Disk(*names), "Delete a.txt and b.txt but keep c.txt", judge, names)
    assert not deleted and not asked and "do not ask to delete it" in text


@pytest.mark.parametrize("missing", ["intent", "place"])
async def test_with_an_answer_missing_the_rule_without_a_model_holds(missing):
    async def judge(question):
        if (place_answer(question, "none") is not None) is (missing == "place"):
            raise OSError("busy")
        return place_answer(question, "none") or ("no" if "refer to" in question else "delete")
    assert (await several(Disk(*THREE), ALL_THREE, judge))[:2] == ([(name, False) for name in THREE], [])
    deleted, asked, _ = await deletes(Disk("a.txt"), "Delete the letter", judge)
    assert asked == ["ask.deletesToBin"] and deleted


@pytest.mark.parametrize("names", [["b.txt"], ["a.txt", "b.txt"]], ids=["one item", "two items"])
@pytest.mark.parametrize("kind", ["pause", "private", "steer"])
@pytest.mark.parametrize("came, why", [("intent", "do not ask to delete it"), ("place", "another folder")])
async def test_an_answer_that_keeps_an_item_counts_after_a_pause_took_the_others_back(monkeypatch, came, why, kind, names):
    """The next time the answer that came does not. Only new words of the user are judged anew."""
    files, known, told, again = Disk("a.txt", "b.txt"), asyncio.Event(), [], asyncio.Event()
    if kind == "steer":  # it waits for the answers that are under way
        monkeypatch.setattr("openskydive_bridge.ask_first.STEP_S", 0.2)

    class Agent:
        def steer(self, text):
            return True

        async def judge(self, question):
            where = place_answer(question, "none")
            if kind == "steer" and told or '"b.txt"' not in question:
                return where or "delete"
            if (where is not None) is (came == "place"):
                if told:
                    raise OSError("busy")
                known.set()
                return "other" if where else "keep"
            if told:
                return where or "delete"
            await asyncio.sleep(5)

        async def run(self, query, conversation_id, emit, authorize):
            authorize.delete_worker = lambda: files
            for _ in range(2):
                told.append(await authorize.delete_item(names, False))
                await again.wait()
            return "Finished"

        async def close(self):
            pass
    session = Session(Agent(), lambda event: None, scope=EveryApp(), confirm=False)

    async def send(what, **fields):
        session.arrived(said := command(what, task="t1", **fields))
        await session.handle(said)

    async def tries(number):
        async with asyncio.timeout(1):  # a pause takes effect at once
            while len(told) < number:
                await asyncio.sleep(0.005)
    try:
        await send("start", text="Delete a.txt and b.txt. Wait, keep b.txt", mode="act", by_user=True)
        await asyncio.wait_for(known.wait(), 1)
        await asyncio.sleep(0.01)
        if kind == "private":
            session._authorize.ask_first.private = True
            session._authorize.ask_first.without_model()
        else:
            await (send("follow_up", text="No, delete b.txt too", steer=True, by_user=True) if kind == "steer" else send("pause"))
        await tries(1)
        assert not told[0][0] and not files.deleted
        if kind == "pause":
            await send("resume")
        again.set()
        await tries(2)
        if kind == "steer":
            assert told[1][0] and [name for name, _ in files.deleted] == names
        else:
            assert not told[1][0] and not files.deleted and why in told[1][1]
    finally:
        await session.close()


async def test_answers_for_it_before_and_after_a_pause_do_not_make_one():
    run, came = desk(files := Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Delete it, in Docs", says(), yes=False), asyncio.Event()

    async def first(question):
        heard.append(question)
        if place_answer(question, "marked") is None:
            came.set()
            return "no" if "refer to" in question else "yes"
        await asyncio.sleep(5)

    async def then(question):
        heard.append(question)
        return await partly(place="marked", longer="whole")(question)
    for judge in (first, then):
        heard, run.authorize.ask_first.judge = [], judge
        trying = asyncio.ensure_future(run.authorize.delete_item(["a.txt"], False))
        if judge is first:
            await came.wait()
            await asyncio.sleep(0.01)
            run.authorize._arbiter.signal(pause())
            assert not (await asyncio.wait_for(trying, 1))[0] and not run.asked
            run.authorize._arbiter.signal(resume_button())
        else:
            assert not (await trying)[0]
        assert len(heard) == 4
    assert len(run.asked) == 1 and not files.deleted


def partly(asks=None, names=None, place=None, longer=None):
    """A model of which these answers come, and no others."""
    async def judge(question):
        where = place_answer(question, "place", "longer")
        answer = {"place": place, "longer": longer}[where] if where else names if "refer to" in question else asks
        if answer is None:
            raise OSError("busy")
        return answer
    return judge


@pytest.mark.parametrize("files, said, names, judge", [
    (Disk("a.txt", selected=[DOCS + "\\a.txt"]), "Delete it, in Invoices", ["a.txt"], partly(asks="yes", names="points")),
    (Disk("a.txt", "b.txt"), "把 C:\\Docs 里的 a.txt 和 b.txt 删掉", ["a.txt", "b.txt"], partly(place="marked", longer="whole")),
    (Disk("a.txt"), "Keep a.txt in C:\\Docs please", ["a.txt"], partly(place="marked", longer="whole")),
], ids=["where it is", "whether to delete them", "whether to delete it"])
async def test_answers_for_it_do_not_count_when_another_does_not_come(files, said, names, judge):
    deleted, asked, _ = await several(files, said, judge, names, yes=False)
    assert not deleted and len(asked) == 1


SELECTED = dict(selected=[DOCS + "\\a.txt"])


@pytest.mark.parametrize("names, options, said", [
    (["a.txt"], SELECTED, "Delete it"),
    (["a.txt"], SELECTED, "Delete it, in Invoices"),
    (["a.txt"], SELECTED, "Delete the one in Docs"),
    (["a.txt"], {}, "Delete a.txt"),
    (["a.txt"], {}, "Delete a.txt in Invoices"),
    (["a.txt"], {}, "Delete a.txt in Docs"),
    (["a.txt"], {}, "Delete a.txt on drive E"),
    (["a.txt"], {}, "Keep a.txt in C:\\Docs please"),
    (["a.txt", "D:\\Work\\a.txt"], {"folders": (DOCS, "D:\\Work")}, "Delete the a.txt in Docs"),
    (["C:\\Docs\\Old\\a.txt"], {"folders": ("C:\\Docs\\Old",)}, "Delete a.txt in Docs"),
])
async def test_answers_that_came_never_allow_more_than_none(names, options, said):
    """Each answer missing or any of these, and the next time the others come and say all for it."""
    async def outcomes(*judges):
        run, seen = desk(files := Disk(*names, **options), said, None), []

        async def let_go(question, allow, shown=None):  # neither a yes nor a no: a no would hold the next time
            run.asked.append(question)
            raise asyncio.CancelledError
        run.authorize._answer, run.authorize.ask_first = let_go, AskFirst(judges[0], said)
        for judge in judges:
            run.authorize.ask_first.judge = judge
            run.asked.clear()
            try:
                await run.authorize.delete_item(["a.txt"], False)
            except asyncio.CancelledError:
                pass
            seen.append(2 if files.deleted else len(run.asked))  # without a question, after one, or not at all
            files.deleted.clear()
        return seen
    for_it = {"asks": "yes", "names": "no", "place": "marked", "longer": "whole"}
    [without] = await outcomes(partly())
    for answers in itertools.product((None, "yes", "no"), (None, "yes", "no"), (None, "none", "marked", "other", "documents"), (None, "whole", "part")):
        came, heard = dict(zip(for_it, answers, strict=True)), set()

        async def first(question, judge=partly(**came), heard=heard):
            heard.add(came[place_answer(question, "place", "longer") or ("names" if "refer to" in question else "asks")])
            return await judge(question)
        rest = partly(**{which: None if came[which] else answer for which, answer in for_it.items()})
        seen = await outcomes(first, rest)
        if None in heard and heard != {None}:
            assert max(seen) <= without, came


@pytest.mark.parametrize("let_go", [False, True])
async def test_no_question_goes_on_or_fails_unheard_after_the_check_ended(let_go):
    ended, unheard = [], []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: unheard.append(context["message"]))

    async def judge(question):
        if question == "first":
            raise OSError("busy")
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            ended.append(question)
            raise
    ask_first = AskFirst(judge, "Delete a.txt")
    questions = ("first", "second", "third")
    if let_go:
        checking = asyncio.ensure_future(ask_first.about_delete(questions, []))
        await asyncio.sleep(0.02)
        checking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await checking
    else:
        assert await ask_first.about_replace(questions) is None
    await asyncio.sleep(0.02)
    gc.collect()
    assert ended == ["second", "third"] and not unheard


async def test_several_items_wait_out_a_pause():
    files = Disk(*THREE)

    async def judge(question):
        run.authorize._arbiter.signal(pause())
        await asyncio.sleep(5)
    run = desk(files, ALL_THREE, judge)
    done, text = await asyncio.wait_for(run.authorize.delete_item(THREE, False), 3)
    assert not done and "interrupted" in text and not files.deleted


@pytest.mark.parametrize("names, given", [
    (["a.txt", "b.txt"], ["a.txt", "b.txt"]), ("a.txt", ["a.txt"]),
    ([], None), (None, None), ([""], None), (["a.txt", 3], None), ([f"{n}.txt" for n in range(delete_item.MOST + 1)], None)])
async def test_the_tool_takes_a_list_of_names(names, given):
    pytest.importorskip("openjiuwen", reason="the jiuwen agent needs openJiuwen; CI installs only .[dev,mcp]")
    from openskydive_bridge.jiuwen_tools import DeleteItemTool

    got = []

    async def delete(names, for_good):
        got.append((names, for_good))
        return True, "Done"
    output = await DeleteItemTool(delete).invoke({"names": names, "for_good": False})
    assert output.success is (given is not None) and got == ([(given, False)] if given else [])
    assert given or output.data["content"].startswith("Not run")
