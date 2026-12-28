"""A field for a password: whether a window shows one to sign in with, and the user's words without the passwords in them.

openSkydive types one after the user agreed, only into a field that is for a
password to sign in with by this look at its window (``sign_in_field``): it says yes only to what it can tell for sure.
What the user said is sent to the model that judges a step only without the passwords in it (``without_passwords``).
Nothing is kept.
"""

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from .code_apps import Reading
from .element_labels import _APP_READ, _name_of, _role_and_name, apps_read, identity, tree_labels
from .gate import _PASSWORD_ELSEWHERE, _PASSWORD_HINDI, risky_words
from .plan_steps import _ROLE, _ROLE_STATES, _SECRET, TooMuch, _is_text_field, tree_words
from .runs_commands import role_of
from .secret_fields import _FIELD, HIDDEN
from .tree_lines import pieces_on

# What a password to sign in with is called. A passcode, a PIN or a code has other names, and is the user's to type.
_NAMES = rf"(?:(?<![a-z])(?:password|passwd|pwd)(?![a-z])|{_PASSWORD_ELSEWHERE.pattern}|{_PASSWORD_HINDI.pattern})"
_NAME = re.compile(_NAMES, re.IGNORECASE)
_QUOTED = r"\"([^\"\n]+)\"|“([^”\n]+)”|‘([^’\n]+)’|「([^」\n]+)」|『([^』\n]+)』|`([^`\n]+)`|'([^'\n]+)'"
_END = r"(?![，。；：！？、）]|[,.;:!?)]+(?:\s|$))"  # a mark that ends or parts the sentence is no password
_VALUE = rf"{_END}(?:{_QUOTED}|([!-~]+|\S+))"
_SAID = re.compile(rf"{_NAMES}(?P<between>[^\n,，。；;]{{0,60}}?)(?:(?<![a-z])is(?![a-z])\s*[:：]?|[:：=](?!//)|[是为為]\s*[:：]?)\s*{_VALUE}",
                   re.IGNORECASE)
_BARE = re.compile(rf"{_NAMES}\s*{_VALUE}", re.IGNORECASE)
_PART = re.compile(r"[\n,，.。;；:：!！?？、(（]")
# "the password for Chat is": the app or website alone. Any other words there may deny it or make it a hint.
_FOR = re.compile(r"(?:for|to|of)\s+(\S.*)", re.IGNORECASE)
# What an address bar shows: a browser may leave out the scheme. The host is in the group.
_BAR = re.compile(r"(?:https?://(?=[^/?#]))?((?:[^\W_][\w-]*\.)+[^\W_][\w-]*|localhost)(?::\d+)?(?:[/?#]\S*)?", re.IGNORECASE)
_HOLDS = ("Value", "Control value")
_OF_A_TITLE = re.compile(rf"\b(?:URL|Document|{'|'.join(_HOLDS)}):(?! |$)")  # the driver writes a space after each key
_LINE = re.compile(r"(\t*)(.*)")
_PAGES = ("document", "web area", "文档")
# What the driver writes of an element after its name. It puts a name or a value with a comma in quotes.
_HELD_KEYS = "Value|(?:Native|Control|Range) value|Document text|Selected text"
_KEYS = (rf"(?:{_HELD_KEYS}|Description|Help|Visual label|Placeholder|URL|Document|Protected|Has popup|Labels for|Position|Minimum|Maximum|Activate"
         r"|(?:Secondary )?Actions)")
_IN_QUOTES = r'"(?:[^"\\]|\\.)*"'
_NO_NAME = re.compile(rf'([^"(,]*\([^()]*\)|[^\s"(,]+) (?={_KEYS}:)')
_NAMED = re.compile(rf"({_IN_QUOTES}|.*?)(?=(?:^|, ){_KEYS}:|$)")
_KEYED = re.compile(rf"(?:^|, )({_KEYS}):\s*({_IN_QUOTES}|.*?)(?=, {_KEYS}:|$)")
_HELD = re.compile(rf"\b(?:{_HELD_KEYS}):")
_CHILD = re.compile(r"(?:^| )\[(?=\d+ )")  # an element that the driver writes inside another's line
# The computer's own windows that ask for a password: a password typed there is the computer's, never an app's.
_SYSTEM = frozenset({
    "credential manager ui host", "credentialuibroker", "consent", "consent ui for administrative applications", "logonui",
    "windows logon user interface host", "windows security", "windows 安全中心", "windows 安全性", "windows 安全",
    "settings", "设置", "user account control", "用户帐户控制", "用户账户控制",
    "securityagent", "coreauthd", "coreautha", "loginwindow", "system settings", "system preferences", "系统设置", "系统偏好设置",
    "gnome-shell", "gcr-prompter", "gcr prompter", "lxpolkit", "kwalletd", "kwalletd5", "kwalletd6", "ksecretd", "sudo",
})
_SYSTEM_FAMILY = re.compile(r"polkit|pinentry|authentication[- ]agent")


class Unclear(Exception):
    """It cannot be told what an element is called and what it holds."""


class _Said(NamedTuple):
    start: int
    end: int
    texts: frozenset[str]  # the password, with and without the mark that may end the sentence
    sure: bool  # called a password to sign in with, and nothing else


def _said(words: str) -> list[_Said]:
    """All that these words may give as a password, as ``password is x`` and as ``password x``: what a pattern takes wrongly
    for one makes it unsure, and the password is left to the user."""
    found = []
    named = list(_SAID.finditer(words))
    clear = {match.start() for match in named if not match["between"].strip() or _FOR.fullmatch(match["between"].strip())}
    bare = [match for match in _BARE.finditer(words) if match.start() not in clear  # there the word after the name is "is"
            and not any(each.start(each.lastindex) <= match.start() < each.end(each.lastindex) for each in named)]
    for match in named + bare:
        group = match.lastindex
        value = match[group]
        between = (match.groupdict().get("between") or "").strip()
        place = _FOR.fullmatch(between)
        texts = {value} if match[0][-1] in "\"”’」』`'" and len(match[0]) - len(value) >= 2 and words[match.start(group) - 1] in "\"“‘「『`'" \
            else {value, value.rstrip(".,;")}
        owner = _PART.split(words[:match.start()])[-1].strip()
        sure = (not between or place is not None) and not risky_words(owner[-8:])
        end = match.start(group) + len(value if len(texts) == 1 else value.rstrip(".,;"))  # the mark is the sentence's
        found.append(_Said(match.start(group), end, frozenset(texts - {""}), sure))
    return found


def without_passwords(words: str, earlier: Sequence[str] = ()) -> str:
    """The user's words without the passwords named in them or ``earlier``, for a model beside the work. A word that tells of
    a step to ask about stays, unless it has a digit in it: it may be no password."""
    known = {text for each in (words, *earlier) for one in _said(each) if one.sure for text in one.texts}
    words = _cut(words, [each for each in _said(words)
                         if not risky_words(text := words[each.start:each.end]) or text.isascii() and re.search(r"\d", text)], HIDDEN)
    return _hide(words, {text for text in known if len(text) > 3 and not (text.isalpha() and risky_words(text))})


def _cut(words: str, found: Iterable[_Said], instead: str) -> str:
    """The words with each of these, which may overlap, replaced."""
    end = len(words)
    for each in sorted(found, key=lambda one: (one.end, one.start), reverse=True):
        if each.start < end:
            words = words[:each.start] + instead + words[min(each.end, end):]
            end = each.start
    return words


def _hide(words: str, texts: Iterable[str]) -> str:
    for text in sorted(texts, key=len, reverse=True):
        words = words.replace(text, HIDDEN)
    return words


def typed_text(reading: Reading | None) -> tuple[int, int | None] | None:
    """The element and the window of a step that does no more than type one text, written in the call, into one
    element. None: any other step."""
    if reading is None or len(reading.sites) != 1 or reading.refocuses or not (reading.ordered and reading.whole):
        return None
    site = reading.sites[0]
    if (site.method != "type_text" or not site.quoted or not site.text or site.shared or site.path
            or not isinstance(site.element, int) or not (site.window is None or type(site.window) is int)
            or not site.text.isprintable()):
        return None
    return site.element, site.window


class Field(NamedTuple):
    app: str
    name: str


def sign_in_field(tree: str, element: int) -> Field | None:
    """The app and the name of this field, where this whole read of a window shows it as one for a password to sign in with.
    None: it is for a code, a payment or the computer itself, or that cannot be told."""
    if len(apps_read(tree)) != 1 or not re.search(r"^Tree: full\b", tree, re.MULTILINE):
        return None
    app = _APP_READ.findall(tree)[0]
    try:
        elements = tree_words(tree)
    except TooMuch:
        return None
    words = elements.get(element, "")
    names = [_name_of(each) for each in elements.values()]
    if not _SECRET.search(words) or not _NAME.fullmatch(_name_of(words).strip(" *:：")):
        return None
    if _another_password(tree, element):
        return None  # one to set or to confirm, not to sign in with
    if _of_system(_plain(app)) or any(_of_system(name) for name in names) or any(
            _of_system(title.casefold()) for title in re.findall(r'^Window \d+: "([^"\n]*)"', tree, re.MULTILINE)):
        return None
    # In a browser only the page counts, by its place in the tree: the browser has buttons of its own for payments.
    page = _page(tree, element)
    counted = set(elements)
    if page:
        lines = _lines(tree)
        counted = {number for index in page for number in tree_words(lines[index])}
        if any(counted & set(tree_words(line)) for index, line in enumerate(lines) if index not in page):
            return None  # which of them is on the page cannot be told
    if any(risky_words(_NAME.sub(" ", _name_of(each))) for number, each in elements.items() if number in counted):
        return None
    return Field(app, _role_and_name(identity(words))[1].strip(" *:："))


def _another_password(tree: str, element: int) -> bool:
    """Whether the window has a password field of another name too. One of the same name may be the same one, shown twice."""
    labels = tree_labels(tree)
    mine = {_name_of(each).strip(" *:：") for each in labels[element]}
    return any(number != element and mine.isdisjoint(names := {_name_of(each).strip(" *:：") for each in known})
               and any(map(_takes_typing, known)) and any(map(_SECRET.search, known)) | any(map(_NAME.search, names))
               for number, known in labels.items())


def _plain(app: str) -> str:
    return re.sub(r"\.(?:exe|app)$", "", app.strip().casefold())


def _of_system(name: str) -> bool:
    return name in _SYSTEM or _SYSTEM_FAMILY.search(name) is not None


def _lines(tree: str) -> list[str]:
    return tree.partition("Tree: full")[2].splitlines()


def _around(lines: list[str], element: int) -> list[tuple[int, int]] | None:
    """The line of the element and of all that it is in, the outermost first, each with its depth. None: that cannot be told."""
    above: list[tuple[int, int]] = []
    found = None
    for index, line in enumerate(lines):
        depth = len(_LINE.fullmatch(line)[1])
        while above and above[-1][0] >= depth:
            above.pop()
        above.append((depth, index))
        if element in tree_words(line):
            if found is not None:
                return None
            found = list(above)
    return found


def _known(lines: list[str], index: int) -> list[tuple[str, str, str]]:
    """The role of each element on this line, with each address or value that the driver writes of it by key."""
    known = []
    if _OF_A_TITLE.search(lines[index]):
        raise Unclear
    for _, words in pieces_on(lines[index])[1]:
        role, parts = _parts_of(re.sub(r"^\D*\d+ ", "", words, count=1))
        # A value with a comma in it is in quotes, so an open one ends there: another key may follow, such as "Shortcut".
        known += [(role, "", ""), *((role, key, value.strip('"') if value.startswith('"') else value.partition(",")[0])
                                    for key, value in parts if key in ("URL", "Document", *_HOLDS))]
    return known


def _page(tree: str, element: int) -> range | None:
    """The lines, counted after ``Tree: full``, of the web page that the element is in, by the tree alone: the outermost document
    around it that has an address, and what is below it. A page can write what it likes there, but nothing outside. Windows gives
    the address as what the document holds, as it does for other apps' documents, so there it must be the one in the address bar
    too: a field outside every document.
    None: there is no such page, or it cannot be told."""
    lines = _lines(tree)
    if (around := _around(lines, element)) is None:
        return None
    try:
        top = next(((depth, index) for depth, index in around[:-1]
                    if any(_is_page(role) or key == "URL" and value for role, key, value in _known(lines, index))), None)
        if top is None or len(pieces_on(lines[top[1]])[1]) != 1:
            return None
        end = _end(lines, *top)
        own = [(key, value) for _, key, value in _known(lines, top[1]) if value and key in ("URL", *_HOLDS)]
        bars = _bars(lines, range(top[1], end))
        if not own or bars != {_host_of(value) for _, value in own} and (bars or any(key != "URL" for key, _ in own)):
            return None
    except Unclear:
        return None
    return range(top[1], end)


def _end(lines: list[str], depth: int, index: int) -> int:
    """The line after the last one below this one."""
    return next((after for after in range(index + 1, len(lines)) if len(_LINE.fullmatch(lines[after])[1]) <= depth), len(lines))


def _bars(lines: list[str], page: range) -> set[str]:
    """The hosts of all addresses that fields outside of this page and of any other document hold."""
    hosts, index = set(), 0
    while index < len(lines):
        known = [] if index in page else _known(lines, index)
        if index in page or any(_is_page(role) for role, _, _ in known):
            index = page.stop if index in page else _end(lines, len(_LINE.fullmatch(lines[index])[1]), index)
            continue
        hosts |= {_host_of(value) for role, key, value in known if key in _HOLDS and _takes_typing(role)} - {""}
        index += 1
    return hosts


def _host_of(address: str) -> str:
    match = _BAR.fullmatch(address)
    return match[1].casefold().removeprefix("www.") if match else ""


def _is_page(role: str) -> bool:
    return role_of(role, _PAGES)


def _takes_typing(words: str) -> bool:
    """Whether what this element is called may be what was typed. A document is a web page as a rule; one to write in is marked."""
    return _is_text_field(words) or role_of(words, tuple(role for role in _FIELD if role != "document"))


def _parts_of(words: str) -> tuple[str, list[tuple[str, str]]]:
    """The role of an element, and what the driver writes of it by key."""
    if bare := _NO_NAME.match(words):
        role, rest = bare[1], words[bare.end():]
    else:
        found = _ROLE_STATES.match(words) or _ROLE.match(words)
        role = found[0].strip() if found else ""
        rest = words[found.end() if found else 0:].strip()
    quoted = re.match(_IN_QUOTES, rest)
    inside = _CHILD.split(rest[quoted.end():] if quoted else rest)
    rest = ((quoted[0] if quoted else "") + inside[0]).rstrip(" |")
    name = _NAMED.match(rest)[1]
    if _HELD.search(name.removeprefix(quoted[0]) if quoted else name):
        raise Unclear
    return role, _KEYED.findall(rest[len(name):])
