"""Replay TextEdit's AX observations through the session. No desktop or filesystem access."""
import asyncio
import re
import sys
import time

import pytest

from .test_session import Overlay, Scripted

REQUEST = "用文本编辑新建纯文本文件 /Library/demo.txt，写入 hello world 并保存。"
APP = 'App: "文本编辑".\nTree: full\n'
SHEET = APP + '0 表单 保存, Actions: AXRaise\n\t5 文本栏 (text-input, reports focus) 保存为：, Value: demo.txt\n'
DENIED = (APP + '0 表单 (reports focus) 警告, Actions: AXRaise\n'
          '\t2 text 未能将文稿“未命名”保存为“demo.txt”。你没有权限。, Actions: AXShowMenu')
WRONG = (APP + '0 standard window /Library/demo.txt.rtf, Document: file:///Users/test/Downloads/:Library:demo.txt.rtf, Actions: AXRaise\n'
         '\t2 文本输入区 (text-input, reports focus) Value: Hello world, Actions: AXShowMenu')
RIGHT = APP + '0 standard window demo.txt, Document: file:///Library/demo.txt, Actions: AXRaise\n'


async def replay(monkeypatch, observation, *, request=REQUEST, platform="darwin", plan=False):
    monkeypatch.setattr(sys, "platform", platform)
    refusals = []

    async def script(emit, authorize):
        def read(text):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": text}]}})

        read(SHEET)
        emit("tool_call", {"name": "computer_use", "arguments": {"title": "保存", "code": "app.element(9).click()"}})
        if plan:
            authorize.saw(observation)
        else:
            read(observation)
        refusals.append(await authorize("保存", "app.element(9).click()"))
        return "已保存"

    agent = Scripted(script)
    overlay = Overlay(agent)
    await overlay.send("start", task="t1", text=request, mode="act")
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    return overlay.events[-1], refusals[0], agent.conversations[0][0]


@pytest.mark.parametrize("plan", [False, True])
async def test_permission_dialog_stops_retries_even_when_model_claims_success(monkeypatch, plan):
    end, refused, _ = await replay(monkeypatch, DENIED, plan=plan)
    assert end.type == "failed" and end.fields["reason"].code == "failed.saveDenied"
    assert refused and "Not run" in refused


async def test_document_url_beats_window_title(monkeypatch):
    end, _, _ = await replay(monkeypatch, WRONG)
    assert end.type == "failed" and end.fields["reason"].code == "failed.savePlace"
    assert "Users/test" not in str(end.fields)


async def test_filename_is_not_proof_of_save(monkeypatch):
    end, _, _ = await replay(monkeypatch, SHEET)
    assert end.type == "failed"


async def test_correct_url_and_guidance(monkeypatch):
    end, refused, query = await replay(monkeypatch, RIGHT + "2 text area (text-input) Value: hello world, Actions: AXShowMenu")
    assert end.type == "done" and refused is None
    assert "Cmd+Shift+G" in query and "Document:" in query


async def test_other_platform_and_other_tasks_unchanged(monkeypatch):
    for opts in ({"platform": "linux"}, {"request": "请阅读 /Library/demo.txt"}):
        end, refused, query = await replay(monkeypatch, DENIED, **opts)
        assert end.type == "done" and refused is None and "Cmd+Shift+G" not in query


async def test_capitalization_matters_even_when_the_url_matches(monkeypatch):
    def editor(value):
        return RIGHT + f"\t2 文本输入区 (text-input, reports focus) Value: {value}, Actions: AXShowMenu"

    end, _, _ = await replay(monkeypatch, editor("Hello world"))
    assert end.type == "failed" and end.fields["reason"].code == "failed.saveText"
    end, _, _ = await replay(monkeypatch, editor("hello world"))
    assert end.type == "done"


def test_only_the_whole_path_in_the_save_sheet_is_refused(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    full = 'app.element(5).type_text("/Library/demo.txt")'
    assert check.refusal(full) is None
    check.saw(SHEET)
    assert "Cmd+Shift+G" in check.refusal(full)
    assert check.refusal('app.type_text("/Library")') is None
    assert check.refusal('app.type_text("demo.txt")') is None
    for mode in ("dry", "guide"):
        assert TextEditSave.requested(mode, REQUEST) is None
    assert TextEditSave.requested("act", "save /a.txt and /b.txt") is None
    assert TextEditSave.requested("act", "save https://example.org/a.txt") is None


async def test_english_alert_and_percent_encoded_url(monkeypatch):
    request = 'Save "/Library/my file.txt" in TextEdit'
    alert = 'App: "TextEdit".\n0 sheet Alert, Actions: AXRaise\n1 text “my file.txt” could not be saved. You don’t have permission.'
    end, _, _ = await replay(monkeypatch, alert, request=request)
    assert end.type == "failed" and "permission" in end.fields["reason"]
    end, _, _ = await replay(monkeypatch, RIGHT.replace("demo.txt", "my%20file.txt"), request=request)
    assert end.type == "done"

async def test_missing_body_cannot_confirm_literal_text(monkeypatch):
    end, _, _ = await replay(monkeypatch, RIGHT)
    assert end.type == "failed" and end.fields["reason"].code == "failed.saveText"


def test_single_call_can_hide_the_save_sheet(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    check.saw(WRONG)
    assert check.failure().code == "failed.savePlace"


def test_unrelated_app_or_document_text_is_not_a_permission_alert(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    check.saw(DENIED.replace("文本编辑", "Other"))
    check.saw(APP + "1 text 未能将文稿“未命名”保存为“demo.txt”。你没有权限。")
    assert check.failure() is None
    assert check.refusal("app.element(1).click()") is None


def saved(url, *lines):
    """TextEdit after a save, written as the pinned driver does: several lines as a block, and a comma in quotes."""
    shown = [f'"{line}"' if "," in line or not line else line for line in lines]
    editor = "\t2 text area (text-input, reports focus) "
    if len(shown) == 1:
        editor += f"Value: {shown[0]}, Actions: AXShowMenu\n"
    else:
        editor += "Actions: AXShowMenu\n\t\tValue:\n" + "".join(f"\t\t| {line}\n" for line in shown)
    return f'App: "TextEdit".\nTree: full\n0 standard window x, Document: file://{url}, Actions: AXRaise\n{editor}\t3 button Close\n'


async def ends(monkeypatch, request, url, *lines):
    monkeypatch.setenv("HOME", "/Users/kai")
    return (await replay(monkeypatch, saved(url, *lines), request=request))[0]


@pytest.mark.parametrize("request_text", [
    'In TextEdit write "hello" and save it as ~/Desktop/demo.txt',
    'In TextEdit write "hello" and save it as "~/Desktop/demo.txt"',
    "用文本编辑写入“hello”，保存到~/Desktop/demo.txt。",
    'Write "hello" and save it as ~/Desktop/demo.txt, that is /Users/kai/Desktop/demo.txt',
])
async def test_a_path_from_the_home_folder_is_checked_in_full(monkeypatch, request_text):
    assert (await ends(monkeypatch, request_text, "/Users/kai/Desktop/demo.txt", "hello")).type == "done"
    for wrong in ("/Desktop/demo.txt", "/Users/kai/Documents/demo.txt", "/Users/kai/Desktop/demo2.txt",
                  "/Users/kai/Desktop/demo.txt.rtf", "/Users/other/Desktop/demo.txt"):
        end = await ends(monkeypatch, request_text, wrong, "hello")
        assert end.type == "failed" and ("location" in end.fields["reason"] or end.fields["reason"].code == "failed.savePlace")
    assert (await ends(monkeypatch, request_text, "/Users/kai/Desktop/demo.txt", "Hello")).type == "failed"


@pytest.mark.parametrize("written,place", [
    ("桌面/demo.txt", "/Users/kai/Desktop/demo.txt"), ("桌面/项目/demo.txt", "/Users/kai/Desktop/项目/demo.txt"),
    ("文稿/demo.txt", "/Users/kai/Documents/demo.txt"), ("文稿/etc/demo.txt", "/Users/kai/Documents/etc/demo.txt"),
    ("文档/opt/demo.txt", "/Users/kai/Documents/opt/demo.txt"), ("文档/opt/demo.txt", "/opt/demo.txt"),
    ("下载/demo.txt", "/Users/kai/Downloads/demo.txt"), ("图片/demo.txt", "/Users/kai/Pictures/demo.txt"),
    (":~/Desktop/demo.txt", "/Users/kai/Desktop/demo.txt"), ("：~/Desktop/demo.txt", "/Users/kai/Desktop/demo.txt"),
])
async def test_a_chinese_folder_word_and_a_colon_before_the_path(monkeypatch, written, place):
    request = f"用文本编辑写入“hello”，保存到{written}。"
    assert (await ends(monkeypatch, request, place, "hello")).type == "done"
    assert (await ends(monkeypatch, request, "/Users/kai/Music/demo.txt", "hello")).type == "failed"
    assert (await ends(monkeypatch, request, place, "Hello")).type == "failed"


@pytest.mark.parametrize("words,saved_at,on_main", [
    ("写入“hello”，不要保存到下载/demo.txt，保存到桌面/demo.txt", "/Users/kai/Downloads/demo.txt", "failed"),
    ("写入“hello”，不要保存到下载/demo.txt，保存到桌面/demo.txt", "/Users/kai/Desktop/demo.txt", "failed"),
    ("写入“hello”，保存到项目文档/demo.txt", "/Users/kai/Documents/demo.txt", "failed"),
    ("写入“hello”，保存到桌面上的文档/demo.txt", "/Users/kai/Documents/demo.txt", "failed"),
    ("写入“hello”，保存到项目文档/demo.txt", "/demo.txt", "done"),
    ("写入“hello”，保存到/a.txt，不是~/a.txt", "/Users/kai/a.txt", "failed"),
])
async def test_an_unclear_folder_word_ends_as_on_main(monkeypatch, words, saved_at, on_main):
    assert (await ends(monkeypatch, words, saved_at, "hello")).type == on_main


@pytest.mark.parametrize("before", ["保存到", "存至", "放在", "存于", "存入", "放进", "存为", "新建", "保存到 ", "，", ""])
async def test_a_folder_word_counts_at_the_start_of_a_place(monkeypatch, before):
    request = f"{before}文档/demo.txt，写入“hello”并保存"
    assert (await ends(monkeypatch, request, "/Users/kai/Documents/demo.txt", "hello")).type == "done"
    assert (await ends(monkeypatch, request, "/Users/kai/Desktop/demo.txt", "hello")).type == "failed"


LIST = "/Users/kai/list.txt"


@pytest.mark.parametrize("words", [
    'write "Milk" and "Eggs" on two lines and save it as /Users/kai/list.txt',
    'write "Milk", "Eggs" and save it as "/Users/kai/list.txt"',
    'write "Milk", then on the next line "Eggs", and save it as ~/list.txt',
    "写入“Milk”和“Eggs”，保存为 /Users/kai/list.txt",
    "写入“Milk”，换行后写入“Eggs”，保存为 /Users/kai/list.txt",
    "写入“Milk”和“Eggs”，然后“存储”为 /Users/kai/list.txt",
])
async def test_every_text_of_a_plain_list_is_needed(monkeypatch, words):
    assert (await ends(monkeypatch, words, LIST, "Milk", "Eggs")).type == "done"
    assert (await ends(monkeypatch, words, LIST, "Milk", "", "Eggs")).type == "done"
    for wrong in (["Milk"], ["Eggs"], ["MilkEggs"], ["Eggs", "Milk"], ["Milk", "eggs"], ["Milk", "Bread", "Eggs"],
                  ["Milk", "Eggs", "Bread"], ["Oat Milk", "Eggs"], ["Milk", "Eggs and more"]):
        end = await ends(monkeypatch, words, LIST, *wrong)
        assert end.type == "failed" and ("exact text" in end.fields["reason"] or end.fields["reason"].code == "failed.saveText")
    assert (await ends(monkeypatch, words, "/Users/kai/other.txt", "Milk", "Eggs")).type == "failed"


async def test_a_requested_line_break_is_needed_and_a_list_may_be_on_one_line(monkeypatch):
    listed = 'write "Milk" and "Eggs" and save it as /Users/kai/list.txt'
    for right in ("Milk and Eggs", "Milk, Eggs", "Milk Eggs"):
        assert (await ends(monkeypatch, listed, LIST, right)).type == "done"
    assert (await ends(monkeypatch, listed, LIST, "Milk or Eggs")).type == "failed"
    lines = 'write "Milk", on the next line "Eggs" and save it as /Users/kai/list.txt'
    assert (await ends(monkeypatch, lines, LIST, "Milk Eggs")).type == "failed"


@pytest.mark.parametrize("words,shown,on_main", [
    ('write "Eggs" below "Milk" and save it as /Users/kai/list.txt', ["Eggs", "Milk"], "failed"),
    ('write "Eggs" below "Milk" and save it as /Users/kai/list.txt', ["Eggs"], "done"),
    ('write "Eggs" on line 2 and "Milk" on line 1 and save it as /Users/kai/list.txt', ["Eggs", "Milk"], "failed"),
    ('write "Milk" or "Eggs" and save it as /Users/kai/list.txt', ["Milk", "Eggs"], "failed"),
    ("写入“hello”，然后“存储”为 /Users/kai/list.txt", ["hello"], "done"),
    ("写入“hello”，然后“存储”为 /Users/kai/list.txt", ["hello存储"], "failed"),
    ("写入“hello”和“存储”，保存为 /Users/kai/list.txt", ["hello"], "done"),
    ("写入“hello”，“存储为”/Users/kai/list.txt", ["hello"], "done"),
    ('write "hello" and "Save As" /Users/kai/list.txt', ["hello"], "done"),
    ("写入“hello”，“demo”作为文件名，保存为 /Users/kai/list.txt", ["hello"], "done"),
    ("写入“hello”，“demo”作为文件名，保存为 /Users/kai/list.txt", ["hello", "demo"], "failed"),
    ('write "hello", "Arial" font, and save it as /Users/kai/list.txt', ["hello"], "done"),
    ("写入“hello”，“宋体”字体，保存为 /Users/kai/list.txt", ["hello"], "done"),
    ('write "hello" and "demo" as the title, save it as /Users/kai/list.txt', ["hello"], "done"),
    ("写入“hello”，在“文稿”文件夹里保存为 /Users/kai/list.txt", ["hello"], "done"),
    ("写入“hello”，然后输入“a.txt”作为文件名，保存为 /Users/kai/list.txt", ["hello"], "done"),
    ('write "Hello", do not add "World", save it as /Users/kai/list.txt', ["Hello", "World"], "failed"),
    ('write "Hello", do not add "World", save it as /Users/kai/list.txt', ["Hello"], "done"),
    ('write "hello" in the font "Arial" and save it as /Users/kai/list.txt', ["oh hello there Arial bla"], "failed"),
    ('write "hello" in the font "Arial" and save it as /Users/kai/list.txt', ["hello"], "done"),
    ('write "Milk" and "Eggs" in the font "Arial" and save it as /Users/kai/list.txt', ["Milk"], "done"),
    ('write "Milk" and "Eggs", not "Bread", and save it as /Users/kai/list.txt', ["Milk", "Eggs"], "failed"),
    ('write "Saved at /Users/kai/list.txt" and save it as /Users/kai/list.txt', ["garbage"], "failed"),
    ('write "Saved at /Users/kai/list.txt" and save it as /Users/kai/list.txt', ["Saved at /Users/kai/list.txt"], "done"),
    ('open "TextEdit", write "hello" and save it as "/Users/kai/list.txt"', ["hello"], "done"),
    ('open "TextEdit", write "hello" and save it as "/Users/kai/list.txt"', ["hello hello"], "failed"),
    ("新建 /Users/kai/list.txt，写入 hello 并保存", ["Hello"], "failed"),
])
async def test_any_other_sentence_with_quotes_ends_as_on_main(monkeypatch, words, shown, on_main):
    assert (await ends(monkeypatch, words, LIST, *shown)).type == on_main


@pytest.mark.parametrize("folder", ["文稿", "文档", "下载", "桌面", "图片"])
async def test_a_full_path_right_after_a_word_for_document_is_checked(monkeypatch, folder):
    for path in ("/Users/kai/a.txt", "~/a.txt"):  # main fails the wrong ends of the first
        words = f"新建{folder}{path}，写入“hello”并保存"
        assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "hello")).type == "done"
        assert (await ends(monkeypatch, words, "/Users/kai/b.txt", "hello")).type == "failed"
        assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "Hello")).type == "failed"
        end, refused, _ = await replay(monkeypatch, DENIED.replace("demo.txt", "a.txt"), request=words)
        assert end.type == "failed" and end.fields["reason"].code == "failed.saveDenied" and refused


@pytest.mark.parametrize("mark", ["~", "+"])
async def test_changed_rows_of_a_two_line_text_are_read(monkeypatch, mark):
    monkeypatch.setenv("HOME", "/Users/kai")
    words = 'write "Milk" and "Eggs" and save it as ~/list.txt'

    def changed(*lines):
        tree = saved(LIST, *lines).replace("Tree: full", "Tree: diff").replace("\t2 text area", mark + "\t2 text area")
        return tree.replace("\t\tValue:", mark + "\t\tValue:").replace("\t\t| ", mark + "\t\t| ")

    assert (await replay(monkeypatch, changed("Milk", "Eggs"), request=words))[0].type == "done"
    assert (await replay(monkeypatch, changed("Milk", "Bread"), request=words))[0].type == "failed"


async def test_text_that_the_driver_puts_in_quotes(monkeypatch):
    words = 'write "Hello, world" and save it as /Users/kai/a.txt'
    assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "Hello, world")).type == "done"
    assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "Hello, World")).type == "failed"


@pytest.mark.parametrize("typed", ["~/Desktop/demo.txt", "/Users/kai/Desktop/demo.txt"])
def test_the_whole_home_path_is_no_filename(monkeypatch, typed):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", "/Users/kai")
    check = TextEditSave.requested("act", "Write “hello” and save it as ~/Desktop/demo.txt")
    check.saw(SHEET)
    assert "Cmd+Shift+G" in check.refusal(f'app.element(5).type_text("{typed}")')
    assert check.refusal('app.type_text("~/Desktop")') is None
    assert check.refusal(f'app.element(5).type_text("{typed}")'.ljust(16_000))
    flat = TextEditSave.requested("act", "Write “hello” and save it as ~/Desktop/demo.txt")
    flat.saw(saved("/Users/kai/Downloads/" + typed.replace("/", ":") + ".rtf", "hello"))
    assert "location" in flat.failure()


@pytest.mark.parametrize("value,right", [
    ("hello, world, Selection: 0:5, Actions: AXShowMenu", True), ('"hello, world"', True), ('"hello, world', False),
    ('"hello, \\q"', False), ("hello", False), ('""', False),
])
def test_the_editor_value_is_read_whole(monkeypatch, value, right):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", "写入“hello, world”并保存到 /Library/demo.txt")
    check.saw(SHEET)
    check.saw(RIGHT + "\t2 text area (text-input) Value: " + value + "\n")
    assert (check.failure() is None) is right


async def test_chinese_texts_need_no_space_between_them(monkeypatch):
    words = "写入“你好”和“世界”，保存为 /Users/kai/a.txt"
    assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "你好世界")).type == "done"
    assert (await ends(monkeypatch, words, "/Users/kai/a.txt", "你好")).type == "failed"


# Every request here is checked on main.
CHECKED = [
    REQUEST, 'Save "/Library/my file.txt" in TextEdit', 'In TextEdit write "hello" and save it as ~/Desktop/demo.txt',
    "写入“hello”，保存到~/Desktop/demo.txt。", "写入“hello”，保存到 桌面/demo.txt。", "写入“hello”，保存到桌面/项目/demo.txt。",
    "写入“hello”，保存到文档/opt/demo.txt。", "写入“hello”，保存到文稿/etc/demo.txt。", "写入“hello”，保存到下载/demo.txt。", "写入“hello”，保存到图片/demo.txt。",
    "新建文稿/Users/kai/a.txt，写入“hello”并保存", "新建文档~/a.txt，写入“hello”并保存", "写入“hello”，保存到:~/Desktop/demo.txt",
    "写入“hello”，保存到我的项目/demo.txt", "写入“hello”，保存到目录/demo.txt", 'write "hello" and save it as kai~/demo.txt',
    'write "hello" to ~/a.txt and save, not to /a.txt', 'write "hello" and save it to ~/Desktop as demo.txt',
    'write "hello" and save it as ~/desktop/demo.txt', "新建 /tmp/a.txt", 'write "/Users/kai/a.txt" and save it as /Users/kai/a.txt',
    'write "Saved at /Users/kai/a.txt" and save it as /Users/kai/a.txt', "写入“hello”和“存储”，保存为 /Users/kai/a.txt",
]


@pytest.mark.parametrize("request_text", CHECKED)
async def test_every_request_that_main_checks_stays_checked(monkeypatch, request_text):
    end = await ends(monkeypatch, request_text, "/Users/kai/Music/other.txt", "hello")
    assert end.type == "failed" and ("location" in end.fields["reason"] or end.fields["reason"].code == "failed.savePlace")
    name = re.search(r"[^/~]+\.txt", request_text)[0]
    end, refused, _ = await replay(monkeypatch, DENIED.replace("demo.txt", name), request=request_text)
    assert end.type == "failed" and (end.fields["reason"].code == "failed.saveDenied" or "permission" in end.fields["reason"])
    assert "denied this save" in refused


@pytest.mark.parametrize("pasted", ["“", "「", "写入“", "写入“a", "“，", " ", "\t", "\n", "/a ", "~/a", "/a.txtx ", "/a/", "桌面/", "/a.txt "])
def test_long_pasted_quotes_and_paths_are_read_once(monkeypatch, pasted):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    text = (pasted * 50_000)[:50_000]
    started = time.process_time()
    TextEditSave.requested("act", 'write "x" and save /a.txt ' + text)
    TextEditSave.requested("act", "保存 /b.txt 写入" + text)
    assert time.process_time() - started < 4  # reading on from each mark needs over 10 s


@pytest.mark.parametrize("pasted,end", [("/a ", " //x.txt"), ("/a ", "/.txt"), ("/usr/lib/a.so ", " https://x.org/a.txt")])
def test_a_list_of_paths_before_an_end_that_no_path_reaches_is_read_once(monkeypatch, pasted, end):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    started = time.process_time()
    TextEditSave.requested("act", 'write "x" and save ' + (pasted * 50_000)[:50_000] + end)
    assert time.process_time() - started < 2  # reading on from each path needs over 5 s


@pytest.mark.parametrize("words,path,shown", [
    ("“不闭合\n写入“hello”并保存到 /Users/kai/a.txt", "/Users/kai/a.txt", "hello"),
    ("写入“不闭合\n写入“hello”并保存到 /Users/kai/a.txt", "/Users/kai/a.txt", "hello"),
    ("写入“不闭合，内容为\n“hello”，保存到 /Users/kai/a.txt", "/Users/kai/a.txt", "hello"),
    ("写入“hello”，保存到 /Users/kai/a.txt。/b.txtx /c 之后“结束", "/Users/kai/a.txt", "hello"),
    ("写入“hello”，保存到 /Users/kai/a.TXT", "/Users/kai/a.TXT", "hello"),
    ("写入“hello”，保存到 /Users/kai/a.txt //x.txt", "/Users/kai/a.txt", "hello"),
    ("写入“hello”，保存到 /Users/kai/a.txtx/b.txt", "/Users/kai/a.txtx/b.txt", "hello"),
])
async def test_an_open_quote_or_a_near_path_hides_nothing(monkeypatch, words, path, shown):
    assert (await ends(monkeypatch, words, path, shown)).type == "done"
    assert (await ends(monkeypatch, words, path, "bye")).type == "failed"
    assert (await ends(monkeypatch, words, "/Users/kai/z.txt", shown)).type == "failed"
