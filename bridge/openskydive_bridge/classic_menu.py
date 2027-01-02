"""Safe mode: an item of a menu that Windows draws itself is chosen by its element number, as read, not at a point or by a key.

Neither a point nor a key says which item it chooses, and neither does an element whose text was not read. A step that chooses
"Delete" in one of those ways would run without the question that the same item has by its number. So while such a menu is open, a
step that may choose in it like that is not run, unless the user is asked about that step anyway (for a key). The model is told
to read the menu and to use the number. Escape, the arrows, Tab and other keys that put no character into a field go on, and so do
shortcuts with Ctrl or the Windows key.

A call that may open a menu ends there: nothing of the menu was read as the call was written, so whatever may choose in one
after that is not run, by its number neither. What opens one is read from the code of each call (``Site.opens``), and where the
code does not show it, it counts. Which app each part is for makes no difference.

Whether one is open is what Windows says (the class of its window), not what a title, a tree or the model says. Only that
kind of menu is known here: one that an app draws itself, as Windows 11's own context menu, is a window like any other.
Other systems have no such reader, and nothing is held back there.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from .chords import windows_key
from .code_apps import HARMLESS, PRESSES, TYPES, App, Reading, Site
from .secret_fields import NO_CHARACTER

if TYPE_CHECKING:
    from .runs_commands import CommandInput

MENU_WINDOW = "#32768"  # the class of every menu that Windows draws
_NO_ITEM = frozenset({"shift", "ctrl", "alt", "super", "apps"})  # besides ``NO_CHARACTER``

BY_NUMBER = ("In Safe mode an item of a menu is clicked by its element number, so that the user can be asked about it. Read the app, "
             "then click the item with app.element(number).click() and nothing else in the call.")
_WHAT = "a point, an element that was not read, or a key that may choose an item, which does not show what it chooses. "
MENU_OPEN = "Not run: a menu is open, and this step would press at " + _WHAT + BY_NUMBER
MENU_MAY_OPEN = ("Not run: this call may open a menu, and then it clicks, types or presses a key that may choose an item of it. "
                 "End the call where the menu opens. A mouse button or a key that the call does not write out may open one, too. "
                 "If there is no menu, write out the button or the key, and do one action in each call. " + BY_NUMBER)
MENU_NOT_READ = "Not run: Windows did not say whether a menu is open, and this step would press at " + _WHAT + BY_NUMBER


@dataclass(frozen=True)
class OpenMenus:
    """The apps with such a menu open, and every other app with a window, by the names in ``runs_commands.names``; and the
    window and the process of each menu: a number of a window may be given again, to a menu of another app."""

    apps: frozenset[str] = frozenset()
    others: frozenset[str] = frozenset()
    shown: frozenset[tuple[int, int]] = frozenset()


def _presses(site: Site) -> bool:
    """Whether this may press, or let go of, a button of the mouse, or do what such a press does. A method that a name holds
    counts: what it is, or what it is done on, was written elsewhere."""
    return site.kept or site.method not in TYPES and site.method not in HARMLESS and not (site.on_element and site.method == "open_menu")


def _chooses_by_key(site: Site) -> bool:
    """Whether this sends a key that may choose an item of an open menu: a character (an item's letter), Enter or Space, whatever
    is typed, and a key that the code does not tell."""
    if site.method not in TYPES or site.method == "paste":
        return False
    if site.text is None or site.method == "type_text":
        return site.text != ""
    held, key = windows_key(site.text)
    if key in ("return", "space"):
        return True
    return not ("super" in held or "ctrl" in held and "alt" not in held or NO_CHARACTER.fullmatch(key) or key in _NO_ITEM)


def only_unshown_keys(reading: Reading) -> bool:
    """Whether this sends only keys and text, and only a key that the code does not show may open a menu. The question about
    what the keys of such a step run is about all of it."""
    return all(site.method in HARMLESS or site.method in TYPES and not (site.opens and site.text) for site in reading.sites)


def opens_and_chooses(reading: Reading) -> bool:
    """Whether this may open a menu and then choose in it."""
    return any(before.opens and (_presses(site) or _chooses_by_key(site)) and (
        before.place < site.place or not reading.ordered or before is site and site.method in reading.loose)
        for before in reading.sites for site in reading.sites)


def unseen(reading: Reading, keys: bool, was_read: Callable[[int], bool]) -> list[Site]:
    """What in this step may choose an item of an open menu without showing which. ``was_read``: whether the text of the element
    of this number was."""
    def shown(site: Site) -> bool:
        return not site.kept and site.on_element and site.method in PRESSES and all(
            aim.what and all(isinstance(one, int) and was_read(one) for one in aim.what) for aim in site.aims)

    return [site for site in reading.sites if _presses(site) and not shown(site) or keys and _chooses_by_key(site)]


def reached(sites: list[Site], reading: Reading, menus: OpenMenus, commands: "CommandInput") -> bool:
    """Whether one of these may be on an open menu. The shared mouse presses whatever is there."""
    def on_it(app: object) -> bool:
        if not isinstance(app, App):
            return True
        called = commands.shown_as(app)
        return bool(called & menus.apps) or not called & menus.others

    return bool(menus.apps) and any(site.shared or any(map(on_it, commands.targets(site, reading))) for site in sites)
