"""The bridge's own sentences: English text for whoever reads it, with the code a page translates."""

import copy
import json
import re
from pathlib import Path

import pytest

from openskydive_bridge import protocol
from openskydive_bridge.arbiter import Arbiter, pause_button, user_input, voice_pause, voice_soft_hold
from openskydive_bridge.authorizer import YOU_MOVED
from openskydive_bridge.mapping import EventMapper
from openskydive_bridge.messages import Message, sentence_of
from openskydive_bridge.redact import Redactor
from openskydive_bridge.session import PAUSED_BY_USER, YOU_MOVED_WHILE_VOICE


def line(fields, keys=()):
    return json.loads(protocol.encode_event(protocol.Event("paused", fields), Redactor(keys).scrub))


def test_a_message_is_its_english_sentence_with_its_values():
    asked = Message("paused.clickedUnasked", text="'Pay'")
    assert asked == ("Paused: a step may have clicked 'Pay' (text on the screen), which you were not asked about. "
                     "Look at the app, then resume or stop.")
    assert (asked.code, asked.values) == ("paused.clickedUnasked", {"text": "'Pay'"})


def test_a_value_is_put_in_as_it_is():
    assert "{text} \\1" in Message("paused.clickedUnasked", text="{text} \\1")


@pytest.mark.parametrize("wrong", [lambda: Message("paused.unknown"), lambda: Message("paused.clickedUnasked")])
def test_an_unknown_code_or_a_missing_value_is_an_error_where_it_is_written(wrong):
    with pytest.raises(KeyError):
        wrong()


def test_a_copy_is_the_same_message():
    asked = Message("paused.clickedUnasked", text="x")
    for twin in (copy.copy(asked), copy.deepcopy(asked)):
        assert (twin, twin.code, twin.values) == (asked, asked.code, asked.values)


def test_the_line_has_the_sentence_and_says_which_one_it_is():
    sent = line({"task": "t1", "reason": Message("paused.byButton"), "resumable": True})
    assert sent["reason"] == "Paused" and sent["say"] == {"reason": {"code": "paused.byButton", "values": {}}}


def test_words_that_are_not_the_bridges_come_without_a_code():
    assert "say" not in line({"task": "t1", "reason": "The provider said no"})
    assert "say" not in line({"task": "t1", "reason": f"{Message('paused.byButton')}: and more"})


@pytest.mark.parametrize("secret", ["sk-secret-0123456789", "api_key=abcd1234efgh5678ijkl"])
def test_a_sentence_with_a_key_in_it_goes_without_its_code_and_values(secret):
    sent = line({"task": "t1", "reason": Message("paused.clickedUnasked", text=secret)}, ["sk-secret-0123456789"])
    assert secret not in json.dumps(sent) and "[redacted]" in sent["reason"] and "say" not in sent


@pytest.mark.parametrize(("signal", "code"), [
    (pause_button(PAUSED_BY_USER), "paused.byButton"), (user_input(YOU_MOVED), "paused.byHands"),
    (user_input(YOU_MOVED_WHILE_VOICE), "paused.byHandsDuringVoice"), (voice_pause(), "paused.byVoice"),
    (voice_soft_hold(), "paused.speaking"),
])
def test_every_pause_of_a_run_says_which_it_is(signal, code):
    said = []
    arbiter = Arbiter()
    arbiter.begin(lambda kind, **fields: said.append(line({"task": "t1", **fields})))
    assert arbiter.signal(signal)
    assert said[0]["say"]["reason"]["code"] == code


def test_the_agents_own_wait_says_so_too():
    [event] = EventMapper("t1").map("desktop_paused", {})
    assert line(event.fields)["say"]["reason"]["code"] == "paused.whileYouWork"


def test_a_message_in_another_goes_with_its_own_code():
    inner = Message("paused.clickedUnasked", text="x")
    sent = line({"task": "t1", "reason": Message("failed.modelRefused", said=inner)})
    assert sent["say"]["reason"]["values"] == {"said": {"code": "paused.clickedUnasked", "values": {"text": "x"}}}
    assert str(inner) in sent["reason"]


def test_a_message_can_be_said_in_the_language_spoken_and_keeps_its_code():
    said = Message("paused.clickedUnasked", text="x").worded("任务已暂停")
    assert (said, said.code, said.values) == ("任务已暂停", "paused.clickedUnasked", {"text": "x"})
    for twin in (copy.copy(said), copy.deepcopy(said)):
        assert (twin, twin.code, twin.values) == (said, said.code, said.values)


def test_an_error_made_with_a_message_gives_it_back_and_any_other_gives_its_text():
    asked = Message("paused.byButton")
    assert sentence_of(ValueError(asked)) is asked
    assert [sentence_of(error) for error in (ValueError("no"), ValueError(), OSError(2, "gone"))] == ["no", "", "[Errno 2] gone"]


def message_in(say):
    return Message(say["code"], **{name: message_in(value) if isinstance(value, dict) else value for name, value in say["values"].items()})


def test_the_examples_of_the_protocol_say_what_their_codes_mean():
    fixtures = (Path(__file__).parents[2] / "protocol" / "fixtures.jsonl").read_text(encoding="utf-8").splitlines()
    coded = [(event[field], say) for event in map(json.loads, fixtures) for field, say in event.get("say", {}).items()
             if not say["code"].startswith(("core.", "bar."))]  # those are the app's (src/i18n)
    assert coded and all(message_in(say) == text for text, say in coded if not re.search("[\u4e00-\u9fff]", text))  # those are as spoken


@pytest.mark.parametrize(("say", "kept"), [
    ({"reason": {"code": "core.task.callerLeft", "values": {}}}, True), (None, False), ("x", False), ({"reason": {"code": 5, "values": {}}}, False),
    ({"reason": {"code": "core.task.callerLeft"}}, False), ({"reason": None}, False), ({}, False),
])
def test_a_task_the_app_ends_says_so_in_the_apps_sentence_and_with_its_code(say, kept):
    stop = {"dir": "command", "type": "stop", "task": "t1", "reason": "The agent left."} | ({} if say is None else {"say": say})
    said = protocol.parse_command(json.dumps(stop)).said("reason")
    sent = line({"task": "t1", "reason": said, "resumable": True})
    assert sent["reason"] == "The agent left." and sent.get("say") == (say if kept else None)


def test_a_command_without_the_text_says_nothing():
    assert protocol.parse_command('{"dir":"command","type":"stop","task":"t1"}').said("reason") is None


def test_a_sentence_within_another_leaves_its_full_stop_to_the_mark_that_follows():
    busy = Message("failed.busy")
    assert Message("ask.question", step=busy) == "The model is busy right now. Try again in a moment?"
    assert Message("voiceOff.deviceFailed", why=busy) == ("Cloud voice stopped: The model is busy right now. Try again in a moment. "
                                                         "Check audio devices, then turn Cloud voice on again.")


@pytest.mark.parametrize("folder, named", [
    (r"D:\Claude\osd-sim-1zo0um6g\测试文件夹", "测试文件夹"), (r"~\Documents\2026 Q4", "2026 Q4"), ("/home/me/notes/", "notes"),
    ("D:\\", "D:\\"), ("~", "~"), ("Downloads", "Downloads")])
@pytest.mark.parametrize("code", ["ask.deletesForGood", "ask.deletesNoBin", "ask.deletesToBin"])
def test_aloud_a_folder_goes_by_its_own_name_and_the_rest_stays(code, folder, named):
    item = Message("ask.deletedFolder", name=r"a\b 旧资料")
    question = Message(code, item=item, folder=folder)
    assert folder in question and str(item) in question
    assert question.aloud == Message(code, item=item, folder=named) and str(item) in question.aloud


def test_aloud_a_sentence_in_the_spoken_language_and_one_without_a_folder_are_as_they_are():
    worded = Message("ask.deletesForGood", item="a.txt", folder=r"C:\x\y").worded(r"永久删除 C:\x\y 里的 a.txt?")
    assert worded.aloud == worded
    question = Message("ask.question", step=r"Run del C:\x\y\a.txt")
    assert question.aloud == question
