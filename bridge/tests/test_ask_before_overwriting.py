"""Overwriting a file and closing without saving are asked about; find and replace is not."""

import pytest

from openskydive_bridge.gate import needs_confirmation, risky_element, risky_words

CLICK = 'computer.app("Files").element(5).click()'


@pytest.mark.parametrize("name", [
    "Overwrite", "Overwrite All", "Yes, overwrite", "Replace the file in the destination", "Replace existing file",
    "Replace files", "Don't Save", "Don’t save", "Do not save",
    "覆盖", "全部覆盖", "替换目标中的文件", "替换文件", "替换现有文件", "替换同名文件", "不保存", "不保存(N)",
    "覆寫", "覆蓋檔案", "取代目的地中的檔案", "不儲存",
])
def test_a_button_that_overwrites_or_drops_changes_is_asked_about(name):
    assert risky_element(f"button {name}") and needs_confirmation("Go on", CLICK, label=f"button {name}")


@pytest.mark.parametrize("name", [
    "Replace", "Replace All", "Find and Replace", "Replace in Files", "Replace with", "Find Next", "Save", "Save As",
    "替换", "全部替换", "查找和替换", "替换为", "替换(R)", "取代", "全部取代", "保存", "另存为", "覆盖率", "覆盖范围",
])
def test_find_and_replace_and_saving_are_not(name):
    assert not risky_element(f"button {name}")


def test_text_that_is_only_shown_is_not():
    assert not risky_element("text Do you want to overwrite it?") and not risky_element("文本 要覆盖它吗?")


@pytest.mark.parametrize("title, asked", [
    ("Click Yes to overwrite the existing file", True), ("Replace the file in the destination", True),
    ("Close Notepad and don't save", True), ("覆盖已有的文件", True), ("关闭记事本，不保存", True),
    ("Replace cat with dog", False), ("把 A 替换为 B", False), ("Save the file", False), ("查看代码覆盖率", False)])
def test_the_title_counts_too(title, asked):
    """The Windows question about an existing file has only Yes and No."""
    assert risky_words(title) is asked and needs_confirmation(title, CLICK) is asked


def test_the_driver_s_own_word_for_typing_over_a_field_is_not():
    assert not needs_confirmation("Type the name", 'computer.app("Files").element(5).type_text("Ada", replace=True)')
