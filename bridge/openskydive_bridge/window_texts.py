"""What a window shows, for the question whether a given password is meant for it (``given_password.question``).

Only the names, descriptions and help of its buttons, texts and links are told, but none that has a whole web address in a
common form, nor one of a link that has even the name of a website, and nothing of an image or of what is in a list. An address in a
rare form may not be recognised, and is then told. What a field holds never is, whatever role the field has. Every
other element with a name is counted, so that the model knows of it. Where what an element holds cannot be told
from what it is called, or an element that is no field holds text, nothing is told: that text may be the one that matters.
Not so where that text only repeats what the window says elsewhere, or what a field in that element holds. It is not told then either.
"""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass

from .element_labels import NOT_READ, tree_labels
from .plan_steps import _ROLE, _ROLE_STATES, _is_text_field
from .runs_commands import role_of
from .secret_fields import _FIELD
from .tree_lines import Alike, _spans, pieces_on, shared_role, words_on

MAX_SHOWN = 4_000  # characters; a sign-in has far fewer, and a part of them may leave out what matters
# The roles, as the driver writes them.
_TOLD = ("button", "push button", "toggle button", "pop-up button", "menu button", "close button", "full screen button",
         "minimize button", "minimise button", "zoom button", "按钮", "切换按钮", "开关按钮", "弹出式按钮",
         "text", "static text", "heading", "label", "文本", "静态文本", "标题", "标签")
_LINKS = ("link", "hyperlink", "链接", "超链接")
# A link without a text of its own is called by its address, which may hold what resets a password. In any word of it: a scheme, a
# host or file (``name.ending``), a port or what is asked of the page. In a text of one word: a path, or a part of the page.
_ADDRESS = re.compile(r"://|(?<!\w)(?:www\.|mailto:|javascript:)|[^\W_]\.[^\W\d_]{2,}|\d+(?:\.\d+){3}|[a-z\]]:\d|\S=|=\S", re.IGNORECASE)
_PATH = re.compile(r"[/#]\S*|\S*(?:[!-~][/\\]|[/\\][!-~]|[?&#:;%]\w)\S*")
# A whole web address, in any text: one with its scheme, or a host with a path or with what is asked of the page. The name of a website
# alone is none: it tells what the window is for.
_WHOLE_ADDRESS = re.compile(r"""://\S|(?<!\w)(?:https?|ftp|mailto|javascript):\S
    |(?:[^\s/\\?#:]\.[^\W\d_][^\s./\\?#:,]+\.? | (?<!\w)localhost | \d{1,3}(?:\.\d{1,3}){3} | \[[\da-f:.]{2,45}\])(?::\d+)?[/\\?#][^\s，。；！？）、]*\w
    |[a-z][\w-]{0,62}:\d{2,5}[/\\?#][^\W\d]""", re.IGNORECASE | re.VERBOSE)
_PAGES = ("document", "web area", "文档")
# Where a page or a link leads: the whole of it, as a browser writes it. A sentence may look like an address, so this is strict.
_LEADS_TO = re.compile(r"""[a-z][a-z\d+.-]*://[^\W_][!#-\[\]-~]*|about:blank|mailto:[\w.+-]+@[\w.-]+|tel:[+\d-]+|javascript:(?:void\(0\))?;?""",
                       re.IGNORECASE | re.ASCII)
_ADDRESS_KEYS = ("Value", "Control value")  # the others hold what is written on the page
_TITLE_BARS = ("title bar", "标题栏")
# A text or link in one of these is an entry, such as a message or a command, and not a text of the window.
_ENTRIES = ("list", "list item", "listitem", "row", "cell", "table", "grid", "outline", "tree", "tree item", "data item", "列表", "内容列表",
            "列表项", "列表项目", "行", "单元格", "表格", "数据项", "数据项目", "树", "树项目", "列表框", "表格行", "data grid", "datagrid", "log", "feed", "article",
            "menu", "menu item", "menu bar", "menu bar item", "菜单", "菜单项", "菜单项目", "菜单栏", "菜单栏项目")
# What the driver writes of an element after its name. It puts a name or a value with a comma in quotes.
_HOLDS = "Value|(?:Native|Control|Range) value|Document text|Selected text"
_SAYS = "Description|Help|Visual label"
_KEYS = (rf"(?:{_HOLDS}|{_SAYS}|Placeholder|URL|Document|Protected|Has popup|Labels for|Position|Minimum|Maximum|Activate"
         r"|(?:Secondary )?Actions)")
_QUOTED = r'"(?:[^"\\]|\\.)*"'
_NO_NAME = re.compile(rf'([^"(,]*\([^()]*\)|[^\s"(,]+) (?={_KEYS}:)')
_NAMED = re.compile(rf"({_QUOTED}|.*?)(?=(?:^|, ){_KEYS}:|$)")
_PART = re.compile(rf"(?:^|, )({_KEYS}):\s*({_QUOTED}|.*?)(?=, {_KEYS}:|$)")
_HELD = re.compile(rf"\b(?:{_HOLDS}):")
_NOTHING = re.compile(r'""|-?\d[\d.,]*\s?%?|true|false', re.IGNORECASE)  # no words: how far a slider is, or a box is ticked
_CHILD = re.compile(r"(?:^| )\[(?=\d+ )")  # an element that the driver writes inside another's line
_OWN_LINE = re.compile(rf"({_KEYS}):\s*(.*)")
_SHARED_LINE = re.compile(r"([^|].*?) \[elements? ([^\[\]]*)\]:\s*(.*)")  # what several elements say or hold alike, fields or not
_NUMBERS = re.compile(r"\d[\d–, ]*")
_BLANK = re.compile(r"[\s\ufffc]+")  # a field stands as U+FFFC in the text around it
# The driver's own lines that show no element.
_ABOUT = re.compile(r"(?:Window \d+: |AX: |Image\b|Reported AX focus |Selection \[|Text selection (?:\[|of )|Caret (?:\[|of \d+ )|Document text (?:\[(?!element)|of \d+: )|Interface source |Capture status |Scope: |App: "
                    r"|Elements? [^:]*:?$|Native notes \(|Application menu:$|Menus unexpanded: |(?:tree|window): observation_|Window references: "
                    r"|Displayed pixels |Window \d+ bounds |Bounds can |Preview this point: |App click: |Global click: )")


class Unclear(Exception):
    """It cannot be told what an element says and what it holds."""


@dataclass(frozen=True)
class Shown:
    texts: list[str]
    others: int  # how many more elements with a name there are


def shown(tree: str, element: int, page: range | None = None) -> Shown | None:
    """What the window says beside this field. None: it cannot be told, or is too much to ask a model about whole. ``page``: the
    lines after ``Tree: full`` that are the web page with the field (``given_password._page``). Only what they say is told then."""
    labels = tree_labels(tree)
    if labels is NOT_READ:
        return None
    texts: dict[str, None] = {}
    others = 0
    field = entry = link = None  # how deep the field, the list or entry, and the link are that the line may be inside of
    told, part = True, False  # of the element above: whether it is told, and whether its lines are of a part that is not
    counted = False  # whether it is among the others already
    title: str | None = None  # of the window
    inside: Shown | None = None  # what the page says, once it is over
    rules: dict[int, tuple[bool, bool]] = {}  # of each element so far: whether it is told, and whether it is in a link
    alike: list[tuple[str, str]] = []  # what several elements say, with their numbers: they may stand further on

    def settle() -> None:
        nonlocal others
        for numbers, words in alike:
            each = [rules.get(number, (False, False)) for number in Alike("", _spans(numbers)).numbers()]
            if each and all(is_told for is_told, _ in each) and not has_address(words, any(in_link for _, in_link in each)):
                texts[words] = None
            else:
                others += 1
        alike.clear()

    owed: list[tuple[int, str]] = []  # how deep each element is that holds text, and what of it was not said inside it yet
    try:
        for index, line in enumerate(tree.partition("Tree: full")[2].splitlines()[1:], 1):
            if page and index == page.start:
                texts, others = {}, 0
                alike.clear()
            elif page and index == page.stop:
                settle()
                inside = Shown(list(filter(None, texts)), others)
            depth, own = len(line) - len(line.lstrip("\t")), line.strip()
            head, pieces = pieces_on(line)
            found = [(number, re.sub(rf"^\D*{number} ", "", words, count=1), labels.get(number, ())) for number, words in pieces]
            if not found:  # elements that the line only names together
                found = [(None, words, ()) for words in words_on(line)]
            if not found and (shared := shared_role(line)):  # a role of elements that it writes further on without one
                if field is None or depth <= field:
                    owed = _above(owed, depth)
                    entry = None if entry is not None and depth <= entry else entry
                    entry = depth if entry is None and _is_entry(shared.words) else entry
                    link = None if link is not None and depth <= link else link
                    field = depth if takes_typing(shared.words) else None
                    told, part, counted = False, False, False
                continue
            if not found:  # a part of the element above, more lines of its text, or the driver's own
                if field is not None or not own or _ABOUT.match(own):
                    continue
                shared_text = _SHARED_LINE.fullmatch(own)
                if shared_text and re.fullmatch(_HOLDS, shared_text[1]):
                    if not _NOTHING.fullmatch(shared_text[3]):
                        return None
                    continue
                if key := _OWN_LINE.fullmatch(own):
                    if re.fullmatch(_HOLDS, key[1]) and not _NOTHING.fullmatch(key[2]):
                        return None
                    part, own = not re.fullmatch(_SAYS, key[1]), key[2]
                elif _HELD.search(own):
                    return None
                elif shared_text:  # not of the element above: each of its own elements must be one that may say it
                    part = True
                    if re.fullmatch(_SAYS, shared_text[1]) and _NUMBERS.fullmatch(shared_text[2]) and shared_text[3]:
                        alike.append((shared_text[2], shared_text[3]))
                    elif not re.fullmatch(_KEYS, shared_text[1]):
                        others += 1
                    continue
                own = own.removeprefix("| ")
                if told and own and not part and not has_address(own, link is not None):
                    texts[own] = None
                elif own and not part and not counted:
                    others, counted = others + 1, True
                continue
            if field is not None and depth > field:
                continue
            owed = _above(owed, depth)
            entry = None if entry is not None and depth <= entry else entry
            link = None if link is not None and depth <= link else link
            # An element may stand without its role, where that is told of several at once.
            found = [(number, next((each for each in known if each.endswith(f" {words}")), words), known) for number, words, known in found]
            typed = [any(map(takes_typing, (words, *known))) for _, words, known in found]
            field = depth if any(typed) else None
            if entry is None and (head.lstrip().startswith(("Row", "(column"))
                                  or any(_is_entry(each) for _, words, known in found for each in (words, *known))):
                entry = depth
            if link is None and any(role_of(each, _LINKS) for _, words, known in found for each in (words, *known)):
                link = depth
            told, part, counted = False, False, False
            for (number, words, known), is_field in zip(found, typed):
                if is_field:
                    rules[number] = False, False
                    others += number != element or re.search(rf"(?:{_SAYS}): ", words) is not None
                    for key, value in _PART.findall(words):
                        owed = _less(owed, value) if key == "Value" else owed
                    continue
                for says, whole, role, unsaid in _each(words, title):
                    title = _bare(says[0]) if title is None and depth == 0 else title
                    if _is_read_only(whole):
                        owed = _less(owed, says[0])
                    if unsaid and len(found) > 1:
                        return None  # it cannot be told which of them has the elements below
                    owed = [*owed, (depth, unsaid)] if unsaid else owed
                    told = entry is None and any(role_of(each, _TOLD + _LINKS) for each in (whole, *(known if whole == words else ())))
                    if whole == words:  # not one written inside it
                        rules[number] = told and rules.get(number, (True, False))[0], link is not None
                    if told:
                        kept = [each for each in says if not has_address(each, link is not None) and not has_address(role)]
                        counted = len(kept) < len(says)
                        if any(kept):
                            name = f"{role} {says[0]}".strip() if says[0] in kept else role
                            texts.update(dict.fromkeys([name, *(each for each in says[1:] if each in kept)]))
                        others += counted
                    else:
                        counted = any(says)
                        others += counted
            if sum(map(len, texts)) > MAX_SHOWN:
                return None
        _above(owed, 0)
        settle()
    except Unclear:
        return None
    if sum(map(len, texts)) > MAX_SHOWN:
        return None
    return inside or Shown([each for each in texts if each], others)


def has_address(text: str, in_link: bool = False) -> bool:
    """Whether a text has a whole web address or, in a link, may have any part of where that leads."""
    if _WHOLE_ADDRESS.search(text):
        return True
    text = text.strip('" ')
    return in_link and (_ADDRESS.search(text) is not None or _PATH.fullmatch(text) is not None)


def _is_entry(words: str) -> bool:
    """Whether this element is a list, a menu or an entry in one, by its role or by a state: ``container (list)``."""
    if role_of(words, _TOLD):
        return False  # a "menu button" is no menu
    states = re.match(r'[^"()]*\(([^()]*)\)', words)
    return any(role_of(each.strip(), _ENTRIES) for each in (words, *(states[1].split(",") if states else ())))


def is_page(role: str) -> bool:
    return role_of(role, _PAGES)


def takes_typing(words: str) -> bool:
    """Whether what this element is called may be what was typed. A document is a web page as a rule; one to write in is marked."""
    return _is_text_field(words) or role_of(words, tuple(role for role in _FIELD if role != "document"))


def _is_read_only(words: str) -> bool:
    states = _ROLE_STATES.match(words)
    return states is not None and "read-only" in states[2].split(", ")


def _bare(text: str) -> str:
    """The text as it is compared: out of its quotes, without spaces and places of fields."""
    if re.fullmatch(_QUOTED, text):
        try:
            text = json.loads(text)
        except ValueError:
            pass
    return _BLANK.sub("", text)


def _above(owed: list[tuple[int, str]], depth: int) -> list[tuple[int, str]]:
    """The texts of the elements that one at this depth is inside of. The others are over, and must have been said whole."""
    if any(unsaid for above, unsaid in owed if above >= depth):
        raise Unclear
    return [each for each in owed if each[0] < depth]


def _less(owed: list[tuple[int, str]], said: str) -> list[tuple[int, str]]:
    """What is still not said of each text, now that this was. The driver writes the elements in the order of the text."""
    return [(depth, unsaid.removeprefix(_bare(said))) for depth, unsaid in owed]


def _unsaid(key: str, value: str, words: str, role: str, name: str, title: str | None) -> str:
    """What this element, which is no field, holds that is not known already."""
    if role_of(role, _TITLE_BARS):
        return "" if _bare(value) == title else _bare(value)
    if key in _ADDRESS_KEYS and _LEADS_TO.fullmatch(value.strip('"')) and (
            is_page(role) or _is_read_only(words) and role_of(role, _LINKS)):
        return ""
    if _is_read_only(words) and _bare(value) in _bare(name):
        return ""
    return _bare(value)


def parts_of(words: str) -> tuple[str, str, list[tuple[str, str]], list[str]]:
    """The role of an element, its name, what the driver writes of it by key, and the elements written inside it."""
    if bare := _NO_NAME.match(words):
        role, rest = bare[1], words[bare.end():]
    else:
        found = _ROLE_STATES.match(words) or _ROLE.match(words)
        role = found[0].strip() if found else ""
        rest = words[found.end() if found else 0:].strip()
    quoted = re.match(_QUOTED, rest)
    inside = _CHILD.split(rest[quoted.end():] if quoted else rest)
    rest = ((quoted[0] if quoted else "") + inside[0]).rstrip(" |")
    name = _NAMED.match(rest)[1]
    if _HELD.search(name.removeprefix(quoted[0]) if quoted else name):
        raise Unclear
    return role, name, _PART.findall(rest[len(name):]), inside[1:]


def _each(words: str, title: str | None) -> Iterator[tuple[list[str], str, str, str]]:
    """What an element says, its name first, and what those say that are written inside it; with the words and the role of each,
    and with what it holds that is not known already."""
    role, name, parts, inside = parts_of(words)
    says, unsaid = [name], ""
    for key, value in parts:
        if re.fullmatch(_HOLDS, key) and not _NOTHING.fullmatch(value):
            more = _unsaid(key, value, words, role, name, title)
            if more and (unsaid or key == "Selected text"):
                raise Unclear
            unsaid = unsaid or more
        if re.fullmatch(_SAYS, key):
            says.append(value)
    yield says, words, role, unsaid
    for child in inside:
        child = child.partition(" ")[2].removesuffix("]")
        if takes_typing(child):
            yield ["field"], "", "", ""
        else:
            yield from _each(child, title)
