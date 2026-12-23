"""What the person's words say about saving, submitting, sending and overwriting.

A plain command allows an action and a recognised ban forbids it. Everything else that names an action (a condition, a
question, a hold, a title or a path) is only ``named``: the person is asked before it.
"""
import re
from collections.abc import Iterator
from typing import NamedTuple

ACTIONS = {
    "save": r'保存|另存为|存储|\bsave\b',
    "submit": r'提交|\bsubmit\b',
    "send": r'发送|\bsend\b',
    "overwrite": r'覆盖|\boverwrite\b',
}
_NAMED = {
    "save": r'保存|另存为|存储|\bsav(?:e|ing)\b',
    "submit": r'提交|\bsubmit(?:ting)?\b',
    "send": r'发送|\bsend(?:ing)?\b',
    "overwrite": r'覆盖|\boverwrit(?:e|ing)\b',
}
_COMMANDED = "(?:" + "|".join(ACTIONS.values()) + ")"
_VERB = "(?:" + "|".join(_NAMED.values()) + ")"
_CLICK = r'\s*(?:(?:点击?|按下|click)\s*)?[“"]?'
# A single negation can govern several actions: "不要提交或发送", "don't save or submit".
_NEGATIVE = (r"(?:不(?:要|用|能|必|需要|允许)?|别|禁止|勿|不要再|do not|don['’]t|without|never)"
             + r'(?:' + _CLICK + _VERB + r'[”"]?\s*(?:、|或者|或|以及|和|与|并且?|and|or)){0,3}' + _CLICK)
_BANS = {name: re.compile(_NEGATIVE + f"(?:{pattern})", re.I) for name, pattern in _NAMED.items()}

ENTERED_TEXT = re.compile(r'(改成|改为|替换为|换成|填成|填为|填写为|输入|填写|填入|写入|type|fill)\s*[“"][^”"\n]*[”"]', re.I)
_QUOTED_TEXT = re.compile(r'[“"](?!\s*' + _VERB + r'\s*[”"])[^“”"\n]*[”"]', re.I)
_SENTENCE = re.compile(r"[^。！!;；?？\n]+[。！!;；?？\n]?")
_JOINT = re.compile(r"(\b(?:but|without|and|or|then)\b|但是?|不过|并且?|或者?|以及|然后|和|后|[,，、:：])", re.I)
_AND = re.compile(r"and|or|then|并且?|或者?|以及|然后|和|、", re.I)
_LISTING = re.compile(_AND.pattern + "|[,，]", re.I)  # "do not save, submit or send"

_NOT = re.compile(r"(?<![能可])[不别勿没]|禁止|\b(?:not|never|no|dont)\b|n['’]t\b", re.I)
_HOLD = re.compile(r"\b(?:wait|hold on|hang on|not yet)\b|(?:别|不要|先不)(?:存|发(?!送)|交|动|急)|稍等|等一下|等等", re.I)
_CONDITION = re.compile(r"\b(?:if|unless|until|when|once|before)\b|如果|要是|除非|等(?!于)|之前|以前", re.I)
_OWN_CONDITION = re.compile(r"\bafter\b|" + _VERB + "前", re.I)
_ASKS = re.compile(r"[?？]\s*$|[吗呢]\W*$")
_REQUEST = re.compile(r"\W*(?:(?:can|could|will|would) you\b|please\b|请|帮我|你?能|可)", re.I)
_WHY = re.compile(r"\W*(?:why|did|have|has)\b|\W*(?:为什么|为何|怎么)", re.I)
_COMMAND = re.compile(
    r"\W*(?:(?:please|now|also|just|finally|ok|okay|(?:can|could|will|would) you|you can|请|帮我|现在|再|就|直接|最后|可以|能不能|可不可以|能)\W*)*"
    r"(?:(?:把|将|给|向)[^改换填写为成输设]{1,40}?)?"
    r"(?:(?P<click>(?:click|press)(?: on)?(?: the)?|点击?|按下?)\W*)?"
    rf"(?P<action>{_COMMANDED})(?!的|过|\.\w)(?(click)|(?!\s*(?:按钮|键|button)))(?P<done>了?)", re.I)


class Said(NamedTuple):
    allowed: frozenset[str]
    forbidden: frozenset[str]
    named: frozenset[str]


def _actions_in(words: str) -> set[str]:
    return {name for name, pattern in _NAMED.items() if re.search(pattern, words, re.I)}


def _plain_clauses(sentence: str) -> Iterator[str]:
    """The clauses with no negation and no condition, which also reach over "and" and to the end of the sentence."""
    listing = _LISTING if re.search(r"\bor\b|或", sentence, re.I) else _AND
    negated = conditional = False
    parts = ["", *_JOINT.split(sentence)]
    for joint, clause in zip(parts[::2], parts[1::2]):
        reached = negated and listing.fullmatch(joint)
        negated = any((reached, joint.lower() == "without", _NOT.search(clause)))
        conditional = any((conditional, _CONDITION.search(clause)))
        if not (negated or conditional or _OWN_CONDITION.search(clause)):
            yield clause


def _commands(sentence: str) -> set[str]:
    """The actions this sentence plainly tells to do."""
    if _ASKS.search(sentence) and not _REQUEST.match(sentence):
        return set()
    commands = filter(None, map(_COMMAND.match, _plain_clauses(sentence)))
    # 保存了 tells what is done, 可以保存了 allows it.
    return {name for command in commands if not command["done"] or re.search("可以|能|现在", command[0])
            for name in _actions_in(command["action"])}


def said_about(words: str) -> Said:
    """Quoted text neither allows nor forbids an action, unless the quote is just its name, as in 点击“保存”."""
    named = _actions_in(ENTERED_TEXT.sub(r"\1", words))
    words = _QUOTED_TEXT.sub('""', ENTERED_TEXT.sub(r"\1", words))
    forbidden: set[str] = set()
    allowed: set[str] = set()
    for sentence in _SENTENCE.findall(words):
        if not (_ASKS.search(sentence) and _WHY.match(sentence)):
            forbidden |= {name for name, ban in _BANS.items() if ban.search(sentence)}
        allowed |= _commands(sentence)
    if _HOLD.search(words):
        allowed = set()
    return Said(frozenset(allowed - forbidden), frozenset(forbidden), frozenset(named))
