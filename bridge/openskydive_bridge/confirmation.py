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


# A Chinese, Japanese or Korean title names its button only in the shapes below, with one of gate.py's risky words as
# its verb. Every other one gets the plain word: a missing name costs little, a wrong one hides what the step does.
_CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uff66-\uff9f]")
# After these a Chinese verb is part of a name: "发送按钮" is the Send button, "支付宝" an app.
_NAMES = ("按钮|按鈕|键|鍵|的|页|頁|栏|框|记录|列表|历史|方式|金额|状态|设置|时|前|中"
          "|宝|寶|人|者|码|碼|数量|信息|结果|箱|清单|链接|地址|日期|法")
# Another step, or a word that turns this one round, anywhere in a Chinese title.
_ANOTHER = (
    "并|並|然后|然後|再|后|後|且|同时|以及|[，；、,;]|不|未|没|沒|无|無|勿|别|別|被|失败|失敗|成功|完成"
    "|打开|打開|关闭|關閉|关掉|点击|點擊|单击|双击|查看|查询|显示|展示|阅读|刷新|搜索|选择|選擇|输入|輸入|填写|填寫"
    "|修改|更改|改为|改成|调整|切换|标记|保存|儲存|复制|複製|备份|恢复|恢復|撤|取消|确认|確認|确定|確定|处理"
    "|新建|创建|添加|加入|移动|移動|移到|移除|移走|清空|清除|清理|删掉|归档|覆盖|重置|格式化|卸载|安装|安裝|运行|执行"
    "|下载|下載|上传|上傳|导出|导入|分享|回复|回覆|转发|轉發|转给|转钱|抄送|推送|发给|发出|汇款|匯款|付钱|结账|结算"
    "|登录|登入|退出|注销|作废")


def _cjk_verb(title: str) -> str:
    """The verb of a Chinese title that begins with it, or of a Japanese or Korean one that ends with an object and it;
    "" when the title has another shape or may name another step."""
    text = title.rstrip("。．.!！?？… ")
    risky = risky_cjk_words(text)
    if len(risky) != 1:
        return ""
    [verb] = risky
    shapes = (
        f"[请請]? *{verb}(?!{_NAMES})(?!.*(?:{_ANOTHER}))[^\u3040-\u30ff\uac00-\ud7af]*",
        f"[^をてでず]*を{verb}(?:する|します|してください)?",
        f"(?:(?![을를고후서며] ).)*[을를] {verb}(?:하기|합니다|하세요|해 ?주세요)?",
    )
    return verb if any(re.fullmatch(shape, text) for shape in shapes) else ""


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
    """The word on the button that lets the step run: its verb, or a plain one when that is not certain."""
    if _CJK.search(title):
        return _cjk_verb(title.strip()) or PLAIN_ALLOW
    verb, _ = _verb_and_rest(title)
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
