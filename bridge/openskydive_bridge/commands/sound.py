"""The computer's sound."""

import re

from ..messages import Message
from .local import CannotDo, Computer, Local, Reply
from .shortcut import sentence

STEP = 10
NUMBERS = {word: value for value, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {word: value * 10 for value, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
NUMBERS |= TENS | {"hundred": 100, "a hundred": 100, "one hundred": 100, "half": 50, "一半": 50, "最大": 100, "max": 100, "maximum": 100, "full": 100}
_WORDS = "|".join(sorted(map(re.escape, NUMBERS), key=len, reverse=True))
_NUMBER = rf"(?P<{{}}>\d{{{{1,3}}}}|(?:{_WORDS})(?:[ -](?:{_WORDS}))?)"


def number(words: str) -> int | None:
    """0 to 100 from digits or English words, or None."""
    if words.isdecimal():
        value = int(words)
    elif words in NUMBERS:
        value = NUMBERS[words]
    else:
        tens, _, ones = words.replace("-", " ").partition(" ")
        if tens not in TENS or not 1 <= NUMBERS.get(ones, 0) <= 9:
            return None
        value = TENS[tens] + NUMBERS[ones]
    return value if value <= 100 else None


def _told(computer: Computer, wanted: int) -> Reply:
    """The volume read back: a device that keeps its own volume does not take one."""
    computer.sound.set_volume(wanted)
    now = computer.sound.volume()
    if abs(now - wanted) > 2:
        raise CannotDo(f"the volume is {now}, not {wanted}")
    return Reply(Message("done.volume", percent=now), f"音量已调到 {now}%。")


def _by(change: int):
    def do(heard: re.Match[str], computer: Computer) -> Reply:
        return _told(computer, max(0, min(100, computer.sound.volume() + change)))
    return do


def _to(heard: re.Match[str], computer: Computer) -> Reply | None:
    wanted = number(next(value for value in heard.groupdict().values() if value))
    return None if wanted is None else _told(computer, wanted)


def _mute(muted: bool):
    def do(heard: re.Match[str], computer: Computer) -> Reply:
        computer.sound.set_muted(muted)
        return Reply(Message("done.muted"), "已静音。") if muted else Reply(Message("done.unmuted"), "已取消静音。")
    return do


COMMANDS = (
    Local(
        "louder",
        sentence(r"(?:make it |turn it )?(?:a (?:little|bit) )?(?:louder|up)|(?:turn|crank) (?:the )?(?:volume|sound) up|turn up (?:the )?(?:volume|sound)|volume up",
                 r"(?:大声|响)一?点儿?|(?:调大|增大|提高)(?:一点)?(?:音量|声音)|(?:音量|声音)(?:调)?(?:大|高)一?点儿?"),
        Reply(Message("step.louder"), "调大音量"), _by(STEP), acts=True,
    ),
    Local(
        "quieter",
        sentence(r"(?:make it |turn it )?(?:a (?:little|bit) )?(?:quieter|softer|down)|turn (?:the )?(?:volume|sound) down|turn down (?:the )?(?:volume|sound)|volume down",
                 r"(?:小声|轻)一?点儿?|(?:调小|减小|降低)(?:一点)?(?:音量|声音)|(?:音量|声音)(?:调)?(?:小|低)一?点儿?"),
        Reply(Message("step.quieter"), "调小音量"), _by(-STEP), acts=True,
    ),
    Local(
        "volume",
        sentence(rf"(?:set |turn |put )?(?:the )?volume (?:to |at )?{_NUMBER.format('a')}(?: ?%| percent)?",
                 rf"(?:把)?(?:音量|声音)(?:调|设|开)?(?:到|为|成)? ?(?:百分之)?{_NUMBER.format('b')}%?"),
        Reply(Message("step.volume"), "调整音量"), _to, acts=True,
    ),
    Local("mute", sentence(r"mute(?: (?:the )?(?:sound|volume|computer|speakers?))?|turn (?:the )?sound off|turn off (?:the )?sound",
                           r"静音|关(?:掉|闭)?声音"),
          Reply(Message("step.mute"), "静音"), _mute(True), acts=True),
    Local("unmute", sentence(r"unmute(?: (?:the )?(?:sound|volume|computer|speakers?))?|turn (?:the )?sound (?:back )?on|turn on (?:the )?sound",
                             r"取消静音|(?:打)?开声音"),
          Reply(Message("step.unmute"), "取消静音"), _mute(False), acts=True),
)
