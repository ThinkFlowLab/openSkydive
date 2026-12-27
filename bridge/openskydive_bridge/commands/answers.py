"""Questions that a clock or arithmetic answers, with nothing from the screen, the network or a model."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Context, Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..messages import Message
from .shortcut import sentence


@dataclass(frozen=True)
class Reply:
    """What is answered: a message for the pages, and its words for a question in Chinese."""

    message: Message
    chinese: str

    def spoken(self, chinese: bool) -> Message:
        return self.message.worded(self.chinese) if chinese else self.message


@dataclass(frozen=True)
class Question:
    action: str
    words: re.Pattern[str]
    reply: Callable[[re.Match[str], datetime], Reply | None]  # None: these words are for the model after all
    may_mean_the_answer: bool  # right after the model's turn, "the date" can be that of the invoice it told about


# A comma has two digits after it at most: "1,500" can be 1500 or one and a half.
_N = r"(?:minus |-)?\d{1,12}(?:\.\d{1,8}|,\d{1,2})?"
_HOW_MUCH = r"(?:what(?:'s| is)|how much is|calculate|work out)"
_WORK_OUT = r"(?:calculate|work out)"
_ASKED = rf"(?:{_HOW_MUCH} )?"
_EXACT = Context(prec=50)  # two numbers of 20 digits make one of 40
_PLUS, _MINUS, _TIMES, _DIVIDED = _EXACT.add, _EXACT.subtract, _EXACT.multiply, _EXACT.divide
_SIGNS = {
    "plus": _PLUS, "+": _PLUS, "加": _PLUS, "minus": _MINUS, "-": _MINUS, "减": _MINUS,
    "times": _TIMES, "multiplied by": _TIMES, "x": _TIMES, "*": _TIMES, "×": _TIMES, "乘以": _TIMES, "乘": _TIMES,
    "divided by": _DIVIDED, "/": _DIVIDED, "÷": _DIVIDED, "除以": _DIVIDED,
}
_LOOSE = "[-/x×]"  # also in 24/7, "3 - 5" guests and 1920x1080: a sum only when it is asked for
_CLEAR = "|".join(re.escape(sign) for sign in _SIGNS if not re.fullmatch(_LOOSE, sign))
_SUMS = (  # what comes before the sum, the gap around its sign, the signs, what comes after
    (_ASKED, " ?", _CLEAR, r"(?: ?=)?\??"),
    (rf"{_HOW_MUCH} ", " ", _LOOSE, r"\??"),
    (rf"{_WORK_OUT} ", " ?", _LOOSE, r"\??"),
    ("", " ?", _LOOSE, r" ?=\??"),
    ("", " ?", rf"{_CLEAR}|{_LOOSE}", r" ?(?:等于多少|等于几|是多少)\??"),
)

# Unit -> (what it measures, how many of the base unit it is). Temperatures have different zeros: see ``converted``.
_SIZES = {unit: (kind, Decimal(size)) for kind, sizes in {
    "length": {"mm": "0.001", "cm": "0.01", "m": "1", "km": "1000", "in": "0.0254", "ft": "0.3048", "yd": "0.9144", "mi": "1609.344"},
    "weight": {"g": "1", "kg": "1000", "oz": "28.349523125", "lb": "453.59237"},
    "volume": {"ml": "0.001", "l": "1"},
    "time": {"s": "1", "min": "60", "h": "3600", "d": "86400"},
}.items() for unit, size in sizes.items()}
_NAMES = {
    "mm": "millimeters|millimeter|millimetres|millimetre|毫米", "cm": "centimeters|centimeter|centimetres|centimetre|厘米",
    "m": "meters|meter|metres|metre|米", "km": "kilometers|kilometer|kilometres|kilometre|公里|千米", "in": "inches|inch|英寸",
    "ft": "feet|foot|英尺", "yd": "yards|yard|码", "mi": "miles|mile|英里", "g": "grams|gram|克",
    "kg": "kilograms|kilogram|kilos|kilo|公斤|千克", "oz": "ounces|ounce|盎司", "lb": "pounds|pound|lbs|磅",
    "ml": "milliliters|milliliter|millilitres|millilitre|毫升", "l": "liters|liter|litres|litre|升", "s": "seconds|second|秒",
    "min": "minutes|minute|分钟", "h": "hours|hour|小时", "d": "days|day|天",
    "°C": "celsius|degrees celsius|degrees c|c|摄氏度", "°F": "fahrenheit|degrees fahrenheit|degrees f|f|华氏度",
}
_UNITS = {word: unit for unit, names in _NAMES.items() for word in (unit.casefold(), *names.split("|"))}
_U = "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True))


def _parts(heard: re.Match[str]) -> dict[str, str]:
    """What was heard under each name, whichever way it was said: the ways number their groups, as l1 and l2."""
    return {name.rstrip("0123456789"): words for name, words in heard.groupdict().items() if words is not None}


def _number(words: str) -> Decimal:
    return Decimal(words.replace("minus ", "-").replace(",", "."))


def written(value: Decimal) -> str:
    """With six decimals at most, or six digits when it is smaller than one, and no zeros at the end."""
    last = min(-6, value.adjusted() - 5)
    short = _EXACT.add(value.quantize(Decimal(f"1e{last}"), context=_EXACT), 0)
    text = f"{short:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def converted(value: Decimal, unit: str, wanted: str) -> Decimal | None:
    """None for two units that measure different things."""
    match unit, wanted:
        case "°C", "°F":
            return value * 9 / 5 + 32
        case "°F", "°C":
            return (value - 32) * 5 / 9
    (kind, size), (wanted_kind, wanted_size) = _SIZES.get(unit, (unit, Decimal(1))), _SIZES.get(wanted, (wanted, Decimal(1)))
    return _DIVIDED(_TIMES(value, size), wanted_size) if kind == wanted_kind else None


def _result(text: str) -> Reply:
    return Reply(Message("done.result", result=text), f"{text}。")


def _time(heard: re.Match[str], now: datetime) -> Reply:
    clock = f"{now:%H:%M}"
    return Reply(Message("done.time", clock=clock), f"现在是 {clock}。")


def _date(heard: re.Match[str], now: datetime) -> Reply:
    return Reply(Message(f"done.today{now.isoweekday()}", date=f"{now:%Y-%m-%d}"),
                 f"今天是 {now.year} 年 {now.month} 月 {now.day} 日，星期{'一二三四五六日'[now.weekday()]}。")


def _sum(heard: re.Match[str], now: datetime) -> Reply | None:
    said = _parts(heard)
    left, right, work = _number(said["l"]), _number(said["r"]), _SIGNS[said["s"]]
    return None if work == _DIVIDED and not right else _result(written(work(left, right)))


def _percent(heard: re.Match[str], now: datetime) -> Reply:
    said = _parts(heard)
    return _result(written(_DIVIDED(_TIMES(_number(said["p"]), _number(said["w"])), 100)))


def _convert(heard: re.Match[str], now: datetime) -> Reply | None:
    said = _parts(heard)
    wanted = _UNITS[said["t"]]
    value = converted(_number(said["n"]), _UNITS[said["u"]], wanted)
    return None if value is None else _result(f"{written(value)} {wanted}")


_CITIES = {
    alias: (english, chinese, zone)
    for english, chinese, zone in (
        ("Tokyo", "东京", "Asia/Tokyo"), ("Shanghai", "上海", "Asia/Shanghai"), ("Beijing", "北京", "Asia/Shanghai"),
        ("Hong Kong", "香港", "Asia/Hong_Kong"), ("Taipei", "台北", "Asia/Taipei"), ("Seoul", "首尔", "Asia/Seoul"),
        ("Singapore", "新加坡", "Asia/Singapore"), ("Mumbai", "孟买", "Asia/Kolkata"), ("Delhi", "德里", "Asia/Kolkata"),
        ("London", "伦敦", "Europe/London"), ("Paris", "巴黎", "Europe/Paris"), ("Berlin", "柏林", "Europe/Berlin"),
        ("Zurich", "苏黎世", "Europe/Zurich"), ("New York", "纽约", "America/New_York"), ("Chicago", "芝加哥", "America/Chicago"),
        ("Toronto", "多伦多", "America/Toronto"), ("San Francisco", "旧金山", "America/Los_Angeles"),
        ("Los Angeles", "洛杉矶", "America/Los_Angeles"), ("Sydney", "悉尼", "Australia/Sydney"),
        ("Auckland", "奥克兰", "Pacific/Auckland"), ("Dubai", "迪拜", "Asia/Dubai"), ("Nairobi", "内罗毕", "Africa/Nairobi"),
    ) for alias in (english.casefold(), chinese)
}
_CITY = "|".join(map(re.escape, _CITIES))
_MONTHS = "january february march april may june july august september october november december".split()
_MONTH = "|".join(_MONTHS)


def city_names(alias: str) -> tuple[str, str] | None:
    city = _CITIES.get(alias)
    return (city[0], city[1]) if city else None


def _city_time(heard: re.Match[str], now: datetime) -> Reply | None:
    city, chinese, zone = _CITIES[_parts(heard)["city"]]
    try:
        local = now.astimezone(ZoneInfo(zone))
    except ZoneInfoNotFoundError:
        return None
    clock = f"{local:%Y-%m-%d %H:%M}"
    return Reply(Message("done.cityTime", city=city, clock=clock), f"{chinese}，{clock}。")


def _next_date(today: date, year: str, month: int, day: int) -> date | None:
    # A missing leap day can span eight years across a non-leap century.
    years = [int(year)] if year else range(today.year, min(today.year + 9, 10000))
    for candidate in years:
        try:
            target = date(candidate, month, day)
        except ValueError:
            continue
        if target >= today:
            return target
    return None


def _days_until(heard: re.Match[str], now: datetime) -> Reply | None:
    parts = _parts(heard)
    text = parts["month"]
    month = int(text) if text.isdecimal() else _MONTHS.index(text) + 1
    target = _next_date(now.date(), parts.get("year", ""), month, int(parts["day"]))
    if target is None:
        return None
    count = (target - now.date()).days
    message = Message("done.dayUntil" if count == 1 else "done.daysUntil", count=count, date=target.isoformat())
    return Reply(message, f"距离 {target} 还有 {count} 天。")


QUESTIONS = (
    Question("city_time", sentence(rf"what(?: time is it|'s the time| is the time) in (?P<city1>{_CITY})\??",
                                   rf"(?:现在)?(?P<city2>{_CITY})(?:现在|时间)?几点(?:了|钟)?\??"), _city_time, may_mean_the_answer=False),
    Question("days_until", sentence(
        rf"how many days until (?P<day1>[0-9]{{1,2}}) (?P<month1>{_MONTH})(?: (?P<year1>[0-9]{{4}}))?\??",
        rf"how many days until (?P<month2>{_MONTH}) (?P<day2>[0-9]{{1,2}})(?:,? (?P<year2>[0-9]{{4}}))?\??",
        r"(?:到|距离|离)(?:(?P<year3>[0-9]{4})年)?(?P<month3>[0-9]{1,2})月(?P<day3>[0-9]{1,2})[日号]还有(?:几|多少)天\??"),
        _days_until, may_mean_the_answer=False),
    Question("time", sentence(r"what time is it(?: now)?\??", r"what(?:'s| is) the time now\??", r"现在几点(?:了|钟)?\??"), _time, may_mean_the_answer=False),
    Question("its_time", sentence(r"what(?:'s| is) the time\??", r"几点(?:了|钟)?\??"), _time, may_mean_the_answer=True),
    Question("date", sentence(r"what(?:'s| is) (?:the date today|today's date)\??", r"what day is (?:it(?: today)?|today)\??",
                              r"今天(?:是)?(?:几号|几月几号|星期几|周几|什么日期)\??"), _date, may_mean_the_answer=False),
    Question("its_date", sentence(r"what(?:'s| is) the date\??"), _date, may_mean_the_answer=True),
    Question("sum", sentence(*(rf"{before}(?P<l{way}>{_N}){gap}(?P<s{way}>{signs}){gap}(?P<r{way}>{_N}){after}"
                               for way, (before, gap, signs, after) in enumerate(_SUMS))), _sum, may_mean_the_answer=False),
    Question("percent", sentence(rf"{_ASKED}(?P<p1>{_N}) ?(?:%|percent) of (?P<w1>{_N})\??",
                                 rf"(?P<w2>{_N})的(?:百分之(?P<p2>{_N})|(?P<p3>{_N})%)(?:是多少)?\??"), _percent, may_mean_the_answer=False),
    Question("convert", sentence(rf"(?:convert |{_ASKED})(?P<n1>{_N}) ?(?P<u1>{_U}) (?:in|to|into) (?P<t1>{_U})\??",
                                 rf"(?P<n2>{_N}) ?(?P<u2>{_U})(?:(?:是|等于|有)多少|等于几|换算成)(?P<t2>{_U})\??"), _convert,
             may_mean_the_answer=False),
)
