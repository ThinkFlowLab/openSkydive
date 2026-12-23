"""The one table (RFC v2 step 3, 2026-12-21): state x the ear's kind, with the user's words as evidence."""
import pytest

from openskydive_bridge.voice_decide import (ANSWER, ASK_WHICH, CANCEL_QUEUED, DEFAULT, EXIT, NOTHING, PAUSE, QUEUE,
                                             RELEASE, REQUEST, RESUME, STEER, Heard, State, decide, grounded, whole)

IDLE = State()
RUNNING = State(running=True)
VOICE_PAUSED = State(running=True, voice_paused=True, paused_at_start=True)
HANDS_PAUSED = State(running=True, other_paused=True, paused_at_start=True)
CARD = State(running=True, card=True)


def said(kind, words, **more):
    return Heard(kind=kind, evidence=more.pop("evidence", words), transcript=words, **more)


@pytest.mark.parametrize("evidence, transcript, ok", [
    ("批准粘贴", "批准粘贴。", True), ("可以", "嗯，可以", True), ("go ahead", "Yes, go ahead!", True),
    ("可以", "不可以吗", True),  # grounded is only "was it said": the ear judges the meaning
    ("用计算器算一下13乘以8", "用计算器计算13乘以8", True),
    ("算一下十三乘八", "计算13×8", True),
    ("算一下13乘8", "计算13×9", False),
    ("不要算一下13乘8", "计算13×8", False),
    ("算一下13乘8", "不要计算13×8", False),
    ("14乘以8", "先别计算14×8", False),
    ("打开乘车码", "不要付款，只打开乘车码", True),
    ("13乘8", "计算负十三乘八", False),
    ("13乘8", "计算-13×8", False), ("13乘8", "计算1.3×8", False),
    ("13乘8", "计算− 13×8", False), ("13乘8", "计算13×-8", False),
    ("算一下13元", "计算13元", False),
    ("计算十四乘以八", "请用计算器计算14×8。", True),
    ("14 × 8", "计算14 乘 8", True),
    ("14乘以8", "14×80", False), ("14乘8", "114×8", False),
    ("14乘以8", "14除以8", False), ("乘车", "×车", False),
    ("转账140元", "转账14元", False), ("账号0123", "账号123", False),
    ("可以", "粘贴", False), ("", "可以", False), ("可以", "", False)])
def test_grounded_is_whether_the_quoted_words_were_said(evidence, transcript, ok):
    assert grounded(evidence, transcript) is ok


@pytest.mark.parametrize("heard, state, action", [
    # a stop is a pause; the task ends only on an exit said while paused (the user's decision)
    (said("stop", "不做了"), RUNNING, PAUSE),
    (said("stop", "退出吧"), VOICE_PAUSED, EXIT),
    (said("stop", "退出吧"), HANDS_PAUSED, EXIT),
    (said("stop", "退出吧", evidence="结束任务"), VOICE_PAUSED, PAUSE),  # not said: no exit
    (said("stop", "不做了"), IDLE, NOTHING),
    (said("pause", "等一下"), RUNNING, PAUSE),
    # going on: by the ear, with the user's words, only from a voice pause
    (said("resume", "好了，没问题了，你继续做吧"), VOICE_PAUSED, RESUME),
    (said("resume", "好了，没问题了，你继续做吧", evidence="你继续做吧"), VOICE_PAUSED, DEFAULT),  # a part: no (B2)
    (said("resume", "继续", evidence="go on"), VOICE_PAUSED, DEFAULT),
    (said("resume", "继续"), HANDS_PAUSED, DEFAULT),
    (said("resume", "继续"), RUNNING, RELEASE),
    # changes and requests
    (said("change", "改成发给李四"), RUNNING, STEER),
    (said("change", "改成发给李四"), VOICE_PAUSED, STEER),
    (said("change", "改成发给李四", evidence="发给王五"), RUNNING, DEFAULT),
    (said("change", "点那个", needs_which=True), RUNNING, ASK_WHICH),
    (said("change", "打开计算器"), IDLE, REQUEST),
    (said("request", "打开计算器"), IDLE, REQUEST),
    (said("request", "打开计算器"), RUNNING, QUEUE),
    # answers: by the ear, with the user's words, for the question on screen
    (said("answer", "批准粘贴", answer="allow"), CARD, ANSWER),
    (said("answer", "嗯，可以", answer="allow"), CARD, ANSWER),
    (said("answer", "跳过", answer="deny"), CARD, ANSWER),
    (said("answer", "批准粘贴", answer="allow", evidence="可以"), CARD, DEFAULT),
    (said("answer", "批准粘贴", answer=None), CARD, DEFAULT),
    (said("answer", "可以", answer="allow"), RUNNING, DEFAULT),
    (said("answer", "可以", answer="allow"), IDLE, NOTHING),
    # the rest
    (said("cancel_queued", "那个不要了"), State(running=True, queued=True), CANCEL_QUEUED),
    (said("cancel_queued", "那个不要了"), RUNNING, PAUSE),  # nothing queued: it takes back the running task
    (said("ack", "嗯"), RUNNING, RELEASE),
    (said("question", "现在做到哪了？"), RUNNING, DEFAULT),
    (said("question", "现在几点？"), IDLE, NOTHING),
    (said("chat", "今天天气不错"), RUNNING, DEFAULT),
    (said("unclear", "呃那个"), RUNNING, DEFAULT),
    # no call: released only on positive evidence of no speech
    (Heard(), RUNNING, DEFAULT),
    (Heard(no_speech=True), RUNNING, RELEASE),
    (Heard(unsent_noise=True), RUNNING, RELEASE),
    (Heard(transcript="打开设置", no_speech=True), RUNNING, DEFAULT),
    (Heard(transcript="打开设置"), IDLE, NOTHING),
])
def test_the_table(heard, state, action):
    assert decide(heard, state)[0] == action


# Review of steps 2-6: an exit needs the task paused when the sentence began; an ack needs its words said.
def test_a_stop_said_while_the_task_ran_is_a_pause_though_it_paused_meanwhile():
    paused_since = State(running=True, voice_paused=True, paused_at_start=False)
    assert decide(said("stop", "不做了"), paused_since)[0] == PAUSE


def test_an_ack_the_user_did_not_say_is_the_default():
    assert decide(said("ack", "改成发给李四", evidence="嗯"), RUNNING)[0] == DEFAULT



# The user's decision (2026-12-21): a pause your hands made goes on by the ear's resume with your words.
def test_a_hands_pause_goes_on_by_the_ears_resume_with_the_users_words():
    hands = State(running=True, hands_paused=True, paused_at_start=True)
    assert decide(said("resume", "继续"), hands)[0] == RESUME
    assert decide(said("resume", "继续", evidence="go on"), hands)[0] == DEFAULT
    assert decide(said("stop", "不做了"), hands)[0] == EXIT


# The user's rule (2026-12-22): speech that began while the app played audio is no answer and no approval.
def test_an_answer_begun_over_the_apps_own_audio_answers_nothing():
    card = State(running=True, card=True, echo=True)
    assert decide(said("answer", "好", answer="allow"), card) == (DEFAULT, "echo")



# The user's decision (2026-12-22, "改成整句检查"): an answer, a resume and an exit rest on the whole sentence, and
# never on a question. Part of a sentence is no answer ("不可以" quoted as "可以").
@pytest.mark.parametrize("words, evidence, ok", [
    ("可以。", "可以", True), ("批准粘贴", "批准粘贴", True),
    ("不可以", "可以", False), ("可以吗？", "可以吗", False), ("好像不太对", "好", False),
    ("这个是干什么的", "的", False),
])
def test_a_card_answer_is_the_whole_sentence_and_no_question(words, evidence, ok):
    action = decide(said("answer", words, answer="allow", evidence=evidence), CARD)[0]
    assert (action == ANSWER) is ok


@pytest.mark.parametrize("words, evidence, ok", [
    ("继续", "继续", True), ("继续。", "继续", True), ("先不要继续", "继续", False), ("可以继续吗？", "可以继续吗", False),
])
def test_a_resume_is_the_whole_sentence_and_no_question(words, evidence, ok):
    assert (decide(said("resume", words, evidence=evidence), VOICE_PAUSED)[0] == RESUME) is ok


def test_an_exit_a_later_sentence_overtook_only_holds():
    assert decide(said("stop", "不做了"), State(running=True, voice_paused=True, overtaken=True))[0] == PAUSE


def test_an_exit_is_the_whole_sentence():
    assert decide(said("stop", "不做了"), VOICE_PAUSED)[0] == EXIT
    assert decide(said("stop", "先别说不做了", evidence="不做了"), VOICE_PAUSED)[0] == PAUSE


# Re-review B-1 (2026-12-22): within the app's own audio, a resume and an exit are no decision either; a pause is.
def test_a_resume_or_an_exit_begun_over_the_apps_own_audio_decides_nothing():
    over = State(running=True, voice_paused=True, echo=True)
    assert decide(said("resume", "继续"), over)[0] == DEFAULT
    assert decide(said("stop", "退出"), over)[0] == PAUSE
    assert decide(said("pause", "停"), State(running=True, echo=True))[0] == PAUSE


# Re-review S-2 (2026-12-22): what this computer heard must agree for an answer and an exit too, as for a resume (#289).
@pytest.mark.parametrize("local, cloud", [("不可以", "可以"), ("可以吗", "可以"), ("先别允许", "允许")])
def test_an_answer_this_computer_heard_otherwise_answers_nothing(local, cloud):
    assert decide(said("answer", cloud, answer="allow", local=local), CARD)[0] == DEFAULT


def test_an_answer_this_computer_heard_less_of_still_answers():
    assert decide(said("answer", "可以", answer="allow", local="可"), CARD)[0] == ANSWER


def test_an_exit_this_computer_heard_otherwise_only_holds():
    assert decide(said("stop", "退出", local="先别退出"), VOICE_PAUSED)[0] == PAUSE
    assert decide(said("stop", "退出", local="退出"), VOICE_PAUSED)[0] == EXIT


@pytest.mark.parametrize("words", ["¿Puedo?", "موافق؟", "可以吗？", "ok﹖"])
def test_a_question_in_any_script_answers_no_card(words):
    assert decide(said("answer", words, answer="allow"), CARD)[0] == DEFAULT


# The user's decision (2026-12-22): GPT Realtime's transcriber wrote "繼續" while the ear quoted "继续" (3 of 3 live),
# so a spoken go-on never matched. Traditional and simplified characters are one for the whole-sentence check only.
@pytest.mark.parametrize("evidence, transcript", [("继续", "繼續"), ("繼續", "继续"), ("先不要继续", "先不要繼續")])
def test_traditional_and_simplified_characters_are_the_same_words(evidence, transcript):
    assert whole(evidence, transcript)


def test_a_resume_heard_in_traditional_characters_goes_on():
    assert decide(said("resume", "繼續", evidence="继续"), VOICE_PAUSED)[0] == RESUME
    assert decide(said("resume", "繼續", evidence="继续", local="继续"), VOICE_PAUSED)[0] == RESUME


def test_a_quiet_sentence_cannot_allow_or_go_on_but_can_deny():  # #294
    quiet = State(running=True, card=True, voice_paused=True, quiet=True)
    assert decide(said("answer", "确认", answer="allow"), quiet)[0] == DEFAULT
    assert decide(said("answer", "不要", answer="deny"), quiet)[0] == ANSWER
    assert decide(said("resume", "继续"), State(running=True, voice_paused=True, quiet=True))[0] == DEFAULT


# No cloud transcript came: a resume goes on when the ear's quote is all that this computer heard (the user's decision,
# 2026-12-23: "continue" was refused three times running, understood by both).
HANDS_BEFORE = State(running=True, hands_paused=True, paused_at_start=True)


@pytest.mark.parametrize("evidence, local, state, action", [
    ("continue", "CONTINUE", HANDS_BEFORE, RESUME),
    ("继续", "继续", VOICE_PAUSED, RESUME),
    ("continue", "CONTINU", VOICE_PAUSED, DEFAULT),  # cut off here: not the same words
    ("continue", "DON'T CONTINUE", VOICE_PAUSED, DEFAULT),
    ("继续", "可以继续吗？", VOICE_PAUSED, DEFAULT),
    ("continue", "CONTINUE?", VOICE_PAUSED, DEFAULT),
    ("Continue?", "CONTINUE", VOICE_PAUSED, DEFAULT),  # the recognizer writes no question mark: the quote has it
    ("continue", "", VOICE_PAUSED, DEFAULT),  # one hearing alone
    ("", "CONTINUE", VOICE_PAUSED, DEFAULT),
    ("continue", "CONTINUE", HANDS_PAUSED, DEFAULT),  # the pause button, or hands after the sentence began
    ("continue", "CONTINUE", State(running=True, voice_paused=True, quiet=True), DEFAULT),
    ("continue", "CONTINUE", State(running=True, voice_paused=True, echo=True), DEFAULT),
])
def test_a_resume_with_no_transcript_needs_both_hearings_to_agree(evidence, local, state, action):
    assert decide(Heard(kind="resume", evidence=evidence, local=local), state)[0] == action


@pytest.mark.parametrize("kind, state", [("answer", CARD), ("stop", VOICE_PAUSED), ("change", RUNNING)])
def test_nothing_but_a_resume_goes_by_this_computers_hearing(kind, state):
    heard = Heard(kind=kind, evidence="yes", local="YES", answer="allow")
    assert decide(heard, state)[0] in (DEFAULT, PAUSE)
