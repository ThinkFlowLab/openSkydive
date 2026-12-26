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
        self.session = 0  # another value each time the driver began anew
        self._told: dict[int, str] = {}  # the name each number had when the model was last given it, also before that
        self._new: set[str] | None = None  # the ids shown since the driver last began anew; None: all of them
        self._ids: OrderedDict[str, str | None] = OrderedDict()  # an open app's id: its name, None when two were given

    def saw(self, selector: str, name: str | None) -> None:
        """An id shown with two names stands for neither: a text on the screen that looks like the driver's line cannot
        give a terminal's id another app's name."""
        self._ids[selector] = name if self._ids.get(selector, name) == name else None
        self._ids.move_to_end(selector)
        if self._new is not None:
            self._new.add(selector)
        if len(self._ids) > MAX_IDS:
            self._ids.popitem(last=False)

    def of(self, selector: str) -> str | None:
        return self._ids.get(selector)

    def unsure(self, selector: str) -> bool:
        """Whether this id was shown with two names."""
        return self._ids.get(selector, "") is None

    def tell(self, number: int, name: str) -> None:
        self._told[number] = name.strip().lower()

    def told(self, number: int) -> str | None:
        """Which app the model means by this number. Only to compare with ``listed``: after a reset it may be another's."""
        return self._told.get(number)

    def new_conversation(self) -> None:
        """The model has none of the numbers it was given; the driver still has them."""
        self._told = {}

    def renumbered(self, working: bool = False) -> None:
        """The driver gives new numbers from here on. ``working``: a task goes on, which keeps the names of its old ids
        until it ends."""
        self.listed, self._new, self.session = {}, set(), self.session + 1
        if not working:
            self.task_ended()

    def task_ended(self) -> None:
        """The ids of a driver session that ended go with the task."""
        if self._new is not None:
            for selector in self._ids.keys() - self._new:
                del self._ids[selector]
            self._new = None
