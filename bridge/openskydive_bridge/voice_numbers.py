"""Cross-check numbers before a spoken request or change reaches the desktop agent."""

import re
import unicodedata

_FIELD = re.compile(r"(?P<account>账号|帐号|账户|帐户|卡号|account|card)|"
                    r"(?P<amount>金额|转账|付款|支付|amount|transfer|pay|[$¥€£])")
_NUMBER = re.compile(r"[负-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9零〇一幺二两三四五六七八九十百千万]+)"
                     r"(?:[.点][0-9零〇一幺二两三四五六七八九]+)?")
_DIGITS = str.maketrans("零〇一幺二两三四五六七八九点负", "0011223456789.-")


def _whole(text: str) -> int:
    for unit, scale in (("万", 10000), ("千", 1000), ("百", 100), ("十", 10)):
        if unit in text:
            left, right = text.split(unit, 1)
            return _whole(left or "1") * scale + _whole(right)
    return int(text or "0")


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
