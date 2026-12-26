"""Questions that need a clock or arithmetic, and nothing from the screen or the network."""

import re
from decimal import Decimal, localcontext

from ..messages import Message
from .local import Computer, Local, Reply
from .shortcut import sentence

_N = r"(?:minus |-)?\d{1,12}(?:[.,]\d{1,8})?"
_ASKED = r"(?:what(?:'s| is)|how much is|calculate|work out)?"
_SIGNS = {"plus": "+", "+": "+", "加": "+", "minus": "-", "-": "-", "减": "-", "times": "*", "x": "*", "*": "*", "×": "*", "乘以": "*", "乘": "*",
          "divided by": "/", "over": "/", "/": "/", "÷": "/", "除以": "/"}
_SIGN = "|".join(sorted(map(re.escape, _SIGNS), key=len, reverse=True))
WEEKDAYS = "星期一 星期二 星期三 星期四 星期五 星期六 星期日".split()

# Unit -> (what it measures, how many of the base unit it is). Temperatures are apart: they have different zeros.
UNITS = {name: (kind, Decimal(size)) for kind, sizes in {
    "length": {"mm": "0.001", "cm": "0.01", "m": "1", "km": "1000", "in": "0.0254", "ft": "0.3048", "yd": "0.9144", "mi": "1609.344"},
    "weight": {"g": "1", "kg": "1000", "oz": "28.349523125", "lb": "453.59237"},
    "volume": {"ml": "0.001", "l": "1"},
    "time": {"s": "1", "min": "60", "h": "3600", "day": "86400", "week": "604800"},
}.items() for name, size in sizes.items()}
NAMES = {
    "mm": "millimeters millimeter millimetres millimetre 毫米", "cm": "centimeters centimeter centimetres centimetre 厘米",
    "m": "meters meter metres metre 米", "km": "kilometers kilometer kilometres kilometre 公里 千米", "in": "inches inch 英寸",
    "ft": "feet foot 英尺", "yd": "yards yard 码", "mi": "miles mile 英里", "g": "grams gram 克", "kg": "kilograms kilogram kilos kilo 公斤 千克",
    "oz": "ounces ounce 盎司", "lb": "pounds pound lbs 磅", "ml": "milliliters milliliter millilitres millilitre 毫升",
    "l": "liters liter litres litre 升", "s": "seconds second 秒", "min": "minutes minute 分钟", "h": "hours hour 小时", "day": "days 天",
    "week": "weeks 周", "°C": "celsius c 摄氏度", "°F": "fahrenheit f 华氏度",
}
UNIT = {word: unit for unit, words in NAMES.items() for word in (unit, *words.split())}
_U = "|".join(sorted(map(re.escape, UNIT), key=len, reverse=True))


def _value(words: str) -> Decimal:
    return Decimal(words.replace("minus ", "-").replace(",", "."))


def written(value: Decimal) -> str:
    """Up to six significant decimals, without zeros at the end."""
    with localcontext() as context:
        context.prec = 12
        short = +value.quantize(Decimal("0.000001")) if abs(value) >= 1 or value == 0 else +value
    text = f"{short:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _result(value: Decimal, unit: str) -> Reply:
    text = f"{written(value)}{' ' if unit else ''}{unit}"
    return Reply(Message("done.result", result=text), f"{text}。")


def _time(heard: re.Match[str], computer: Computer) -> Reply:
    clock = computer.now().strftime("%H:%M")
    return Reply(Message("done.time", clock=clock), f"现在是 {clock}。")


def _date(heard: re.Match[str], computer: Computer) -> Reply:
    now = computer.now()
    return Reply(Message("done.date", date=f"{now:%A}, {now.day} {now:%B %Y}"),
                 f"今天是 {now.year} 年 {now.month} 月 {now.day} 日，{WEEKDAYS[now.weekday()]}。")


def _sum(heard: re.Match[str], computer: Computer) -> Reply | None:
    groups = {name[0]: value for name, value in heard.groupdict().items() if value}
    left, right, sign = _value(groups["l"]), _value(groups["r"]), _SIGNS[groups["s"]]
    if sign == "/" and right == 0:
        return None
    return _result({"+": lambda: left + right, "-": lambda: left - right, "*": lambda: left * right, "/": lambda: left / right}[sign](), "")


def _percent(heard: re.Match[str], computer: Computer) -> Reply:
    groups = {name[0]: value for name, value in heard.groupdict().items() if value}
    return _result(_value(groups["p"]) * _value(groups["w"]) / 100, "")


def converted(value: Decimal, unit: str, wanted: str) -> Decimal | None:
    match unit, wanted:
        case "°C", "°F":
            return value * 9 / 5 + 32
        case "°F", "°C":
            return (value - 32) * 5 / 9
    if unit not in UNITS or wanted not in UNITS or UNITS[unit][0] != UNITS[wanted][0]:
        return None
    return value * UNITS[unit][1] / UNITS[wanted][1]


def _convert(heard: re.Match[str], computer: Computer) -> Reply | None:
    groups = {name[0]: value for name, value in heard.groupdict().items() if value}
    wanted = UNIT[groups["t"]]
    value = converted(_value(groups["n"]), UNIT[groups["u"]], wanted)
    return None if value is None else _result(value, wanted)


_TITLE = Reply(Message("step.answer"), "回答")
COMMANDS = (
    Local("time", sentence(r"what(?:'s| is) the time(?: now)?\??|what time is it(?: now)?\??", r"(?:现在)?几点(?:了|钟)?\??"), _TITLE, _time, acts=False),
    Local("date", sentence(r"what(?:'s| is) (?:the|today's) date(?: today)?\??|what day is (?:it|today)(?: today)?\??",
                           r"今天(?:是)?(?:几号|几月几号|星期几|周几|什么日期)\??"), _TITLE, _date, acts=False),
    Local("sum", sentence(rf"{_ASKED} ?(?P<l1>{_N}) ?(?P<s1>{_SIGN}) ?(?P<r1>{_N}) ?=?\??",
                          rf"(?P<l2>{_N}) ?(?P<s2>{_SIGN}) ?(?P<r2>{_N})(?:等于多少|是多少|等于几)\??"), _TITLE, _sum, acts=False),
    Local("percent", sentence(rf"{_ASKED} ?(?P<p1>{_N}) ?(?:%|percent) of (?P<w1>{_N})\??", rf"(?P<w2>{_N})的(?:百分之(?P<p2>{_N})|(?P<p3>{_N})%)(?:是多少)?\??"),
          _TITLE, _percent, acts=False),
    Local("convert", sentence(rf"(?:convert |{_ASKED} ?)(?P<n1>{_N}) ?(?P<u1>{_U}) (?:in|to|into) (?P<t1>{_U})\??",
                              rf"(?P<n2>{_N}) ?(?P<u2>{_U})(?:是|等于|换算成|有)多?少?(?P<t2>{_U})\??"), _TITLE, _convert, acts=False),
)
