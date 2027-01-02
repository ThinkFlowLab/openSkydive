"""Whether a list has several rows that the request fits equally well."""

import re
from collections.abc import Iterable

from .element_labels import tree_labels

_ROW = re.compile(r'(?:list item|data item|tree item|row)(?: \([^()\n]*\))? (?P<name>"(?:[^"\\]|\\.)*"|[^\n]*?(?=, Secondary Actions: |$))')
# Words that say which of them, or that it is about all.
_SAYS = frozenset("""all every each both everyone everything any other another first second third last latest newest oldest next previous top bottom
newer older bigger smaller larger largest smallest biggest
alle alles beide jede jeden jedes andere anderen erste ersten letzte letzten neueste neuesten todos todas ambos otro otra primero primera
último última tous toutes tout toute chaque autre premier première dernier dernière tutti tutte все всех всем каждый каждое каждую оба обе
другой другую другое первый первую первое последний последнюю последнее""".split())
_SAYS_IN_CHINESE = re.compile("所有|全部|每|都|另|其他|第.|最")
_NUMBER = r"(?:two|three|four|five|six|seven|eight|nine|ten|zwei|drei|vier|fünf|\d+)"
_NO_NAMES = frozenset("the new open".split())
WHICH = ("Not run: the request fits {count} rows equally well: {names}. If the task does not say which one is meant, change nothing and "
         "call finish with one short question that names them. If it does, do this step again.")


def _words(text: str) -> set[str]:
    return {_plain(word) for word in re.findall(r"\w+", text.casefold())}


def _plain(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _name(row: str) -> set[str]:
    return _words(re.split(r"[,\t]", row)[0])


def _says_which(request: str, first: str) -> bool:
    words = set(re.findall(r"\w+", request.casefold()))
    counted = re.search(rf"\b{_NUMBER}\s+(?:\w+\s+)?{re.escape(_plain(first))}", request, re.I)
    return bool(words & _SAYS or _SAYS_IN_CHINESE.search(request) or counted)


def rows_that_fit(request: str, rows: Iterable[str], chosen: str) -> list[str]:
    """The rows that begin with the same name as ``chosen``, where the request gives that name and nothing that tells them
    apart; [] when it does, when it is about all of them, or when there is only one."""
    asked, first = _words(request), next(iter(re.findall(r"\w+", chosen.casefold())), "")
    if len(first) < 2 or first.isdigit() or first in _NO_NAMES or _plain(first) not in asked or _says_which(request, first):
        return []
    same = [row for row in dict.fromkeys(rows) if re.match(rf"\W*{re.escape(first)}\b", row, re.I)]
    told = _words(chosen) - set.intersection(*map(_words, same)) if same else set()
    exact = _name(chosen) <= asked and any(not _name(row) <= asked for row in same)
    return same if len(same) > 1 and not exact and not told & asked else []


def question(request: str, tree: str, element: int) -> str | None:
    """What to tell the model that clicks on this element of ``tree``; None when the click may go."""
    rows = {number: row["name"].strip('"') for number, words in tree_labels(tree).items() if words and (row := _ROW.match(words[-1]))}
    fit = rows_that_fit(request, rows.values(), rows[element]) if element in rows else []
    return WHICH.format(count=len(fit), names="; ".join(f'"{row[:60]}"' for row in fit[:5])) if fit else None
