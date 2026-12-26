"""Overwriting a file and closing without saving are asked about; find and replace is not."""

import pytest

from openskydive_bridge.gate import needs_confirmation, risky_element, risky_words

CLICK = 'computer.app("Files").element(5).click()'


@pytest.mark.parametrize("name", [
    "Overwrite", "Overwrite All", "Yes, overwrite", "Replace the file in the destination", "Replace existing file",
    "Replace files", "Don't Save", "Don’t save", "Do not save", "Close without saving", "Replace existing",
    "覆盖", "全部覆盖", "替换目标中的文件", "替换文件", "替换现有文件", "替换同名文件", "不保存", "不保存(N)",
    "覆寫", "覆蓋檔案", "取代目的地中的檔案", "不儲存", "不存储", "覆盖并继续",
])
def test_a_button_that_overwrites_or_drops_changes_is_asked_about(name):
    assert risky_element(f"button {name}") and needs_confirmation("Go on", CLICK, label=f"button {name}")


@pytest.mark.parametrize("name", [
    "Replace", "Replace All", "Find and Replace", "Replace in Files", "Replace with", "Find Next", "Save", "Save As",
    "Replace existing text", "Replace File Name", "替换文档中的文字", "替换现有文字", "替换文件名",
    "替换", "全部替换", "查找和替换", "替换为", "替换(R)", "取代", "全部取代", "保存", "另存为", "覆盖率", "覆盖范围",
])
def test_find_and_replace_and_saving_are_not(name):
    assert not risky_element(f"button {name}")


@pytest.mark.parametrize("label", ["row Overwrite policy.docx", "list item 覆盖说明.docx", "cell 不保存", "行 替换文件"])
def test_a_row_that_lists_something_named_so_is_not(label):
    assert not risky_element(label)


def test_text_that_is_only_shown_is_not():
    assert not risky_element("text Do you want to overwrite it?") and not risky_element("文本 要覆盖它吗?")


@pytest.mark.parametrize("title, asked", [
    ("Click Yes to overwrite the existing file", True), ("Replace the file in the destination", True),
    ("Close Notepad and don't save", True), ("覆盖已有的文件", True), ("关闭记事本，不保存", True),
    ("Replace cat with dog", False), ("把 A 替换为 B", False), ("Save the file", False), ("查看代码覆盖率", False),
    ("覆盖", True), ("覆盖旧版本", True), ("要覆盖它吗", True), ("Close without saving", True),
    ("写一份覆盖三个城市的计划", False), ("活动覆盖全国 30 个城市", False), ("替换文档中的旧日期", False),
    ("Replace the file name", False), ("Replace the document's title", False), ("Replace existing text", False)])
def test_the_title_counts_too(title, asked):
    """The Windows question about an existing file has only Yes and No."""
    assert risky_words(title) is asked and needs_confirmation(title, CLICK) is asked


def test_a_button_named_in_the_code_counts():
    assert needs_confirmation("Go on", "app.element('Don\\'t Save').click()")
    assert not needs_confirmation("Write the plan", 'app.type_text("活动覆盖全国 30 个城市")')


def test_the_driver_s_own_word_for_typing_over_a_field_is_not():
    assert not needs_confirmation("Type the name", 'computer.app("Files").element(5).type_text("Ada", replace=True)')
