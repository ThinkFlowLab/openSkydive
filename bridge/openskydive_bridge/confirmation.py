"""Asking the user before a risky step, and matching answers to questions."""

import asyncio
import re
from itertools import count

from .gate import risky_cjk_words

PLAIN_QUESTION = "Continue?"
PLAIN_ALLOW = "Allow"
TAKE_OVER = "Take over your mouse and keyboard"
TAKE_OVER_ALLOW = "Take over"

# Risky verbs as step titles often carry them, and as a question should.
_INSTRUCTIONS = {
    "sending": "Send",
    "deleting": "Delete",
    "paying": "Pay",
    "submitting": "Submit",
    "purchasing": "Purchase",
    "buying": "Buy",
    "entering": "Enter",
    "typing": "Type",
    "emptying": "Empty",
    "removing": "Remove",
    "posting": "Post",
    "publishing": "Publish",
    "transferring": "Transfer",
    "confirming": "Confirm",
}


# Chinese, Japanese and Korean titles have no first word that is their verb: Chinese often starts with it, the others
# end with it. These name steps that are not risky; gate.py has the risky words.
_CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_KANA_OR_HANGUL = re.compile("[\u3040-\u30ff\uac00-\ud7af]")
_FIRST = ("点击", "點擊", "单击", "双击", "打开", "打開", "关闭", "關閉", "输入", "輸入", "填写", "填寫", "选择", "選擇",
          "保存", "儲存", "复制", "複製", "粘贴", "移动", "上传", "下载", "安装", "确认", "切换", "搜索", "新建", "创建",
          "添加", "清空", "取消", "登录", "回复", "转发", "分享", "导出")
_LAST = ("クリック", "入力", "選択", "保存", "コピー", "追加", "変更", "確認", "開く", "閉じる", "押す",
         "클릭", "입력", "선택", "저장", "복사", "추가", "변경", "확인", "열기", "닫기", "누르기")
_PLEASE = re.compile("^(?:请|請)")
# After these a Chinese verb is part of a name: "发送按钮" is the Send button, "发送失败的邮件" a message.
_NAMES = "(?!按[钮鈕]|键|的|页|頁|栏|框|记录|列表|历史|方式|金额|状态|设置|失败|成功|完成|[后後前时時中])"
_ENDINGS = "(?:する|します|して(?:ください)?|하기|합니다|하세요|해 ?주세요)?$"


def _cjk_verb(title: str) -> str:
    """The one verb of a Chinese, Japanese or Korean title, or "" when it is not plain or a second risky word is there."""
    text = _PLEASE.sub("", title.rstrip("。．.!！?？… "))
    risky = risky_cjk_words(text)
    if _KANA_OR_HANGUL.search(text):
        found = re.search(f"({'|'.join((*risky, *_LAST))}){_ENDINGS}", text)
    else:
        verbs = "|".join((*risky, *_FIRST))
        # "把…发送给…" and "将…删除": the verb comes after its object.
        found = re.match(f"({verbs}){_NAMES}|[把将將].+?(?<![已未待])({verbs})(?:[给給到至]|$)", text)
    verb = next(filter(None, found.groups()), "") if found else ""
    return verb if risky <= {verb} else ""


def _verb_and_rest(title: str) -> tuple[str, str]:
    """The title's first word, reworded as an instruction if it is a known -ing form, and what follows it."""
    first, _, rest = title.strip().partition(" ")
    return _INSTRUCTIONS.get(first.lower(), first), rest.strip()


def question_for(title: str) -> str:
    """The step title turned into a question, such as "Send the reply?"."""
    text = " ".join(_verb_and_rest(title)).rstrip(".!?… ").strip()
    return f"{text}?" if text else PLAIN_QUESTION


def take_over_question(title: str, keys_into: str | None = None) -> str:
    """Asking for your mouse and keyboard for this step, such as "Take over your mouse and keyboard to click Save?".

    keys_into: the app in front, for a step whose keys go to whichever app that is.
    """
    text = " ".join(_verb_and_rest(title)).rstrip(".!?… ").strip()
    question = f"{TAKE_OVER} to {text[0].lower()}{text[1:]}?" if text else f"{TAKE_OVER}?"
    if keys_into:
        question += f" The keys go to {keys_into}, the app in front now."
    return question


def allow_label(title: str) -> str:
    """The word on the button that lets the step run: its verb, or a plain one when a title has none to tell apart."""
    verb, _ = _verb_and_rest(title)
    if _CJK.search(verb):
        return _cjk_verb(title.strip()) or PLAIN_ALLOW
    return verb.capitalize() if verb else PLAIN_ALLOW


# What the model is told of a call a new instruction withdrew, in every mode: not run, and why.
STEERED_NOTE = "Not run: the user gave a new instruction, which comes next. Read it before acting again."


class Confirmations:
    """Open questions, each waiting for the answer that carries its id."""

    def __init__(self):
        self._ids = count(1)
        self._open: dict[str, asyncio.Future[bool]] = {}
        self.withdrawals = 0  # how many times questions were withdrawn, asked or not yet (``withdraw``)

    def open(self) -> tuple[str, "asyncio.Future[bool]"]:
        request_id = f"c{next(self._ids)}"
        answer = asyncio.get_running_loop().create_future()
        self._open[request_id] = answer
        answer.add_done_callback(lambda _: self._open.pop(request_id, None))
        return request_id, answer

    @property
    def waiting(self) -> bool:
        """Whether a question is on screen now."""
        return bool(self._open)

    def withdraw(self) -> int:
        """Answer every open question no: what it asked about was planned for an instruction that changed.
        How many there were; an answer that comes for one later does nothing. A call that began before this and
        has not run yet (one waiting out a pause, before or after its question) is not asked about or run either
        (``withdrawals``, read by the Authorizer)."""
        self.withdrawals += 1
        open_now = [pending for pending in self._open.values() if not pending.done()]
        for pending in open_now:
            pending.set_result(False)
        return len(open_now)

    def pending(self, request_id: str) -> "asyncio.Future[bool] | None":
        """The answer an open question waits for, or None once it is answered or withdrawn (or never was)."""
        pending = self._open.get(request_id)
        return pending if pending is not None and not pending.done() else None

    def answer(self, request_id: str, allow: bool) -> None:
        pending = self._open.get(request_id)
        if pending is not None and not pending.done():
            pending.set_result(allow)
