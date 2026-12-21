"""Conservative checks on spoken desktop commands. Never rewrite the transcript sent to the agent."""

import re
import unicodedata

from .voice_overlap import acknowledgement


_FINANCIAL = str.maketrans("壹贰叁肆伍陆柒捌玖拾佰仟萬億圆", "一二三四五六七八九十百千万亿元")
_DIGITS = str.maketrans("零〇一二两三四五六七八九点负−", "001223456789.--")
_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 100000000}
_NUMERAL = "0-9零〇一二两三四五六七八九"
_NUMBER = re.compile(rf"([负−+-]\s*)?(?:([{_NUMERAL}十百千万亿]+)([点.][{_NUMERAL}]+)?|(\.[{_NUMERAL}]+))"
                     r"(%|元|角|分(?!钟))?")


def _integer(text: str) -> str:
    """Keep digit strings (including leading zeroes). Expand only unambiguous place values."""
    if text.isdecimal():
        return text
    if len(text) > 1 and text[:-1].isdecimal() and text[-1] in _UNITS and text[0] != "0":
        return text[:-1] + str(_UNITS[text[-1]])[1:]
    if text.startswith("十"):
        text = "1" + text
    if not re.fullmatch(r"[1-9][十百千](?:0?[1-9][十百千])*0?[1-9]?", text) or text.endswith("0"):
        return text
    total, last = 0, None
    for zero, digit, symbol in re.findall(r"(0?)([1-9])([十百千]?)", text):
        unit = _UNITS.get(symbol, 1)
        # Refuse to guess whether 一千二 means 1,002 or 1,200.
        if last and (unit >= last or bool(zero) != (unit * 10 < last)):
            return text
        total += int(digit) * unit
        last = unit
    return str(total)


def comparable(text: str) -> tuple[str, list[str]]:
    """Compare quantities before removing punctuation so 1.25, 125 and 1,25 stay distinct."""
    numbers = []

    def number(match: re.Match) -> str:
        sign, integer, fraction, decimal_only, unit = match.groups("")
        value = (sign.strip().translate(_DIGITS) + _integer((integer or "0").translate(_DIGITS))
                 + (fraction or decimal_only).translate(_DIGITS) + unit)
        numbers.append(value)
        return value

    normalized = _NUMBER.sub(number, unicodedata.normalize("NFKC", text).lower().translate(_FINANCIAL))
    return "".join(c for c in normalized if c.isalnum()), numbers


_ADDRESSED = re.compile(r"^(?:[小老][一-龥]|[一-龥]{1,3}(?:经理|老师|同事|主管|主任))"
                        r"(?=[,、: ]|请|麻烦你|你?帮我|你?继续|你来)")
_PROGRESS = re.compile(r"(?:现在)?(?:做到哪(?:里|一步)?了|进度怎么样了?|完成了吗|好了吗|how far along are you|what['’]s the status)")


def conversation_only(text: str) -> bool:
    """Narrow cues for a listener response, a progress question or speech explicitly directed elsewhere."""
    words = unicodedata.normalize("NFKC", text).casefold().strip(" \t,。!?.")
    return (acknowledgement(words) or bool(_PROGRESS.fullmatch(words)) or bool(_ADDRESSED.match(words))
            or any(cue in words for cue in ("不是跟你说", "不是对你说", "没跟你说", "not talking to you")))
