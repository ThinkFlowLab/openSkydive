"""Which app each number and id of the driver's stands for, as its results showed it: the one record of that.

An app that cannot be named is asked about as a terminal is (runs_commands.py), so this is kept as long as the driver keeps
its numbers, over several tasks, with the elements' labels (id_ledger.py). After a reset the driver gives the same numbers
to other apps, so the old ones are dropped at once. Its ids are new ones each time: an old one never stands for another
app."""

from collections import OrderedDict

Listed = tuple[str, tuple[str, ...], int | None]  # an app's name, its window titles, how many windows (None: not said)
MAX_IDS = 1000


class AppNames:
    def __init__(self) -> None:
        self.listed: dict[int, Listed] = {}  # the apps the last app list showed, by number
        self._ids: OrderedDict[str, str | None] = OrderedDict()  # an open app's id: its name, None when two were given

    def saw(self, selector: str, name: str | None) -> None:
        """An id shown with two names stands for neither: a text on the screen that looks like the driver's line cannot
        give a terminal's id another app's name."""
        self._ids[selector] = name if self._ids.get(selector, name) == name else None
        self._ids.move_to_end(selector)
        if len(self._ids) > MAX_IDS:
            self._ids.popitem(last=False)

    def of(self, selector: str) -> str | None:
        return self._ids.get(selector)

    def renumbered(self) -> None:
        """The driver gives new numbers from here on."""
        self.listed = {}
