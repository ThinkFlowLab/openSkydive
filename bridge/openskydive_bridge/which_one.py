"""Whether a list has several rows that the request fits equally well."""

import re
from collections.abc import Callable, Iterable

from .element_labels import tree_labels

_ROW = re.compile(r'(?:list item|data item|tree item|row)(?: \([^()\n]*\))? (?P<name>"(?:[^"\\]|\\.)*"|[^\n]*?(?=, Secondary Actions: |$))')
# Words that say which of them, or that it is about all.
_SAYS = frozenset("""all every each both everyone everything any other another first second third last latest newest oldest next previous top bottom
newer older upper lower either whichever bigger smaller larger largest smallest biggest
alle alles beide jede jeden jedes andere anderen erste ersten letzte letzten neueste neuesten todos todas ambos otro otra primero primera
último última tous toutes tout toute chaque autre premier première dernier dernière tutti tutte все всех всем каждый каждое каждую оба обе
другой другую другое первый первую первое последний последнюю последнее""".split())
_SAYS_IN_CHINESE = re.compile("所有|全部|每|都|另|其他|第.|最")
_NUMBER = r"(?:two|three|four|five|six|seven|eight|nine|ten|zwei|drei|vier|fünf|\d+)"
_NO_NAMES = frozenset("the new open".split())
WHICH = ("Not run: the request fits {count} rows equally well: {names}. If the task does not say which one is meant, change nothing and "
         "call finish with one short question that names them. If it does, do this step again.")


_EMPTY = re.compile(r'(?:edit|text field|text area|combo box) \([^)\n]*text-input[^)\n]*\) [^\n]*Value: ""')
_FINDS = re.compile(r"search|filter|find|such|搜索|查找|筛选", re.I)
_NEW = re.compile(r"\b(?:add|new|sign|write|create|register|book|enter|insert|compose|neu\w*|hinzu\w*|erstell\w*|anleg\w*|schreib\w*|nuev\w*|nouveau\w*|"
                  r"nouvelle\w*|ajout\w*|añad\w*)\b|新|添加|加入|写|创建|建立", re.I)
_COMBO = re.compile(r"[+~\t ]*\d+ combo box\b")
SELECT_IT = ("Not run: the request names {names}, which this window lists, and no row is selected, so the form may add a new entry. To change "
             "that entry, select its row first: the form then shows it. If a new entry is meant, do this step again.")


AGAIN = ("Still not run: nothing in the request tells these rows apart: {names}. Do not pick one yourself: call finish with the question. "
         "Only if the request does say which one is meant, do this step again.")


def is_row(label: str) -> bool:
    return _ROW.match(label) is not None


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


def _outside_combo_boxes(tree: str) -> str:
    kept, within = [], None
    for line in tree.splitlines():
        depth = len(line) - len(line.lstrip("+~\t "))
        if within is not None and depth > within:
            continue
        within = depth if _COMBO.match(line) else None
        kept.append(line)
    return "\n".join(kept)


def not_selected(request: str, tree: str, element: int, latest: Callable[[int], str]) -> str | None:
    """What to tell the model that begins an empty form beside a list with the entry that the request names; None when it may.
    ``tree`` is the window's whole list and ``latest`` gives what the newest read said of an element, "" when that is not known."""
    if _NEW.search(request):
        return None
    listed = {number: words[-1] for number, words in tree_labels(_outside_combo_boxes(tree)).items() if words}
    now = {number: latest(number) or ("" if _ROW.match(label) else label) for number, label in listed.items()}
    target = now.get(element, "")
    if not _EMPTY.match(target) or _FINDS.search(target) or sum(_EMPTY.match(label) is not None for label in now.values()) < 2:
        return None
    rows = [(label, row["name"].strip('"')) for label in now.values() if (row := _ROW.match(label))]
    if "" in now.values() or any(re.match(r"[a-z ]+\([^)]*\bselected\b", label) for label, _ in rows):
        return None
    asked = set(re.findall(r"\w+", request.casefold()))
    named = [name for _, name in rows if len(first := next(iter(re.findall(r"\w+", name.casefold())), "")) > 2
             and not first.isdigit() and first not in _NO_NAMES and first in asked]
    return SELECT_IT.format(names="; ".join(f'"{name[:60]}"' for name in named[:5])) if named else None


def question(request: str, tree: str, element: int) -> tuple[str, str, str] | None:
    """The name that several rows begin with, what to tell the model that clicks on this one of them, and what when it does so again;
    None when the click may go."""
    rows = {number: row["name"].strip('"') for number, words in tree_labels(tree).items() if words and (row := _ROW.match(words[-1]))}
    fit = rows_that_fit(request, rows.values(), rows[element]) if element in rows else []
    names = "; ".join(f'"{row[:60]}"' for row in fit[:5])
    return (re.findall(r"\w+", fit[0].casefold())[0], WHICH.format(count=len(fit), names=names), AGAIN.format(names=names)) if fit else None
