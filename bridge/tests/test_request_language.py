"""The request's language, named in the preamble: a model told only "the same language as the request below" wrote
the titles and the answer of English requests in Chinese (Windows report 12-22, finding 3; GPU box 12-22: qwen4-35b-a3b,
the first title in Chinese 9 of 12 times; with the language named, 0 of 16)."""

import pytest

from openskydive_bridge.preamble import mode_preamble, with_preamble
from openskydive_bridge.request_language import language_of


@pytest.mark.parametrize("text, language", [
    ("Open Notepad and write: tomorrow meeting at 3 p.m.", "English"),
    ("In the text editor window showing notes.txt, change the eggs from 12 to 6, then save the file.", "English"),
    ("Compute 12 times 7 in Calculator.", "English"),
    ("在 Google Chrome 里打开的工单收件箱中，把所有未读工单勾选上，然后点“归档”。", "Chinese"),
    ("打开记事本，写上明天下午三点开会", "Chinese"),
    ("メモ帳を開いて、明日の会議と書いて", "Japanese"),
    ("메모장을 열고 내일 회의라고 써 줘", "Korean"),
])
def test_a_request_s_language_is_read_from_its_own_text(text, language):
    assert language_of(text) == language


@pytest.mark.parametrize("text", [
    "Ouvre le Bloc-notes et écris : réunion demain à 15 h.",  # Latin letters, not English: not named
    "Abre el Bloc de notas y escribe: reunión mañana",
    "Notepad",  # one word: no telling
    "",
    "12 * 7",
])
def test_a_language_it_cannot_tell_is_not_named(text):
    assert language_of(text) is None


def test_an_english_request_is_told_to_answer_in_english():
    text = with_preamble("act", "Open Notepad and write: tomorrow meeting at 3 p.m.")
    before, _, request = text.rpartition("\n\n")
    assert request == "Open Notepad and write: tomorrow meeting at 3 p.m."
    assert before.endswith("The request below is written in English: write every title and reply in English, "
                           "even where your other instructions use another language.")
    assert "same language as the request" not in before


def test_a_chinese_request_is_told_to_answer_in_chinese():
    assert "written in Chinese: write every title and reply in Chinese" in with_preamble("act", "打开记事本，写上明天开会")


def test_the_language_is_the_request_s_not_its_notes():
    """The app's notes go with the request and may be in another language: the language is read from the request."""
    text = with_preamble("act", "Notes for Notepad: 用中文写日期\n\nOpen Notepad and write the date",
                         request="Open Notepad and write the date")
    assert "written in English" in text


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
def test_a_request_in_a_language_it_cannot_tell_keeps_the_same_language_rule(mode):
    text = with_preamble(mode, "Ouvre le Bloc-notes et écris la date")
    assert text == mode_preamble(mode) + "\n\nOuvre le Bloc-notes et écris la date"
    assert "same language as the request" in text


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
@pytest.mark.parametrize("request_text", ["Compute 12 times 7 in Calculator.", "打开记事本，写上明天开会", "Ouvre le Bloc-notes"])
def test_the_live_brain_still_takes_the_preamble_off_whatever_language_it_names(mode, request_text):
    from openskydive_bridge.live_brain import request_of
    assert request_of(with_preamble(mode, request_text)).endswith(request_text)
    assert "write every title and reply" not in request_of(with_preamble(mode, request_text))
