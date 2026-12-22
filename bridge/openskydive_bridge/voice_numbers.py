"""Cross-check numbers before a spoken request or change reaches the desktop agent."""

import re
import unicodedata

_FIELD = re.compile(r"(?P<account>账号|帐号|账户|帐户|卡号|account|card)|"
                    r"(?P<amount>金额|转账|付款|支付|amount|transfer|pay|[$¥€£])")
_NUMBER = re.compile(r"[负-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9零〇一幺二两三四五六七八九十百千万]+)"
                     r"(?:[.点][0-9零〇一幺二两三四五六七八九]+)?")
_LARGE_EN = re.compile(r"\b(?:hundred|thousand|million|billion)\b")  # a recognizer may write a number out
_DIGITS = str.maketrans("零〇一幺二两三四五六七八九点负", "0011223456789.-")


def _whole(text: str) -> int:
    for unit, scale in (("万", 10000), ("千", 1000), ("百", 100), ("十", 10)):
        if unit in text:
            left, right = text.split(unit, 1)
            return _whole(left or "1") * scale + _whole(right)
    return int(text or "0")


def _numbers(text: str) -> list[re.Match[str]]:
    return [match for match in _NUMBER.finditer(text)
            if not (match[0] == "一" and text.startswith(("下", "个", "笔", "次"), match.end()))]


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _values(text: str) -> list[tuple[str, str]]:
    values = []
    start = 0
    for match in _numbers(text):
        labels = list(_FIELD.finditer(text, start, match.start()))
        kind = labels[-1].lastgroup if labels else ""
        start = match.end()
        if text.startswith(("元", "块", "美元", "欧元", "人民币"), start):
            kind = "amount"
        raw = match[0].translate(_DIGITS).replace(",", "")
        # Digit strings keep all leading zeros. Only unit words need arithmetic.
        if kind != "account":
            if "." in raw:
                raw = raw.rstrip("0").rstrip(".")
            whole = raw.lstrip("-").partition(".")[0]
            if len(whole) <= 16 and not whole.isdigit():  # keep unit parsing bounded
                raw = raw.replace(whole, str(_whole(whole)), 1)
        values.append((kind, raw))
    return values


def _matters(values: list[tuple[str, str]]) -> bool:
    return any(kind or len(value) >= 3 for kind, value in values)


def needs_checking(text: str) -> bool:
    """Whether it has an amount, an account or a long number, which one hearing alone may get wrong."""
    text = _plain(text)
    return _matters(_values(text)) or _LARGE_EN.search(text) is not None


def read_back(text: str) -> str:
    """The question that says the numbers heard in ``text``, in its language; the whole text when none is in figures."""
    numbers = [match[0] for match in _numbers(_plain(text))]
    if re.search(r"[\u3400-\u9fff]", text):
        return f"我听到的是{'、'.join(numbers)}，对吗？"
    return f"I heard {', '.join(numbers) or f'“{text.strip()}”'}. Is that right?"


def heard_once(text: str) -> str:
    """The numbers heard in ``text``, to show; the whole text when none is in figures."""
    numbers = [match[0] for match in _numbers(_plain(text))]
    if re.search(r"[\u3400-\u9fff]", text):
        return f"听到的是{'、'.join(numbers) or text.strip()}"
    return f"Heard: {', '.join(numbers) or text.strip()}"


def numbers_conflict(*texts: str) -> bool:
    """Compare corresponding values in order. Skip missing sources and generic summaries."""
    readings = []
    for text in texts:
        text = _plain(text)
        values = _values(text)
        if values or _FIELD.search(text):
            readings.append(values)
    # Also catch an unlabelled correction like "改成2000". Leave short ordinary counts alone.
    if not any(_matters(values) for values in readings):
        return False
    if len({tuple(value for _, value in values) for values in readings}) > 1:
        return True
    return any(len({kind for kind, _ in column if kind}) > 1 for column in zip(*readings))


_SMALL = {word: n for n, word in enumerate(
    "ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN FIFTEEN SIXTEEN SEVENTEEN EIGHTEEN "
    "NINETEEN".split(), 1)}
_TENS = {word: n * 10 for n, word in enumerate("TWENTY THIRTY FORTY FIFTY SIXTY SEVENTY EIGHTY NINETY".split(), 2)}
_SCALES = ("HUNDRED", "THOUSAND", "MILLION")
_ANY = "|".join((*_SMALL, *_TENS, *_SCALES, "BILLION", "ZERO", "OH", "POINT"))
_ORDINAL = r"FIRST|SECOND|THIRD|FIFTH|EIGHTH|NINTH|TWELFTH|[A-Z]+TIETH|(?:FOUR|SIX|SEVEN|TEN|ELEVEN|[A-Z]+TEEN|HUNDRED)TH"
_RUN = re.compile(rf"\b(?:{_ANY})(?: (?:{_ANY}))*\b")
_ENDS_OPEN = re.compile(rf" (?:{_ORDINAL})\b")
_AND_MORE = re.compile(rf" AND (?:{_ANY})\b")
_BELOW_100 = rf"(?:(?:{'|'.join(_TENS)})(?: (?:{'|'.join(list(_SMALL)[:9])}))?|{'|'.join(_SMALL)})"
_BELOW_1000 = rf"(?:(?:{'|'.join(_SMALL)}) HUNDRED(?: {_BELOW_100})?|{_BELOW_100})"
_SPOKEN = re.compile(rf"(?:(?P<millions>{_BELOW_1000}) MILLION\b ?)?(?:(?P<thousands>{_BELOW_1000}) THOUSAND\b ?)?"
                     rf"(?P<rest>{_BELOW_1000})?")


def _below_1000(words: str | None) -> int:
    total = 0
    for word in (words or "").split():
        total = total * 100 if word == "HUNDRED" else total + _SMALL.get(word, 0) + _TENS.get(word, 0)
    return total


_NUMBER_LAST = re.compile(rf"\b(?:{_ANY})(?: AND)?(?=$|\")")


def ends_on_a_number(text: str) -> bool:
    """Whether the recognizer's words, here or inside quotes, stop at a number that may still go on."""
    return _NUMBER_LAST.search(text) is not None


def in_digits(text: str, more_to_come: bool = False) -> str:
    """The recognizer's numbers (all capitals) of a hundred or more in digits. What may be no number, or two, stays in
    words, and so does the last one while ``more_to_come``."""
    def digits(run: re.Match) -> str:
        after = text[run.end():]
        number = _SPOKEN.fullmatch(run[0])
        open_end = run[0].endswith(_SCALES) and _AND_MORE.match(after)
        coming = more_to_come and not after.startswith(" ")
        if number is None or not any(w in run[0] for w in _SCALES) or open_end or coming \
                or _ENDS_OPEN.match(after) or text[:run.start()].endswith(tuple(f"{w} AND " for w in _SCALES)):
            return run[0]
        return str(_below_1000(number["millions"]) * 1_000_000 + _below_1000(number["thousands"]) * 1000
                   + _below_1000(number["rest"]))
    return _RUN.sub(digits, text)


# All that may stand between a number and the one that takes its place: "1231, no, 1232".
_TAKEN_BACK = re.compile(r"(?:[\W_]|元|块|\b(?:no|sorry|wait|actually|rather|oops|i mean|make (?:it|that))\b|不对|不是|不|错了|应该是|我是说)+")
_SAYS_NO = re.compile(r"[^\W_]")


def _without_taken_back(text: str) -> str:
    """The text without each number that the person replaced with the next one."""
    text = _plain(text)
    numbers = _numbers(text)
    for number, following in reversed(list(zip(numbers, numbers[1:]))):
        between = text[number.end():following.start()]
        if _TAKEN_BACK.fullmatch(between) and _SAYS_NO.search(between.replace("元", "").replace("块", "")):
            text = text[:number.start()] + text[following.start():]
    return text


def request_conflicts(local: str, heard: str, model: str) -> bool:
    """Whether the numbers of a request differ between this computer's recognizer, the transcript and the model's words.
    The model may leave out a number that the person took back: what is passed on is what the person said."""
    texts = [in_digits(text) for text in (local, heard, model)]
    if not numbers_conflict(*texts):
        return False
    return numbers_conflict(*texts[:2]) or numbers_conflict(*map(_without_taken_back, texts))
