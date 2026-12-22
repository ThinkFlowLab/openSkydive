"""Cross-check numbers before a spoken request or change reaches the desktop agent."""

import re
import unicodedata

_FIELD = re.compile(r"(?P<account>账号|帐号|账户|帐户|卡号|account|card)|"
                    r"(?P<amount>金额|转账|付款|支付|amount|transfer|pay|[$¥€£])")
_NUMBER = re.compile(r"[负-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9零〇一幺二两三四五六七八九十百千万]+)"
                     r"(?:[.点][0-9零〇一幺二两三四五六七八九]+)?")
_SMALL = {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())} | {word: n * 10 for n, word in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_LARGE = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
_NAME = "|".join([*_SMALL, *_LARGE])
_SPELLED = re.compile(rf"\b(?:a (?=hundred|thousand|million))?(?:{_NAME})(?:(?:[\s-]+|\s+and\s+)(?:{_NAME}))*\b")
_HAN_NUMBER = re.compile(r"[零〇一幺二两三四五六七八九十百千万]{1,16}")
_SIGNS = {"+": " plus ", "=": " equals ", "×": " times ", "÷": " divided by ", "%": " percent ", "&": " and "}
_DIGITS = str.maketrans("零〇一幺二两三四五六七八九点负", "0011223456789.-")


def _whole(text: str) -> int:
    for unit, scale in (("万", 10000), ("千", 1000), ("百", 100), ("十", 10)):
        if unit in text:
            left, right = text.split(unit, 1)
            return _whole(left or "1") * scale + _whole(right)
    return int(text or "0")


def _spelled(match: re.Match) -> str:
    """An English number in digits; words that make no one number ("five five", "one two") stay apart, in order."""
    said, total, group, last = [], 0, 0, 0
    begun = False
    for word in re.findall(r"[a-z]+", match[0]):
        if word in _LARGE:
            scale = _LARGE[word]
            if scale == 100:
                group = (group or 1) * 100
            else:
                total, group = total + (group or 1) * scale, 0
            last, begun = scale, True
        elif word in _SMALL:
            value = _SMALL[word]
            fits = not begun or last >= 100 or (20 <= last < 100 and 0 < value < 10)
            if not fits:
                said.append(total + group)
                total = group = 0
            group, last, begun = group + value, value or 1, True
    return " ".join(str(n) for n in [*said, total + group])


def in_digits(text: str) -> str:
    """``text`` with its numbers in digits and its signs in words, for comparing only: one transcriber writes "1 to 30"
    or "5 + 3" where the voice model quotes "one to thirty" or "five plus three" (Windows test, 2026-12-22)."""
    text = unicodedata.normalize("NFKC", text).casefold()
    for sign, word in _SIGNS.items():
        text = text.replace(sign, word)
    text = _HAN_NUMBER.sub(lambda m: str(_whole(m[0].translate(_DIGITS))) if re.search("[十百千万]", m[0])
                           else m[0].translate(_DIGITS), text)
    return _SPELLED.sub(_spelled, text)


def _values(text: str) -> list[tuple[str, str]]:
    values = []
    start = 0
    for match in _NUMBER.finditer(text):
        if match[0] == "一" and text.startswith(("下", "个", "笔", "次"), match.end()):
            continue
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


def numbers_conflict(*texts: str) -> bool:
    """Compare corresponding values in order. Skip missing sources and generic summaries."""
    readings = []
    for text in texts:
        text = unicodedata.normalize("NFKC", text).casefold()
        values = _values(text)
        if values or _FIELD.search(text):
            readings.append(values)
    # Also catch an unlabelled correction like "改成2000". Leave short ordinary counts alone.
    if not any(kind or len(value) >= 3 for values in readings for kind, value in values):
        return False
    if len({tuple(value for _, value in values) for values in readings}) > 1:
        return True
    return any(len({kind for kind, _ in column if kind}) > 1 for column in zip(*readings))
