"""Which element numbers the model may use: one ledger for every brain (the jiuwen model, the realtime brain, any later
one), kept by the agent, not by the brain.

The driver numbers a window's elements per driver session, starting from 0 at a session's first read, and never anew
within one. A reset of its worker (a stop, a call cut by a pause or at its limit) or a new connection starts a new session:
the next read numbers the elements again, and an old number then names a live, different element (the v5 voice test:
after a pause mid-sum every key was two buttons off). The driver itself refuses only a number used before any read in
the new session.

So a call that names an element number runs only if, when the model planned it, it had been given a read of that app
made in the driver session the call runs in. "When it planned it" is the model call before the call (``planned``):
openJiuwen runs a reply's calls in order, one at a time (``parallel_tool_calls`` off), so a reply's calls are all
planned at that call. A reset since then, or no read of that app in this session before it, refuses the call
(``STALE_IDS``). The first result after a reset says so (``RENUMBERED_SAID``), whichever call it is: a brain that
hands out a reply's actions one by one stops its queue there.

Apps are keyed as the code names them, ``computer.app(1)`` or ``computer.app("Calculator")``, and by the name a
read's header gives, so a read by number and a click by name (or the other way round) are the same app.
"""

import ast
import builtins
import re
from dataclasses import dataclass, field, replace

from .after_pause import Seen, whole_window
from .app_bindings import App, Element, bound_apps
from .app_names import AppNames
from .element_labels import ElementLabels
from .window_frames import app_of  # the app a read's header names: ``App: "X".`` or ``Window 0: "T", App: "X"``

STALE_IDS = ("Not run: this code names an element number, and no read of its app in the driver's current session was "
             "given to you before you wrote it. The driver's worker was reset since (a pause, a stop or a call cut at "
             "its limit), or the app was not read yet in this task, so the numbers you have may name other elements. "
             "Read the window with app.read(full=True) and use only the numbers of that read.")
RENUMBERED_SAID = ("Discard all element numbers from before the reset. If this result includes the target window's "
                   "new full tree, use its numbers directly. Otherwise read it with app.read(full=True). "
                   "Plan only the remaining steps from the current state.")

# Before a request whose conversation has numbers of an ended driver session, and none of this one: after a stop, a pause or a
# failure the driver begins anew, and the model wrote the next task's first plan with the last one's element numbers (4 of 8
# refused, 12-25), or began with its app or window number (3 of 8 tasks, 12-26).
OLD_NUMBERS_NOTE = ("App, window and element numbers from before this message are no longer current, such as computer.app(3), "
                    "window=2 or element(5): use none of them. Give an app by its name. If a step must name a window or an "
                    "element, read the app first and use the numbers of that read.\n\n")

# After STALE_IDS when openSkydive read the window for the model (real_agent): nothing of the refused call was run.
READ_FOR_YOU = ("\n(openSkydive made that read for you now, and ran nothing of the call. Only the numbers below are "
                "current; those of every earlier read, of any app, are not. Check in it what was done already, then "
                "write the remaining steps.)\n\n")

# The driver's refusals of input to a window it gave no read of in this session, or with a number of none; nothing sent.
UNREAD = re.compile(r"^ComputerUseError: [^\n]*(?:has no delivered input context|element reference (?:was not observed|"
                    r"expired))[^\n]*\nEffect: none\b", re.M)
# After such a refusal, when openSkydive read the window for the model.
UNREAD_READ = ("\n(openSkydive read the window for you now. The action that failed was not sent, and is not sent again. "
               "Actions before it, or in the handling of the error, may have run: check below what was done, then write "
               "the remaining steps. Only the numbers below are current.)\n\n")
# On Windows a read without window= does not tell the driver where an app's keys go (54 of 54 first reads, 12-23).
WINDOW_FOR_KEYS = ("Give app.press_key, app.type_text and app.paste the window number from the latest read, as "
                   "app.press_key(\"enter\", window=1), or use the element's own method: a read without window= does not "
                   "set where they go.")
# The same for a run_plan step that gave no window number.
WINDOW_FOR_STEP = ("nothing was sent: the driver does not know which window this step's keys go to. In run_plan give the "
                   "step `window`, that window's number in the tree, or the `element` and `label` that take them")
# To the other calls of a reply one of whose calls openSkydive began a new read after.
PLANNED_BEFORE = ("Not run: a call before this one in your reply failed, and openSkydive read the window again after it. "
                  "Write the remaining steps from what that call returned; read the window first if it shows none.")

_ELEMENT_NUMBER = re.compile(r"\.element\(\s*\d+\s*[,)]")
_APP = re.compile(r"computer\.app\(\s*(?:(\d+)|\"([^\"\n]*)\"|'([^'\n]*)')")
_ANY_APP = re.compile(r"computer\.app\b")
_TREE_WHOLE = re.compile(r"^Tree: full\b", re.M)
_TREE_OTHER = re.compile(r"^Tree: (?!unchanged\b)", re.M)  # a tree that says anything but that nothing changed
_ONE_ELEMENT = re.compile(r"^Element \d+:", re.M)
_WINDOW_LINE = re.compile(r"^Window \d+\b", re.M)
_KEPT_BEHIND = re.compile(r"^Observation preparation: activation=\w+; window raise=unknown; foreground=false\.", re.M)
_ERROR_LINE = re.compile(r"^ComputerUseError", re.M)  # the driver's error, not a window's text in the tree
_HEADER_ID = re.compile(r"""Window \d+(?:: "(?:[^"\\]|\\.)*")?, App: "(?:[^"\\]|\\.)*"(?: \([^()]*\))?; computer\.app\('([^'\\\n]+)'\)""")
_HEADED = re.compile(r"^Window \d+.*$", re.M)
_OTHER_PART = re.compile(r"""App: |Action \[|Element \d+:|Captured text |Scope: application menu|Window \d+(?:: "(?:[^"\\]|\\.)*")?, App: """)
# A page of ``read_details()``, how the driver gives a tree it deferred: it names its app itself.
_DETAILS = re.compile(r'Captured interface metadata: \{"application":"((?:[^"\\]|\\.)*)"')
_WHOLE_LINE = re.compile(r"Tree: (?:full)(?:$|\.)")
_FAILED = ("ComputerUseError", "Not run", "Stopped", "Error")
_LISTED = re.compile(r"app=(\d+) '([^'\n]*)'")  # an apps list's line: the session's number of an app, and its name


def shows_window(text: str) -> bool:
    """Whether a read's result has the whole tree of a window."""
    return _TREE_WHOLE.search(text) is not None and _ERROR_LINE.search(text) is None


def names_a_window(text: str) -> bool:
    """Whether a read's result shows the app has a window: its tree, or the windows to choose from."""
    return shows_window(text) or _WINDOW_LINE.search(text) is not None


def kept_behind(text: str) -> bool:
    """Whether the driver asked Windows to bring the window it read to the front, and another one stayed there."""
    return _KEPT_BEHIND.search(text) is not None


def names_elements(code: str) -> bool:
    """Whether the code names an element by its number (``app.element(44)``)."""
    return bool(_ELEMENT_NUMBER.search(code))


def apps_of(code: str) -> set:
    """The apps the code names, as keys: ``("n", 1)`` for ``computer.app(1)``, ``("s", "calculator")`` for a name."""
    keys = set()
    for number, double, single in _APP.findall(code):
        keys.add(("n", int(number)) if number else ("s", (double or single).strip().lower()))
    return keys


# The methods of an app or an element whose answer can end with a window's tree.
_GIVE_TREE = frozenset({"read", "reopen", "click", "scroll", "drag", "gesture", "begin_drag", "type_text", "paste", "press_key",
                        "focus", "open_menu", "perform_action", "close_window", "read_details",
                        "perform", "move_to", "move_and_observe", "release"})


def apps_used(code: str, names: dict | None = None) -> set | None:
    """The apps a tree in the code's result can be of, as keys, by the app each handle was made for (app_bindings:
    ``names``, what earlier calls left); None among them for a handle whose app is not known. None when the code asks the
    driver for no tree, and one in its result is a text it printed."""
    names = names or {}
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    bound = {node.id for node in nodes if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)}
    bound |= {node.arg for node in nodes if isinstance(node, ast.arg)}
    bound |= {node.name for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    asks, unknown = False, False
    for node in nodes:
        if isinstance(node, ast.Attribute) and node.attr in _GIVE_TREE:
            asks, root = True, node.value
            while isinstance(root, (ast.Attribute, ast.Call, ast.Subscript, ast.Await)):
                root = root.func if isinstance(root, ast.Call) else root.value
            if isinstance(root, ast.Name) and root.id != "computer" and root.id not in bound:
                unknown = unknown or not isinstance(names.get(root.id), (App, Element))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not hasattr(builtins, node.func.id):
            asks = True  # a function, or a method kept in a name: one of an earlier call reads what it is given, or its own
            unknown = unknown or not (node.args or node.keywords or node.func.id in bound)
    if not asks:
        return None
    apps = {None if app is None else ("n", app) if isinstance(app, int) else ("s", app.strip().lower())
            for app in bound_apps(code, names)}
    return apps | {None} if unknown or not apps else apps


def whole_trees(text: str, blocks: list | None = None) -> list:
    """The whole trees of a result: for each its app's name and its id, as keys, None where its header gives none.
    ``blocks``: the texts of the result as the driver sent them. Its trees are blocks of their own, so a header counts only
    where one begins; in a joined text, at any line. One header is of the one tree after it, also of a deferred one."""
    found = []
    for block in [text] if blocks is None else blocks:
        header, open_ = (None, None), blocks is None
        for number, line in enumerate(block.split("\n")):
            if (open_ or not number) and (name := app_of(line)):
                by_id = _HEADER_ID.match(line)
                header = ("s", name.lower()), by_id and ("id", by_id[1].lower())
            elif details := _DETAILS.match(line):
                header = ("s", details[1].lower()), None
            elif line.startswith("Tree: "):
                if _TREE_WHOLE.match(line) and (open_ or header[0] or number < 2):  # ``Element 3:`` and its tree
                    found.append((header[0], header[1] if _WHOLE_LINE.match(line) else None))
                header = None, None
            elif _OTHER_PART.match(line):
                header = None, None
    return found


def one_app(code: str) -> str | None:
    """The app's name when the code names one app, by that name, wherever it calls computer.app; else None."""
    names = {double or single for _, double, single in _APP.findall(code)}
    if len(names) != 1 or len(_APP.findall(code)) != len(_ANY_APP.findall(code)):
        return None
    name = next(iter(names))
    return None if "\\" in name else name.strip() or None


def plan_app(app: object) -> set:
    """A run_plan's app (a number or a name) as keys."""
    if isinstance(app, bool):
        return set()
    if isinstance(app, int):
        return {("n", app)}
    if isinstance(app, str) and app.strip():
        return {("s", app.strip().lower())}
    return set()


@dataclass(frozen=True)
class Planned:
    session: int
    read: frozenset  # the apps the model had been given a read of in that session
    seen: dict = field(default_factory=dict)  # what the model had been given of each app (``IdLedger._seen``)


@dataclass
class IdLedger:
    session: int = 0
    _read: set = field(default_factory=set)  # apps read in this session and given to the model
    _names: dict = field(default_factory=dict)  # ("n", number) -> ("s", name), as a read's header named the app
    _planned: Planned | None = None
    _notice_due: bool = False
    _reread: bool = False  # a new read was due, for a refused call of this reply
    _superseded: bool = False  # and was begun: the reply's other calls were written before it
    _name_of_id: dict = field(default_factory=dict)  # ("id", an app's id in the driver) -> its name, as a read's header gave both
    _seen: dict = field(default_factory=dict)  # an app's key -> after_pause.Seen, for the first step after a pause
    _paused: bool = False  # the run was paused in this session, and the driver kept its numbers
    _shown: bool = False  # the model was given a result in this session, which may hold app and window numbers
    _outdated: bool = False  # and in one that ended
    _alias: dict = field(default_factory=dict)  # ("s", a name of an app) -> ("s", the name it is listed under)

    labels: ElementLabels = field(default_factory=ElementLabels)  # what this session's numbers showed, for the gate
    # And which apps they stand for. ``_names`` above is not a second copy of it: it is the names in what the model was given,
    # a read's header included, and only says which read covers which call. What is asked about never follows from it.
    app_names: AppNames = field(default_factory=AppNames)
    working: bool = False  # a task goes on

    def know_apps(self, apps) -> None:
        """The apps running at a task's start, as (name, windows, other names) (first_look.running_apps): any of an
        app's names then keys the same app, so a read through one name and a click through another agree. A name
        two apps share joins neither."""
        owners: dict = {}
        for name, _windows, *others in apps:
            for alias in {name, *(others[0] if others else ())}:
                owners.setdefault(("s", alias.strip().lower()), set()).add(("s", name.strip().lower()))
        self._alias = {alias: next(iter(apps_)) for alias, apps_ in owners.items() if len(apps_) == 1}

    def renew(self, notice: bool = True) -> None:
        """A new driver session: its worker reset, or its connection replaced or restarted. ``notice``: the next result
        says so; not for a worker that no task used (driver_warm.py)."""
        self.session += 1
        self._outdated, self._shown = self._outdated or self._shown, False
        self.labels.renumbered(self.working)
        self.app_names.renumbered(self.working)
        self._read, self._names = set(), {}  # app numbers are the session's too
        self._seen, self._name_of_id, self._paused = {}, {}, False
        self._notice_due = self._notice_due or notice

    def plan(self) -> None:
        """A model call starts: what it is given is what its calls are planned on."""
        self._planned = Planned(self.session, frozenset(self._read), dict(self._seen))
        self._reread = self._superseded = False

    def reread(self) -> bool:
        """Whether a refused call may be answered with a new read: once for a reply, whose other calls are refused too.
        Never where nothing notes what a reply was planned on (the classic agent): the new read would then make the old
        numbers of the reply's next call pass."""
        due, self._reread = self._planned is not None and not self._reread, True
        return due

    def reread_started(self) -> None:
        """The new read is sent, whether or not the model gets its text. In the driver it lifts the refusal of input to an app not read yet, so
        the reply's other calls, written before it, are not run (``superseded``)."""
        self._superseded = True

    def reread_undone(self) -> None:
        """The read found the app as the model was given it: the reply goes on, and one of its calls may need a read yet."""
        self._reread = False

    def new_task(self) -> None:
        """The last task may have ended in a reply that was held back; this one's first look is before its first
        reply."""
        self._superseded = False

    def began(self, new: bool) -> None:
        """A run begins. ``new``: of another task than the last one."""
        self.working = True
        if new:
            self.labels.new_task()

    def ended(self) -> None:
        """The task is over: what it kept of a driver session that ended goes now, not when the next one begins."""
        self.working = False
        self.labels.task_ended()
        self.app_names.task_ended()

    def new_conversation(self) -> None:
        """The model is given none of the earlier tasks: it has no old numbers to be told of, and was given no read,
        though the driver still has the numbers."""
        self._outdated = self._shown = False
        self.app_names.new_conversation()
        self._read, self._seen = set(), {}
        self._planned = self._planned and Planned(self.session, frozenset())  # ``labels`` stay: the numbers still name the same

    def reads_left_out(self) -> None:
        """A new task's model no longer has the windows that the tasks before it read: an element number of theirs is not
        one it can know, though the driver still has it. ``labels`` stay, as in a new conversation.

        A window number (``window=2``) is not refused. In one driver session it names the same window for good: the driver
        counts them up and never gives one again (its session/windows.py), so an old one names its window or none. After
        a reset the driver itself refuses input to a window that was not read since (``UNREAD``)."""
        self._read, self._seen = set(), {}
        self._planned = self._planned and Planned(self.session, frozenset())

    def only_old_numbers(self) -> bool:
        """Whether every number the conversation has, of an app, a window or an element, is of a driver session that ended."""
        return self._outdated and not self._shown

    def has_read(self) -> bool:
        """Whether the model has an app's whole tree in this session."""
        return bool(self._read)

    def superseded(self) -> bool:
        return self._superseded

    def _same(self, keys: set) -> set:
        """The keys and the other keys of the same app: its number and its name, where the name is of one app."""
        keys = set(keys) | {self._alias.get(key, key) for key in keys}  # any name of a listed app: the listed one
        out = set(keys)
        for key in keys:
            name = self._names.get(key, key)
            numbers = {n for n, other in self._names.items() if other == name}
            if len(numbers) <= 1:  # two apps of one name (two Chromes): a read of one is not one of the other
                out |= {name} | numbers
        return out

    def stale(self, code: str) -> bool:
        """Whether a call's element numbers may name other elements than the model saw (``STALE_IDS``)."""
        if not names_elements(code):
            return False
        return not self.current(apps_of(code))

    def current(self, apps: set) -> bool:
        """Whether the model planned on a read, in this driver session, of each of these apps (of any, if none is
        known)."""
        planned = self._planned if self._planned is not None else Planned(self.session, frozenset(self._read))
        if planned.session != self.session:
            return False
        if not apps:
            return any(kind != "id" for kind, _ in planned.read)
        read = self._same(set(planned.read))
        return all(self._same({app}) & read or ("id", app[1]) in planned.read for app in apps)

    def paused(self) -> None:
        """The run was paused, and the driver kept its numbers (code_loop.Worker.hold): what the model was given before may
        not be so any more."""
        self._paused = True

    def unseen(self, apps: set | None, holds: int) -> str | None:
        """For input to these apps (keys; None: not known): None when the model planned it on a read made since the run was last
        held. Else the window's tree as the model planned on it, or "" when there is none to compare with."""
        seen = self._planned_seen()
        if not self._paused and all(one.holds == holds for one in seen.values()):
            return None
        if not apps or None in apps:
            return None if any(one.holds == holds for one in seen.values()) else ""
        found = [next((seen[key] for key in self._kept_as(app) if key in seen), None) for app in apps]
        # One it was given nothing of can only have changed for it in a pause of this task (``next_task``).
        if all(one.holds == holds if one is not None else not self._paused for one in found):
            return None
        return found[0].tree if len(found) == 1 and found[0] is not None else ""

    def next_task(self, ended: int, now: int) -> None:
        """A new task begins: the end of the last one is counted as a hold too, but it is no pause. What the model had been given
        since the last pause, when the last task ended at ``ended`` holds, still counts as given since; what it was given before
        that pause keeps its lower count, which is all that is left of the pause."""
        self._paused = False
        self._seen = {key: replace(one, holds=now if one.holds == ended else one.holds) for key, one in self._seen.items()}
        if self._planned is not None:
            self._planned = replace(self._planned, seen=dict(self._seen))

    def never_given(self, apps: set) -> bool:
        """Whether the model planned on nothing it was given of these apps in this session."""
        return not {key for app in apps for key in self._kept_as(app)} & self._planned_seen().keys()

    def name_of(self, app: str) -> str | None:
        """The name of the app that the model names by this id, as a read's header gave both."""
        return self._name_of_id.get(("id", app.strip().lower()))

    def only_app(self) -> str | None:
        """The name of the one app whose whole tree the model planned on, or None when there are more, or none."""
        names = {app_of(one.tree) for one in self._planned_seen().values() if one.tree}
        return names.pop() if len(names) == 1 else None

    def _kept_as(self, app: tuple) -> list:
        """The keys under which ``_seen`` may have this app. The model may name it by the id that a read's header gives, and that
        id is of one app, where two may have one name: so it is asked first."""
        return [("id", app[1]), *self._same({app})]

    def still_so(self, apps: set, holds: int) -> None:
        """A read made now says what the model was given of these apps."""
        for seen in (self._planned_seen(), self._seen):
            looked = [seen[key] for app in apps for key in self._kept_as(app) if key in seen]
            for key, one in seen.items():  # the same read is kept under each name of its app
                if one in looked:
                    seen[key] = replace(one, holds=holds)

    def _planned_seen(self) -> dict:
        if self._planned is None:
            return self._seen
        return self._planned.seen if self._planned.session == self.session else {}

    def _looked(self, apps: set | None, text: str, holds: int) -> None:
        """A result without a whole tree to compare with later (part of one, only what changed, windows to choose from): the
        model has looked at the app since, or an app that never gives its whole tree would take no input after a pause.
        The tree it was given before stays when the driver says that nothing changed. A result that names no tree (windows to
        choose from, a receipt) says nothing of what a window read before showed, in whole or in part, so that stays as old as
        it is; it counts only for an app that never showed more."""
        if not apps or not text.strip() or _ERROR_LINE.search(text) or _ONE_ELEMENT.search(text):
            return
        name = app_of(text)
        keys = apps - {None} | ({("s", name.lower())} if name else set()) | self._ids_of(_HEADED.findall(text)[:1])
        says_more, says_so = _TREE_OTHER.search(text) is not None, re.search(r"^Tree: ", text, re.M) is not None
        for key in keys:
            one = next((self._seen[same] for same in self._same({key}) if same in self._seen), Seen("", holds, shown=False))
            if says_so or not one.shown:
                self._saw({key}, "" if says_more else one.tree, holds, shown=says_so)

    def _ids_of(self, headers: list) -> set:
        """The ids that these header lines give their apps, as keys; the names beside them are kept."""
        ids = set()
        for line in headers:
            if (by_id := _HEADER_ID.match(line)) and (name := app_of(line)):
                ids.add(key := ("id", by_id[1].lower()))
                self._name_of_id[key] = name if self._name_of_id.get(key, name) == name else None  # two names: neither
        return ids

    def _saw(self, keys: set, tree: str, holds: int, shown: bool = True) -> None:
        self._seen.update(dict.fromkeys({key for key in self._same(keys) if key != ("s", "")}, Seen(tree, holds, shown)))

    def given(self, code: str, text: str, names: dict | None = None, blocks: list | None = None, holds: int = 0) -> None:
        """A result given to the model: a whole tree in it makes the numbers of the app its header names this session's,
        whichever call gave it: ``app.reopen()`` ends with the tree of the window it opened (12-26). The driver does not
        mark which text of a result is its own and which the code printed, so a tree counts only for an app the code
        used (``apps_used``; ``names``: what earlier calls left). ``blocks``: the result's texts as the driver sent
        them. An apps list names the session's app numbers. ``holds``: how often the run had been held when the call began."""
        self._shown = self._shown or bool(text.strip())
        if text.lstrip()[:200].startswith(_FAILED):
            return
        if "list_apps" in code:
            for number, name in _LISTED.findall(text):
                self._names[("n", int(number))] = ("s", name.strip().lower())
                self.app_names.tell(int(number), name)
        apps = apps_used(code, names)
        if not shows_window(text):
            self._looked(apps, text, holds)
            return  # only a whole tree the model was given makes the numbers it shows the model's
        self._ids_of(_HEADED.findall(text))
        trees = whole_trees(text, blocks)
        if apps is None or not trees:
            return
        headers = {tree for tree in trees if tree[0] is not None}
        known = apps - {None}
        if not headers:  # an element's own read, or a driver that writes no header
            self._looked(apps, text, holds)
            self._read |= known if len(known) == 1 else set() if known else {("s", "")}
            return
        used = headers if None in apps else {  # a handle of an app that is not known may be of any of them
            (name, id_) for name, id_ in headers if self._listed(name) in map(self._listed, known)}
        by_id = {id_ for _, id_ in headers if id_ and ("s", id_[1]) in known}
        if not used and len(known) == len(headers) == 1:
            (name, _), = headers
            if by_id or not self._listed_apart(name, *known):  # the header may name the app in another language
                used = headers
        given = {key for header in used for key in header if key} | by_id
        self._read |= given
        if used and len(known) == 1 and None not in apps:
            app, = known
            if app[0] == "n":
                self._names.setdefault(app, min(used, key=str)[0])
            self._read.add(app)
            given.add(app)
        self._saw(given, whole_window(text, blocks) if len(headers) == 1 else "", holds)

    def _listed(self, key: tuple) -> tuple:
        """The name an app is listed under, for its number or any of its names."""
        key = self._names.get(key, key)
        return self._alias.get(key, key)

    def _listed_apart(self, *keys: tuple) -> bool:
        """Whether these are known to be different apps: each was listed, under another name."""
        names = {self._listed(key) for key in keys}
        return len(names) > 1 and names <= {*self._alias.values(), *self._names.values()}

    def given_plan(self, app: object, text: str, tree: str = "", holds: int = 0) -> None:
        """A run_plan's report given to the model: it ends with the app's whole tree, read after its last step. ``tree``: that
        tree alone; ``holds``: how often the run had been held when it was read."""
        self._shown = self._shown or bool(text.strip())
        keys = plan_app(app)
        if not _TREE_WHOLE.search(text):
            if tree:
                self._saw(keys, "", holds)  # as ``_looked``
            return
        header = app_of(text)
        if header:
            name = ("s", header.strip().lower())
            for key in keys:
                if key[0] == "n":
                    self._names.setdefault(key, name)
            keys.add(name)
        self._read |= keys
        self._saw(keys, whole_window(tree), holds)

    def notice(self) -> bool:
        """Whether this result is the first after a new session (``RENUMBERED_SAID``), once."""
        due, self._notice_due = self._notice_due, False
        return due


def planning(ledger: IdLedger, brain: object = None):
    """What the agent does at each of its model calls (jiuwen_rails.PlanningRail). A model behind the agent that
    hands one reply of its own out over several of the agent's calls (live_brain.LiveBrain) plans at its own model
    calls instead: it is given ``plan``, and the agent's calls take nothing."""
    if brain is not None and hasattr(brain, "plan"):
        brain.plan = ledger.plan
        return lambda: None
    return ledger.plan
