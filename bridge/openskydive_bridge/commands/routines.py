"""Whole requests that make, run, show or delete a routine: a name for the words of several commands."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..instant import whole_command
from .shortcut import sentence

MOST_STEPS = 10
LONGEST_NAME = 40
_NAME = rf"[\"“]?([^:：,，、;；\n\"“”]{{1,{LONGEST_NAME}}}?)[\"”]?"
_STEPS = r"(?: *[:：,，] *(.*))?"
_MAKE = (
    re.compile(rf"(?:please )?(?:make|create|save|add)(?: me)?(?: a)?(?: new)? routine (?:called|named) {_NAME}{_STEPS}", re.I | re.S),
    re.compile(rf"请?(?:帮我)?(?:新建|创建|保存|添加)(?:一个)?(?:名为|名叫|叫做?){_NAME}的?例程{_STEPS}", re.S),
)
_DELETE = (
    re.compile(rf"(?:delete|remove) (?:the |my )?routine (?:called |named )?{_NAME}", re.I),
    re.compile(rf"(?:delete|remove) (?:the |my )?{_NAME} routine", re.I),
    re.compile(rf"(?:删除|删掉)例程{_NAME}"),
    re.compile(rf"(?:删除|删掉)(?:名为|名叫|叫做?)?{_NAME}的?例程"),
)
_RUN = (
    re.compile(rf"run (?:the |my )?(?:routine (?:called |named )?)?{_NAME}", re.I),
    re.compile(rf"(?:运行|执行)(?:例程)?(?:名为|名叫|叫做?)?{_NAME}(?:的?例程)?"),
)
_SHOW = sentence(r"(?:show|list)(?: me)?(?: all)?(?: of)?(?: my| the)? routines", r"what routines do i have\??", r"(?:查看|显示|列出)(?:我的)?(?:所有|全部)?(?:的)?例程")
_FIRST_WORDS = re.compile(r"^(?:(?:and then|and|then) |然后|最后)", re.I)


class Request(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["make", "run", "show", "delete"]
    name: str = ""
    steps: tuple[str, ...] = Field(default=(), repr=False)


def key(name: str) -> str:
    """Two names with the same key are one routine."""
    plain = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    return re.sub(r"^(?:the|my) (?=.)|(?<=.) routine$", "", plain)


def split(words: str) -> tuple[str, ...]:
    parts = (part.strip(" .。!！") for part in re.split(r"[,，、;；\n]", words))
    return tuple(step for part in parts if (step := _FIRST_WORDS.sub("", part).strip()))


def _heard(patterns: tuple[re.Pattern[str], ...], words: str) -> re.Match[str] | None:
    return next((match for pattern in patterns if (match := pattern.fullmatch(words)) and match[1].strip()), None)


def parse(text: str) -> Request | None:
    if made := _heard(_MAKE, text.strip()):
        return Request(kind="make", name=made[1].strip(), steps=split(made[2] or ""))
    said = whole_command(text) or ""
    if _SHOW.fullmatch(said.casefold()):
        return Request(kind="show")
    if gone := _heard(_DELETE, said):
        return Request(kind="delete", name=gone[1].strip())
    if ran := _heard(_RUN, said):
        return Request(kind="run", name=ran[1].strip())
    return None
