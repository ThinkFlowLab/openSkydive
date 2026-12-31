"""One item deleted in File Explorer as one action: what is deleted, when it is asked about, and what the model is told
(delete_item.py, ``Authorizer.delete_item``). The disk is a fake here: test_explorer_items.py has the real one."""

import asyncio
import ntpath
from dataclasses import replace

import pytest

from openskydive_bridge import delete_item, explorer_items as disk
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.delete_worker import Lost
from openskydive_bridge.gate import Gate
from openskydive_bridge.scope import EveryApp, OneApp

from .test_normal_mode import EXPLORER, steps

DOCS = "C:\\Docs"


class Disk:
    """The process: the folders open in File Explorer, and what it was asked to delete."""

    def __init__(self, *names, folders=(DOCS,), selected=(), bin=True, result=None):
        self.items = [{"name": ntpath.basename(path), "path": path, "folder": ntpath.dirname(path), "dir": "." not in path, "link": False,
                       "id": [1, n], "selected": list(selected) == [path]}
                      for n, path in enumerate(name if ntpath.isabs(name) else ntpath.join(DOCS, name) for name in names)]
        self.folders, self.selected, self.bin, self.result = folders, selected, bin, result
        self.deleted, self.closed, self.probed = [], 0, 0

    def ask(self, request, limit=None):
        match request["do"]:
            case "selected":
                return {"selected": len(self.selected)}
            case "has_bin":
                self.probed += 1
                return {"bin": self.bin}
            case "find":
                return self._find(**request)
        if self.result is not None:
            return self.result
        if not self.bin and not request["for_good"]:
            return {"done": disk.NOT_DONE, "why": disk.NO_BIN, "at": ""}
        self.deleted.append((ntpath.basename(request["path"]), request["for_good"]))
        return {"done": disk.FOR_GOOD if request["for_good"] else disk.BIN}

    def _find(self, do, name, words, missed=()):
        fit = [item for item in self.items if item["path"] == name] if ntpath.isabs(name) else disk.called(self.items, name)
        return {"folders": len(self.folders), "fit": [item["path"] for item in fit], "items": fit,
                "close": disk.close_to(self.items, [ntpath.basename(name)]), **disk.in_words(self.items, fit, words, missed)}

    def tell(self, line):
        pass

    def close(self):
        self.closed += 1


def says(asks="yes", names="no", heard=None):
    """A model with these answers: whether they ask to delete it, and whether they say a name."""
    async def judge(question):
        if heard is not None:
            heard.append(question)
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
    done, text = await run.authorize.delete_item(name, for_good)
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
    assert (await run.authorize.delete_item("a.txt", True))[0] and files.deleted == [("a.txt", True)]
    [question] = run.asked
    assert question.code == "ask.deletesForGood" and "“a.txt”" in question and DOCS in question and "cannot be restored" in question


async def test_a_no_to_deleting_for_good_deletes_nothing_until_the_user_says_something_new():
    run = desk(files := Disk("a.txt"), "Permanently delete a.txt", says(), yes=False)
    done, text = await run.authorize.delete_item("a.txt", True)
    assert not done and not files.deleted and text == delete_item.DECLINED and "in another way" in text
    for for_good in (True, False):  # without new words it stays, and no question comes again
        assert await run.authorize.delete_item("a.txt", for_good) == (False, delete_item.DECLINED)
    assert not files.deleted and len(run.asked) == 1
    run.authorize.given.append("The Recycle Bin is fine")
    assert (await run.authorize.delete_item("a.txt", False))[0]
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
    assert (await run.authorize.delete_item("a.txt", False))[0]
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
    assert (await run.authorize.delete_item("a.txt", False))[0] and files.deleted == [("a.txt", False)] and not run.asked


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
    assert not (await run.authorize.delete_item(missed, for_good))[0]
    done, text = await run.authorize.delete_item("a.txt", for_good)
    assert not done and not files.deleted and not run.asked and "do not have the name" in text


async def test_a_name_not_found_before_its_folder_was_open_is_still_the_one_named():
    files = Disk()
    run = desk(files, "Delete a.txt", says())
    assert not (await run.authorize.delete_item("a.txt", False))[0]
    files.items = Disk("a.txt").items
    assert (await run.authorize.delete_item("a.txt", False))[0] and not run.asked


async def test_with_two_items_of_the_name_the_user_is_asked_which_one():
    files = Disk("a.txt", "D:\\More\\a.txt")
    deleted, asked, text = await deletes(files, "Delete a.txt", says())
    assert not deleted and not asked and "C:\\Docs\\a.txt" in text and "D:\\More\\a.txt" in text
    # The agent alone picking one of them is not the user's choice.
    assert (await deletes(files, "Delete a.txt", says(), name="D:\\More\\a.txt"))[1] == ["ask.deletesToBin"]


@pytest.mark.parametrize("answer, asks", [("the one in More", []), ("the other one", ["ask.deletesToBin"]), ("in More, not in Docs", ["ask.deletesToBin"])])
async def test_the_one_whose_folder_the_user_then_names_is_deleted(answer, asks):
    files = Disk("a.txt", "D:\\More\\a.txt")
    result = await deletes(files, f"Delete a.txt\n{answer}", says(), name="D:\\More\\a.txt")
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
    assert (await run.authorize.delete_item("A", for_good))[0]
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
    assert await run.authorize.delete_item("a.txt", False) == (False, STEERED_NOTE) and not files.deleted


async def test_a_pause_while_the_folders_are_looked_into_deletes_nothing():
    files = Disk("a.txt")

    async def judge(question):
        run.authorize._arbiter.signal(pause())
        await asyncio.sleep(5)
    run = desk(files, "Delete a.txt", judge)
    done, text = await asyncio.wait_for(run.authorize.delete_item("a.txt", False), 3)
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
    assert len(heard) == 1 and "Zebra99x" not in "".join(heard)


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
